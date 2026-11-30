"""Broadband spectral indices and the rule-based sample-type suggestion
(core.indices), on hyperspectral and multispectral versions of the same
targets. The thresholds were checked against real data: 40 OSSL lab soils
(KSSL and ICRAF-ISRIC), EnMAP Potsdam labelled pixels and Sentinel-2 L2A
Central Valley fields."""

import numpy as np
import pytest

from spectral_library_manager.core import examples, indices, processing, sensors


def _pairs():
    return examples.build_example_pairs()


@pytest.mark.parametrize("sensor_key", [None, "sentinel2_msi_l2a", "landsat89_oli_sr", "planetscope_4", "modis_land_7"])
def test_suggestion_matches_the_example_types_on_every_sensor(sensor_key):
    for sample, spectrum in _pairs():
        w, v = spectrum.as_arrays()
        if sensor_key:
            w, v = processing.resample_to_sensor(w, v, sensors.get_sensor(sensor_key))
        assert indices.suggest_sample_type(w, v)[0] == sample.sample_type, (sensor_key, sample.sample_code)


def test_ndvi_is_consistent_between_hyperspectral_and_sentinel2():
    veg = next(sp for s, sp in _pairs() if s.sample_type == "vegetation")
    w, v = veg.as_arrays()
    hyper = {i.key: i.value for i in indices.compute_indices(w, v)}
    cw, cv = processing.resample_to_sensor(w, v, sensors.get_sensor("sentinel2_msi_l2a"))
    multi = {i.key: i.value for i in indices.compute_indices(cw, cv)}
    assert hyper["NDVI"] == pytest.approx(multi["NDVI"], abs=0.08)
    assert "NBR" in multi  # S2 B12 lies inside the SWIR-2 window


def test_narrow_band_indices_only_on_dense_data():
    veg = next(sp for s, sp in _pairs() if s.sample_type == "vegetation")
    w, v = veg.as_arrays()
    keys = {i.key for i in indices.compute_indices(w, v)}
    assert {"CAI", "REP"} <= keys
    cw, cv = processing.resample_to_sensor(w, v, sensors.get_sensor("landsat89_oli_sr"))
    assert "CAI" not in {i.key for i in indices.compute_indices(cw, cv)}


def test_rep_lies_on_the_red_edge():
    veg = next(sp for s, sp in _pairs() if s.sample_type == "vegetation")
    rep = next(i.value for i in indices.compute_indices(*veg.as_arrays()) if i.key == "REP")
    assert 700 < rep < 740


def test_water_is_recognised_by_dark_nir_and_swir_and_its_ndvi_is_not_reported():
    w = np.arange(400.0, 2401.0, 10.0)
    v = np.where(w < 600, 0.06, np.where(w < 700, 0.03, 0.004))
    kind, _reason = indices.suggest_sample_type(w, v)
    assert kind == "water"
    ndvi = next(i.value for i in indices.compute_indices(w, v) if i.key == "NDVI")
    assert ndvi < -0.5  # clear water: a meaningful, strongly negative NDVI
    # near-black (deep water/shadow, as in real EnMAP lake pixels): ratio is noise, not reported
    black = np.where(w < 700, 0.006, 0.003)
    assert "NDVI" not in {i.key for i in indices.compute_indices(w, black)}
    assert indices.suggest_sample_type(w, black)[0] == "water"


def test_dark_organic_soil_is_not_water():
    w = np.arange(400.0, 2401.0, 10.0)
    v = 0.03 + 0.06 * (w - 400) / 2000  # dark but rising into a bright SWIR
    assert indices.suggest_sample_type(w, v)[0] == "soil"


def test_bright_soil_with_ndvi_above_point_three_stays_soil():
    # a real KSSL soil: NDVI 0.31 but BSI 0.30 and NDMI -0.27
    w = np.array([480.0, 560.0, 660.0, 830.0, 1650.0, 2200.0])
    v = np.array([0.08, 0.10, 0.12, 0.23, 0.40, 0.42])
    assert indices.suggest_sample_type(w, v)[0] == "soil"


def test_rgb_photo_uses_excess_green():
    w = np.array([460.0, 540.0, 600.0])
    assert indices.suggest_sample_type(w, np.array([0.10, 0.35, 0.12]))[0] == "vegetation"
    assert indices.suggest_sample_type(w, np.array([0.30, 0.32, 0.36]))[0] == "soil"
    assert {"ExG", "VARI"} <= {i.key for i in indices.compute_indices(w, np.array([0.10, 0.35, 0.12]))}


def test_no_red_nir_no_suggestion():
    w = np.array([1500.0, 1600.0, 1700.0])
    assert indices.suggest_sample_type(w, np.array([0.2, 0.2, 0.2]))[0] == "other"
