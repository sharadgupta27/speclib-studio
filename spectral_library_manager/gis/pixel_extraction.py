"""Reads spectra from raster layers of any format QGIS can open. This is
the "click a pixel to plot its spectrum" feature.

It works in three steps:

1. :func:`describe_raster` collects the raw band metadata of a layer from
   GDAL (any GDAL format: GeoTIFF/COG, ENVI, ERDAS IMG, JPEG2000, NetCDF,
   HDF5, GeoPackage, VRT, PNG/JPEG with world files, ...). Non-GDAL
   providers (WCS, virtual rasters, ...) are described from the QGIS
   provider alone.
2. :func:`analyse_layer` decides which bands are spectral, their
   wavelengths and the reflectance scaling. The pure rules live in
   :mod:`..core.raster_metadata`. Per-band file scenes (Landsat
   ``..._SR_B4.TIF``, Sentinel-2 ``..._B04_10m.jp2``) loaded as separate
   layers are assembled into one spectrum. Settings the user saved for a
   layer (sensor, band wavelengths, included bands, scaling) are stored as
   layer custom properties, so they travel with the QGIS project.
3. :func:`extract_pixel` reads a 1×1, 3×3 or 5×5 pixel window through the
   provider (``QgsRasterDataProvider.block``), with no-data masked. It
   returns the window mean and standard deviation per band.

The clicked point arrives in the map canvas CRS and is transformed to each
layer's own CRS. QGIS already applies GDAL scale/offset metadata to the
values it returns, so the plugin only adds scaling the file does not
document.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
from dataclasses import dataclass, field

import numpy as np
from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsPointXY,
    QgsProject,
    QgsRaster,
    QgsRasterLayer,
    QgsRectangle,
)

from ..core import raster_metadata as rm
from ..core.models import SensorBand, SensorProfile, Spectrum
from ..core.sensors import sensors_with_band_count

SETTINGS_PROPERTY = "spectral_manager/raster_settings"

try:  # QGIS 3.30+/4: Qgis.RasterIdentifyFormat
    _IDENTIFY_FORMAT_VALUE = Qgis.RasterIdentifyFormat.Value
except AttributeError:  # pragma: no cover - QGIS 3.28: the same value, scoped access
    _IDENTIFY_FORMAT_VALUE = QgsRaster.IdentifyFormat.IdentifyFormatValue


class NeedsBandWavelengths(ValueError):
    """The raster documents no wavelengths: the user must name its sensor
    or type the band wavelengths (see the Raster settings dialog)."""

    def __init__(self, layer_name: str, n_bands: int, candidates: list[SensorProfile]):
        self.layer_name = layer_name
        self.n_bands = n_bands
        self.candidates = candidates
        super().__init__(
            f"“{layer_name}” has {n_bands} spectral bands but no wavelength metadata: "
            "choose its sensor or enter the band wavelengths in Raster settings"
        )


# --------------------------------------------------------------------------- per-layer user settings


@dataclass
class RasterSettings:
    """What the user decided for one layer. It is saved in the layer's
    custom properties, so it is stored in the .qgz project."""

    sensor_key: str | None = None  # a built-in or custom sensor labelling the bands
    centers_nm: list[float] | None = None  # explicit per-spectral-band wavelengths ("custom")
    fwhms_nm: list[float] | None = None
    excluded_bands: list[int] = field(default_factory=list)  # 1-based band numbers the user switched off
    scale_factor: float | None = None  # manual scaling; None = automatic
    scale_offset: float = 0.0

    def to_json(self) -> str:
        return json.dumps(self.__dict__)

    @classmethod
    def from_json(cls, text: str | None) -> "RasterSettings":
        if not text:
            return cls()
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            return cls()
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        try:
            return cls(**known)
        except TypeError:
            return cls()

    @property
    def is_empty(self) -> bool:
        return self == RasterSettings()


def load_settings(layer: QgsRasterLayer) -> RasterSettings:
    try:
        return RasterSettings.from_json(layer.customProperty(SETTINGS_PROPERTY, ""))
    except Exception:  # noqa: BLE001 - a corrupt property must never block picking
        return RasterSettings()


def save_settings(layer: QgsRasterLayer, settings: RasterSettings) -> None:
    if settings.is_empty:
        layer.removeCustomProperty(SETTINGS_PROPERTY)
    else:
        layer.setCustomProperty(SETTINGS_PROPERTY, settings.to_json())


# --------------------------------------------------------------------------- describing a layer


def _gdal_source(layer: QgsRasterLayer) -> str:
    return layer.dataProvider().dataSourceUri().split("|")[0]


def describe_raster(layer: QgsRasterLayer) -> rm.RasterDescription:
    """Raw band metadata of ``layer`` (see :class:`core.raster_metadata.RasterDescription`)."""

    provider = layer.dataProvider()
    n = provider.bandCount()
    bands = []
    for b in range(1, n + 1):
        bands.append(
            rm.BandInfo(
                number=b,
                name=layer.bandName(b) or "",
                description=provider.bandDescription(b) if hasattr(provider, "bandDescription") else "",
                color_interp=_qgis_color_interp_name(provider, b),
            )
        )
    desc = rm.RasterDescription(bands=bands, data_type=_data_type_name(provider), source=layer.source())
    if layer.providerType() != "gdal":
        return desc
    try:
        from osgeo import gdal

        with _quiet_gdal(gdal):
            ds = gdal.Open(_gdal_source(layer))
    except Exception:  # noqa: BLE001 - not readable by bare GDAL: keep the provider-only description
        return desc
    if ds is None or ds.RasterCount != n:
        return desc
    desc.dataset_metadata = dict(ds.GetMetadata() or {})
    domains = ds.GetMetadataDomainList() or []
    if "ENVI" in domains:
        desc.envi = dict(ds.GetMetadata("ENVI") or {})
    for info in bands:
        band = ds.GetRasterBand(info.number)
        info.metadata = dict(band.GetMetadata() or {})
        info.imagery = dict(band.GetMetadata("IMAGERY") or {})
        info.description = band.GetDescription() or info.description
        info.color_interp = gdal.GetColorInterpretationName(band.GetColorInterpretation()) or info.color_interp
        info.scale = band.GetScale() if band.GetScale() is not None else 1.0
        info.offset = band.GetOffset() if band.GetOffset() is not None else 0.0
    desc.data_type = gdal.GetDataTypeName(ds.GetRasterBand(1).DataType) or desc.data_type
    return desc


class _quiet_gdal:
    """Suppresses GDAL's stderr chatter while probing (restores state)."""

    def __init__(self, gdal):
        self._gdal = gdal

    def __enter__(self):
        self._gdal.PushErrorHandler("CPLQuietErrorHandler")
        return self

    def __exit__(self, *exc):
        self._gdal.PopErrorHandler()
        return False


