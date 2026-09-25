import pytest

from spectral_library_manager.core.models import (
    Sample,
    SensorBand,
    SensorProfile,
    Spectrum,
)


def test_spectrum_requires_matching_lengths():
    with pytest.raises(ValueError):
        Spectrum(id=None, sample_id=None, wavelengths_nm=(400.0, 500.0), values=(0.1,))


def test_spectrum_requires_strictly_increasing_wavelengths():
    with pytest.raises(ValueError):
        Spectrum(id=None, sample_id=None, wavelengths_nm=(500.0, 400.0), values=(0.1, 0.2))
    with pytest.raises(ValueError):
        Spectrum(id=None, sample_id=None, wavelengths_nm=(400.0, 400.0), values=(0.1, 0.2))


def test_spectrum_rejects_unknown_value_type():
    with pytest.raises(ValueError):
        Spectrum(
            id=None,
            sample_id=None,
            wavelengths_nm=(400.0, 500.0),
            values=(0.1, 0.2),
            value_type="bogus",
        )


def test_spectrum_as_arrays_roundtrip():
    spectrum = Spectrum(id=None, sample_id=None, wavelengths_nm=(400.0, 500.0, 600.0), values=(0.1, 0.2, 0.3))
    w, v = spectrum.as_arrays()
    assert list(w) == [400.0, 500.0, 600.0]
    assert list(v) == [0.1, 0.2, 0.3]
    assert spectrum.n_bands == 3
    assert spectrum.wavelength_range_nm == (400.0, 600.0)


def test_spectrum_replace_values_carries_metadata():
    spectrum = Spectrum(
        id=5,
        sample_id=7,
        wavelengths_nm=(400.0, 500.0),
        values=(0.1, 0.2),
        instrument="ASD",
        quality_flag="good",
    )
    replaced = spectrum.replace_values((410.0, 510.0), (0.15, 0.25))
    assert replaced.id is None  # a new, unpersisted record
    assert replaced.sample_id == 7
    assert replaced.quality_flag == "good"
    assert replaced.wavelengths_nm == (410.0, 510.0)


def test_sample_rejects_bad_sample_type():
    with pytest.raises(ValueError):
        Sample(id=None, library_id=1, sample_code="S1", sample_type="not-a-type")


def test_sample_rejects_empty_code():
    with pytest.raises(ValueError):
        Sample(id=None, library_id=1, sample_code="  ", sample_type="soil")


def test_sample_is_linked():
    s = Sample(id=1, library_id=1, sample_code="S1", sample_type="soil")
    assert not s.is_linked
    s.layer_id, s.feature_fid = "layer123", 4
    assert s.is_linked


def test_sensor_band_validation():
    with pytest.raises(ValueError):
        SensorBand(index=0, name="b1", center_nm=-1.0, fwhm_nm=10.0)
    with pytest.raises(ValueError):
        SensorBand(index=0, name="b1", center_nm=500.0, fwhm_nm=0.0)


def test_sensor_profile_requires_bands():
    with pytest.raises(ValueError):
        SensorProfile(key="empty", label="Empty", bands=())


def test_sensor_profile_properties():
    bands = (
        SensorBand(index=0, name="blue", center_nm=480.0, fwhm_nm=60.0),
        SensorBand(index=1, name="red", center_nm=660.0, fwhm_nm=30.0),
    )
    profile = SensorProfile(key="test", label="Test sensor", bands=bands)
    assert profile.n_bands == 2
    assert profile.centers_nm == (480.0, 660.0)
    assert profile.band_names == ("blue", "red")
