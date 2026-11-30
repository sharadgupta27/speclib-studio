"""Built-in sensor band profiles used for bandpass resampling
(see :func:`processing.resample_to_sensor`).

Sentinel-2 and Landsat 8/9 band centers/FWHMs below are the sensors'
published, official values (ESA/USGS) and are safe to treat as exact.

EnMAP, PRISMA and EMIT are imaging-spectrometer missions whose true band
centers are calibrated per-detector and not perfectly regular; reproducing
them exactly requires the mission's spectral response function (SRF) file.
Shipping fabricated "exact" values for those would be misleading, so instead
:func:`_regular_grid` builds an evenly-spaced grid with each detector
segment's *published band count* over its documented wavelength range
(EnMAP 91 VNIR + 133 SWIR = 224; PRISMA 66 + 173 = 239; EMIT 285), with
FWHM equal to the resulting sampling interval — a well-defined
approximation, good enough for library/pixel bandpass resampling, and
clearly labelled as such. Users who have the mission's official SRF file
can import exact bands via Tools ▸ Sensor profiles
(:func:`sensor_from_rows`).

The further multispectral profiles (Landsat 4-5 TM / 7 ETM+, MODIS bands
1-7, PlanetScope 4/8-band, the MicaSense and DJI P4 Multispectral drone
cameras, common Sentinel-2 10-band and 4-band stacks, and an approximate RGB
camera for photos and orthomosaics) use the manufacturers' published band
centres and widths, in the order each product stores its bands.

Multispectral sensors ship in the band subsets real products actually
contain, because a pixel's band count must match the profile exactly:
Sentinel-2 L1C (13 bands) vs. L2A (12 — the B10 cirrus band is dropped by
atmospheric correction), and Landsat 8/9 OLI top-of-atmosphere (8
reflective bands incl. cirrus) vs. Collection-2 Level-2 surface
reflectance (the 7 SR bands).
"""

from __future__ import annotations

import csv
import io
import re

from .models import SensorBand, SensorProfile


def _regular_grid(
    key: str,
    label: str,
    segments: list[tuple[float, float, int, str]],
) -> SensorProfile:
    """Build a :class:`SensorProfile` from one or more detector segments of
    ``(first_center_nm, last_center_nm, n_bands, name_prefix)``: ``n_bands``
    evenly spaced centers from first to last, each with FWHM equal to the
    sampling interval (typical for pushbroom imaging spectrometers).
    Overlapping VNIR/SWIR segments are kept as separate bands, as the
    missions themselves deliver them."""

    bands: list[SensorBand] = []
    index = 0
    for first_nm, last_nm, n_bands, prefix in segments:
        sampling_nm = (last_nm - first_nm) / (n_bands - 1)
        for i in range(n_bands):
            center = round(first_nm + i * sampling_nm, 3)
            bands.append(
                SensorBand(index=index, name=f"{prefix}{i + 1}", center_nm=center, fwhm_nm=round(sampling_nm, 3))
            )
            index += 1
    return SensorProfile(key=key, label=label, bands=tuple(bands), is_builtin=True)


# ESA Sentinel-2A published central wavelengths / bandwidths (nm).
_S2_ROWS = [
        ("B01_coastal_aerosol", 442.7, 21.0),
        ("B02_blue", 492.4, 66.0),
        ("B03_green", 559.8, 36.0),
        ("B04_red", 664.6, 31.0),
        ("B05_red_edge1", 704.1, 15.0),
        ("B06_red_edge2", 740.5, 15.0),
        ("B07_red_edge3", 782.8, 20.0),
        ("B08_nir", 832.8, 106.0),
        ("B8A_narrow_nir", 864.7, 21.0),
        ("B09_water_vapour", 945.1, 20.0),
        ("B10_cirrus", 1373.5, 31.0),
        ("B11_swir1", 1613.7, 91.0),
        ("B12_swir2", 2202.4, 175.0),
]


def _sentinel2(key: str, label: str, exclude: tuple[str, ...] = ()) -> SensorProfile:
    rows = [r for r in _S2_ROWS if r[0].split("_")[0] not in exclude]
    bands = tuple(
        SensorBand(index=i, name=n, center_nm=c, fwhm_nm=f) for i, (n, c, f) in enumerate(rows)
    )
    return SensorProfile(key=key, label=label, bands=bands, is_builtin=True)


