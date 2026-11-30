"""Similarity metrics between two spectra (e.g. a raster pixel spectrum and a
library entry), and ranking a library against a query spectrum.

All metrics operate on a *common wavelength grid*. :func:`align_to_common_grid`
compares two spectra at the band positions of the *coarser* of the two,
within their overlapping range — interpolating only the finer spectrum, so
no values are invented between a multispectral pixel's few bands. When the
query comes from a known sensor, :func:`rank_library` goes one step
further and convolves each library spectrum with that sensor's band
response functions first (the physically correct way to see a
field/lab spectrum "through" a multispectral sensor).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .models import Sample, SensorProfile, SimilarityScore, Spectrum
from .processing import resample_to_sensor

METRIC_LOWER_IS_BETTER = {"spectral_angle_deg", "rmse", "sid"}
METRIC_HIGHER_IS_BETTER = {"correlation"}
ALL_METRICS = ("spectral_angle_deg", "correlation", "rmse", "sid")

# Short display names and units, for the UI.
METRIC_LABELS = {
    "spectral_angle_deg": ("Spectral angle (SAM)", "°"),
    "correlation": ("Correlation (r)", ""),
    "rmse": ("RMSE", ""),
    "sid": ("Spectral information divergence", ""),
}


def align_to_common_grid(
    w1: np.ndarray, v1: np.ndarray, w2: np.ndarray, v2: np.ndarray, n_points: int | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Put two spectra on a shared wavelength grid within their overlap.

    By default the grid is the coarser spectrum's own band positions inside
    the overlap (so a 10-band pixel is compared at its 10 bands, not at
    points interpolated between them); pass ``n_points`` for an evenly
    spaced grid instead."""

    w1 = np.asarray(w1, dtype=np.float64)
    v1 = np.asarray(v1, dtype=np.float64)
    w2 = np.asarray(w2, dtype=np.float64)
    v2 = np.asarray(v2, dtype=np.float64)

    lo = max(w1.min(), w2.min())
    hi = min(w1.max(), w2.max())
    if lo >= hi:
        raise ValueError(
            f"no overlapping wavelength range: [{w1.min():.0f}, {w1.max():.0f}] nm vs "
            f"[{w2.min():.0f}, {w2.max():.0f}] nm"
        )
    if n_points is None:
        coarse = w1 if len(w1) <= len(w2) else w2
        grid = coarse[(coarse >= lo) & (coarse <= hi)]
        if grid.size < 2:
            grid = np.linspace(lo, hi, max(min(len(w1), len(w2)), 2))
    else:
        grid = np.linspace(lo, hi, n_points)
    return grid, np.interp(grid, w1, v1), np.interp(grid, w2, v2)


