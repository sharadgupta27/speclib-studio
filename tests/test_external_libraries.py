"""Tests for the JHU/ASTER/ECOSTRESS and USGS SP07 local-archive importers.

These build small, hand-verified fixture files in the exact ASCII formats
documented (and parsed) by the optional `spectral` package, so the tests
exercise this plugin's *own* directory-walking/category-filtering/
unit-conversion code against a real parser — without needing a multi-GB
official archive download. Skipped entirely if `spectral` isn't installed
(it's an optional dependency, only needed for these two importers).
"""

import os

import pytest

spectral = pytest.importorskip("spectral")

from spectral_library_manager.core import external_libraries
from spectral_library_manager.core.importers import ImportDefaults


# ---------------------------------------------------------------------------
# JHU / ASTER / ECOSTRESS fixtures
# ---------------------------------------------------------------------------
def _write_ecostress_fixture(tmp_path, *, name="Quartz GDS42", type_="Mineral", class_="Silicate",
                             subclass="Tectosilicate", filename=None) -> str:
    text = (
        f"Name: {name}\n"
        f"Type: {type_}\n"
        f"Class: {class_}\n"
        f"Subclass: {subclass}\n"
        "Particle Size: Solid\n"
        "Sample No.: GDS42\n"
        "Owner: JPL\n"
        "Origin: USA\n"
        "Description: A reference sample.\n"
        "Measurement: Directional Hemispherical Reflectance\n"
        "First Column: Wavelength\n"
        "Second Column: Reflectance\n"
        "X Units: Micrometers\n"
        "Y Units: Reflectance (0-1)\n"
        "\n"
        "0.400 0.850\n"
        "0.450 0.860\n"
        "0.500 0.870\n"
        "0.600 0.880\n"
        "0.800 0.900\n"
    )
    filename = filename or f"{type_.lower()}.{class_.lower()}.{subclass.lower()}.gds42.jpl.beckman.spectrum.txt"
    path = os.path.join(str(tmp_path), filename)
    with open(path, "w") as fh:
        fh.write(text)
    return path


def test_import_ecostress_directory_basic(tmp_path):
    _write_ecostress_fixture(tmp_path)
    result = external_libraries.import_jhu_aster_ecostress_directory(str(tmp_path), ImportDefaults(library_id=1))
    assert result.n_imported == 1
    assert result.warnings == []
    sample, spectrum = result.samples[0], result.spectra[0]
    assert sample.sample_type == "mineral"
    assert sample.library_id == 1
    assert spectrum.wavelengths_nm[0] == pytest.approx(400.0, abs=0.01)  # microns -> nm
    assert spectrum.values[0] == pytest.approx(0.85, abs=1e-4)
    assert spectrum.instrument == "beckman"


def test_import_ecostress_directory_maps_vegetation_type(tmp_path):
    _write_ecostress_fixture(
        tmp_path, name="Live Oak Leaf", type_="Vegetation", class_="NonConiferous", subclass="Leaf"
    )
    result = external_libraries.import_jhu_aster_ecostress_directory(str(tmp_path))
    assert result.samples[0].sample_type == "vegetation"


def test_import_ecostress_directory_category_filter(tmp_path):
    _write_ecostress_fixture(tmp_path, name="Quartz", type_="Mineral", filename="mineral.quartz.gds1.jpl.a.spectrum.txt")
    _write_ecostress_fixture(
        tmp_path, name="Basalt", type_="Rock", filename="rock.basalt.gds2.jpl.b.spectrum.txt"
    )
    result = external_libraries.import_jhu_aster_ecostress_directory(str(tmp_path), categories={"mineral"})
    assert result.n_imported == 1
    assert result.samples[0].sample_type == "mineral"


def test_import_ecostress_directory_no_files_warns_nothing_imported(tmp_path):
    result = external_libraries.import_jhu_aster_ecostress_directory(str(tmp_path))
    assert result.n_imported == 0