# USGS Landsat 8/9 OLI published band ranges (nm), center = range midpoint.
# Panchromatic (B8) and thermal TIRS bands (B10/B11) are excluded: they are
# not useful targets for reflectance spectral-library resampling.
_LANDSAT89_ROWS = [
        ("B1_coastal_aerosol", 435.0, 451.0),
        ("B2_blue", 452.0, 512.0),
        ("B3_green", 533.0, 590.0),
        ("B4_red", 636.0, 673.0),
        ("B5_nir", 851.0, 879.0),
        ("B6_swir1", 1566.0, 1651.0),
        ("B7_swir2", 2107.0, 2294.0),
        ("B9_cirrus", 1363.0, 1384.0),
]


def _landsat89(key: str, label: str, exclude: tuple[str, ...] = ()) -> SensorProfile:
    rows = [r for r in _LANDSAT89_ROWS if r[0].split("_")[0] not in exclude]
    bands = tuple(
        SensorBand(index=i, name=name, center_nm=(lo + hi) / 2.0, fwhm_nm=hi - lo)
        for i, (name, lo, hi) in enumerate(rows)
    )
    return SensorProfile(key=key, label=label, bands=bands, is_builtin=True)


def _enmap() -> SensorProfile:
    return _regular_grid(
        key="enmap",
        label="EnMAP (224 bands, approximate)",
        segments=[
            (418.2, 992.6, 91, "VNIR"),
            (902.4, 2445.5, 133, "SWIR"),
        ],
    )


def _prisma() -> SensorProfile:
    return _regular_grid(
        key="prisma",
        label="PRISMA (239 bands, approximate)",
        segments=[
            (402.0, 1010.0, 66, "VNIR"),
            (920.0, 2505.0, 173, "SWIR"),
        ],
    )


def _emit() -> SensorProfile:
    return _regular_grid(
        key="emit",
        label="EMIT (285 bands, approximate)",
        segments=[(381.0, 2493.0, 285, "B")],
    )


def _from_ranges(key: str, label: str, rows: list[tuple[str, float, float]]) -> SensorProfile:
    """Profile from published ``(name, lower_nm, upper_nm)`` band edges, in
    the order the product stores its bands: center = midpoint, FWHM = width."""

    bands = tuple(
        SensorBand(index=i, name=name, center_nm=(lo + hi) / 2.0, fwhm_nm=hi - lo)
        for i, (name, lo, hi) in enumerate(rows)
    )
    return SensorProfile(key=key, label=label, bands=bands, is_builtin=True)


def _from_centers(key: str, label: str, rows: list[tuple[str, float, float]]) -> SensorProfile:
    bands = tuple(SensorBand(index=i, name=n, center_nm=c, fwhm_nm=f) for i, (n, c, f) in enumerate(rows))
    return SensorProfile(key=key, label=label, bands=bands, is_builtin=True)


def _sentinel2_subset(key: str, label: str, keep: tuple[str, ...]) -> SensorProfile:
    return _from_centers(key, label, [r for r in _S2_ROWS if r[0].split("_")[0] in keep])


# USGS Landsat 4-5 TM and Landsat 7 ETM+ Collection-2 surface-reflectance
# bands (1-5, 7), published band edges (nm).
_LANDSAT_TM_ROWS = [
    ("B1_blue", 450.0, 520.0), ("B2_green", 520.0, 600.0), ("B3_red", 630.0, 690.0),
    ("B4_nir", 760.0, 900.0), ("B5_swir1", 1550.0, 1750.0), ("B7_swir2", 2080.0, 2350.0),
]
_LANDSAT_ETM_ROWS = [
    ("B1_blue", 450.0, 515.0), ("B2_green", 525.0, 605.0), ("B3_red", 630.0, 690.0),
    ("B4_nir", 775.0, 900.0), ("B5_swir1", 1550.0, 1750.0), ("B7_swir2", 2090.0, 2350.0),
]
# NASA MODIS land bands 1-7 (MOD09/MYD09 surface reflectance), in product
# band order -- NOT wavelength order (band 3 is blue).
_MODIS_ROWS = [
    ("B1_red", 620.0, 670.0), ("B2_nir", 841.0, 876.0), ("B3_blue", 459.0, 479.0), ("B4_green", 545.0, 565.0),
    ("B5_swir_1240", 1230.0, 1250.0), ("B6_swir1", 1628.0, 1652.0), ("B7_swir2", 2105.0, 2155.0),
]
# Planet PlanetScope (PSB.SD "SuperDove") published band edges.
_PLANET_4_ROWS = [("blue", 465.0, 515.0), ("green", 547.0, 583.0), ("red", 650.0, 680.0), ("nir", 845.0, 885.0)]
_PLANET_8_ROWS = [
    ("coastal_blue", 431.0, 452.0), ("blue", 465.0, 515.0), ("green_i", 513.0, 549.0), ("green", 547.0, 583.0),
    ("yellow", 600.0, 620.0), ("red", 650.0, 680.0), ("red_edge", 697.0, 713.0), ("nir", 845.0, 885.0),
]
# Drone multispectral cameras: manufacturer-published centre / bandwidth,
# in the cameras' own band order (MicaSense stores NIR before red edge).
_MICASENSE_ROWS = [
    ("1_blue", 475.0, 32.0), ("2_green", 560.0, 27.0), ("3_red", 668.0, 14.0),
    ("4_nir", 842.0, 57.0), ("5_red_edge", 717.0, 12.0),
]
_DJI_P4M_ROWS = [
    ("blue", 450.0, 32.0), ("green", 560.0, 32.0), ("red", 650.0, 32.0), ("red_edge", 730.0, 32.0), ("nir", 840.0, 52.0),
]
# Consumer RGB (Bayer) camera: broad, overlapping responses. Approximate --
# good enough to place an RGB photo's three values on a wavelength axis and
# compare *shapes*, never a radiometric calibration.
_RGB_CAMERA_ROWS = [("red", 600.0, 80.0), ("green", 540.0, 100.0), ("blue", 460.0, 100.0)]


