import numpy as np
import pytest

from spectral_library_manager.core import processing
from spectral_library_manager.core.examples import default_wavelength_grid, synthetic_vegetation_spectrum
from spectral_library_manager.core.models import Sample, Spectrum
from spectral_library_manager.core.sensors import get_sensor


def test_gaussian_bandpass_weights_sum_to_one_when_in_range():
    src = np.linspace(400, 1000, 601)
    w = processing.gaussian_bandpass_weights(src, center_nm=560.0, fwhm_nm=36.0)
    assert w.sum() == pytest.approx(1.0, abs=1e-6)


def test_gaussian_bandpass_weights_zero_when_far_out_of_range():
    src = np.linspace(400, 1000, 601)
    w = processing.gaussian_bandpass_weights(src, center_nm=5000.0, fwhm_nm=10.0)
    assert w.sum() == 0.0


def test_resample_to_sensor_flat_spectrum_preserves_value():
    src_w = np.linspace(400, 2400, 2001)
    src_v = np.full_like(src_w, 0.3)
    sensor = get_sensor("sentinel2_msi")
    out_w, out_v = processing.resample_to_sensor(src_w, src_v, sensor)
    assert out_w.shape == (sensor.n_bands,)
    assert np.allclose(out_v, 0.3, atol=1e-6)


def test_resample_to_sensor_marks_out_of_range_bands_as_nan():
    src_w = np.linspace(1000, 1200, 201)  # doesn't cover Sentinel-2's blue band
    src_v = np.full_like(src_w, 0.2)
    sensor = get_sensor("sentinel2_msi")
    out_w, out_v = processing.resample_to_sensor(src_w, src_v, sensor)
    assert np.isnan(out_v[0])  # coastal aerosol band, well outside range


def test_resample_spectrum_to_sensor_returns_valid_spectrum():
    grid = default_wavelength_grid()
    values = synthetic_vegetation_spectrum(grid, seed=1)
    spectrum = Spectrum(id=1, sample_id=1, wavelengths_nm=tuple(grid.tolist()), values=tuple(values.tolist()))
    sensor = get_sensor("sentinel2_msi")
    resampled = processing.resample_spectrum_to_sensor(spectrum, sensor)
    assert resampled.n_bands == sensor.n_bands
    assert resampled.sample_id == 1


def test_continuum_removed_hull_vertices_equal_one():
    w = np.array([500.0, 600.0, 700.0, 800.0, 900.0])
    v = np.array([0.30, 0.20, 0.40, 0.25, 0.45])  # endpoints + max are hull vertices
    removed = processing.continuum_removed(w, v)
    assert removed[0] == pytest.approx(1.0, abs=1e-9)  # first point always on hull
    assert removed[-1] == pytest.approx(1.0, abs=1e-9)  # last point always on hull
    assert removed[1] < 1.0  # the 600nm dip is below the continuum


def test_continuum_removed_convex_spectrum_is_all_ones():
    w = np.linspace(500, 900, 5)
    v = np.linspace(0.2, 0.5, 5)  # perfectly linear -> the whole thing IS the continuum
    removed = processing.continuum_removed(w, v)
    assert np.allclose(removed, 1.0, atol=1e-9)


@pytest.mark.parametrize("method", ["max", "l2", "minmax", "area"])
def test_normalize_methods(method):
    w = np.linspace(400, 900, 50)
    v = np.linspace(0.1, 0.5, 50)
    result = processing.normalize(v, wavelengths_nm=w, method=method)
    assert np.all(np.isfinite(result))


def test_normalize_minmax_rejects_constant_spectrum():
    with pytest.raises(ValueError):
        processing.normalize(np.full(10, 0.3), method="minmax")


def test_normalize_unknown_method_raises():
    with pytest.raises(ValueError):
        processing.normalize(np.array([0.1, 0.2]), method="bogus")


