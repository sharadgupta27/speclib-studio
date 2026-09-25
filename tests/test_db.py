import sqlite3

import pytest

from spectral_library_manager.core.db import SpectralLibraryStore
from spectral_library_manager.core.models import Sample, SensorBand, SensorProfile, Spectrum


@pytest.fixture
def store(tmp_path):
    path = str(tmp_path / "library.gpkg")
    s = SpectralLibraryStore.create(path)
    yield s
    s.close()


@pytest.fixture
def plain_store(tmp_path):
    path = str(tmp_path / "library.sqlite")
    s = SpectralLibraryStore.create(path)
    yield s
    s.close()


def test_create_rejects_existing_path(tmp_path):
    path = tmp_path / "x.gpkg"
    path.write_bytes(b"")
    with pytest.raises(FileExistsError):
        SpectralLibraryStore.create(str(path))


def test_gpkg_header_and_registration(store):
    raw = sqlite3.connect(store.path)
    app_id = raw.execute("PRAGMA application_id").fetchone()[0]
    assert app_id == 0x47504B47
    tables = {r[0] for r in raw.execute("SELECT table_name FROM gpkg_contents").fetchall()}
    assert {"libraries", "samples", "spectra", "sensors", "sensor_bands"} <= tables
    data_types = {r[0] for r in raw.execute("SELECT data_type FROM gpkg_contents").fetchall()}
    assert data_types == {"attributes"}
    raw.close()


def test_plain_sqlite_store_has_no_gpkg_tables(plain_store):
    raw = sqlite3.connect(plain_store.path)
    names = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "gpkg_contents" not in names
    assert "samples" in names
    raw.close()


def test_reopen_existing_store(tmp_path):
    path = str(tmp_path / "lib.gpkg")
    s1 = SpectralLibraryStore.create(path)
    lib = s1.create_library("Campaign 2024")
    s1.close()

    s2 = SpectralLibraryStore(path)
    libs = s2.list_libraries()
    assert len(libs) == 1
    assert libs[0].name == "Campaign 2024"
    assert libs[0].id == lib.id
    s2.close()


def test_library_crud(store):
    lib = store.create_library("Soil campaign", "2024 field soil samples")
    assert lib.id is not None
    fetched = store.get_library(lib.id)
    assert fetched.name == "Soil campaign"
    assert store.list_libraries() == [fetched]
    store.delete_library(lib.id)
    assert store.list_libraries() == []


def test_library_name_must_be_unique(store):
    store.create_library("A")
    with pytest.raises(sqlite3.IntegrityError):
        store.create_library("A")


def test_sample_crud_and_cascade_delete(store):
    lib = store.create_library("L1")
    sample = store.add_sample(Sample(id=None, library_id=lib.id, sample_code="S001", sample_type="soil"))
    assert sample.id is not None

    spectrum = store.add_spectrum(
        Spectrum(id=None, sample_id=sample.id, wavelengths_nm=(400.0, 500.0, 600.0), values=(0.1, 0.2, 0.3))
    )
    assert store.list_spectra(sample_id=sample.id) == [spectrum]

    store.delete_sample(sample.id)
    with pytest.raises(KeyError):
        store.get_sample(sample.id)
    assert store.list_spectra(sample_id=sample.id) == []  # cascaded


def test_sample_code_unique_within_library(store):
    lib = store.create_library("L1")
    store.add_sample(Sample(id=None, library_id=lib.id, sample_code="S001", sample_type="soil"))
    with pytest.raises(sqlite3.IntegrityError):
        store.add_sample(Sample(id=None, library_id=lib.id, sample_code="S001", sample_type="vegetation"))


def test_sample_code_can_repeat_across_libraries(store):
    lib1 = store.create_library("L1")
    lib2 = store.create_library("L2")
    store.add_sample(Sample(id=None, library_id=lib1.id, sample_code="S001", sample_type="soil"))
    store.add_sample(Sample(id=None, library_id=lib2.id, sample_code="S001", sample_type="soil"))
    assert len(store.list_samples()) == 2


def test_list_samples_filters(store):
    lib = store.create_library("L1")
    store.add_sample(Sample(id=None, library_id=lib.id, sample_code="soil-1", sample_type="soil"))
    store.add_sample(Sample(id=None, library_id=lib.id, sample_code="veg-1", sample_type="vegetation"))
    assert len(store.list_samples(sample_type="soil")) == 1
    assert len(store.list_samples(search="veg")) == 1
    assert len(store.list_samples(library_id=lib.id)) == 2


def test_spectrum_wavelengths_roundtrip_exactly(store):
    lib = store.create_library("L1")
    sample = store.add_sample(Sample(id=None, library_id=lib.id, sample_code="S1", sample_type="soil"))
    wavelengths = tuple(400.0 + 0.5 * i for i in range(500))
    values = tuple((i % 7) * 0.01 for i in range(500))
    spectrum = store.add_spectrum(
        Spectrum(id=None, sample_id=sample.id, wavelengths_nm=wavelengths, values=values)
    )
    fetched = store.get_spectrum(spectrum.id)
    assert fetched.wavelengths_nm == wavelengths
    assert fetched.values == values


def test_link_and_unlink_sample_to_feature(store):
    lib = store.create_library("L1")
    sample = store.add_sample(Sample(id=None, library_id=lib.id, sample_code="S1", sample_type="soil"))
    linked = store.link_sample_to_feature(sample.id, "layer-abc", 42)
    assert linked.is_linked
    assert store.samples_for_feature("layer-abc", 42) == [linked]

    unlinked = store.unlink_sample(sample.id)
    assert not unlinked.is_linked
    assert store.samples_for_feature("layer-abc", 42) == []


def test_library_pairs_joins_samples_and_spectra(store):
    lib = store.create_library("L1")
    sample = store.add_sample(Sample(id=None, library_id=lib.id, sample_code="S1", sample_type="soil"))
    store.add_spectrum(Spectrum(id=None, sample_id=sample.id, wavelengths_nm=(400.0, 500.0), values=(0.1, 0.2)))
    pairs = store.library_pairs(lib.id)
    assert len(pairs) == 1
    assert pairs[0][0].sample_code == "S1"


def test_custom_sensor_persistence(store):
    bands = (
        SensorBand(index=0, name="b1", center_nm=500.0, fwhm_nm=20.0),
        SensorBand(index=1, name="b2", center_nm=700.0, fwhm_nm=25.0),
    )
    sensor = SensorProfile(key="custom1", label="Custom drone camera", bands=bands)
    store.add_sensor(sensor)
    fetched = store.get_sensor_by_key("custom1")
    assert fetched is not None
    assert fetched.n_bands == 2
    assert fetched.centers_nm == (500.0, 700.0)
    assert len(store.list_sensors()) == 1


def test_delete_sensor_by_key(store):
    bands = (SensorBand(index=0, name="b1", center_nm=500.0, fwhm_nm=20.0),)
    store.add_sensor(SensorProfile(key="temp", label="Temp", bands=bands))
    assert store.get_sensor_by_key("temp") is not None
    store.delete_sensor_by_key("temp")
    assert store.get_sensor_by_key("temp") is None


def test_metadata_json_roundtrip(store):
    lib = store.create_library("L1")
    sample = store.add_sample(
        Sample(
            id=None,
            library_id=lib.id,
            sample_code="S1",
            sample_type="soil",
            metadata={"depth_cm": 10, "texture": "loam"},
        )
    )
    fetched = store.get_sample(sample.id)
    assert fetched.metadata == {"depth_cm": 10, "texture": "loam"}
