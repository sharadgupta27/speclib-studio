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


BUILTIN_SENSORS: dict[str, SensorProfile] = {
    s.key: s
    for s in (
        _sentinel2("sentinel2_msi_l2a", "Sentinel-2 MSI L2A (12 bands)", exclude=("B10",)),
        _sentinel2("sentinel2_msi", "Sentinel-2 MSI L1C (13 bands)"),
        _landsat89("landsat89_oli_sr", "Landsat 8/9 OLI surface reflectance (7 bands)", exclude=("B9",)),
        _landsat89("landsat89_oli", "Landsat 8/9 OLI TOA (8 bands incl. cirrus)"),
        _enmap(),
        _prisma(),
        _emit(),
    )
}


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
