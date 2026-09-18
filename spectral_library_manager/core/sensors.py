"""Built-in sensor band profiles used for bandpass resampling
(see :func:`processing.resample_to_sensor`).

Sentinel-2 and Landsat 8/9 band centers/FWHMs below are the sensors'
published, official values (ESA/USGS) and are safe to treat as exact.

EnMAP, PRISMA and EMIT are imaging-spectrometer missions whose true band
centers are calibrated per-detector and not perfectly regular; reproducing
them exactly requires the mission's spectral response function (SRF) file.
Shipping fabricated "exact" values for those would be misleading, so instead
:func:`_regular_grid` builds an evenly-spaced grid spanning each segment's
documented wavelength range and native sampling interval — a well-defined
approximation, good enough for library/pixel bandpass resampling, and
clearly labelled as such. Users who have the mission's official SRF file
can import exact bands via the Sensor Profile Editor
(:func:`sensor_from_rows`).
"""

from __future__ import annotations

import csv
import io

from .models import SensorBand, SensorProfile


def _regular_grid(
    key: str,
    label: str,
    segments: list[tuple[float, float, float, str]],
) -> SensorProfile:
    """Build a :class:`SensorProfile` from one or more contiguous segments of
    ``(start_nm, end_nm, sampling_nm, name_prefix)``, evenly spaced at the
    given sampling interval with FWHM equal to the sampling interval
    (typical for pushbroom imaging spectrometers)."""

    bands: list[SensorBand] = []
    used_centers: set[float] = set()
    index = 0
    for start_nm, end_nm, sampling_nm, prefix in segments:
        n = max(int(round((end_nm - start_nm) / sampling_nm)) + 1, 1)
        for i in range(n):
            center = round(start_nm + i * sampling_nm, 6)
            if center > end_nm + 1e-6:
                break
            if center in used_centers:
                # Adjacent detector-array segments (e.g. EnMAP/PRISMA's
                # overlapping VNIR/SWIR modules) can land on the exact same
                # float by coincidence at a shared sampling step; skip the
                # exact duplicate rather than register the same band twice.
                continue
            used_centers.add(center)
            bands.append(
                SensorBand(index=index, name=f"{prefix}{i + 1}", center_nm=center, fwhm_nm=sampling_nm)
            )
            index += 1
    return SensorProfile(key=key, label=label, bands=tuple(bands), is_builtin=True)


def _sentinel2() -> SensorProfile:
    # ESA Sentinel-2A published central wavelengths / bandwidths (nm).
    rows = [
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
    bands = tuple(
        SensorBand(index=i, name=n, center_nm=c, fwhm_nm=f) for i, (n, c, f) in enumerate(rows)
    )
    return SensorProfile(key="sentinel2_msi", label="Sentinel-2 MSI (L2A)", bands=bands, is_builtin=True)


def _landsat89() -> SensorProfile:
    # USGS Landsat 8/9 OLI published band ranges (nm), center = range midpoint.
    # Panchromatic (B8) and thermal TIRS bands (B10/B11) are excluded: they
    # are not useful targets for reflectance spectral-library resampling.
    rows = [
        ("B1_coastal_aerosol", 435.0, 451.0),
        ("B2_blue", 452.0, 512.0),
        ("B3_green", 533.0, 590.0),
        ("B4_red", 636.0, 673.0),
        ("B5_nir", 851.0, 879.0),
        ("B6_swir1", 1566.0, 1651.0),
        ("B7_swir2", 2107.0, 2294.0),
        ("B9_cirrus", 1363.0, 1384.0),
    ]
    bands = []
    for i, (name, lo, hi) in enumerate(rows):
        bands.append(SensorBand(index=i, name=name, center_nm=(lo + hi) / 2.0, fwhm_nm=hi - lo))
    return SensorProfile(
        key="landsat89_oli", label="Landsat 8/9 OLI", bands=tuple(bands), is_builtin=True
    )


def _enmap() -> SensorProfile:
    return _regular_grid(
        key="enmap",
        label="EnMAP (approximate regular grid)",
        segments=[
            (423.0, 998.0, 6.5, "VNIR"),
            (902.0, 2445.0, 10.0, "SWIR"),
        ],
    )


def _prisma() -> SensorProfile:
    return _regular_grid(
        key="prisma",
        label="PRISMA (approximate regular grid)",
        segments=[
            (402.0, 1010.0, 9.5, "VNIR"),
            (920.0, 2500.0, 10.0, "SWIR"),
        ],
    )


def _emit() -> SensorProfile:
    return _regular_grid(
        key="emit",
        label="EMIT (approximate regular grid)",
        segments=[(381.0, 2493.0, 7.4, "B")],
    )


BUILTIN_SENSORS: dict[str, SensorProfile] = {
    s.key: s for s in (_sentinel2(), _landsat89(), _enmap(), _prisma(), _emit())
}


def get_sensor(key: str) -> SensorProfile:
    try:
        return BUILTIN_SENSORS[key]
    except KeyError as exc:
        raise KeyError(f"Unknown built-in sensor {key!r}. Known: {sorted(BUILTIN_SENSORS)}") from exc


def sensor_from_rows(key: str, label: str, rows: list[tuple[str, float, float]]) -> SensorProfile:
    """Build a custom :class:`SensorProfile` from ``(name, center_nm, fwhm_nm)``
    rows, e.g. entered in the Sensor Profile Editor or imported from CSV."""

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
