import numpy as np
import pytest

from spectral_library_manager.core import exporters
from spectral_library_manager.core.models import Sample, Spectrum


def _pair(code, sample_type, values):
    sample = Sample(id=len(values), library_id=1, sample_code=code, sample_type=sample_type)
    spectrum = Spectrum(id=len(values), sample_id=sample.id, wavelengths_nm=(400.0, 500.0, 600.0), values=values)
    return sample, spectrum


PAIRS = [
    _pair("soil-1", "soil", (0.1, 0.15, 0.2)),
    _pair("soil-2", "soil", (0.12, 0.16, 0.21)),
    _pair("soil-3", "soil", (0.11, 0.14, 0.19)),
    _pair("veg-1", "vegetation", (0.05, 0.4, 0.35)),
]


def test_class_counts():
    counts = exporters.class_counts(PAIRS)
    assert counts == {"soil": 3, "vegetation": 1}


def test_balanced_sample_defaults_to_smallest_class():
    balanced = exporters.balanced_sample(PAIRS, random_state=0)
    counts = exporters.class_counts(balanced)
    assert counts == {"soil": 1, "vegetation": 1}


def test_balanced_sample_explicit_n_per_class_caps_at_available():
    balanced = exporters.balanced_sample(PAIRS, n_per_class=2, random_state=0)
    counts = exporters.class_counts(balanced)
    assert counts["soil"] == 2
    assert counts["vegetation"] == 1  # only 1 available, kept whole rather than erroring


def test_balanced_sample_is_reproducible_with_seed():
    a = exporters.balanced_sample(PAIRS, n_per_class=2, random_state=42)
    b = exporters.balanced_sample(PAIRS, n_per_class=2, random_state=42)
    assert [s.sample_code for s, _ in a] == [s.sample_code for s, _ in b]


def test_balanced_sample_empty_input():
    assert exporters.balanced_sample([]) == []


def test_build_ml_table_shape_and_columns():
    df = exporters.build_ml_table(PAIRS)
    assert len(df) == 4
    assert "b_400.0" in df.columns
    assert "sample_type" in df.columns
    assert list(df["sample_code"]) == ["soil-1", "soil-2", "soil-3", "veg-1"]


def test_build_ml_table_resamples_onto_common_grid():
    a = Sample(id=1, library_id=1, sample_code="a", sample_type="soil")
    sa = Spectrum(id=1, sample_id=1, wavelengths_nm=(400.0, 500.0, 600.0), values=(0.1, 0.2, 0.3))
    b = Sample(id=2, library_id=1, sample_code="b", sample_type="soil")
    sb = Spectrum(id=2, sample_id=2, wavelengths_nm=(450.0, 550.0, 650.0), values=(1.0, 2.0, 3.0))
    df = exporters.build_ml_table([(a, sa), (b, sb)], wavelengths_nm=np.array([450.0, 550.0]))
    assert list(df.columns[-2:]) == ["b_450.0", "b_550.0"]
    assert df.iloc[1]["b_450.0"] == pytest.approx(1.0)


def test_build_ml_table_empty_raises():
    with pytest.raises(ValueError):
        exporters.build_ml_table([])


def test_export_csv_roundtrip(tmp_path):
    df = exporters.build_ml_table(PAIRS)
    path = str(tmp_path / "out.csv")
    exporters.export_csv(df, path)
    import pandas as pd

    reloaded = pd.read_csv(path)
    assert len(reloaded) == 4


def test_samples_to_geojson_dict_skips_samples_without_location():
    with_loc = Sample(id=1, library_id=1, sample_code="a", sample_type="soil", longitude=10.0, latitude=20.0)
    without_loc = Sample(id=2, library_id=1, sample_code="b", sample_type="soil")
    fc = exporters.samples_to_geojson_dict([with_loc, without_loc])
    assert len(fc["features"]) == 1
    assert fc["features"][0]["geometry"]["coordinates"] == [10.0, 20.0]
    assert fc["features"][0]["properties"]["sample_code"] == "a"


def test_export_parquet_missing_pyarrow_raises_helpful_error(tmp_path, monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "pyarrow":
            raise ImportError("no pyarrow")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    df = exporters.build_ml_table(PAIRS)
    with pytest.raises(RuntimeError, match="pyarrow"):
        exporters.export_parquet(df, str(tmp_path / "out.parquet"))
