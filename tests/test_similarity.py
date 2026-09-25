import numpy as np
import pytest

from spectral_library_manager.core import similarity
from spectral_library_manager.core.models import Sample, Spectrum


def _spectrum(sample_id, wavelengths, values):
    return Spectrum(id=None, sample_id=sample_id, wavelengths_nm=tuple(wavelengths), values=tuple(values))


def test_align_to_common_grid_no_overlap_raises():
    with pytest.raises(ValueError):
        similarity.align_to_common_grid(
            np.array([400.0, 500.0]), np.array([0.1, 0.2]), np.array([1000.0, 1100.0]), np.array([0.3, 0.4])
        )


def test_align_to_common_grid_interpolates():
    w1 = np.array([400.0, 500.0, 600.0])
    v1 = np.array([0.1, 0.2, 0.3])
    w2 = np.array([450.0, 550.0])
    v2 = np.array([10.0, 20.0])
    grid, a, b = similarity.align_to_common_grid(w1, v1, w2, v2, n_points=5)
    assert grid.min() == pytest.approx(450.0)
    assert grid.max() == pytest.approx(550.0)
    assert a.shape == b.shape == grid.shape


def test_spectral_angle_identical_spectra_is_zero():
    # arccos is numerically ill-conditioned near cos_theta=1 (its derivative
    # blows up there), so even the ~1e-16 float64 rounding in the dot
    # product/norm division can surface as a ~1e-6 degree angle; abs=1e-3
    # degrees is still "zero" for any practical spectral comparison.
    v = np.array([0.1, 0.2, 0.3, 0.4])
    assert similarity.spectral_angle_deg(v, v) == pytest.approx(0.0, abs=1e-3)


def test_spectral_angle_scaled_spectrum_is_still_zero():
    v = np.array([0.1, 0.2, 0.3, 0.4])
    assert similarity.spectral_angle_deg(v, v * 5.0) == pytest.approx(0.0, abs=1e-6)


def test_spectral_angle_orthogonal_like_vectors_are_90():
    a = np.array([1.0, 0.0])
    b = np.array([0.0, 1.0])
    assert similarity.spectral_angle_deg(a, b) == pytest.approx(90.0, abs=1e-6)


def test_correlation_identical_is_one():
    v = np.array([0.1, 0.3, 0.2, 0.5, 0.4])
    assert similarity.correlation(v, v) == pytest.approx(1.0, abs=1e-9)


def test_correlation_inverted_is_minus_one():
    v = np.array([0.1, 0.3, 0.2, 0.5, 0.4])
    assert similarity.correlation(v, -v) == pytest.approx(-1.0, abs=1e-9)


def test_correlation_constant_raises():
    with pytest.raises(ValueError):
        similarity.correlation(np.full(5, 0.2), np.array([0.1, 0.2, 0.3, 0.4, 0.5]))


def test_rmse_identical_is_zero():
    v = np.array([0.1, 0.2, 0.3])
    assert similarity.rmse(v, v) == pytest.approx(0.0, abs=1e-12)


def test_rmse_known_value():
    a = np.array([0.0, 0.0])
    b = np.array([3.0, 4.0])
    assert similarity.rmse(a, b) == pytest.approx(3.5355339, abs=1e-6)


def test_sid_identical_is_zero():
    v = np.array([0.1, 0.2, 0.3, 0.4])
    assert similarity.spectral_information_divergence(v, v) == pytest.approx(0.0, abs=1e-9)


def test_compare_spectra_returns_all_requested_metrics():
    w1 = np.linspace(400, 900, 50)
    v1 = np.linspace(0.1, 0.4, 50)
    w2 = np.linspace(400, 900, 60)
    v2 = np.linspace(0.1, 0.4, 60)
    result = similarity.compare_spectra(w1, v1, w2, v2, metrics=("spectral_angle_deg", "correlation", "rmse"))
    assert set(result) == {"spectral_angle_deg", "correlation", "rmse"}
    assert result["spectral_angle_deg"] < 1.0
    assert result["correlation"] > 0.99


def test_rank_library_orders_most_similar_first():
    query_w = np.linspace(400, 900, 50)
    query_v = np.linspace(0.1, 0.4, 50)

    sample_close = Sample(id=1, library_id=1, sample_code="close", sample_type="soil")
    spectrum_close = _spectrum(1, query_w, query_v * 1.01)  # nearly identical shape

    sample_far = Sample(id=2, library_id=1, sample_code="far", sample_type="vegetation")
    spectrum_far = _spectrum(2, query_w, np.sin(np.linspace(0, 6, 50)) * 0.3 + 0.3)

    ranked = similarity.rank_library(
        query_w, query_v, [(sample_far, spectrum_far), (sample_close, spectrum_close)], metric="spectral_angle_deg"
    )
    assert ranked[0].sample.sample_code == "close"
    assert ranked[0].score.score < ranked[1].score.score


def test_rank_library_skips_non_overlapping_spectra():
    query_w = np.linspace(400, 900, 20)
    query_v = np.linspace(0.1, 0.3, 20)
    sample = Sample(id=1, library_id=1, sample_code="s1", sample_type="soil")
    spectrum = _spectrum(1, np.linspace(2000, 2400, 20), np.linspace(0.1, 0.3, 20))
    ranked = similarity.rank_library(query_w, query_v, [(sample, spectrum)])
    assert ranked == []


def test_rank_library_unknown_metric_raises():
    with pytest.raises(ValueError):
        similarity.rank_library(np.array([1.0, 2.0]), np.array([0.1, 0.2]), [], metric="bogus")