def _finite_pair(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mask = np.isfinite(a) & np.isfinite(b)
    return a[mask], b[mask]


def spectral_angle_deg(v1: np.ndarray, v2: np.ndarray) -> float:
    """Spectral Angle Mapper (SAM): the angle in degrees between the two
    spectra as vectors. 0 deg = identical shape and scale; larger = less
    similar. Insensitive to illumination/albedo scaling."""

    a, b = _finite_pair(np.asarray(v1, dtype=np.float64), np.asarray(v2, dtype=np.float64))
    if a.size < 2:
        raise ValueError("need at least 2 overlapping finite samples for SAM")
    denom = np.linalg.norm(a) * np.linalg.norm(b)
    if denom == 0:
        raise ValueError("cannot compute SAM against an all-zero spectrum")
    cos_theta = float(np.clip(np.dot(a, b) / denom, -1.0, 1.0))
    return float(np.degrees(np.arccos(cos_theta)))


def correlation(v1: np.ndarray, v2: np.ndarray) -> float:
    """Pearson correlation coefficient (-1..1; 1 = perfectly correlated shape)."""

    a, b = _finite_pair(np.asarray(v1, dtype=np.float64), np.asarray(v2, dtype=np.float64))
    if a.size < 2:
        raise ValueError("need at least 2 overlapping finite samples for correlation")
    if np.std(a) == 0 or np.std(b) == 0:
        raise ValueError("cannot compute correlation against a constant spectrum")
    return float(np.corrcoef(a, b)[0, 1])


def rmse(v1: np.ndarray, v2: np.ndarray) -> float:
    """Root-mean-square error between the two (aligned) spectra."""

    a, b = _finite_pair(np.asarray(v1, dtype=np.float64), np.asarray(v2, dtype=np.float64))
    if a.size == 0:
        raise ValueError("no overlapping finite samples for RMSE")
    return float(np.sqrt(np.mean((a - b) ** 2)))


def spectral_information_divergence(v1: np.ndarray, v2: np.ndarray, eps: float = 1e-12) -> float:
    """Spectral Information Divergence (Chang, 2000): treats each spectrum as
    a probability distribution over bands and sums the symmetric
    Kullback-Leibler divergence. Requires strictly positive values (typical
    for reflectance); non-positive samples are dropped."""

    a, b = _finite_pair(np.asarray(v1, dtype=np.float64), np.asarray(v2, dtype=np.float64))
    mask = (a > 0) & (b > 0)
    a, b = a[mask], b[mask]
    if a.size < 2:
        raise ValueError("need at least 2 overlapping positive samples for SID")
    p = a / (a.sum() + eps)
    q = b / (b.sum() + eps)
    return float(np.sum(p * np.log((p + eps) / (q + eps))) + np.sum(q * np.log((q + eps) / (p + eps))))


_METRIC_FUNCS = {
    "spectral_angle_deg": spectral_angle_deg,
    "correlation": correlation,
    "rmse": rmse,
    "sid": spectral_information_divergence,
}


def compare_spectra(
    query_w: np.ndarray,
    query_v: np.ndarray,
    ref_w: np.ndarray,
    ref_v: np.ndarray,
    metrics: tuple[str, ...] = ("spectral_angle_deg", "correlation", "rmse"),
) -> dict[str, float]:
    """Align two spectra onto a common grid and compute each requested metric."""

    _, aq, ar = align_to_common_grid(query_w, query_v, ref_w, ref_v)
    return {m: _METRIC_FUNCS[m](aq, ar) for m in metrics}


def _convolved(spectrum: Spectrum, sensor: SensorProfile, cache: dict | None):
    key = None
    if cache is not None and spectrum.id is not None:
        key = (sensor.centers_nm, sensor.fwhms_nm, spectrum.id)
        hit = cache.get(key)
        if hit is not None:
            return hit
    ref_w, ref_v = spectrum.as_arrays()
    result = resample_to_sensor(ref_w, ref_v, sensor)
    if key is not None:
        cache[key] = result
    return result


def _aligned(query_w, query_v, spectrum: Spectrum, sensor: SensorProfile | None, cache: dict | None):
    """The query and one library spectrum as two comparable vectors."""

    if sensor is None:
        ref_w, ref_v = spectrum.as_arrays()
        _, aq, ar = align_to_common_grid(query_w, query_v, ref_w, ref_v)
        return aq, ar
    conv_w, conv_v = _convolved(spectrum, sensor, cache)
    ar = np.interp(query_w, conv_w, conv_v, left=np.nan, right=np.nan)
    if np.isfinite(ar).sum() < 2:
        raise ValueError("library spectrum does not cover the sensor's bands")
    return query_v, ar


@dataclass(frozen=True)
class RankedMatch:
    sample: Sample
    spectrum: Spectrum
    score: SimilarityScore


def rank_library(
    query_w: np.ndarray,
    query_v: np.ndarray,
    pairs: list[tuple[Sample, Spectrum]],
    metric: str = "spectral_angle_deg",
    top_n: int | None = None,
    sensor: SensorProfile | None = None,
    cache: dict | None = None,
) -> list[RankedMatch]:
    """Rank every (sample, spectrum) pair in a library against a query
    spectrum by the given metric, most-similar first. Pairs that fail to
    compare (e.g. no wavelength overlap, degenerate spectrum) are silently
    skipped rather than aborting the whole ranking.

    If ``sensor`` is given, the query is taken to be that sensor's band
    values (at its band centers) and every library spectrum is first
    convolved with the sensor's spectral response functions — so a
    Sentinel-2 pixel is compared against what Sentinel-2 *would have
    measured* over each library target, not against a linear
    interpolation of the library curve.

    ``cache`` (any dict, kept by the caller between calls) memoizes those
    convolutions per (sensor bands, stored spectrum id), so ranking the
    same library against many clicked pixels convolves it only once."""

    if metric not in _METRIC_FUNCS:
        raise ValueError(f"unknown metric {metric!r}; choose one of {ALL_METRICS}")

    func = _METRIC_FUNCS[metric]
    query_w = np.asarray(query_w, dtype=np.float64)
    query_v = np.asarray(query_v, dtype=np.float64)
    results: list[RankedMatch] = []
    for sample, spectrum in pairs:
        try:
            aq, ar = _aligned(query_w, query_v, spectrum, sensor, cache)
            score_value = func(aq, ar)
        except ValueError:
            continue
        if not np.isfinite(score_value):
            continue
        score = SimilarityScore(
            spectrum_id=spectrum.id,
            sample_id=sample.id,
            sample_code=sample.sample_code,
            metric=metric,
            score=score_value,
        )
        results.append(RankedMatch(sample=sample, spectrum=spectrum, score=score))

    reverse = metric in METRIC_HIGHER_IS_BETTER
    results.sort(key=lambda m: m.score.score, reverse=reverse)
    return results[:top_n] if top_n is not None else results
