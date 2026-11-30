"""Turns whatever spectral metadata an image file carries into one answer:
*which bands are spectral, at what wavelengths, and how to scale them to
reflectance*. It covers every image format GDAL reads.

This module is pure Python: no ``qgis``/``osgeo`` import. The QGIS layer
(:mod:`..gis.pixel_extraction`) collects the raw metadata from GDAL/QGIS
into the plain dataclasses below, and this module decides. That keeps
every per-format rule unit-testable without a QGIS install.

Sources of band wavelengths, in order of trust:

1. GDAL's standard ``IMAGERY`` band domain (``CENTRAL_WAVELENGTH_UM`` /
   ``FWHM_UM``; GDAL >= 3.10 and the EMIT/EnMAP/PRISMA converters).
2. Per-band default-domain items: ENVI ``wavelength`` / ``wavelength_units``
   / ``fwhm``, and the SENTINEL2 driver's ``WAVELENGTH`` / ``WAVELENGTH_UNIT``
   / ``BANDWIDTH`` / ``BANDWIDTH_UNIT``.
3. NetCDF/HDF cubes: ``NETCDF_DIM_<dim>`` per band, where ``<dim>`` is a
   wavelength-like dimension. Units come from the dataset's ``<dim>#units``.
4. Dataset-level ENVI header lists (``wavelength = {...}``) when a driver
   did not copy them onto the bands.
5. Wavelengths written into band names or descriptions, for example
   ``"Band 1 (450.0 Nanometers)"``, ``"wavelength=450 (nm)"`` or ``"482nm"``.
6. Sensor band codes in band names or the file name, for example
   Sentinel-2 ``B04`` / ``B8A`` or Landsat ``SR_B4``. These are mapped to
   that sensor's published band centres.

Alpha bands and ENVI bad bands (``bbl`` = 0) are never treated as spectral.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field

from . import sensors

# --------------------------------------------------------------------------- input model


@dataclass
class BandInfo:
    """Raw metadata of one raster band, as collected from GDAL/QGIS."""

    number: int  # 1-based
    name: str = ""  # QGIS band name, e.g. "Band 1: B04"
    description: str = ""  # GDAL band description
    color_interp: str = "Undefined"  # GDAL colour interpretation name: Gray, Red, Alpha, Palette, ...
    metadata: dict[str, str] = field(default_factory=dict)  # default domain
    imagery: dict[str, str] = field(default_factory=dict)  # IMAGERY domain
    scale: float = 1.0
    offset: float = 0.0


@dataclass
class RasterDescription:
    """Everything the decision rules need about one raster."""

    bands: list[BandInfo]
    data_type: str = "Float32"  # GDAL data type name
    dataset_metadata: dict[str, str] = field(default_factory=dict)  # default domain
    envi: dict[str, str] = field(default_factory=dict)  # ENVI domain (header items)
    source: str = ""  # file path / URI, used for product-id hints


# --------------------------------------------------------------------------- output model


@dataclass(frozen=True)
class WavelengthResult:
    centers_nm: tuple[float, ...]  # one per input band, NaN = unknown
    fwhms_nm: tuple[float, ...] | None  # one per input band, or None when not documented
    source: str


@dataclass(frozen=True)
class Scaling:
    """``reflectance = raw * factor + offset``. It is applied *after* any
    scale/offset that QGIS already applies from GDAL metadata."""

    factor: float = 1.0
    offset: float = 0.0
    note: str = ""
    value_kind: str = "reflectance"  # or "relative" (8-bit photos: brightness, not reflectance)
    confident: bool = True  # False when the rule is a guess from the value range

    @property
    def is_identity(self) -> bool:
        return self.factor == 1.0 and self.offset == 0.0


INTEGER_TYPES = {"Byte", "Int8", "UInt16", "Int16", "UInt32", "Int32", "UInt64", "Int64"}

# --------------------------------------------------------------------------- helpers

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_UNIT = r"nanometers?|nanometres?|nm|micrometers?|micrometres?|microns?|um|µm|μm"
_WAVELENGTH_IN_TEXT_RE = re.compile(rf"({_NUM})\s*\(?\s*({_UNIT})\b", re.IGNORECASE)
_WAVELENGTH_KEY_RE = re.compile(r"(?:wave|lambda|wvl|band_?centers?)", re.IGNORECASE)


def unit_to_nm_factor(unit: str | None, value: float | None = None) -> float:
    """Multiplier that converts ``unit`` to nanometres. When the unit is
    missing or unrecognised it is inferred from the magnitude: wavelengths
    below 30 can only be micrometres, for any optical sensor."""

    u = (unit or "").strip().lower().replace("μ", "µ")
    if u.startswith(("micro", "um", "µm", "µ")):
        return 1000.0
    if u.startswith(("nano", "nm")):
        return 1.0
    if u in ("m", "meter", "meters", "metre", "metres"):
        return 1e9
    if u.startswith(("wavenumber", "cm-1", "1/cm")):
        return float("nan")  # wavenumbers need inversion; not a wavelength unit
    if value is not None and math.isfinite(value) and 0 < abs(value) < 30.0:
        return 1000.0
    return 1.0


def _float(text) -> float | None:
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def parse_envi_list(text: str | None) -> list[str]:
    """``"{1.0, 2.0 ,3}"`` -> ``["1.0", "2.0", "3"]``."""

    if not text:
        return []
    body = str(text).strip()
    if body.startswith("{"):
        body = body[1:]
    if body.endswith("}"):
        body = body[:-1]
    return [p.strip() for p in body.split(",") if p.strip()]


def _lower_keys(d: dict[str, str]) -> dict[str, str]:
    return {str(k).lower(): v for k, v in (d or {}).items()}


# --------------------------------------------------------------------------- spectral band selection


def is_palette_image(desc: RasterDescription) -> bool:
    return any(b.color_interp.lower() == "palette" for b in desc.bands)


def good_band_flags(desc: RasterDescription) -> list[bool]:
    """Per band: False for ENVI bad bands (``bbl`` = 0, which GDAL exposes
    per band as ``good_band=false``)."""

    flags = []
    bbl = parse_envi_list(desc.envi.get("bbl"))
    for i, band in enumerate(desc.bands):
        md = _lower_keys(band.metadata)
        good = True
        if "good_band" in md:  # GDAL ENVI driver
            good = str(md["good_band"]).strip().lower() not in ("false", "0", "no")
        elif "bbl" in md:  # per-band ENVI-style flag (EnMAP-Box GeoTIFFs)
            value = _float(md["bbl"])
            good = value is None or value != 0.0
        elif len(bbl) == len(desc.bands):
            value = _float(bbl[i])
            good = value is None or value != 0.0
        flags.append(good)
    return flags


def spectral_band_mask(desc: RasterDescription) -> tuple[list[bool], list[str]]:
    """Which bands carry spectral values, and a note for each excluded group."""

    notes = []
    alpha = [b.color_interp.lower() == "alpha" for b in desc.bands]
    good = good_band_flags(desc)
    mask = [not a and g for a, g in zip(alpha, good)]
    if any(alpha):
        notes.append(f"{sum(alpha)} alpha (transparency) band excluded")
    n_bad = sum(1 for a, g in zip(alpha, good) if not a and not g)
    if n_bad:
        notes.append(f"{n_bad} bad band{'s' if n_bad != 1 else ''} (ENVI bbl) excluded")
    return mask, notes


# --------------------------------------------------------------------------- wavelengths


def _from_imagery(desc: RasterDescription) -> WavelengthResult | None:
    centers, fwhms = [], []
    for band in desc.bands:
        im = {k.upper(): v for k, v in (band.imagery or {}).items()}
        c = _float(im.get("CENTRAL_WAVELENGTH_UM"))
        if c is None:
            return None
        centers.append(c * 1000.0)
        f = _float(im.get("FWHM_UM"))
        fwhms.append(f * 1000.0 if f and f > 0 else float("nan"))
    return _result(centers, fwhms, "band metadata (IMAGERY)")


def _from_band_items(desc: RasterDescription) -> WavelengthResult | None:
    centers, fwhms = [], []
    for band in desc.bands:
        md = _lower_keys(band.metadata)
        raw = _float(md.get("wavelength"))
        if raw is None:
            return None
        unit = md.get("wavelength_units") or md.get("wavelength_unit") or desc.envi.get("wavelength_units")
        factor = unit_to_nm_factor(unit, raw)
        if not math.isfinite(factor):
            return None
        centers.append(raw * factor)
        fw = _float(md.get("fwhm"))
        if fw is not None:
            fwhms.append(fw * factor)
        else:
            bw = _float(md.get("bandwidth"))
            bw_unit = md.get("bandwidth_unit") or unit
            fwhms.append(bw * unit_to_nm_factor(bw_unit, bw) if bw else float("nan"))
    return _result(centers, fwhms, "band metadata")


def _from_netcdf_dims(desc: RasterDescription) -> WavelengthResult | None:
    """NetCDF/HDF5 cubes: each band carries ``NETCDF_DIM_<dim>`` for the
    extra (non-spatial) dimension it slices."""

    first = _lower_keys(desc.bands[0].metadata) if desc.bands else {}
    dims = [k[len("netcdf_dim_"):] for k in first if k.startswith("netcdf_dim_")]
    dim = next((d for d in dims if _WAVELENGTH_KEY_RE.search(d)), None)
    if dim is None:
        # A single anonymous extra dimension ("bands") whose values look like
        # wavelengths is accepted too: many converters name it "band".
        if len(dims) != 1:
            return None
        dim = dims[0]
    ds = _lower_keys(desc.dataset_metadata)
    unit = ds.get(f"{dim}#units") or ds.get(f"{dim}#unit")
    values = []
    for band in desc.bands:
        v = _float(_lower_keys(band.metadata).get(f"netcdf_dim_{dim}"))
        if v is None:
            return None
        values.append(v)
    if not _WAVELENGTH_KEY_RE.search(dim) and not unit:
        # anonymous dimension: only believe it when it is clearly a wavelength axis
        if not all(300.0 <= v <= 15000.0 for v in values):
            return None
    factor = unit_to_nm_factor(unit, values[0] if values else None)
    if not math.isfinite(factor):
        return None
    centers = [v * factor for v in values]
    fwhm_dim = next((d for d in dims if "fwhm" in d or "bandwidth" in d), None)
    fwhms = [float("nan")] * len(centers)
    if fwhm_dim:
        fw = [_float(_lower_keys(b.metadata).get(f"netcdf_dim_{fwhm_dim}")) for b in desc.bands]
        if all(f is not None for f in fw):
            fwhms = [f * factor for f in fw]
    return _result(centers, fwhms, f"NetCDF dimension '{dim}'")


def _from_envi_header(desc: RasterDescription) -> WavelengthResult | None:
    envi = _lower_keys(desc.envi)
    values = [_float(v) for v in parse_envi_list(envi.get("wavelength"))]
    if len(values) != len(desc.bands) or any(v is None for v in values):
        return None
    factor = unit_to_nm_factor(envi.get("wavelength_units") or envi.get("wavelength units"), values[0])
    if not math.isfinite(factor):
        return None
    fw = [_float(v) for v in parse_envi_list(envi.get("fwhm"))]
    fwhms = [f * factor for f in fw] if len(fw) == len(values) and all(f is not None for f in fw) else None
    return _result([v * factor for v in values], fwhms, "ENVI header")


def wavelength_from_text(text: str) -> float | None:
    """A wavelength in nm written in a band name/description, or ``None``."""

    m = _WAVELENGTH_IN_TEXT_RE.search(text or "")
    if not m:
        return None
    value = _float(m.group(1))
    if value is None:
        return None
    return value * unit_to_nm_factor(m.group(2), value)


def _from_band_text(desc: RasterDescription) -> WavelengthResult | None:
    centers = []
    for band in desc.bands:
        found = None
        for text in (band.description, band.name):
            found = wavelength_from_text(text)
            if found is not None:
                break
        if found is None:
            return None
        centers.append(found)
    return _result(centers, None, "band names")


_BAND_CODE_RE = re.compile(
    r"(?<![a-z0-9])(sr_b\d{1,2}|b\d{1,2}a?|coastal|blue|green|red|rededge[123]|nir0[89]|nir|swir16|swir22|cirrus)(?![a-z0-9])",
    re.IGNORECASE,
)


def _band_tokens(band: BandInfo) -> list[str]:
    texts = [band.description, band.name.split(":", 1)[-1]]
    tokens = []
    for text in texts:
        tokens += _BAND_CODE_RE.findall(text or "")
    return tokens


def _from_band_codes(desc: RasterDescription) -> WavelengthResult | None:
    """Band names that are sensor band codes (``B04``, ``B8A``, ``SR_B4``,
    ``rededge1``) mapped to that sensor's published centres. The sensor
    family comes from the codes themselves (two-digit / 8A codes are
    Sentinel-2) or from a Landsat product id in the file name."""

    tokens = [_band_tokens(b) for b in desc.bands]
    if not all(tokens):
        return None
    first = [t[0] for t in tokens]
    family = sensors.landsat_family(os.path.basename(desc.source or ""))
    looks_s2 = any(re.fullmatch(r"B\d{2}|B8A", t, re.IGNORECASE) for t in first) or any(
        t.lower().startswith(("rededge", "nir08", "nir09", "swir16", "swir22")) for t in first
    )
    results = []
    if family and not looks_s2:
        bands = [sensors.landsat_band(t, family) for t in first]
        label = f"Landsat {family.upper()} band names"
    else:
        if not looks_s2 and not re.search(r"S2[ABC]?_|MSIL[12][AC]|sentinel-?2", desc.source or "", re.IGNORECASE):
            return None
        bands = [sensors.sentinel2_band(t) for t in first]
        label = "Sentinel-2 band names"
    if any(b is None for b in bands):
        return None
    if len({b.name for b in bands}) != len(bands):
        return None  # the same band twice: not a plain band stack
    results = bands
    return _result([b.center_nm for b in results], [b.fwhm_nm for b in results], label)


def _result(centers, fwhms, source: str) -> WavelengthResult | None:
    if not centers or not all(math.isfinite(c) and c > 0 for c in centers):
        return None
    fw = None
    if fwhms is not None and len(fwhms) == len(centers) and all(math.isfinite(f) and f > 0 for f in fwhms):
        fw = tuple(float(f) for f in fwhms)
    return WavelengthResult(tuple(float(c) for c in centers), fw, source)


def resolve_wavelengths(desc: RasterDescription) -> WavelengthResult | None:
    """Per-band wavelengths for *all* bands of ``desc`` (exclusions are
    applied separately), or ``None``. Every band must yield a wavelength,
    because a partly guessed axis would silently corrupt every comparison."""

    if not desc.bands:
        return None
    for rule in (_from_imagery, _from_band_items, _from_netcdf_dims, _from_envi_header, _from_band_text, _from_band_codes):
        try:
            found = rule(desc)
        except Exception:  # noqa: BLE001 - malformed metadata must fall through to the next rule
            found = None
        if found is not None and len(found.centers_nm) == len(desc.bands):
            return found
    return None


# --------------------------------------------------------------------------- scaling


_S2_BASELINE_RE = re.compile(r"_N(\d{4})_")
# ESA SAFE (S2A_MSIL2A_20240729T185921_N0511_...) and earth-search / AWS
# COG product ids (S2A_10SGF_20240729_0_L2A, sentinel-s2-l2a-cogs paths).
_S2_L2A_ID_RE = re.compile(r"S2[A-D]_(?:MSIL2A_(?P<safe>\d{8})T|\d{2}[A-Z]{3}_(?P<cog>\d{8})_\d+_L2A)", re.IGNORECASE)
_LANDSAT_C2_L2_RE = re.compile(r"(?<![A-Za-z0-9])L[COTE]0\d_L2S[PR]_", re.IGNORECASE)


def product_scaling(desc: RasterDescription) -> Scaling | None:
    """Published radiometric scaling for well-known products whose files do
    not record it in GDAL metadata, recognised from the product id."""

    src = desc.source or ""
    name = os.path.basename(src)
    if _LANDSAT_C2_L2_RE.search(src) and ("_SR_" in name.upper() or "SR_B" in name.upper()):
        # USGS Landsat Collection 2 Level-2 surface reflectance.
        return Scaling(2.75e-5, -0.2, "Landsat C2 L2 surface reflectance (× 0.0000275 − 0.2)")
    s2 = _S2_L2A_ID_RE.search(src)
    if s2 and desc.data_type in INTEGER_TYPES:
        # Since ESA processing baseline 04.00 (products from 25 Jan 2022),
        # L2A digital numbers carry BOA_ADD_OFFSET = -1000:
        # reflectance = (DN - 1000) / 10000. The baseline is read from a SAFE
        # name (_N0511_); otherwise it is implied by the acquisition date.
        m = _S2_BASELINE_RE.search(src)
        date = s2.group("safe") or s2.group("cog")
        if m:
            offset_era = int(m.group(1)) >= 400
            why = f"baseline {m.group(1)[:2]}.{m.group(1)[2:]}"
        else:
            offset_era = date >= "20220125"
            why = f"acquired {date[:4]}-{date[4:6]}-{date[6:]}"
        if offset_era:
            return Scaling(1e-4, -0.1, f"Sentinel-2 L2A, {why}: (DN − 1000) ÷ 10000")
        return Scaling(1e-4, 0.0, f"Sentinel-2 L2A, {why}: DN ÷ 10000")
    return None


def verify_offset(scaling: Scaling, sample_values) -> Scaling:
    """Checks a negative additive offset against the data. Sentinel-2 L2A
    from baseline 04.00 stores reflectance + 0.1, so its valid DNs sit
    above 1000. Many distributors (for example the earth-search COGs)
    harmonise the archive and remove that offset from the DNs, while the
    product id still says baseline 05.xx. If a substantial share of the
    image (its 1st percentile of positive values) would become clearly
    negative reflectance, the offset is not in the data, so it is dropped
    and the note says why."""

    if scaling.offset >= 0 or not sample_values:
        return scaling
    positive = [v for v in sample_values if v is not None and math.isfinite(v) and v > 0]
    p1 = _percentile(positive, 1.0)
    if p1 is None or p1 * scaling.factor + scaling.offset >= -0.02:
        return scaling
    note = (
        f"{scaling.note.split(':')[0]}: DN ÷ {1 / scaling.factor:g} — the offset is already removed "
        f"in this file (values down to {p1:.0f})"
    )
    return Scaling(scaling.factor, 0.0, note, scaling.value_kind, confident=True)


def _percentile(values, q: float) -> float | None:
    finite = sorted(abs(v) for v in values if v is not None and math.isfinite(v))
    if not finite:
        return None
    k = (len(finite) - 1) * q / 100.0
    lo = int(math.floor(k))
    hi = min(lo + 1, len(finite) - 1)
    return finite[lo] + (finite[hi] - finite[lo]) * (k - lo)


def scaling_from_metadata(desc: RasterDescription) -> Scaling | None:
    """Scaling documented by the file or its product id, or ``None`` when
    it must be inferred from the values (see :func:`decide_scaling`)."""

    if any(b.scale != 1.0 or b.offset != 0.0 for b in desc.bands):
        return Scaling(note="scale/offset from the file's metadata (applied by QGIS)")
    envi = _lower_keys(desc.envi)
    for key in ("reflectance_scale_factor", "reflectance scale factor"):
        f = _float(envi.get(key))
        if f and f > 0 and f != 1.0:
            return Scaling(1.0 / f, 0.0, f"ENVI reflectance scale factor ÷ {f:g}")
    known = product_scaling(desc)
    if known is not None:
        return known
    if desc.data_type == "Byte":
        photo = any(b.color_interp.lower() in ("red", "green", "blue") for b in desc.bands) or len(desc.bands) in (3, 4)
        note = "8-bit image: relative brightness ÷ 255, not calibrated reflectance"
        return Scaling(1.0 / 255.0, 0.0, note, value_kind="relative" if photo else "reflectance", confident=False)
    return None


def decide_scaling(desc: RasterDescription, sample_values=None) -> Scaling:
    """How to bring this raster's values (as QGIS returns them) to 0-1
    reflectance. The decision is made once per *layer*, never per pixel,
    so a dark water pixel and a bright soil pixel of the same image always
    get the same factor. Deciding per pixel would put deep water (DN about
    100) on a "percent" scale and bright soil on a "× 0.0001" scale.

    ``sample_values`` is a representative sample of values over the image
    (for example a decimated read of a few bands). It is only used when
    neither the file nor the product id documents the scaling."""

    documented = scaling_from_metadata(desc)
    if documented is not None:
        return documented
    p99 = _percentile(sample_values or [], 99.0)
    if p99 is None:
        if desc.data_type in INTEGER_TYPES:
            return Scaling(1e-4, 0.0, "integer reflectance assumed × 0.0001", confident=False)
        return Scaling()
    if p99 > 150.0:
        return Scaling(1e-4, 0.0, "integer-coded reflectance assumed (× 0.0001)", confident=False)
    if p99 > 1.5:
        return Scaling(1e-2, 0.0, "percent reflectance assumed (÷ 100)", confident=False)
    return Scaling(note="values already 0-1 reflectance")


# --------------------------------------------------------------------------- multi-file scenes

# One spectral band per file: Landsat Collection-2 (LC09_..._SR_B4.TIF),
# Sentinel-2 SAFE granules (T11SKA_20240601T183921_B04_10m.jp2), STAC asset
# downloads (B04.tif, red.tif, rededge1.tif) and similar.
_SCENE_PATTERNS = [
    re.compile(r"^(?P<scene>L[COTE]0\d_.+?)_(?P<band>SR_B\d{1,2}|B\d{1,2})\.tiff?$", re.IGNORECASE),
    re.compile(r"^(?P<scene>.+?)_(?P<band>B\d{2}|B8A)(?:_(?P<res>\d{2})m)?\.(?:jp2|tiff?)$", re.IGNORECASE),
    re.compile(r"^(?P<band>B\d{2}|B8A|SR_B\d|coastal|blue|green|red|rededge[123]|nir|nir08|nir09|swir16|swir22)\.(?:tiff?|jp2)$", re.IGNORECASE),
]


@dataclass(frozen=True)
class SceneBandFile:
    path: str
    scene_key: str  # case-folded, for grouping
    band_token: str
    resolution_m: int | None
    scene_label: str = ""  # original case, for display


def parse_scene_band_file(path: str) -> SceneBandFile | None:
    """Recognises a single-band file of a per-band scene, or ``None``."""

    clean = (path or "").split("|")[0]
    if clean.startswith("/vsi"):  # /vsicurl/https://..., /vsis3/bucket/...: drop the GDAL prefix
        clean = clean.split("/", 2)[-1] if clean.count("/") > 1 else clean
    name = os.path.basename(clean)
    for i, pattern in enumerate(_SCENE_PATTERNS):
        m = pattern.match(name)
        if not m:
            continue
        band = m.group("band")
        if band.upper().startswith("ST_"):
            return None
        if i == 2:
            # bare band names (B04.tif, red.tif): the folder is the scene
            folder = os.path.dirname(clean) if "://" in clean else os.path.dirname(os.path.abspath(clean))
            label = os.path.basename(folder.rstrip("/\\")) or folder
            scene = folder.lower() if "://" in clean else os.path.normcase(folder)
        else:
            label = m.group("scene")
            scene = label.lower()
        res = m.groupdict().get("res")
        return SceneBandFile(path=path, scene_key=scene, band_token=band, resolution_m=int(res) if res else None, scene_label=label)
    return None


def scene_band(entry: SceneBandFile):
    """The :class:`~.models.SensorBand` a scene file holds, or ``None``."""

    hint = entry.scene_key + " " + os.path.basename(entry.path)
    family = sensors.landsat_family(hint)
    token = entry.band_token
    if family is not None:
        return sensors.landsat_band(token, family)
    return sensors.sentinel2_band(token)


def group_scene_files(anchor: str, candidates: list[str]) -> list[tuple[str, object]]:
    """``[(path, SensorBand)]`` of every file in ``candidates`` (including
    ``anchor``) from the same per-band scene as ``anchor``, sorted by
    wavelength. Where a band exists at several resolutions (Sentinel-2
    SAFE R10m/R20m/R60m), the finest one is kept. Empty if ``anchor`` is
    not a recognised scene band file, or fewer than two bands are found."""

    a = parse_scene_band_file(anchor)
    if a is None:
        return []
    best: dict[str, tuple[int, str, object]] = {}
    for path in dict.fromkeys([anchor] + list(candidates)):
        entry = parse_scene_band_file(path)
        if entry is None or entry.scene_key != a.scene_key:
            continue
        band = scene_band(entry)
        if band is None:
            continue
        res = entry.resolution_m or 0
        current = best.get(band.name)
        if current is None or res < current[0]:
            best[band.name] = (res, path, band)
    if len(best) < 2:
        return []
    return sorted(((p, b) for _r, p, b in best.values()), key=lambda pb: pb[1].center_nm)
