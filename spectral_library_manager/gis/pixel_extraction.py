"""Extracts a spectrum from a raster layer at a map point — the "click a
hyperspectral/multispectral pixel to plot its spectrum" feature.

Wavelengths are recovered, in order of preference, from:

1. Band descriptions that embed a wavelength (GDAL's ENVI driver writes
   band descriptions like ``"Band 1 (450.000000 Nanometers)"`` when the
   source ``.hdr`` has a ``wavelength`` field — the common case for real
   hyperspectral cubes).
2. An explicit :class:`~..core.models.SensorProfile` supplied by the
   caller (e.g. the user picks "Sentinel-2 MSI" for a stacked multispectral
   raster with no embedded wavelength metadata).

If neither is available, extraction fails loudly rather than silently
plotting a spectrum against a meaningless 1..N band-index axis.
"""

from __future__ import annotations

import re

from qgis.core import Qgis, QgsPointXY, QgsRaster, QgsRasterLayer

from ..core.models import SensorProfile, Spectrum

_WAVELENGTH_IN_NAME_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?)\s*(nanometers?|nm|micrometers?|microns?|um)", re.IGNORECASE
)

try:
    # QGIS 3.28+/4: Qgis.RasterIdentifyFormat.Value (scoped enum).
    _IDENTIFY_FORMAT_VALUE = Qgis.RasterIdentifyFormat.Value
except AttributeError:  # pragma: no cover - older API fallback
    _IDENTIFY_FORMAT_VALUE = QgsRaster.IdentifyFormatValue


def guess_band_wavelengths_nm(layer: QgsRasterLayer) -> tuple[float, ...] | None:
    """Tries to read per-band center wavelengths from band descriptions.
    Returns ``None`` (rather than a partial/guessed list) unless *every*
    band yields a wavelength, since a mixed axis would silently corrupt
    every downstream plot/comparison."""

    provider = layer.dataProvider()
    n_bands = provider.bandCount()
    wavelengths = []
    for b in range(1, n_bands + 1):
        name = provider.generateBandName(b) if hasattr(provider, "generateBandName") else layer.bandName(b)
        match = _WAVELENGTH_IN_NAME_RE.search(name or "")
        if not match:
            return None
        value = float(match.group(1))
        unit = match.group(2).lower()
        if unit.startswith(("micro", "um")):
            value *= 1000.0
        wavelengths.append(value)
    return tuple(wavelengths)


def extract_pixel_values(layer: QgsRasterLayer, point: QgsPointXY) -> dict[int, float]:
    """Raw per-band values at ``point`` (in the layer's own CRS), skipping
    no-data bands. Raises if the point falls outside the raster extent."""

    provider = layer.dataProvider()
    result = provider.identify(point, _IDENTIFY_FORMAT_VALUE)
    if not result.isValid():
        raise ValueError("clicked point is outside the raster's extent")
    values = {band: v for band, v in result.results().items() if v is not None}
    if not values:
        raise ValueError("no valid (non-nodata) band values at this pixel")
    return values


def extract_pixel_spectrum(
    layer: QgsRasterLayer,
    point: QgsPointXY,
    sensor: SensorProfile | None = None,
) -> Spectrum:
    """Extracts a pixel's per-band values at ``point`` and pairs them with
    wavelengths — either read from band metadata, or, if that fails, from
    ``sensor.centers_nm`` (band-count must match)."""

    raw_values = extract_pixel_values(layer, point)
    n_bands = layer.dataProvider().bandCount()

    wavelengths = guess_band_wavelengths_nm(layer)
    source = "band metadata"
    if wavelengths is None:
        if sensor is None:
            raise ValueError(
                "this raster has no embedded band-wavelength metadata; pick a sensor "
                "profile (e.g. Sentinel-2 MSI) to assign band wavelengths"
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

    return Spectrum(
        id=None,
        sample_id=None,
        wavelengths_nm=tuple(float(w) for w in w_sorted),
        values=tuple(float(v) for v in v_sorted),
        value_type="reflectance",
        instrument=f"pixel @ {layer.name()} ({source})",
        source_file=layer.source(),
    )
