"""Spectral pre-processing: sensor bandpass resampling, continuum removal,
normalization, Savitzky-Golay smoothing, and a simple quality-flag heuristic.

All functions take/return plain ``numpy`` arrays (not :class:`Spectrum`) so
they compose freely and are easy to unit test; :func:`resample_spectrum_to_sensor`
and :func:`smooth_spectrum` are the thin wrappers that operate on
:class:`~.models.Spectrum` for convenience in the UI layer.
"""

from __future__ import annotations

import numpy as np

from .models import Sample, SensorProfile, Spectrum

_FWHM_TO_SIGMA = 1.0 / (2.0 * np.sqrt(2.0 * np.log(2.0)))


# ---------------------------------------------------------------------------
# Sensor bandpass resampling
# ---------------------------------------------------------------------------
def gaussian_bandpass_weights(
    src_wavelengths_nm: np.ndarray, center_nm: float, fwhm_nm: float
) -> np.ndarray:
    """Normalized Gaussian relative-spectral-response weights (sum to 1,
    or all-zero if the source grid does not sample the band at all)."""

    sigma = fwhm_nm * _FWHM_TO_SIGMA
    weights = np.exp(-0.5 * ((src_wavelengths_nm - center_nm) / sigma) ** 2)
    total = weights.sum()
    if total <= 0:
        return weights
    return weights / total


def resample_to_sensor(
    wavelengths_nm: np.ndarray,
    values: np.ndarray,
    sensor: SensorProfile,
    *,
    out_of_range: str = "nan",
) -> tuple[np.ndarray, np.ndarray]:
    """Convolve a source spectrum with each of ``sensor``'s Gaussian
    band-response functions, producing one output value per sensor band.

    Bands whose center lies outside the source spectrum's measured range
    cannot be honestly estimated by convolution (the true response would
    need data beyond what was measured), so by default they come back as
    ``nan`` (``out_of_range="nan"``); pass ``"skip"`` to omit them entirely.
    """

    if out_of_range not in ("nan", "skip"):
        raise ValueError("out_of_range must be 'nan' or 'skip'")

    src_w = np.asarray(wavelengths_nm, dtype=np.float64)
    src_v = np.asarray(values, dtype=np.float64)
    src_min, src_max = float(src_w.min()), float(src_w.max())

    bands = sorted(sensor.bands, key=lambda b: b.center_nm)
    out_centers: list[float] = []
    out_values: list[float] = []
    for band in bands:
        in_range = src_min <= band.center_nm <= src_max
        if not in_range and out_of_range == "skip":
            continue
        if not in_range:
            out_centers.append(band.center_nm)
            out_values.append(np.nan)
            continue
        weights = gaussian_bandpass_weights(src_w, band.center_nm, band.fwhm_nm)
        if weights.sum() <= 0:
            out_centers.append(band.center_nm)
            out_values.append(np.nan)
            continue
        out_centers.append(band.center_nm)
        out_values.append(float(np.dot(weights, src_v)))

    return np.asarray(out_centers, dtype=np.float64), np.asarray(out_values, dtype=np.float64)


def resample_spectrum_to_sensor(
    spectrum: Spectrum, sensor: SensorProfile, *, out_of_range: str = "nan"
) -> Spectrum:
    src_w, src_v = spectrum.as_arrays()
    out_w, out_v = resample_to_sensor(src_w, src_v, sensor, out_of_range=out_of_range)
    if out_w.size < 2:
        raise ValueError(
            f"resampling {sensor.label!r} produced fewer than 2 bands in range "
            f"[{src_w.min():.0f}, {src_w.max():.0f}] nm"
        )
    instrument = f"{spectrum.instrument} -> {sensor.label}" if spectrum.instrument else sensor.label
    return spectrum.replace_values(out_w, out_v, instrument=instrument)


