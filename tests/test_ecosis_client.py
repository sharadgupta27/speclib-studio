import pytest

from spectral_library_manager.core import ecosis_client
from spectral_library_manager.core.importers import ImportDefaults

SAMPLE_ITEM = {
    "_id": "56e0696597caff69d46a0ce1",
    "project": "NASA HyspIRI Airborne Campaign",
    "affiliation": "VIPER - University of California Santa Barbara",
    "Location Name": "Santa Barbara",
    "Longitude": "-119.84545",
    "Latitude": "34.4180166667",
    "Latin Genus": "Baccharis",
    "Latin species": "pilularis",
    "measurement type": "Bare_Fiber",
    "wavelengths": "Nanometers",
    "Spectra units": "Percent",
    "datapoints": {"400": "10.5", "500": "20.0", "600": "NA", "bogus": "5.0"},
}


def test_item_to_pair_parses_taxon_and_location():
    pair = ecosis_client.item_to_pair(SAMPLE_ITEM)
    assert pair is not None
    sample, spectrum = pair
    assert sample.sample_code.startswith("Baccharis pilularis")
    assert sample.longitude == pytest.approx(-119.84545)
    assert sample.latitude == pytest.approx(34.4180166667)
    assert "NASA HyspIRI" in sample.notes


def test_item_to_pair_drops_unparseable_datapoints():
    pair = ecosis_client.item_to_pair(SAMPLE_ITEM)
    _sample, spectrum = pair
    assert spectrum.n_bands == 2  # "600":"NA" and "bogus":"5.0" both dropped
    assert spectrum.wavelengths_nm == (400.0, 500.0)


def test_item_to_pair_scales_percent_units_to_fraction():
    _sample, spectrum = ecosis_client.item_to_pair(SAMPLE_ITEM)
    assert spectrum.values == pytest.approx((0.105, 0.20))


def test_item_to_pair_converts_micrometer_wavelengths():
    item = dict(SAMPLE_ITEM, wavelengths="Micrometers", datapoints={"0.4": "10", "0.5": "20"})
    _sample, spectrum = ecosis_client.item_to_pair(item)
    assert spectrum.wavelengths_nm == pytest.approx((400.0, 500.0))


def test_item_to_pair_returns_none_for_no_datapoints():
    item = {"_id": "x", "datapoints": {}}
    assert ecosis_client.item_to_pair(item) is None


def test_item_to_pair_returns_none_for_single_point():
    item = {"_id": "x", "datapoints": {"400": "0.1"}}
    assert ecosis_client.item_to_pair(item) is None


def test_item_to_pair_falls_back_to_project_when_no_taxon():
    item = dict(SAMPLE_ITEM)
    del item["Latin Genus"]
    del item["Latin species"]
    sample, _spectrum = ecosis_client.item_to_pair(item)
    assert sample.sample_code.startswith("NASA HyspIRI Airborne Campaign")


def test_results_to_import_result_collects_warnings_for_bad_items():
    items = [SAMPLE_ITEM, {"_id": "empty", "datapoints": {}}]
    result = ecosis_client.results_to_import_result(items, ImportDefaults(sample_type="vegetation"))
    assert result.n_imported == 1
    assert len(result.warnings) == 1
    assert result.samples[0].sample_type == "vegetation"


def test_search_spectra_rejects_oversized_page():
    with pytest.raises(ValueError):
        ecosis_client.search_spectra("soil", start=0, stop=1000)


def test_search_spectra_rejects_backwards_range():
    with pytest.raises(ValueError):
        ecosis_client.search_spectra("soil", start=50, stop=10)


@pytest.mark.live
def test_search_spectra_hits_real_api():
    result = ecosis_client.search_spectra("quercus", stop=5)
    assert result.total > 0
    assert len(result.items) <= 5


@pytest.mark.live
def test_search_and_convert_real_result():
    result = ecosis_client.search_spectra("soil", stop=3)
    import_result = ecosis_client.results_to_import_result(result.items)
    assert import_result.n_imported >= 1
