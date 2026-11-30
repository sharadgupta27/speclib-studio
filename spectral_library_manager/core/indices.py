"""Spectral indices of a single spectrum, plus a transparent rule-based
guess of what the target is (vegetation, soil, water, snow).

Indices are computed from *broadband equivalents*: the mean reflectance
within each band window, taken on a 1 nm grid that the spectrum is
linearly interpolated onto. This makes the same formula valid for a 1 nm
ASD spectrum, a 285-band EMIT pixel and a 10-band Sentinel-2 pixel. For
sparse multispectral data a window counts as measured only when a band
centre lies within it or within 40 nm of its edges, so values are never
extrapolated from distant bands. An index is reported only when all of
its windows are measured.

References
----------
- NDVI: Rouse et al. (1974), NASA SP-351.
- NDWI: McFeeters (1996), Int. J. Remote Sens. 17(7).
- NDMI: Hardisky et al. (1983), NIR vs 1.6 um SWIR; Wilson & Sader (2002),
  Remote Sens. Environ. 80. (Gao's 1996 NDWI uses 1240 nm instead.)
- NBR: Key & Benson (2006), USDA RMRS-GTR-164.
- BSI: Rikimaru et al. (2002), bare soil index.
- NDSI: Hall et al. (1995), Remote Sens. Environ. 54.
- CAI: Nagler et al. (2003), cellulose absorption index (crop residue vs soil).
- REP: Guyot & Baret (1988), linear four-point red-edge position.
- ExG: Woebbecke et al. (1995), Trans. ASAE 38(1), excess green.
- VARI: Gitelson et al. (2002), Remote Sens. Environ. 80.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Band windows (nm) used for broadband equivalents.
WINDOWS: dict[str, tuple[float, float]] = {
    "blue": (450.0, 510.0),
    "green": (540.0, 580.0),
    "red": (640.0, 680.0),
    "nir": (780.0, 880.0),
    "swir1": (1550.0, 1750.0),
    "swir2": (2080.0, 2350.0),
}
_MAX_GAP_NM = 40.0


@dataclass(frozen=True)
class IndexValue:
    key: str
    label: str
    value: float
    description: str


_DESCRIPTIONS = {
    "NDVI": ("NDVI", "Normalized difference vegetation index (NIR vs red): > 0.4 is dense green vegetation, 0.1-0.3 is sparse cover or soil."),
    "NDWI": ("NDWI", "McFeeters water index (green vs NIR): > 0 for open water."),
    "NDMI": ("NDMI", "Moisture index (NIR vs SWIR 1.6 µm): canopy and soil water content."),
    "NBR": ("NBR", "Normalized burn ratio (NIR vs SWIR 2.2 µm): low or negative after fire, and for dry bare soil."),
    "BSI": ("BSI", "Bare soil index: > 0 where bare soil dominates over vegetation."),
    "NDSI": ("NDSI", "Normalized difference snow index (green vs SWIR 1.6 µm): > 0.4 for snow and ice."),
    "CAI": ("CAI", "Cellulose absorption index ×100 (2.0/2.1/2.2 µm): > 0 for dry crop residue and litter, near 0 or < 0 for bare soil."),
    "REP": ("REP", "Red-edge position (nm): shifts to longer wavelengths with chlorophyll content."),
    "ExG": ("ExG", "Excess green 2g − r − b on chromatic coordinates (RGB only): > 0.1 for green vegetation."),
    "VARI": ("VARI", "Visible atmospherically resistant index (RGB only): > 0 for green vegetation."),
}


def _window_mean(w: np.ndarray, v: np.ndarray, lo: float, hi: float) -> float | None:
    """Mean reflectance in ``[lo, hi]``. Densely sampled data (3+ bands in
    the window) is averaged on a 1 nm grid. Sparse multispectral data uses
    the bands inside the window, or the nearest band within
    ``_MAX_GAP_NM`` of it. Values are never interpolated across a gap
    towards a distant band."""

    if w.size < 2:
        return None
    inside = (w >= lo) & (w <= hi)
    n_inside = int(inside.sum())
    if n_inside >= 3:
        grid = np.arange(max(lo, w[0]), min(hi, w[-1]) + 0.5, 1.0)
        values = np.interp(grid, w, v)
        values = values[np.isfinite(values)]
        return float(np.mean(values)) if values.size else None
    if n_inside:
        return float(np.mean(v[inside]))
    distance = np.where(w < lo, lo - w, w - hi)
    nearest = int(np.argmin(distance))
    if distance[nearest] <= _MAX_GAP_NM:
        return float(v[nearest])
    return None


def _point(w: np.ndarray, v: np.ndarray, x: float, tolerance: float = 6.0) -> float | None:
    if x < w[0] or x > w[-1]:
        return None
    if np.min(np.abs(w - x)) > tolerance:
        return None
    y = float(np.interp(x, w, v))
    return y if np.isfinite(y) else None


def _nd(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    s = a + b
    # Below ~1 % reflectance in both terms (open water, deep shadow) the
    # ratio is dominated by noise and calibration offsets: not reported.
    if not np.isfinite(s) or abs(a) + abs(b) < 0.02:
        return None
    return (a - b) / s


def broadband(wavelengths_nm, values) -> dict[str, float]:
    """Broadband equivalents (``blue``, ``green``, ...) that the spectrum covers."""

    w = np.asarray(wavelengths_nm, dtype=np.float64)
    v = np.asarray(values, dtype=np.float64)
    ok = np.isfinite(w) & np.isfinite(v)
    w, v = w[ok], v[ok]
    if w.size < 2:
        return {}
    order = np.argsort(w)
    w, v = w[order], v[order]
    out = {}
    for name, (lo, hi) in WINDOWS.items():
        m = _window_mean(w, v, lo, hi)
        if m is not None:
            out[name] = m
    return out


def compute_indices(wavelengths_nm, values) -> list[IndexValue]:
    """Every index the spectrum supports, in a fixed display order."""

    w = np.asarray(wavelengths_nm, dtype=np.float64)
    v = np.asarray(values, dtype=np.float64)
    ok = np.isfinite(w) & np.isfinite(v)
    w, v = w[ok], v[ok]
    if w.size < 2:
        return []
    order = np.argsort(w)
    w, v = w[order], v[order]
    b = broadband(w, v)
    g = b.get
    raw: dict[str, float | None] = {
        "NDVI": _nd(g("nir"), g("red")),
        "NDWI": _nd(g("green"), g("nir")),
        "NDMI": _nd(g("nir"), g("swir1")),
        "NBR": _nd(g("nir"), g("swir2")),
        "NDSI": _nd(g("green"), g("swir1")),
    }
    if all(k in b for k in ("swir1", "red", "nir", "blue")):
        raw["BSI"] = _nd(b["swir1"] + b["red"], b["nir"] + b["blue"])
    # Narrow-band indices only for imaging-spectrometer / field-spectrometer data.
    # CAI (Nagler et al. 2003) needs the 2.0-2.23 um region resolved: at
    # least one band inside each of its three windows.
    cai_windows = ((2000.0, 2050.0), (2080.0, 2130.0), (2190.0, 2230.0))
    if all(((w >= lo) & (w <= hi)).any() for lo, hi in cai_windows):
        r2000, r2100, r2200 = (float(np.mean(np.interp(np.arange(lo, hi + 0.5), w, v))) for lo, hi in cai_windows)
        raw["CAI"] = 100.0 * (0.5 * (r2000 + r2200) - r2100)
    r670, r700, r740, r780 = (_point(w, v, x, 8.0) for x in (670.0, 700.0, 740.0, 780.0))
    ndvi = raw["NDVI"]
    # REP is only meaningful on a vegetation red edge.
    if ndvi is not None and ndvi > 0.3 and None not in (r670, r700, r740, r780) and abs(r740 - r700) > 1e-6:
        rep = 700.0 + 40.0 * (((r670 + r780) / 2.0 - r700) / (r740 - r700))
        if 680.0 <= rep <= 760.0:
            raw["REP"] = rep
    # Visible-only indices, for RGB photos and drone orthomosaics without NIR.
    if "nir" not in b and all(k in b for k in ("blue", "green", "red")):
        total = b["blue"] + b["green"] + b["red"]
        if total > 1e-9:
            rn, gn, bn = b["red"] / total, b["green"] / total, b["blue"] / total
            raw["ExG"] = 2.0 * gn - rn - bn
        denominator = b["green"] + b["red"] - b["blue"]
        if abs(denominator) > 1e-9:
            raw["VARI"] = (b["green"] - b["red"]) / denominator
    result = []
    for key in ("NDVI", "NDWI", "NDMI", "NBR", "BSI", "NDSI", "CAI", "REP", "ExG", "VARI"):
        value = raw.get(key)
        if value is None or not np.isfinite(value):
            continue
        label, description = _DESCRIPTIONS[key]
        result.append(IndexValue(key, label, float(value), description))
    return result


def suggest_sample_type(wavelengths_nm, values) -> tuple[str, str]:
    """``(sample_type, reason)`` from simple, published thresholds. It is a
    *suggestion* for pre-filling a form, never a classification."""

    idx = {i.key: i.value for i in compute_indices(wavelengths_nm, values)}
    b = broadband(wavelengths_nm, values)
    ndvi, ndwi, ndsi = idx.get("NDVI"), idx.get("NDWI"), idx.get("NDSI")
    ndmi, bsi = idx.get("NDMI"), idx.get("BSI")
    nir, swir1 = b.get("nir"), b.get("swir1")
    if ndsi is not None and ndsi > 0.4 and b.get("green", 0.0) > 0.3:
        return "snow_ice", f"NDSI {ndsi:.2f} > 0.4 and bright in the visible"
    # Water is defined by near-black NIR and SWIR. Ratio indices are noise
    # there (near-zero denominators), so this test comes first. Dark organic
    # soils are dark in the NIR too, but stay bright in the SWIR.
    if nir is not None and nir < 0.06 and (swir1 is None or swir1 < 0.04):
        return "water", f"near-black NIR ({nir:.3f})" + (f" and SWIR ({swir1:.3f})" if swir1 is not None else "")
    if ndwi is not None and ndwi > 0.2 and nir is not None and nir < 0.12 and (swir1 is None or swir1 < 0.05):
        return "water", f"NDWI {ndwi:.2f} > 0.2, dark NIR and SWIR"
    if ndvi is None:
        return _rgb_suggestion(idx)
    if ndvi >= 0.5:
        return "vegetation", f"NDVI {ndvi:.2f} ≥ 0.5"
    # 0.3-0.5 is ambiguous (sparse cover, bright soils): leaf water (NDMI > 0)
    # points to vegetation, and a positive bare-soil index to soil.
    soil_like = (bsi is not None and bsi > 0.1) or (ndmi is not None and ndmi < -0.1)
    if ndvi >= 0.3 and not soil_like:
        return "vegetation", f"NDVI {ndvi:.2f} (sparse vegetation)" + (f", NDMI {ndmi:.2f}" if ndmi is not None else "")
    cai = idx.get("CAI")
    if cai is not None and cai > 3.0:
        return "vegetation", f"NDVI {ndvi:.2f} but CAI {cai:.1f} > 3 (dry crop residue or litter)"
    reason = f"NDVI {ndvi:.2f}"
    if bsi is not None:
        reason += f", BSI {bsi:.2f}"
    if ndmi is not None:
        reason += f", NDMI {ndmi:.2f}"
    return "soil", reason + " (little green vegetation)"


def _rgb_suggestion(idx: dict[str, float]) -> tuple[str, str]:
    """Visible-only data (RGB photos): excess green is all there is."""
    exg = idx.get("ExG")
    if exg is not None:
        if exg > 0.1:
            return "vegetation", f"excess green {exg:.2f} > 0.1 (RGB)"
        return "soil", f"excess green {exg:.2f} ≤ 0.1 (RGB; not green vegetation)"
    return "other", "the spectrum does not cover the red and NIR windows"