# ---------------------------------------------------------------------------
# Continuum removal (Clark & Roush, 1984): divide by the convex-hull upper
# envelope connecting local reflectance maxima.
# ---------------------------------------------------------------------------
def _cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _upper_hull(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Upper convex-hull vertices of ``points`` (must be sorted by x
    ascending), returned sorted by x ascending."""

    hull: list[tuple[float, float]] = []
    for p in reversed(points):
        while len(hull) >= 2 and _cross(hull[-2], hull[-1], p) <= 0:
            hull.pop()
        hull.append(p)
    hull.reverse()
    return hull


def continuum_line(wavelengths_nm: np.ndarray, values: np.ndarray) -> np.ndarray:
    """The piecewise-linear continuum (upper convex-hull envelope),
    resampled back onto ``wavelengths_nm``."""

    w = np.asarray(wavelengths_nm, dtype=np.float64)
    v = np.asarray(values, dtype=np.float64)
    finite = np.isfinite(v)
    points = list(zip(w[finite].tolist(), v[finite].tolist()))
    if len(points) < 2:
        raise ValueError("need at least 2 finite points to compute a continuum")
    hull = _upper_hull(points)
    hull_w = np.array([p[0] for p in hull])
    hull_v = np.array([p[1] for p in hull])
    return np.interp(w, hull_w, hull_v)


def continuum_removed(wavelengths_nm: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Continuum-removed reflectance: ``values / continuum_line`` (hull
    vertices come back as exactly 1.0; absorption features dip below 1.0)."""

    continuum = continuum_line(wavelengths_nm, values)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(continuum != 0, np.asarray(values, dtype=np.float64) / continuum, np.nan)


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------
def normalize(
    values: np.ndarray, wavelengths_nm: np.ndarray | None = None, method: str = "max"
) -> np.ndarray:
    v = np.asarray(values, dtype=np.float64)
    if method == "max":
        denom = np.nanmax(np.abs(v))
    elif method == "l2":
        denom = np.sqrt(np.nansum(v**2))
    elif method == "minmax":
        lo, hi = np.nanmin(v), np.nanmax(v)
        span = hi - lo
        if span == 0:
            raise ValueError("cannot minmax-normalize a constant spectrum")
        return (v - lo) / span
    elif method == "area":
        if wavelengths_nm is None:
            raise ValueError("method='area' requires wavelengths_nm")
        w = np.asarray(wavelengths_nm, dtype=np.float64)
        # Manual trapezoidal rule: avoids relying on numpy.trapz (deprecated
        # in numpy>=2.0) or numpy.trapezoid (unavailable in numpy<2.0).
        denom = float(np.sum((v[1:] + v[:-1]) / 2.0 * np.diff(w)))
    else:
        raise ValueError(f"unknown normalization method {method!r}")
    if denom == 0 or not np.isfinite(denom):
        raise ValueError(f"cannot normalize (method={method!r}): degenerate spectrum")
    return v / denom


# ---------------------------------------------------------------------------
# Savitzky-Golay smoothing
# ---------------------------------------------------------------------------
def savgol_smooth(values: np.ndarray, window_length: int | None = None, polyorder: int = 2) -> np.ndarray:
    from scipy.signal import savgol_filter

    v = np.asarray(values, dtype=np.float64)
    n = v.size
    if window_length is None:
        window_length = min(11, n - 1 if n % 2 == 0 else n)
    if window_length % 2 == 0:
        raise ValueError("window_length must be odd")
    if window_length > n:
        raise ValueError(f"window_length ({window_length}) must be <= number of bands ({n})")
    if window_length <= polyorder:
        raise ValueError(f"window_length ({window_length}) must be > polyorder ({polyorder})")
    return savgol_filter(v, window_length=window_length, polyorder=polyorder)


def smooth_spectrum(spectrum: Spectrum, window_length: int | None = None, polyorder: int = 2) -> Spectrum:
    w, v = spectrum.as_arrays()
    return spectrum.replace_values(w, savgol_smooth(v, window_length, polyorder))


# ---------------------------------------------------------------------------
# Quality flags
# ---------------------------------------------------------------------------
def evaluate_quality_flag(
    *,
    snr: float | None = None,
    view_zenith_deg: float | None = None,
    sun_zenith_deg: float | None = None,
    snr_bad: float = 15.0,
    snr_warn: float = 40.0,
    view_zenith_warn_deg: float = 30.0,
    view_zenith_bad_deg: float = 50.0,
    sun_zenith_warn_deg: float = 60.0,
    sun_zenith_bad_deg: float = 75.0,
) -> str:
    """A simple, transparent SNR / geometry heuristic (not a substitute for
    instrument-specific QA, but a useful default): worst-of-three rule
    across whichever of SNR, view zenith and sun zenith are supplied.
    Returns ``"unverified"`` when none are supplied."""

    if snr is None and view_zenith_deg is None and sun_zenith_deg is None:
        return "unverified"

    flag = "good"
    if snr is not None:
        if snr < snr_bad:
            flag = "bad"
        elif snr < snr_warn and flag == "good":
            flag = "warn"
    if view_zenith_deg is not None:
        vz = abs(view_zenith_deg)
        if vz > view_zenith_bad_deg:
            flag = "bad"
        elif vz > view_zenith_warn_deg and flag == "good":
            flag = "warn"
    if sun_zenith_deg is not None:
        sz = abs(sun_zenith_deg)
        if sz > sun_zenith_bad_deg:
            flag = "bad"
        elif sz > sun_zenith_warn_deg and flag == "good":
            flag = "warn"
    return flag


# ---------------------------------------------------------------------------
# Cross-library resampling: match one library's spectra onto another
# library's (or a single reference spectrum's) observed wavelength grid.
# ---------------------------------------------------------------------------
def resample_pairs_to_grid(
    pairs: list[tuple[Sample, Spectrum]], target_wavelengths_nm: np.ndarray, *, out_of_range: str = "nan"
) -> list[tuple[Sample, Spectrum]]:
    """Linearly interpolates every spectrum in ``pairs`` onto
    ``target_wavelengths_nm`` — typically another library's (or one of its
    reference spectra's) native grid — so spectra from two different
    instruments/libraries can be compared/stacked band-for-band.

    Unlike :func:`resample_to_sensor` (Gaussian convolution against a
    sensor's known band-response function), this is plain linear
    interpolation: appropriate when the target is an *observed* wavelength
    grid rather than a sensor's physical bandpass, and it makes no claim
    about the target instrument's spectral response shape.
    """

    if out_of_range not in ("nan", "edge"):
        raise ValueError("out_of_range must be 'nan' or 'edge'")

    target = np.asarray(target_wavelengths_nm, dtype=np.float64)
    if target.size < 2:
        raise ValueError("target_wavelengths_nm needs at least 2 bands")

    resampled: list[tuple[Sample, Spectrum]] = []
    for sample, spectrum in pairs:
        w, v = spectrum.as_arrays()
        if out_of_range == "nan":
            y = np.interp(target, w, v, left=np.nan, right=np.nan)
        else:
            y = np.interp(target, w, v)
        tag = "resampled to library grid"
        instrument = f"{spectrum.instrument} [{tag}]" if spectrum.instrument else tag
        new_spectrum = spectrum.replace_values(target, y, instrument=instrument)
        resampled.append((sample, new_spectrum))
    return resampled
