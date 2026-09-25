import pytest

from spectral_library_manager.core.sensors import (
    BUILTIN_SENSORS,
    get_sensor,
    parse_sensor_bands_csv,
    sensor_bands_to_csv,
    sensor_from_rows,
)


@pytest.mark.parametrize("key", list(BUILTIN_SENSORS))
def test_builtin_sensors_have_unique_positive_centers(key):
    # Band order need not be globally sorted by wavelength: official band
    # numbering (e.g. Landsat's cirrus band 9 after SWIR bands 6/7) and
    # overlapping multi-detector-array imaging spectrometers (EnMAP/PRISMA's
    # VNIR and SWIR modules genuinely overlap ~900-1000nm) are both
    # legitimate. resample_to_sensor() sorts by center internally anyway.
    sensor = get_sensor(key)
    centers = sensor.centers_nm
    assert len(set(centers)) == len(centers)
    assert all(c > 0 for c in centers)
    assert sensor.n_bands > 0


def test_sentinel2_bands_are_wavelength_ordered():
    # Sentinel-2 has a single detector array, so its official band order
    # (B01..B12) does happen to be wavelength-ascending.
    centers = get_sensor("sentinel2_msi").centers_nm
    assert list(centers) == sorted(centers)


def test_sentinel2_has_13_bands():
    assert get_sensor("sentinel2_msi").n_bands == 13


def test_landsat_has_8_bands():
    assert get_sensor("landsat89_oli").n_bands == 8


def test_get_sensor_unknown_key_raises():
    with pytest.raises(KeyError):
        get_sensor("does-not-exist")


def test_sensor_from_rows_and_csv_roundtrip():
    rows = [("blue", 480.0, 60.0), ("red", 660.0, 30.0)]
    sensor = sensor_from_rows("mysensor", "My Sensor", rows)
    csv_text = sensor_bands_to_csv(sensor)
    parsed = parse_sensor_bands_csv(csv_text)
    assert parsed == rows


def test_parse_sensor_bands_csv_without_header():
    text = "blue,480,60\nred,660,30\n"
    parsed = parse_sensor_bands_csv(text)
    assert parsed == [("blue", 480.0, 60.0), ("red", 660.0, 30.0)]


def test_parse_sensor_bands_csv_rejects_too_few_columns():
    with pytest.raises(ValueError):
        parse_sensor_bands_csv("name,center\nblue,480\n")


def test_parse_sensor_bands_csv_rejects_empty():
    with pytest.raises(ValueError):
        parse_sensor_bands_csv("")
