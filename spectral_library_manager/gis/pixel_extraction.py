"""Extracts a spectrum from a raster layer at a map point — the "click a
hyperspectral/multispectral pixel to plot its spectrum" feature.

Band wavelengths are recovered, in order of preference, from:

1. GDAL band metadata — the standard ``IMAGERY`` domain
   (``CENTRAL_WAVELENGTH_UM`` / ``FWHM_UM``, written by GDAL >= 3.10 and by
   EMIT/EnMAP/PRISMA converters), or ENVI-style ``wavelength`` /
   ``wavelength_units`` / ``fwhm`` items.
2. Band names/descriptions that embed a wavelength (GDAL's ENVI driver
   writes descriptions like ``"Band 1 (450.000000 Nanometers)"``).
3. An explicit :class:`~..core.models.SensorProfile` supplied by the caller
   (e.g. "Sentinel-2 MSI L2A" for a stacked multispectral raster with no
   embedded wavelength metadata) — see :func:`candidate_sensors`.

If none is available, extraction fails loudly rather than silently
plotting a spectrum against a meaningless 1..N band-index axis.

The clicked point arrives in the *map canvas* CRS and is transformed to the
raster's own CRS before sampling — otherwise any project whose CRS differs
from the raster's (e.g. a UTM Sentinel-2 scene in a Web-Mercator project)
would sample the wrong pixel, or none at all.

Integer-coded reflectance (e.g. Sentinel-2/Landsat digital numbers with no
GDAL scale metadata) is detected and rescaled to 0-1 so it can be compared
with library reflectance; the applied factor is recorded in the spectrum's
``instrument`` field. Rasters that *do* carry GDAL scale/offset metadata are
already rescaled by QGIS itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointXY,
    QgsProject,
    QgsRaster,
    QgsRasterLayer,
)

from ..core.models import SensorBand, SensorProfile, Spectrum
from ..core.sensors import sensors_with_band_count

_WAVELENGTH_IN_NAME_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?)\s*(nanometers?|nanometres?|nm|micrometers?|micrometres?|microns?|um|µm)\b",
    re.IGNORECASE,
)

try:
    # QGIS 3.28+/4: Qgis.RasterIdentifyFormat.Value (scoped enum).
    _IDENTIFY_FORMAT_VALUE = Qgis.RasterIdentifyFormat.Value
except AttributeError:  # pragma: no cover - older API fallback
    _IDENTIFY_FORMAT_VALUE = QgsRaster.IdentifyFormatValue


@dataclass(frozen=True)
class BandWavelengths:
    """Per-band center wavelengths (nm) read from a raster, plus FWHMs when
    the raster documents them, and where the values came from."""

    centers_nm: tuple[float, ...]
    fwhms_nm: tuple[float, ...] | None
    source: str

    def as_sensor(self, label: str) -> SensorProfile | None:
        """A sensor profile built from the raster's own band metadata — lets
        library spectra be convolved to *this* raster's bands (only when
        FWHMs are known)."""

        if self.fwhms_nm is None:
            return None
        bands = tuple(
            SensorBand(index=i, name=f"band_{i + 1}", center_nm=c, fwhm_nm=f)
            for i, (c, f) in enumerate(zip(self.centers_nm, self.fwhms_nm))
        )
        return SensorProfile(key="raster", label=label, bands=bands)


def _unit_scale(unit: str | None, value: float) -> float:
    u = (unit or "").strip().lower()
    if u.startswith(("micro", "um", "µm")):
        return 1000.0
    if u.startswith(("nano", "nm")):
        return 1.0
    return 1000.0 if value < 30.0 else 1.0  # unit missing: infer from magnitude


def _gdal_band_wavelengths(layer: QgsRasterLayer) -> BandWavelengths | None:
    """Reads wavelengths from GDAL band metadata, if this is a GDAL layer."""

    if layer.providerType() != "gdal":
        return None
    try:
        from osgeo import gdal
    except ImportError:  # pragma: no cover - GDAL always ships with QGIS
        return None
    source = layer.dataProvider().dataSourceUri().split("|")[0]
    try:
        ds = gdal.Open(source)
    except Exception:  # noqa: BLE001 - unreadable by bare GDAL: fall back to band names
        return None
    if ds is None:
        return None

    centers: list[float] = []
    fwhms: list[float] = []
    for i in range(1, ds.RasterCount + 1):
        band = ds.GetRasterBand(i)
        imagery = band.GetMetadata("IMAGERY") or {}
        default = {k.lower(): v for k, v in (band.GetMetadata() or {}).items()}
        center = fwhm = None
        if "CENTRAL_WAVELENGTH_UM" in imagery:
            center = float(imagery["CENTRAL_WAVELENGTH_UM"]) * 1000.0
            if "FWHM_UM" in imagery:
                fwhm = float(imagery["FWHM_UM"]) * 1000.0
        elif "wavelength" in default:
            try:
                raw = float(default["wavelength"])
            except ValueError:
                return None
            scale = _unit_scale(default.get("wavelength_units"), raw)
            center = raw * scale
            if "fwhm" in default:
                try:
                    fwhm = float(default["fwhm"]) * scale
                except ValueError:
                    fwhm = None
        if center is None:
            return None
        centers.append(center)
        fwhms.append(fwhm if fwhm and fwhm > 0 else float("nan"))

    if not centers:
        return None
    has_fwhm = all(np.isfinite(fwhms))
    return BandWavelengths(tuple(centers), tuple(fwhms) if has_fwhm else None, "band metadata")


def _band_name_wavelengths(layer: QgsRasterLayer) -> BandWavelengths | None:
    provider = layer.dataProvider()
    centers = []
    for b in range(1, provider.bandCount() + 1):
        names = [layer.bandName(b)]
        if hasattr(provider, "bandDescription"):
            names.append(provider.bandDescription(b))
        match = None
        for name in names:
            match = _WAVELENGTH_IN_NAME_RE.search(name or "")
            if match:
                break
        if not match:
            return None
        value = float(match.group(1))
        unit = match.group(2).lower()
        if unit.startswith(("micro", "um", "µm")):
            value *= 1000.0
        centers.append(value)
    return BandWavelengths(tuple(centers), None, "band names") if centers else None


def read_band_wavelengths(layer: QgsRasterLayer) -> BandWavelengths | None:
    """Per-band wavelengths from the raster's own metadata, or ``None``.
    Returns ``None`` (rather than a partial/guessed list) unless *every*
    band yields a wavelength, since a mixed axis would silently corrupt
    every downstream plot/comparison."""

    return _gdal_band_wavelengths(layer) or _band_name_wavelengths(layer)


def guess_band_wavelengths_nm(layer: QgsRasterLayer) -> tuple[float, ...] | None:
    """Backwards-compatible shortcut: just the center wavelengths."""

    found = read_band_wavelengths(layer)
    return found.centers_nm if found else None


def candidate_sensors(layer: QgsRasterLayer, custom: list[SensorProfile] | None = None) -> list[SensorProfile]:
    """Sensor profiles whose band count matches the raster's — the only
    ones that can label its bands."""

    return sensors_with_band_count(layer.dataProvider().bandCount(), custom)


def to_layer_crs(layer: QgsRasterLayer, point: QgsPointXY, point_crs: QgsCoordinateReferenceSystem | None) -> QgsPointXY:
    if point_crs is None or not point_crs.isValid() or point_crs == layer.crs():
        return QgsPointXY(point)
    transform = QgsCoordinateTransform(point_crs, layer.crs(), QgsProject.instance())
    return transform.transform(QgsPointXY(point))


def extract_pixel_values(layer: QgsRasterLayer, point: QgsPointXY) -> dict[int, float]:
    """Per-band values at ``point`` (in the layer's own CRS), skipping
    no-data bands. Raises if the point falls outside the raster extent."""

    if not layer.extent().contains(point):
        raise ValueError("the clicked point is outside this raster — click inside its footprint")
    provider = layer.dataProvider()
    result = provider.identify(point, _IDENTIFY_FORMAT_VALUE)
    if not result.isValid():
        raise ValueError("the clicked point is outside this raster — click inside its footprint")
    values = {}
    for band, v in result.results().items():
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue  # None / NULL QVariant = no-data
        if np.isfinite(fv):
            values[band] = fv
    if not values:
        raise ValueError("this pixel is no-data in every band")
    return values


def reflectance_scale(values) -> tuple[float, str]:
    """Scale factor that brings integer-coded reflectance to 0-1:
    ``1e-4`` for the usual 0-10000 encoding (Sentinel-2, Landsat C2 after
    its own gain, most hyperspectral L2 products), ``1e-2`` for percent,
    else 1. Decided from the 99th percentile so a few saturated or
    specular bands cannot flip it."""

    v = np.asarray(values, dtype=np.float64)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return 1.0, ""
    p99 = float(np.percentile(np.abs(v), 99))
    if p99 > 150.0:
        return 1e-4, "DN × 0.0001, assumed"
    if p99 > 1.5:
        return 1e-2, "percent ÷ 100, assumed"
    return 1.0, ""


def extract_pixel_spectrum(
    layer: QgsRasterLayer,
    point: QgsPointXY,
    sensor: SensorProfile | None = None,
    point_crs: QgsCoordinateReferenceSystem | None = None,
    *,
    rescale: bool = True,
) -> Spectrum:
    """Extracts a pixel's per-band values at ``point`` and pairs them with
    wavelengths — read from the raster's metadata, or, if it has none, from
    ``sensor.centers_nm`` (band count must match).

    ``point_crs`` is the CRS ``point`` is expressed in (the map canvas's);
    ``None`` means it is already in the layer's CRS."""

    layer_point = to_layer_crs(layer, point, point_crs)
    raw_values = extract_pixel_values(layer, layer_point)
    n_bands = layer.dataProvider().bandCount()

    found = read_band_wavelengths(layer)
    if found is not None and len(found.centers_nm) == n_bands:
        wavelengths = found.centers_nm
        source = found.source
    else:
        if sensor is None:
            raise ValueError(
                "this raster has no embedded band-wavelength metadata; pick a sensor "
                "profile (e.g. Sentinel-2 MSI L2A) to assign band wavelengths"
            )
        if sensor.n_bands != n_bands:
            raise ValueError(
                f"sensor {sensor.label!r} has {sensor.n_bands} bands but the raster has {n_bands}"
            )
        wavelengths = sensor.centers_nm
        source = sensor.label

    ordered_values = [raw_values.get(b) for b in range(1, n_bands + 1)]
    pairs = [(w, v) for w, v in zip(wavelengths, ordered_values) if v is not None]
    if len(pairs) < 2:
        raise ValueError("fewer than 2 valid bands at this pixel")
    pairs.sort(key=lambda p: p[0])
    w_sorted, v_sorted = zip(*pairs)
    values = np.asarray(v_sorted, dtype=np.float64)

    notes = [source]
    if rescale:
        factor, note = reflectance_scale(values)
        if factor != 1.0:
            values = values * factor
            notes.append(note)

    return Spectrum(
        id=None,
        sample_id=None,
        wavelengths_nm=tuple(float(w) for w in w_sorted),
        values=tuple(float(v) for v in values),
        value_type="reflectance",
        instrument=f"pixel @ {layer.name()} ({'; '.join(notes)})",
        source_file=layer.source(),
    )
