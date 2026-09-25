"""Sanitising raw (wavelength, value) arrays as they come out of real-world
files, before they become a :class:`~.models.Spectrum`.

Real spectral files routinely violate the tidy "strictly increasing
wavelength, fractional reflectance" contract the rest of the plugin relies
on, in a handful of well-known ways:

- **Descending wavelength order** — the JHU/ASTER/ECOSTRESS archive stores
  most TIR and many VSWIR spectra long-to-short wavelength, and several
  spectrometer exports do the same.
- **Duplicated wavelengths** — detector-array splice points (e.g. an ASD's
  VNIR/SWIR1 junction at ~1000 nm) sometimes appear twice.
- **Micrometres vs. nanometres** — headers say ``Unknown`` or nothing at all.
- **Percent vs. fraction** — and the unit label cannot be trusted: EcoSIS
  records labelled ``"Percent"`` frequently hold fractional reflectance.

Each helper here is deliberately conservative and data-driven, and returns
a human-readable note whenever it changed something, so importers can pass
those notes on as warnings instead of silently rewriting scientific data.
"""

from __future__ import annotations

import numpy as np

# A reflectance/transmittance *fraction* essentially never exceeds ~1.2
# (fresh snow and specular targets top out near 1.0-1.1). A 99th-percentile
# value above this, but no larger than a percent scale allows, is taken as
# percent units.
_PERCENT_THRESHOLD = 1.5
_PERCENT_UPPER = 150.0

# Wavelength grids whose maximum is below this are micrometres (the longest
# thermal-IR library spectra end near 25 um; the shortest nanometre grids
# start in the UV at ~200 nm).
_MICROMETRE_MAX = 30.0


def sort_and_deduplicate(wavelengths, values) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Returns ``(wavelengths, values, notes)`` sorted ascending by
    wavelength, with non-finite wavelengths removed and exact-duplicate
    wavelengths replaced by the mean of their values."""

    w = np.asarray(wavelengths, dtype=np.float64).ravel()
    v = np.asarray(values, dtype=np.float64).ravel()
    if w.shape != v.shape:
        raise ValueError(f"{w.size} wavelengths but {v.size} values")
    notes: list[str] = []

    finite_w = np.isfinite(w)
    if not finite_w.all():
        notes.append(f"dropped {int((~finite_w).sum())} row(s) with a non-numeric wavelength")
        w, v = w[finite_w], v[finite_w]

    if w.size >= 2 and np.any(np.diff(w) < 0):
        order = np.argsort(w, kind="stable")
        w, v = w[order], v[order]
        notes.append("wavelengths were not ascending and have been sorted")

    if w.size >= 2 and np.any(np.diff(w) == 0):
        unique_w, inverse, counts = np.unique(w, return_inverse=True, return_counts=True)
        sums = np.zeros(unique_w.size)
        np.add.at(sums, inverse, np.nan_to_num(v, nan=0.0))
        finite_counts = np.zeros(unique_w.size)
        np.add.at(finite_counts, inverse, np.isfinite(v).astype(float))
        with np.errstate(invalid="ignore", divide="ignore"):
            v = np.where(finite_counts > 0, sums / finite_counts, np.nan)
        notes.append(f"averaged {int((counts > 1).sum())} duplicated wavelength(s)")
        w = unique_w

    return w, v, notes


def infer_wavelength_scale(wavelengths) -> float:
    """``1000.0`` if the grid is evidently in micrometres, else ``1.0``."""

    w = np.asarray(wavelengths, dtype=np.float64)
    w = w[np.isfinite(w)]
    if w.size and float(np.max(w)) < _MICROMETRE_MAX:
        return 1000.0
    return 1.0


def looks_like_percent(values) -> bool:
    """True if ``values`` are evidently on a 0-100 scale rather than 0-1.
    Uses the 99th percentile so a few spikes or saturated bands can't flip
    the decision."""

    v = np.asarray(values, dtype=np.float64)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return False
    p99 = float(np.percentile(v, 99))
    return _PERCENT_THRESHOLD < p99 <= _PERCENT_UPPER


def to_fraction_if_percent(values, value_type: str = "reflectance") -> tuple[np.ndarray, str | None]:
    """Divides by 100 when :func:`looks_like_percent` — only for the
    dimensionless value types (radiance has physical units and is never
    rescaled). Returns ``(values, note_or_None)``."""

    v = np.asarray(values, dtype=np.float64)
    if value_type in ("reflectance", "transmittance") and looks_like_percent(v):
        return v / 100.0, "values looked like percent (0-100) and were converted to fractions (0-1)"
    return v, None
