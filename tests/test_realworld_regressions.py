"""Regression tests for problems found by running the plugin against real
data (OSSL KSSL/LUCAS/ICRAF soil spectra, EcoSIS vegetation spectra, a
Sentinel-2 L2A scene): each test pins one real-world file quirk or
numerical issue to a small, fast fixture."""

import os

import numpy as np
import pytest

from spectral_library_manager.core import cleaning, ecosis_client, exporters, importers, processing, sensors, similarity
from spectral_library_manager.core.db import SpectralLibraryStore
from spectral_library_manager.core.examples import build_example_pairs
from spectral_library_manager.core.importers import ImportDefaults
from spectral_library_manager.core.models import Sample, Spectrum


# --------------------------------------------------------------------- cleaning
def test_sort_and_deduplicate_sorts_descending_and_averages_duplicates():
    w, v, notes = cleaning.sort_and_deduplicate([700, 600, 600, 500], [0.3, 0.2, 0.4, 0.1])
    assert w.tolist() == [500, 600, 700]
    assert v.tolist() == pytest.approx([0.1, 0.3, 0.3])
    assert any("sorted" in n for n in notes) and any("averaged" in n for n in notes)


@pytest.mark.parametrize("values,expected", [([10.0, 45.0, 60.0], True), ([0.1, 0.45, 0.6], False), ([1200.0, 3000.0], False)])
def test_looks_like_percent(values, expected):
    assert cleaning.looks_like_percent(values) is expected


def test_radiance_is_never_rescaled():
    v, note = cleaning.to_fraction_if_percent([10.0, 50.0], "radiance")
    assert v.tolist() == [10.0, 50.0] and note is None


# --------------------------------------------------------------------- importers
def test_descending_two_column_csv_is_sorted_and_named_after_header():
    text = "Wavelength,KSSL_1234.asd\n600,0.30\n500,0.20\n400,0.10\n"
    result = importers.import_generic_csv(text, "export.csv")
    assert result.samples[0].sample_code == "KSSL_1234"
    assert result.spectra[0].wavelengths_nm == (400.0, 500.0, 600.0)
    assert result.spectra[0].values == pytest.approx((0.1, 0.2, 0.3))
    assert any("sorted" in w for w in result.warnings)


def test_micrometre_wavelengths_detected_automatically():
    result = importers.import_generic_csv("wl,refl\n0.40,0.1\n0.50,0.2\n", "s.csv")
    assert result.spectra[0].wavelengths_nm == pytest.approx((400.0, 500.0))


def test_percent_reflectance_converted_with_warning():
    result = importers.import_generic_csv("wl,reflectance\n400,10\n500,20\n600,30\n", "s.csv")
    assert result.spectra[0].values == pytest.approx((0.1, 0.2, 0.3))
    assert any("percent" in w for w in result.warnings)


def test_unmeasured_nan_edges_are_trimmed_interior_gaps_kept():
    text = "wl,a,b\n350,NA,0.1\n400,0.2,0.2\n450,NA,0.3\n500,0.4,0.4\n550,NA,0.5\n"
    result = importers.import_generic_csv(text, "m.csv")
    a = next(sp for s, sp in zip(result.samples, result.spectra) if s.sample_code == "a")
    assert a.wavelengths_nm == (400.0, 450.0, 500.0)
    assert np.isnan(a.values[1])


def test_matrix_column_without_data_is_skipped_not_fatal():
    result = importers.import_generic_csv("wl,good,empty\n400,0.1,\n500,0.2,\n", "m.csv")
    assert [s.sample_code for s in result.samples] == ["good"]
    assert any("empty" in w for w in result.warnings)


def test_envi_unknown_wavelength_units_inferred(tmp_path):
    matrix = np.array([[0.1, 0.2, 0.3]], dtype="<f4")
    (tmp_path / "lib.sli").write_bytes(matrix.tobytes())
    (tmp_path / "lib.hdr").write_text(
        "ENVI\nsamples = 1\nlines = 1\nbands = 3\ndata type = 4\ninterleave = bsq\nbyte order = 0\n"
        "wavelength units = Unknown\nwavelength = {0.4, 0.5, 0.6}\nspectra names = {s1}\n"
    )
    result = importers.import_file(str(tmp_path / "lib.hdr"))
    assert result.spectra[0].wavelengths_nm == pytest.approx((400.0, 500.0, 600.0))


