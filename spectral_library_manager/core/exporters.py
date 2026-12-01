"""Builds ML-ready tabular datasets from ``(Sample, Spectrum)`` pairs and
exports them to CSV or Parquet, with optional class-balanced sampling.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np
import pandas as pd

from .models import Sample, SensorProfile, Spectrum
from .processing import resample_to_sensor


def samples_to_geojson_dict(samples: list[Sample]) -> dict[str, Any]:
    """A GeoJSON ``FeatureCollection`` of every sample that has a location
    (``longitude``/``latitude``), for materializing as a real QGIS point
    layer. Samples without a location are silently skipped."""

    features = []
    for sample in samples:
        if not sample.has_location:
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [sample.longitude, sample.latitude]},
                "properties": {
                    "id": sample.id,
                    "library_id": sample.library_id,
                    "sample_code": sample.sample_code,
                    "sample_type": sample.sample_type,
                    "collected_at": sample.collected_at,
                    "layer_id": sample.layer_id,
                    "feature_fid": sample.feature_fid,
                    "notes": sample.notes,
                },
            }
        )
    return {"type": "FeatureCollection", "features": features}


def class_counts(pairs: list[tuple[Sample, Spectrum]], by: str = "sample_type") -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for sample, _spectrum in pairs:
        counts[str(getattr(sample, by))] += 1
    return dict(counts)


def balanced_sample(
    pairs: list[tuple[Sample, Spectrum]],
    by: str = "sample_type",
    n_per_class: int | None = None,
    random_state: int | None = None,
) -> list[tuple[Sample, Spectrum]]:
    """Randomly subsamples ``pairs`` so every class (grouped by the
    ``by`` attribute on :class:`Sample`, default ``sample_type``) has the
    same number of examples: the size of the smallest class, unless
    ``n_per_class`` is given explicitly (classes smaller than that are kept
    whole, with a shortfall rather than an error)."""

    groups: dict[str, list[tuple[Sample, Spectrum]]] = defaultdict(list)
    for pair in pairs:
        groups[str(getattr(pair[0], by))].append(pair)

    if not groups:
        return []

    target = n_per_class if n_per_class is not None else min(len(g) for g in groups.values())
    # numpy's PCG64 generator: reproducible for a given random_state (not used for security).
    rng = np.random.default_rng(random_state)

    balanced: list[tuple[Sample, Spectrum]] = []
    for members in groups.values():
        take = min(target, len(members))
        balanced.extend(members[i] for i in rng.choice(len(members), size=take, replace=False))
    balanced = [balanced[i] for i in rng.permutation(len(balanced))]
    return balanced


def build_ml_table(
    pairs: list[tuple[Sample, Spectrum]],
    wavelengths_nm: np.ndarray | None = None,
    sensor: SensorProfile | None = None,
) -> pd.DataFrame:
    """One row per (sample, spectrum), metadata columns plus one
    reflectance/radiance column per wavelength (``b_<nm>``), so every row
    has the same feature columns regardless of the source instrument.

    - ``sensor`` given: every spectrum is convolved with the sensor's band
      response functions (:func:`processing.resample_to_sensor`): i.e. the
      table holds what that sensor would have measured, the right input
      for training a model to apply to that sensor's imagery.
    - otherwise: spectra are linearly interpolated onto ``wavelengths_nm``
      (default: the first spectrum's own grid). Values outside a
      spectrum's measured range are NaN, never extrapolated."""

    if not pairs:
        raise ValueError("no (sample, spectrum) pairs to export")

    if sensor is not None:
        wavelengths_nm = np.asarray(sorted(sensor.centers_nm), dtype=np.float64)
    elif wavelengths_nm is None:
        wavelengths_nm = np.asarray(pairs[0][1].wavelengths_nm, dtype=np.float64)
    else:
        wavelengths_nm = np.asarray(wavelengths_nm, dtype=np.float64)

    band_columns = [f"b_{wl:.1f}" for wl in wavelengths_nm]
    rows = []
    for sample, spectrum in pairs:
        w, v = spectrum.as_arrays()
        if sensor is not None:
            _centers, v_grid = resample_to_sensor(w, v, sensor)
        else:
            v_grid = np.interp(wavelengths_nm, w, v, left=np.nan, right=np.nan)
        row = {
            "sample_id": sample.id,
            "sample_code": sample.sample_code,
            "sample_type": sample.sample_type,
            "library_id": sample.library_id,
            "spectrum_id": spectrum.id,
            "instrument": spectrum.instrument,
            "value_type": spectrum.value_type,
            "quality_flag": spectrum.quality_flag,
            "collected_at": sample.collected_at,
            "longitude": sample.longitude,
            "latitude": sample.latitude,
        }
        row.update(zip(band_columns, v_grid.tolist()))
        rows.append(row)
    return pd.DataFrame(rows)


def export_csv(df: pd.DataFrame, path: str) -> None:
    df.to_csv(path, index=False)


def export_parquet(df: pd.DataFrame, path: str) -> None:
    try:
        import pyarrow  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            "Parquet export requires the 'pyarrow' package. Install it with: "
            "pip install pyarrow"
        ) from exc
    df.to_parquet(path, index=False)