_COLOR_INTERP_NAMES = {
    "GrayIndex": "Gray", "PaletteIndex": "Palette", "RedBand": "Red", "GreenBand": "Green",
    "BlueBand": "Blue", "AlphaBand": "Alpha",
}


def _qgis_color_interp_name(provider, band: int) -> str:
    try:
        value = provider.colorInterpretation(band)
        name = getattr(value, "name", None) or str(value).split(".")[-1]
        return _COLOR_INTERP_NAMES.get(name, name)
    except Exception:  # noqa: BLE001
        return "Undefined"


_QGIS_DATA_TYPES = {
    "Byte": "Byte", "Int8": "Int8", "UInt16": "UInt16", "Int16": "Int16", "UInt32": "UInt32", "Int32": "Int32",
    "Float32": "Float32", "Float64": "Float64",
}


def _data_type_name(provider) -> str:
    try:
        value = provider.dataType(1)
        name = getattr(value, "name", None) or str(value).split(".")[-1]
        return _QGIS_DATA_TYPES.get(name, "Float32")
    except Exception:  # noqa: BLE001
        return "Float32"


# --------------------------------------------------------------------------- the spectral layout of a layer


@dataclass
class Channel:
    """One spectral band: which layer/band it is read from and its wavelength."""

    layer: QgsRasterLayer
    band: int
    center_nm: float
    fwhm_nm: float | None
    name: str