BUILTIN_SENSORS: dict[str, SensorProfile] = {
    s.key: s
    for s in (
        _sentinel2("sentinel2_msi_l2a", "Sentinel-2 MSI L2A (12 bands)", exclude=("B10",)),
        _sentinel2("sentinel2_msi", "Sentinel-2 MSI L1C (13 bands)"),
        _sentinel2_subset(
            "sentinel2_10band", "Sentinel-2 MSI, 10 bands (B2-B8A, B11, B12)",
            ("B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B11", "B12"),
        ),
        _sentinel2_subset("sentinel2_4band", "Sentinel-2 MSI, 10 m bands (B2, B3, B4, B8)", ("B02", "B03", "B04", "B08")),
        _landsat89("landsat89_oli_sr", "Landsat 8/9 OLI surface reflectance (7 bands)", exclude=("B9",)),
        _landsat89("landsat89_oli", "Landsat 8/9 OLI TOA (8 bands incl. cirrus)"),
        _from_ranges("landsat7_etm_sr", "Landsat 7 ETM+ surface reflectance (6 bands)", _LANDSAT_ETM_ROWS),
        _from_ranges("landsat45_tm_sr", "Landsat 4-5 TM surface reflectance (6 bands)", _LANDSAT_TM_ROWS),
        _from_ranges("modis_land_7", "MODIS land bands 1-7 (MOD09/MYD09)", _MODIS_ROWS),
        _from_ranges("planetscope_4", "PlanetScope 4-band (B, G, R, NIR)", _PLANET_4_ROWS),
        _from_ranges("planetscope_8", "PlanetScope SuperDove 8-band", _PLANET_8_ROWS),
        _from_centers("micasense_rededge", "MicaSense RedEdge-M/MX (5 bands: B, G, R, NIR, RE)", _MICASENSE_ROWS),
        _from_centers("dji_p4m", "DJI Phantom 4 Multispectral (5 bands: B, G, R, RE, NIR)", _DJI_P4M_ROWS),
        _from_centers("rgb_camera", "RGB photo / orthomosaic (approximate camera response)", _RGB_CAMERA_ROWS),
        _enmap(),
        _prisma(),
        _emit(),
    )
}

# --- band codes found in file or band names -> a built-in sensor band ------
# Sentinel-2 band codes (B01..B12, B8A) plus the asset names used by the
# Element84 earth-search and Microsoft Planetary Computer STAC catalogues.
_S2_ALIASES = {
    "coastal": "B01", "blue": "B02", "green": "B03", "red": "B04", "rededge1": "B05", "rededge2": "B06",
    "rededge3": "B07", "nir": "B08", "nir08": "B8A", "nir09": "B09", "cirrus": "B10", "swir16": "B11", "swir22": "B12",
}
_LANDSAT_OLI_ALIASES = {
    "coastal": "B1", "blue": "B2", "green": "B3", "red": "B4", "nir08": "B5", "swir16": "B6", "swir22": "B7", "cirrus": "B9",
}
_LANDSAT_ROWS_BY_FAMILY = {
    "oli": _LANDSAT89_ROWS,
    "etm": _LANDSAT_ETM_ROWS,
    "tm": _LANDSAT_TM_ROWS,
}