def test_import_ecostress_directory_metadata_preserved(tmp_path):
    _write_ecostress_fixture(tmp_path)
    result = external_libraries.import_jhu_aster_ecostress_directory(str(tmp_path))
    sample = result.samples[0]
    assert sample.metadata["source"] == "JHU/ASTER/ECOSTRESS"
    assert sample.metadata["type"] == "Mineral"


# ---------------------------------------------------------------------------
# USGS splib07 fixtures
# ---------------------------------------------------------------------------
def _write_usgs_fixture(
    tmp_path,
    *,
    chapter="ChapterS_SoilsAndMixtures",
    description="Soil Montmorillonite+Quartz JB111 ASDFRa AREF",
    values=(0.10, 0.15, 0.20, 0.25, 0.30),
    wavelengths_microns=(0.40, 0.50, 0.60, 0.80, 1.00),
    sublib="ASCIIdata_splib07b",
    sample_filename="splib07b_Soil_Montmorillonite+Quartz_JB111_ASDFRa_AREF.txt",
) -> str:
    root = str(tmp_path)
    sublib_dir = os.path.join(root, sublib)
    chapter_dir = os.path.join(sublib_dir, chapter)
    os.makedirs(chapter_dir, exist_ok=True)

    spectrometer_path = os.path.join(sublib_dir, "splib07b_Wavelengths_ASD_microns_ch.txt")
    if not os.path.exists(spectrometer_path):
        with open(spectrometer_path, "w") as fh:
            fh.write("splib07b Record=1: ASD Splib07b Wavelengths in microns\n")
            for w in wavelengths_microns:
                fh.write(f"{w}\n")

    sample_path = os.path.join(chapter_dir, sample_filename)
    with open(sample_path, "w") as fh:
        fh.write(f"splib07b Record=1234: {description}\n")
        for v in values:
            fh.write(f"{v}\n")
    return root


def test_import_usgs_directory_basic(tmp_path):
    root = _write_usgs_fixture(tmp_path)
    result = external_libraries.import_usgs_splib07_directory(root, ImportDefaults(library_id=2))
    assert result.n_imported == 1
    sample, spectrum = result.samples[0], result.spectra[0]
    assert sample.sample_type == "soil"
    assert sample.library_id == 2
    assert spectrum.wavelengths_nm[0] == pytest.approx(400.0, abs=0.01)
    assert spectrum.values == pytest.approx((0.10, 0.15, 0.20, 0.25, 0.30))
    assert spectrum.instrument == "ASDFR"


def test_import_usgs_directory_chapter_filter(tmp_path):
    root = _write_usgs_fixture(tmp_path, chapter="ChapterS_SoilsAndMixtures")
    result = external_libraries.import_usgs_splib07_directory(root, chapters={"Vegetation"})
    assert result.n_imported == 0


def test_import_usgs_directory_drops_deleted_sentinel_bands(tmp_path):
    root = _write_usgs_fixture(
        tmp_path,
        values=(0.10, -1.23e34, 0.20, 0.25, 0.30),
        sample_filename="splib07b_Soil_Sentinel_JB222_ASDFRa_AREF.txt",
        description="Soil Sentinel JB222 ASDFRa AREF",
    )
    result = external_libraries.import_usgs_splib07_directory(root)
    assert result.n_imported == 1
    assert result.spectra[0].n_bands == 4  # the -1.23e34 band was dropped


def test_import_usgs_directory_metadata_preserved(tmp_path):
    root = _write_usgs_fixture(tmp_path)
    result = external_libraries.import_usgs_splib07_directory(root)
    sample = result.samples[0]
    assert sample.metadata["source"] == "USGS SP07"
    assert "SoilsAndMixtures" in sample.metadata["chapter"]


# ---------------------------------------------------------------------------
# Missing optional dependency
# ---------------------------------------------------------------------------
def test_missing_spectral_package_raises_helpful_error(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "spectral.database" or name.startswith("spectral"):
            raise ImportError("simulated missing package")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(external_libraries.MissingSpectralPackageError, match="pip install spectral"):
        external_libraries._require_spectral_database()