@dataclass
class RasterSpectralSource:
    """Everything needed to turn a click into a spectrum for one layer
    (or for one per-band-file scene)."""

    anchor: QgsRasterLayer
    label: str
    channels: list[Channel]
    wavelength_source: str
    scaling: rm.Scaling
    notes: list[str] = field(default_factory=list)
    sensor: SensorProfile | None = None  # the profile that labelled the bands, if any
    is_scene: bool = False
    n_raster_bands: int = 0
    excluded: list[int] = field(default_factory=list)  # band numbers not used (alpha, bad, user-excluded)

    @property
    def centers_nm(self) -> tuple[float, ...]:
        return tuple(c.center_nm for c in self.channels)

    @property
    def layer_ids(self) -> list[str]:
        return list(dict.fromkeys(c.layer.id() for c in self.channels))

    def as_sensor(self) -> SensorProfile | None:
        """A sensor profile from this raster's own bands, for convolving
        library spectra to them. Only available when every band's FWHM is
        known."""

        if self.sensor is not None and len(self.sensor.bands) == len(self.channels):
            return self.sensor
        if any(c.fwhm_nm is None or not c.fwhm_nm > 0 for c in self.channels):
            return None
        bands = tuple(
            SensorBand(index=i, name=c.name or f"band_{c.band}", center_nm=c.center_nm, fwhm_nm=float(c.fwhm_nm))
            for i, c in enumerate(self.channels)
        )
        return SensorProfile(key=f"raster:{self.anchor.id()}", label=self.label, bands=bands)

    def summary(self) -> str:
        parts = [f"{len(self.channels)} bands", f"{self.channels[0].center_nm:.0f}–{self.channels[-1].center_nm:.0f} nm"]
        parts.append(f"wavelengths: {self.wavelength_source}")
        if self.scaling.note:
            parts.append(self.scaling.note)
        return " · ".join(parts)


def candidate_sensors(layer: QgsRasterLayer, custom: list[SensorProfile] | None = None) -> list[SensorProfile]:
    """Sensor profiles whose band count matches the layer's spectral bands
    (alpha and bad bands excluded)."""

    desc = describe_raster(layer)
    mask, _notes = rm.spectral_band_mask(desc)
    return sensors_with_band_count(sum(mask), custom)