def test_envi_data_ignore_value_becomes_nan(tmp_path):
    matrix = np.array([[0.1, -9999.0, 0.3, 0.4]], dtype="<f4")
    (tmp_path / "lib.sli").write_bytes(matrix.tobytes())
    (tmp_path / "lib.hdr").write_text(
        "ENVI\nsamples = 1\nlines = 1\nbands = 4\ndata type = 4\ninterleave = bsq\nbyte order = 0\n"
        "data ignore value = -9999\nwavelength units = Nanometers\nwavelength = {400, 500, 600, 700}\n"
    )
    spectrum = importers.import_file(str(tmp_path / "lib.hdr")).spectra[0]
    assert np.isnan(spectrum.values[1]) and spectrum.values[0] == pytest.approx(0.1)


# --------------------------------------------------------------------- ecosis
def test_ecosis_percent_label_with_fraction_data_is_not_divided_again():
    item = {
        "_id": "abc", "Latin genus": "Quercus", "Latin Species": "agrifolia",
        "Measurement Units": "Percent", "wavelengths": "Nanometers",
        "datapoints": {"400": "0.05", "800": "0.45", "1600": "0.30"},
    }
    sample, spectrum = ecosis_client.item_to_pair(item)
    assert max(spectrum.values) == pytest.approx(0.45)  # real EcoSIS records do this
    assert sample.sample_code.startswith("Quercus agrifolia")  # lower-case "genus" key still found


# --------------------------------------------------------------------- external archives
def test_sample_type_mapping_uses_whole_words_and_primary_type():
    from spectral_library_manager.core.external_libraries import _map_sample_type

    assert _map_sample_type("Rock", "Igneous", "pumice") == "rock"  # 'pumice' contains 'ice'
    assert _map_sample_type("Mineral", "Silicate", "Tectosilicate") == "mineral"
    assert _map_sample_type("NonPhotosyntheticVegetation", "bark", "") == "vegetation"
    assert _map_sample_type("Soil", "Mollisol", "rock fragments") == "soil"
    assert _map_sample_type("ChapterS_SoilsAndMixtures") == "soil"


def test_wavelength_unit_strings():
    from spectral_library_manager.core.external_libraries import _wavelength_scale_from_unit

    assert _wavelength_scale_from_unit("Wavelength (nanometers)") == 1.0  # previously read as um
    assert _wavelength_scale_from_unit("Micrometers") == 1000.0
    assert _wavelength_scale_from_unit(None, [350.0, 2500.0]) == 1.0
    assert _wavelength_scale_from_unit(None, [0.35, 2.5]) == 1000.0


def test_ecostress_descending_percent_file_imports(tmp_path):
    pytest.importorskip("spectral")
    from spectral_library_manager.core.external_libraries import import_jhu_aster_ecostress_directory

    rows = "\n".join(f"{w:.3f}\t{r:.2f}" for w, r in [(2.5, 40.0), (1.5, 35.0), (0.8, 30.0), (0.4, 10.0)])
    (tmp_path / "soil.alfisol.x.spectrum.txt").write_text(
        "Name: Test soil\nType: Soil\nClass: Alfisol\nSubclass: Paleustalf\nParticle Size: fine\n"
        "Sample No.: 1\nOwner: x\nWavelength Range: VSWIR\nOrigin: x\nCollection Date: x\nDescription: x\n"
        "Measurement: x\nFirst Column: X\nSecond Column: Y\nX Units: Wavelength (micrometers)\n"
        "Y Units: Reflectance (percent)\nFirst X Value: 2.5\nLast X Value: 0.4\nNumber of X Values: 4\n"
        "Additional Information: none\n\n" + rows + "\n"
    )
    result = import_jhu_aster_ecostress_directory(str(tmp_path))
    assert result.n_imported == 1, result.warnings
    spectrum = result.spectra[0]
    assert spectrum.wavelengths_nm == pytest.approx((400.0, 800.0, 1500.0, 2500.0))
    assert spectrum.values == pytest.approx((0.10, 0.30, 0.35, 0.40))


# --------------------------------------------------------------------- sensors & resampling
def test_sensor_band_counts_match_real_products():
    counts = {k: s.n_bands for k, s in sensors.BUILTIN_SENSORS.items()}
    assert counts["sentinel2_msi_l2a"] == 12  # L2A drops B10
    assert counts["sentinel2_msi"] == 13
    assert counts["landsat89_oli_sr"] == 7
    assert counts["emit"] == 285 and counts["enmap"] == 224 and counts["prisma"] == 239
    assert "B10_cirrus" not in sensors.BUILTIN_SENSORS["sentinel2_msi_l2a"].band_names