def test_savgol_smooth_reduces_noise_variance():
    rng = np.random.default_rng(0)
    grid = default_wavelength_grid()
    clean = synthetic_vegetation_spectrum(grid, seed=None)
    noisy = clean + rng.normal(0, 0.02, size=clean.shape)
    smoothed = processing.savgol_smooth(noisy, window_length=11, polyorder=2)
    noisy_error = np.var(noisy - clean)
    smoothed_error = np.var(smoothed - clean)
    assert smoothed_error < noisy_error


def test_savgol_smooth_rejects_even_window():
    with pytest.raises(ValueError):
        processing.savgol_smooth(np.arange(20, dtype=float), window_length=10)


def test_savgol_smooth_rejects_window_larger_than_data():
    with pytest.raises(ValueError):
        processing.savgol_smooth(np.arange(5, dtype=float), window_length=11)


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        ({}, "unverified"),
        ({"snr": 200.0}, "good"),
        ({"snr": 20.0}, "warn"),
        ({"snr": 5.0}, "bad"),
        ({"view_zenith_deg": 60.0}, "bad"),
        ({"view_zenith_deg": 35.0}, "warn"),
        ({"sun_zenith_deg": 80.0}, "bad"),
    ],
)
def test_evaluate_quality_flag(kwargs, expected):
    assert processing.evaluate_quality_flag(**kwargs) == expected


def _pair(code, wavelengths, values, instrument=""):
    sample = Sample(id=1, library_id=1, sample_code=code, sample_type="soil")
    spectrum = Spectrum(
        id=1, sample_id=1, wavelengths_nm=tuple(wavelengths), values=tuple(values), instrument=instrument
    )
    return sample, spectrum


def test_resample_pairs_to_grid_matches_target_wavelengths():
    pairs = [_pair("a", [400.0, 500.0, 600.0], [0.1, 0.2, 0.3])]
    target = np.array([450.0, 550.0])
    resampled = processing.resample_pairs_to_grid(pairs, target)
    assert len(resampled) == 1
    new_sample, new_spectrum = resampled[0]
    assert new_spectrum.wavelengths_nm == (450.0, 550.0)
    assert new_spectrum.values == pytest.approx((0.15, 0.25))
    assert new_sample.sample_code == "a"


def test_resample_pairs_to_grid_out_of_range_nan_by_default():
    pairs = [_pair("a", [400.0, 500.0], [0.1, 0.2])]
    resampled = processing.resample_pairs_to_grid(pairs, np.array([100.0, 450.0, 900.0]))
    values = resampled[0][1].values
    assert np.isnan(values[0])
    assert not np.isnan(values[1])
    assert np.isnan(values[2])


def test_resample_pairs_to_grid_edge_mode_clamps_instead_of_nan():
    pairs = [_pair("a", [400.0, 500.0], [0.1, 0.2])]
    resampled = processing.resample_pairs_to_grid(pairs, np.array([100.0, 900.0]), out_of_range="edge")
    values = resampled[0][1].values
    assert values == pytest.approx((0.1, 0.2))


def test_resample_pairs_to_grid_tags_instrument():
    pairs = [_pair("a", [400.0, 500.0], [0.1, 0.2], instrument="ASD")]
    resampled = processing.resample_pairs_to_grid(pairs, np.array([400.0, 500.0]))
    assert "ASD" in resampled[0][1].instrument
    assert "resampled to library grid" in resampled[0][1].instrument


def test_resample_pairs_to_grid_rejects_short_target():
    pairs = [_pair("a", [400.0, 500.0], [0.1, 0.2])]
    with pytest.raises(ValueError):
        processing.resample_pairs_to_grid(pairs, np.array([400.0]))


def test_resample_pairs_to_grid_rejects_bad_out_of_range_mode():
    pairs = [_pair("a", [400.0, 500.0], [0.1, 0.2])]
    with pytest.raises(ValueError):
        processing.resample_pairs_to_grid(pairs, np.array([400.0, 500.0]), out_of_range="bogus")