def _sample_values(layer: QgsRasterLayer, bands: list[int], size: int = 64) -> list[float]:
    """A decimated read of up to three bands over the whole layer, used to
    infer undocumented scaling from the value range."""

    provider = layer.dataProvider()
    extent = layer.extent()
    picks = [bands[0], bands[len(bands) // 2], bands[-1]] if len(bands) >= 3 else list(bands)
    values: list[float] = []
    for b in dict.fromkeys(picks):
        arr = None
        with contextlib.suppress(Exception):  # an unreadable band just contributes no samples
            arr = _block_to_array(provider.block(b, extent, size, size), size, size)
        if arr is not None:
            values.extend(float(x) for x in arr[np.isfinite(arr)].ravel())
    return values


def _custom_sensor(key: str | None, custom: list[SensorProfile]) -> SensorProfile | None:
    if not key:
        return None
    from ..core.sensors import BUILTIN_SENSORS

    if key in BUILTIN_SENSORS:
        return BUILTIN_SENSORS[key]
    return next((s for s in custom if s.key == key), None)


def analyse_layer(
    layer: QgsRasterLayer,
    *,
    settings: RasterSettings | None = None,
    custom_sensors: list[SensorProfile] | None = None,
    project_layers: list[QgsRasterLayer] | None = None,
) -> RasterSpectralSource:
    """Works out how to read spectra from ``layer``.

    Raises :class:`NeedsBandWavelengths` when the raster documents no
    wavelengths and no saved settings say what its bands are, and
    ``ValueError`` (with a user-facing message) for rasters that cannot
    carry a spectrum (paletted/classified images, a single band that is not
    part of a recognised per-band scene)."""

    settings = settings if settings is not None else load_settings(layer)
    custom = list(custom_sensors or [])
    desc = describe_raster(layer)
    if not desc.bands:
        raise ValueError(f"“{layer.name()}” has no bands")
    if rm.is_palette_image(desc):
        raise ValueError(
            f"“{layer.name()}” is a paletted (classified) image: its pixel values are class codes, not a spectrum"
        )
    mask, notes = rm.spectral_band_mask(desc)
    # Wavelengths are assigned to the automatically detected spectral bands
    # (alpha and ENVI bad bands removed); bands the user switched off are
    # dropped only afterwards, so a sensor profile still matches its count.
    spectral = [b.number for b, keep in zip(desc.bands, mask) if keep]

    if len(desc.bands) == 1 and not settings.centers_nm:
        scene = _assemble_scene(layer, desc, project_layers, settings)
        if scene is not None:
            return scene
        raise ValueError(
            f"“{layer.name()}” is a single-band raster. Load the scene's other band files as layers too "
            "(Landsat …_SR_B1…B7.TIF or Sentinel-2 …_B02…B12.jp2 are assembled automatically), or use a "
            "multi-band image"
        )
    if len(spectral) < 2:
        raise ValueError(f"“{layer.name()}” has fewer than 2 usable spectral bands")

    assigned = _assign_wavelengths(desc, spectral, settings, custom)
    if assigned is None:
        raise NeedsBandWavelengths(layer.name(), len(spectral), sensors_with_band_count(len(spectral), custom))
    centers, fwhms, names, source, sensor = assigned

    channels = [
        Channel(layer=layer, band=b, center_nm=c, fwhm_nm=f, name=n)
        for b, c, f, n in zip(spectral, centers, fwhms, names)
    ]
    user_excluded = sorted(set(settings.excluded_bands) & set(spectral))
    if user_excluded:
        channels = [c for c in channels if c.band not in user_excluded]
        notes.append(f"{len(user_excluded)} band{'s' if len(user_excluded) != 1 else ''} switched off in Raster settings")
        if len(channels) < 2:
            raise ValueError(f"“{layer.name()}”: fewer than 2 bands are switched on in Raster settings")
    channels.sort(key=lambda ch: ch.center_nm)
    _check_unique_wavelengths(channels, layer.name())
    scaling = _scaling_for(layer, desc, spectral, settings)
    return RasterSpectralSource(
        anchor=layer,
        label=layer.name(),
        channels=channels,
        wavelength_source=source,
        scaling=scaling,
        notes=notes,
        sensor=sensor if not user_excluded else None,
        n_raster_bands=len(desc.bands),
        excluded=sorted({b.number for b, keep in zip(desc.bands, mask) if not keep} | set(user_excluded)),
    )


@dataclass
class LayerInspection:
    """What the Raster settings dialog shows about a layer before any user setting."""

    desc: rm.RasterDescription
    driver: str
    spectral_bands: list[int]  # after automatic exclusions
    auto_excluded: dict[int, str]  # band number -> reason
    auto_wavelengths: rm.WavelengthResult | None  # for spectral_bands only
    auto_scaling: rm.Scaling
    candidates: list[SensorProfile]


def inspect_layer(layer: QgsRasterLayer, custom_sensors: list[SensorProfile] | None = None) -> LayerInspection:
    desc = describe_raster(layer)
    mask, _notes = rm.spectral_band_mask(desc)
    alpha = {b.number for b in desc.bands if b.color_interp.lower() == "alpha"}
    good = rm.good_band_flags(desc)
    excluded = {}
    for b, keep, g in zip(desc.bands, mask, good):
        if not keep:
            excluded[b.number] = "alpha (transparency)" if b.number in alpha else ("bad band (ENVI bbl)" if not g else "excluded")
    spectral = [b.number for b, keep in zip(desc.bands, mask) if keep]
    found = rm.resolve_wavelengths(desc)
    auto = None
    if found is not None:
        auto = rm.WavelengthResult(
            tuple(found.centers_nm[b - 1] for b in spectral),
            tuple(found.fwhms_nm[b - 1] for b in spectral) if found.fwhms_nm else None,
            found.source,
        )
    else:
        rgb = _rgb_bands(desc, spectral)
        if rgb is not None:
            auto = rm.WavelengthResult(tuple(rgb[0]), tuple(rgb[1]), "RGB colour bands (approximate camera response)")
    driver = layer.providerType()
    if driver == "gdal":
        with contextlib.suppress(Exception):
            from osgeo import gdal

            with _quiet_gdal(gdal):
                ds = gdal.Open(_gdal_source(layer))
            if ds is not None and ds.GetDriver() is not None:
                driver = ds.GetDriver().LongName or ds.GetDriver().ShortName
    scaling = _scaling_for(layer, desc, spectral or [1], RasterSettings())
    return LayerInspection(
        desc=desc,
        driver=driver,
        spectral_bands=spectral,
        auto_excluded=excluded,
        auto_wavelengths=auto,
        auto_scaling=scaling,
        candidates=sensors_with_band_count(len(spectral), custom_sensors),
    )


def _assign_wavelengths(desc: rm.RasterDescription, spectral: list[int], settings: RasterSettings, custom: list[SensorProfile]):
    """``(centers, fwhms, names, source, sensor)`` for the ``spectral``
    bands, or ``None``. In order: wavelengths typed in Raster settings, the
    sensor chosen there, the file's own metadata, then RGB colour bands."""

    n = len(spectral)
    names = [_band_label(desc.bands[b - 1]) for b in spectral]
    if settings.centers_nm and len(settings.centers_nm) == n:
        fw = settings.fwhms_nm or []
        fwhms = [float(f) if f else None for f in fw] if len(fw) == n else [None] * n
        return [float(c) for c in settings.centers_nm], fwhms, names, "entered in Raster settings", None
    if settings.sensor_key:
        sensor = _custom_sensor(settings.sensor_key, custom)
        if sensor is not None and sensor.n_bands == n:
            return list(sensor.centers_nm), list(sensor.fwhms_nm), list(sensor.band_names), sensor.label, sensor
    found = rm.resolve_wavelengths(desc)
    if found is not None:
        centers = [found.centers_nm[b - 1] for b in spectral]
        fwhms = [found.fwhms_nm[b - 1] for b in spectral] if found.fwhms_nm else [None] * n
        return centers, fwhms, names, found.source, None
    rgb = _rgb_bands(desc, spectral)
    if rgb is not None:
        return rgb[0], rgb[1], rgb[2], "RGB colour bands (approximate camera response)", None
    return None


def _rgb_bands(desc: rm.RasterDescription, spectral: list[int]):
    """Photos and orthomosaics tag their bands Red/Green/Blue (in any
    order): place them at the RGB-camera profile's approximate centres."""

    from ..core.sensors import BUILTIN_SENSORS

    camera = {b.name: b for b in BUILTIN_SENSORS["rgb_camera"].bands}
    interps = [desc.bands[b - 1].color_interp.lower() for b in spectral]
    if sorted(interps) != ["blue", "green", "red"]:
        return None
    bands = [camera[i] for i in interps]
    return [b.center_nm for b in bands], [b.fwhm_nm for b in bands], [b.name for b in bands]


def _band_label(band: rm.BandInfo) -> str:
    text = band.description or band.name.split(":", 1)[-1].strip()
    return text or f"Band {band.number}"


def _check_unique_wavelengths(channels: list[Channel], name: str) -> None:
    for a, b in zip(channels, channels[1:]):
        if not b.center_nm > a.center_nm:
            raise ValueError(
                f"“{name}”: two bands share the wavelength {a.center_nm:g} nm: fix the band wavelengths in Raster settings"
            )


def _scaling_for(layer, desc: rm.RasterDescription, spectral: list[int], settings: RasterSettings) -> rm.Scaling:
    if settings.scale_factor is not None:
        return rm.Scaling(
            float(settings.scale_factor), float(settings.scale_offset or 0.0),
            f"× {settings.scale_factor:g}" + (f" {settings.scale_offset:+g}" if settings.scale_offset else "") + " (set in Raster settings)",
        )
    documented = rm.scaling_from_metadata(desc)
    if documented is not None:
        if documented.offset < 0:
            return rm.verify_offset(documented, _sample_values(layer, spectral))
        return documented
    return rm.decide_scaling(desc, _sample_values(layer, spectral))


def _assemble_scene(layer, desc, project_layers, settings) -> RasterSpectralSource | None:
    layers = [lyr for lyr in (project_layers or []) if isinstance(lyr, QgsRasterLayer) and lyr.isValid()]
    if layer not in layers:
        layers.append(layer)
    by_source = {}
    for lyr in layers:
        if lyr.dataProvider().bandCount() == 1:
            by_source.setdefault(lyr.source(), lyr)
    grouped = rm.group_scene_files(layer.source(), list(by_source))
    if len(grouped) < 2:
        return None
    channels = [
        Channel(layer=by_source[path], band=1, center_nm=band.center_nm, fwhm_nm=band.fwhm_nm, name=band.name)
        for path, band in grouped
    ]
    scene = rm.parse_scene_band_file(layer.source())
    label = (scene.scene_label or scene.scene_key) if scene else layer.name()
    scaling = _scaling_for(layer, desc, [1], settings)
    family = "Landsat" if _is_landsat(grouped) else "Sentinel-2"
    return RasterSpectralSource(
        anchor=layer,
        label=f"{label} ({len(channels)} band files)",
        channels=channels,
        wavelength_source=f"{family} band files",
        scaling=scaling,
        notes=[f"assembled from {len(channels)} single-band layers"],
        is_scene=True,
        n_raster_bands=len(channels),
    )


def _is_landsat(grouped) -> bool:
    from ..core.sensors import landsat_family

    return any(landsat_family(os.path.basename(p)) for p, _b in grouped)


# --------------------------------------------------------------------------- reading pixels


def to_layer_crs(layer: QgsRasterLayer, point: QgsPointXY, point_crs: QgsCoordinateReferenceSystem | None) -> QgsPointXY:
    if point_crs is None or not point_crs.isValid() or point_crs == layer.crs():
        return QgsPointXY(point)
    transform = QgsCoordinateTransform(point_crs, layer.crs(), QgsProject.instance())
    return transform.transform(QgsPointXY(point))


def to_wgs84(point: QgsPointXY, crs: QgsCoordinateReferenceSystem | None) -> tuple[float, float] | None:
    """``(lon, lat)`` of ``point`` given in ``crs``, or ``None``."""

    try:
        if crs is None or not crs.isValid():
            return None
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        p = QgsPointXY(point) if crs == wgs84 else QgsCoordinateTransform(crs, wgs84, QgsProject.instance()).transform(QgsPointXY(point))
        if math.isfinite(p.x()) and math.isfinite(p.y()) and -180.0 <= p.x() <= 180.0 and -90.0 <= p.y() <= 90.0:
            return p.x(), p.y()
    except Exception:  # noqa: BLE001
        return None
    return None


def _has_size(provider) -> bool:
    try:
        caps = provider.capabilities()
        flag = getattr(getattr(Qgis, "RasterInterfaceCapability", None), "Size", None)
        if flag is None:
            flag = getattr(type(provider), "Size", None)
        return bool(caps & flag) and provider.xSize() > 0 and provider.ySize() > 0
    except Exception:  # noqa: BLE001
        return False


def _block_to_array(block, rows: int, cols: int) -> np.ndarray:
    """A ``(rows, cols)`` float array with no-data as NaN."""

    if block is None or not block.isValid():
        return np.full((rows, cols), np.nan)
    if hasattr(block, "as_numpy"):
        with contextlib.suppress(Exception):  # fall back to the per-cell API
            arr = block.as_numpy(use_masking=True)
            if isinstance(arr, np.ma.MaskedArray):
                return arr.astype(np.float64).filled(np.nan)
            return np.asarray(arr, dtype=np.float64)
    out = np.full((rows, cols), np.nan)
    for r in range(rows):
        for c in range(cols):
            if not block.isNoData(r, c):
                out[r, c] = block.value(r, c)
    return out


@dataclass(frozen=True)
class PixelPosition:
    row: int
    col: int


def read_window(layer: QgsRasterLayer, point: QgsPointXY, bands: list[int], size: int = 1) -> tuple[np.ndarray, PixelPosition | None]:
    """Values of ``bands`` in a ``size`` × ``size`` window centred on the
    pixel containing ``point`` (in the layer's CRS): shape
    ``(len(bands), n_pixels)``, no-data as NaN. Windows are clipped at the
    raster edge. Providers without a pixel grid (WMS/WCS) fall back to a
    single identify() value."""

    extent = layer.extent()
    if not extent.contains(point):
        raise ValueError("the clicked point is outside this raster: click inside its footprint")
    provider = layer.dataProvider()
    if not _has_size(provider):
        return _identify_values(layer, point, bands), None
    width, height = provider.xSize(), provider.ySize()
    res_x = extent.width() / width
    res_y = extent.height() / height
    col = min(int((point.x() - extent.xMinimum()) / res_x), width - 1)
    row = min(int((extent.yMaximum() - point.y()) / res_y), height - 1)
    half = max(int(size), 1) // 2
    c0, c1 = max(col - half, 0), min(col + half, width - 1)
    r0, r1 = max(row - half, 0), min(row + half, height - 1)
    cols, rows = c1 - c0 + 1, r1 - r0 + 1
    rect = QgsRectangle(
        extent.xMinimum() + c0 * res_x,
        extent.yMaximum() - (r1 + 1) * res_y,
        extent.xMinimum() + (c1 + 1) * res_x,
        extent.yMaximum() - r0 * res_y,
    )
    out = np.empty((len(bands), rows * cols))
    for i, band in enumerate(bands):
        out[i] = _block_to_array(provider.block(band, rect, cols, rows), rows, cols).ravel()
    return out, PixelPosition(row=row, col=col)


def _identify_values(layer: QgsRasterLayer, point: QgsPointXY, bands: list[int]) -> np.ndarray:
    result = layer.dataProvider().identify(point, _IDENTIFY_FORMAT_VALUE)
    if not result.isValid():
        raise ValueError("this layer cannot report pixel values at that point")
    values = result.results()
    out = np.full((len(bands), 1), np.nan)
    for i, band in enumerate(bands):
        try:
            v = float(values.get(band))
        except (TypeError, ValueError):
            continue
        if math.isfinite(v):
            out[i, 0] = v
    return out


@dataclass
class PixelReading:
    """A spectrum read at a map point, with its window statistics."""

    spectrum: Spectrum
    std: np.ndarray | None  # per band, same order as the spectrum; None for a single pixel
    n_pixels: int
    window: int
    lonlat: tuple[float, float] | None
    position: PixelPosition | None
    source: RasterSpectralSource
    map_point: QgsPointXY | None = None
    map_crs: QgsCoordinateReferenceSystem | None = None

    @property
    def title(self) -> str:
        where = f"row {self.position.row + 1}, col {self.position.col + 1}" if self.position else "pixel"
        return f"{self.source.label} · {where}"


def extract_pixel(
    source: RasterSpectralSource,
    point: QgsPointXY,
    point_crs: QgsCoordinateReferenceSystem | None = None,
    *,
    window: int = 1,
) -> PixelReading:
    """Reads the spectrum under ``point`` (given in ``point_crs``) from every
    channel of ``source``, scaled to reflectance."""

    window = max(1, int(window)) | 1  # always odd
    by_layer: dict[str, list[int]] = {}
    for i, ch in enumerate(source.channels):
        by_layer.setdefault(ch.layer.id(), []).append(i)
    stack = [None] * len(source.channels)
    position = None
    anchor_point = None
    for _lid, idxs in by_layer.items():
        lyr = source.channels[idxs[0]].layer
        lp = to_layer_crs(lyr, point, point_crs)
        values, pos = read_window(lyr, lp, [source.channels[i].band for i in idxs], window)
        if lyr is source.anchor or position is None:
            position, anchor_point = pos, lp
        for k, i in enumerate(idxs):
            stack[i] = values[k]
    n_pix = max(len(v) for v in stack)
    matrix = np.full((len(stack), n_pix), np.nan)
    for i, v in enumerate(stack):
        matrix[i, : len(v)] = v
    s = source.scaling
    matrix = matrix * s.factor + s.offset
    valid_counts = np.isfinite(matrix).sum(axis=1)
    keep = valid_counts > 0
    if keep.sum() < 2:
        raise ValueError("this pixel is no-data in (almost) every band")
    with np.errstate(all="ignore"):
        mean = np.nanmean(matrix[keep], axis=1)
        std = np.nanstd(matrix[keep], axis=1) if n_pix > 1 else None
    wavelengths = [c.center_nm for c, k in zip(source.channels, keep) if k]
    n_used = int(np.isfinite(matrix[keep]).all(axis=0).sum()) if n_pix > 1 else 1
    notes = [source.wavelength_source]
    if s.note:
        notes.append(s.note)
    if window > 1:
        notes.append(f"{window}×{window} mean of {n_used} px")
    lonlat = to_wgs84(anchor_point, source.anchor.crs()) if anchor_point is not None else None
    spectrum = Spectrum(
        id=None,
        sample_id=None,
        wavelengths_nm=tuple(float(w) for w in wavelengths),
        values=tuple(float(v) for v in mean),
        value_type="reflectance",
        instrument=f"pixel @ {source.label} ({'; '.join(n for n in notes if n)})",
        source_file=source.anchor.source(),
    )
    return PixelReading(
        spectrum=spectrum,
        std=std,
        n_pixels=n_used,
        window=window,
        lonlat=lonlat,
        position=position,
        source=source,
        map_point=QgsPointXY(point),
        map_crs=point_crs,
    )


# --------------------------------------------------------------------------- backwards-compatible helpers


def extract_pixel_spectrum(
    layer: QgsRasterLayer,
    point: QgsPointXY,
    sensor: SensorProfile | None = None,
    point_crs: QgsCoordinateReferenceSystem | None = None,
    *,
    window: int = 1,
) -> Spectrum:
    """One-call version: analyse ``layer`` (using ``sensor`` when the raster
    documents no wavelengths) and read the spectrum at ``point``."""

    settings = load_settings(layer)
    try:
        source = analyse_layer(layer, settings=settings)
    except NeedsBandWavelengths:
        if sensor is None:
            raise
        settings.sensor_key = sensor.key
        source = analyse_layer(layer, settings=settings, custom_sensors=[sensor])
    return extract_pixel(source, point, point_crs, window=window).spectrum