def sentinel2_band(token: str) -> SensorBand | None:
    """The Sentinel-2 band that ``token`` (``"B04"``, ``"B4"``, ``"B8A"``,
    ``"rededge1"``, ...) names, or ``None``."""

    t = (token or "").strip().lower()
    code = _S2_ALIASES.get(t)
    if code is None:
        m = re.fullmatch(r"b0?(\d{1,2}|8a)", t)
        if not m:
            return None
        raw = m.group(1).upper()
        code = "B8A" if raw == "8A" else f"B{int(raw):02d}"
    for i, (name, center, fwhm) in enumerate(_S2_ROWS):
        if name.split("_")[0] == code:
            return SensorBand(index=i, name=name, center_nm=center, fwhm_nm=fwhm)
    return None


def landsat_band(token: str, family: str) -> SensorBand | None:
    """The Landsat band that ``token`` (``"B4"``, ``"SR_B4"``, ``"red"``)
    names for ``family`` (``"oli"``, ``"etm"`` or ``"tm"``). Thermal and
    panchromatic bands give ``None``."""

    rows = _LANDSAT_ROWS_BY_FAMILY.get(family)
    if rows is None:
        return None
    t = (token or "").strip().lower()
    if t.startswith("sr_"):
        t = t[3:]
    if family == "oli":
        t = _LANDSAT_OLI_ALIASES.get(t, t).lower()
    m = re.fullmatch(r"b0?(\d{1,2})", t)
    if not m:
        return None
    code = f"B{int(m.group(1))}"
    for i, (name, lo, hi) in enumerate(rows):
        if name.split("_")[0] == code:
            return SensorBand(index=i, name=name, center_nm=(lo + hi) / 2.0, fwhm_nm=hi - lo)
    return None


def landsat_family(hint: str) -> str | None:
    """``"oli"`` / ``"etm"`` / ``"tm"`` from a Landsat product id somewhere
    in ``hint`` (``LC09_L2SP_...``, ``LE07_...``, ``LT05_...``), else ``None``."""

    m = re.search(r"(?<![A-Za-z0-9])L([COTE])0?(\d)_", hint or "", re.IGNORECASE)
    if not m:
        return None
    letter, number = m.group(1).upper(), int(m.group(2))
    if letter in ("C", "O") and number in (8, 9):
        return "oli"
    if letter == "E" and number == 7:
        return "etm"
    if letter == "T" and number in (4, 5):
        return "tm"
    return None


def get_sensor(key: str) -> SensorProfile:
    try:
        return BUILTIN_SENSORS[key]
    except KeyError as exc:
        raise KeyError(f"Unknown built-in sensor {key!r}. Known: {sorted(BUILTIN_SENSORS)}") from exc


def sensors_with_band_count(n_bands: int, extra: list[SensorProfile] | None = None) -> list[SensorProfile]:
    """Built-in (plus any ``extra`` custom) profiles with exactly
    ``n_bands`` bands — the candidates for labelling an ``n_bands``-band
    raster that carries no wavelength metadata of its own."""

    candidates = list(BUILTIN_SENSORS.values()) + list(extra or [])
    return [s for s in candidates if s.n_bands == n_bands]


def sensor_from_rows(key: str, label: str, rows: list[tuple[str, float, float]]) -> SensorProfile:
    """Build a custom :class:`SensorProfile` from ``(name, center_nm, fwhm_nm)``
    rows, e.g. entered in Tools ▸ Sensor profiles or imported from CSV."""

    bands = tuple(
        SensorBand(index=i, name=name, center_nm=center, fwhm_nm=fwhm)
        for i, (name, center, fwhm) in enumerate(rows)
    )
    return SensorProfile(key=key, label=label, bands=bands, is_builtin=False)


def parse_sensor_bands_csv(text: str) -> list[tuple[str, float, float]]:
    """Parse a CSV with columns ``name,center_nm,fwhm_nm`` (header optional,
    case-insensitive) into rows usable by :func:`sensor_from_rows`."""

    reader = csv.reader(io.StringIO(text))
    rows: list[tuple[str, float, float]] = []
    for i, raw in enumerate(reader):
        if not raw or all(not c.strip() for c in raw):
            continue
        if i == 0:
            try:
                float(raw[1])
            except (ValueError, IndexError):
                continue  # header row
        if len(raw) < 3:
            raise ValueError(f"line {i + 1}: expected 3 columns (name,center_nm,fwhm_nm), got {raw}")
        name, center, fwhm = raw[0].strip(), float(raw[1]), float(raw[2])
        rows.append((name, center, fwhm))
    if not rows:
        raise ValueError("no sensor band rows found")
    return rows


def sensor_bands_to_csv(sensor: SensorProfile) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["name", "center_nm", "fwhm_nm"])
    for band in sensor.bands:
        writer.writerow([band.name, band.center_nm, band.fwhm_nm])
    return buf.getvalue()