def test_band_count_identifies_the_sensor_uniquely_for_common_stacks():
    for n, key in [(12, "sentinel2_msi_l2a"), (13, "sentinel2_msi"), (10, "sentinel2_10band"), (3, "rgb_camera")]:
        assert [s.key for s in sensors.sensors_with_band_count(n)] == [key]
    # Genuinely ambiguous counts list every candidate, so the user is asked.
    assert {s.key for s in sensors.sensors_with_band_count(8)} == {"landsat89_oli", "planetscope_8"}
    assert {"landsat89_oli_sr", "modis_land_7"} <= {s.key for s in sensors.sensors_with_band_count(7)}


def test_srf_resampling_is_independent_of_source_sampling_density():
    # same linear spectrum sampled densely on one side and sparsely on the other
    w = np.concatenate([np.arange(600, 650, 1.0), np.arange(650, 701, 10.0)])
    band = sensors.sensor_from_rows("t", "t", [("b", 650.0, 40.0)])
    _, out = processing.resample_to_sensor(w, (w - 600) / 100.0, band)
    assert out[0] == pytest.approx(0.5, abs=1e-3)


def test_srf_resampling_ignores_masked_water_bands_unless_mostly_masked():
    w = np.arange(1300, 1601, 1.0)
    v = np.full_like(w, 0.4)
    v[(w > 1340) & (w < 1460)] = np.nan  # masked atmospheric-water region
    s = sensors.sensor_from_rows("t", "t", [("edge", 1500.0, 40.0), ("inside", 1400.0, 20.0)])
    centers, out = processing.resample_to_sensor(w, v, s)
    by_center = dict(zip(centers.tolist(), out.tolist()))
    assert by_center[1500.0] == pytest.approx(0.4)
    assert np.isnan(by_center[1400.0])


# --------------------------------------------------------------------- similarity
def test_align_uses_the_coarser_spectrums_own_bands():
    fine_w = np.arange(400, 1001, 1.0)
    coarse_w = np.array([490.0, 560.0, 665.0, 842.0])
    grid, a, b = similarity.align_to_common_grid(coarse_w, coarse_w / 1000, fine_w, fine_w / 1000)
    assert grid.tolist() == coarse_w.tolist()
    assert a == pytest.approx(b)


def test_rank_with_sensor_matches_the_simulated_sensor_spectrum_exactly():
    s2 = sensors.BUILTIN_SENSORS["sentinel2_msi_l2a"]
    pairs = build_example_pairs()
    for i, (sample, spectrum) in enumerate(pairs):
        sample.id = spectrum.id = i + 1
    target_sample, target_spectrum = pairs[5]
    w, v = target_spectrum.as_arrays()
    qw, qv = processing.resample_to_sensor(w, v, s2)
    ranked = similarity.rank_library(qw, qv, pairs, metric="rmse", sensor=s2)
    assert ranked[0].sample.sample_code == target_sample.sample_code
    assert ranked[0].score.score == pytest.approx(0.0, abs=1e-9)


# --------------------------------------------------------------------- export
def test_ml_export_with_sensor_convolves_instead_of_interpolating():
    pairs = build_example_pairs()
    for i, (sample, spectrum) in enumerate(pairs):
        sample.id = spectrum.id = i + 1
    s2 = sensors.BUILTIN_SENSORS["sentinel2_msi_l2a"]
    df = exporters.build_ml_table(pairs, sensor=s2)
    bands = [c for c in df.columns if c.startswith("b_")]
    assert len(bands) == 12
    w, v = pairs[0][1].as_arrays()
    _, expected = processing.resample_to_sensor(w, v, s2)
    assert df.iloc[0][bands].to_numpy(float) == pytest.approx(expected, nan_ok=True)


# --------------------------------------------------------------------- store
def test_add_pairs_keeps_repeat_measurements_and_skips_exact_duplicates(tmp_path):
    store = SpectralLibraryStore(str(tmp_path / "s.gpkg"))
    lib = store.create_library("L")

    def pair(values):
        return (
            Sample(id=None, library_id=None, sample_code="plot_1", sample_type="soil"),
            Spectrum(id=None, sample_id=None, wavelengths_nm=(400.0, 500.0), values=values),
        )

    first = store.add_pairs([pair((0.1, 0.2))], lib.id)
    assert (first.new_samples, first.new_spectra) == (1, 1)
    again = store.add_pairs([pair((0.1, 0.2)), pair((0.11, 0.21))], lib.id)
    assert again.duplicates_skipped == ["plot_1"]
    assert again.repeat_measurements == 1 and again.new_samples == 0
    assert store.count_spectra() == 2
    assert len(store.list_samples(library_id=lib.id)) == 1
    store.close()


def test_delete_spectra_drops_samples_left_empty(tmp_path):
    store = SpectralLibraryStore(str(tmp_path / "s.gpkg"))
    lib = store.create_library("L")
    store.add_pairs(build_example_pairs()[:2], lib.id)
    pairs = store.library_pairs(lib.id)
    store.delete_spectra([pairs[0][1].id])
    remaining = store.list_samples(library_id=lib.id)
    assert [s.sample_code for s in remaining] == [pairs[1][0].sample_code]
    assert os.path.exists(store.path)
    store.close()


# --------------------------------------------------------------------- NaN-aware processing
def test_smoothing_keeps_isolated_missing_bands_isolated():
    # real OSSL spectra have single missing bands; smoothing used to spread
    # 6 NaN bands into 66
    w = np.arange(400, 1400, 4.0)
    v = 0.3 + 0.1 * np.sin(w / 80.0)
    v[[50, 120, 200]] = np.nan
    out = processing.savgol_smooth(v, 11, 2)
    assert np.isnan(out).sum() == 3
    assert np.nanmax(np.abs(out - v)) < 5e-3


def test_area_normalization_ignores_masked_bands():
    w = np.arange(400, 801, 10.0)
    v = np.full_like(w, 0.5)
    v[10] = np.nan
    out = processing.normalize(v, w, method="area")
    assert np.nansum(np.isfinite(out)) == w.size - 1
    assert processing._trapezoid(np.nan_to_num(out[np.isfinite(out)]), w[np.isfinite(out)]) == pytest.approx(1.0)


def test_envi_standard_layout_one_spectrum_per_row(tmp_path):
    # ENVI itself and the `spectral` package write samples = n_wavelengths,
    # lines = n_spectra, bands = 1 — previously rejected outright.
    matrix = np.array([[0.1, 0.2, 0.3, 0.4], [0.5, 0.4, 0.3, 0.2]], dtype="<f4")
    (tmp_path / "lib.sli").write_bytes(matrix.tobytes())
    (tmp_path / "lib.hdr").write_text(
        "ENVI\nsamples = 4\nlines = 2\nbands = 1\nheader offset = 0\nfile type = ENVI Spectral Library\n"
        "data type = 4\ninterleave = bsq\nbyte order = 0\nwavelength units = Micrometers\n"
        "data ignore value = NaN\nwavelength = {0.4, 0.5, 0.6, 0.7}\nspectra names = {a, b}\n"
    )
    result = importers.import_file(str(tmp_path / "lib.hdr"))
    assert [s.sample_code for s in result.samples] == ["a", "b"]
    assert result.spectra[1].values == pytest.approx((0.5, 0.4, 0.3, 0.2))
    assert result.spectra[0].wavelengths_nm == pytest.approx((400.0, 500.0, 600.0, 700.0))


def test_envi_library_written_by_spectral_package_round_trips(tmp_path):
    envi = pytest.importorskip("spectral.io.envi")
    data = np.array([[0.1, 0.2, 0.3], [0.3, 0.2, 0.1]], dtype="float32")
    lib = envi.SpectralLibrary(data, {"wavelength units": "Nanometers", "spectra names": ["s1", "s2"],
                                      "wavelength": [450.0, 550.0, 650.0]}, None)
    lib.save(str(tmp_path / "spy"), "test")
    result = importers.import_file(str(tmp_path / "spy.hdr"))
    assert result.spectra[1].values == pytest.approx((0.3, 0.2, 0.1))


def test_envi_image_cube_is_rejected_with_guidance(tmp_path):
    (tmp_path / "img.sli").write_bytes(np.zeros(2 * 2 * 3, dtype="<f4").tobytes())
    (tmp_path / "img.hdr").write_text(
        "ENVI\nsamples = 2\nlines = 2\nbands = 3\ndata type = 4\ninterleave = bsq\nwavelength = {1, 2, 3}\n"
    )
    with pytest.raises(ValueError, match="raster layer"):
        importers.import_file(str(tmp_path / "img.hdr"))
