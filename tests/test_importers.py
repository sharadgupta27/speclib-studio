import numpy as np
import pytest

from spectral_library_manager.core import importers
from spectral_library_manager.core.importers import ImportDefaults


def test_import_generic_csv_two_column():
    text = "wavelength,reflectance\n400,0.10\n500,0.20\n600,0.30\n"
    result = importers.import_generic_csv(text, "field_sample_01.csv")
    assert result.n_imported == 1
    assert result.samples[0].sample_code == "field_sample_01"
    assert result.spectra[0].wavelengths_nm == (400.0, 500.0, 600.0)
    assert result.spectra[0].values == (0.10, 0.20, 0.30)


def test_import_generic_csv_two_column_no_header():
    text = "400,0.10\n500,0.20\n600,0.30\n"
    result = importers.import_generic_csv(text, "raw.csv")
    assert result.spectra[0].n_bands == 3


def test_import_generic_csv_wavelength_unit_micrometers():
    text = "wavelength_um,reflectance\n0.4,0.10\n0.5,0.20\n"
    result = importers.import_generic_csv(text, "s.csv", ImportDefaults(wavelength_unit="um"))
    assert result.spectra[0].wavelengths_nm == (400.0, 500.0)


def test_import_generic_csv_matrix_layout():
    text = "wavelength,sample_A,sample_B\n400,0.1,0.5\n500,0.2,0.6\n600,0.3,0.7\n"
    result = importers.import_generic_csv(text, "matrix.csv")
    assert result.n_imported == 2
    codes = {s.sample_code for s in result.samples}
    assert codes == {"sample_A", "sample_B"}
    by_code = {s.sample_code: sp for s, sp in zip(result.samples, result.spectra)}
    assert by_code["sample_A"].values == (0.1, 0.2, 0.3)
    assert by_code["sample_B"].values == (0.5, 0.6, 0.7)


def test_import_generic_csv_matrix_requires_header():
    text = "1,2,3\n400,0.1,0.5\n500,0.2,0.6\n"
    with pytest.raises(ValueError):
        importers.import_generic_csv(text, "bad_matrix.csv")


def test_import_generic_csv_too_few_columns_raises():
    with pytest.raises(ValueError):
        importers.import_generic_csv("400\n500\n", "bad.csv")


def test_import_generic_csv_tab_delimited():
    text = "wavelength\treflectance\n400\t0.1\n500\t0.2\n"
    result = importers.import_generic_csv(text, "s.tsv")
    assert result.spectra[0].values == (0.1, 0.2)


def test_import_asd_text_with_metadata_preamble():
    text = (
        "File name: soil_plot_12.asd\n"
        "Instrument: ASD FieldSpec4\n"
        "Integration: 34 ms\n"
        "\n"
        "350.0 0.045\n"
        "351.0 0.046\n"
        "352.0 0.047\n"
    )
    result = importers.import_asd_text(text, "soil_plot_12.txt")
    assert result.samples[0].sample_code == "soil_plot_12.asd"
    assert result.spectra[0].instrument == "ASD FieldSpec4"
    assert result.spectra[0].n_bands == 3


def test_import_asd_text_no_data_raises():
    with pytest.raises(ValueError):
        importers.import_asd_text("File name: x\nInstrument: y\n", "x.txt")


def test_import_file_asd_binary_not_supported(tmp_path):
    path = tmp_path / "sample.asd"
    path.write_bytes(b"\x00\x01\x02")
    with pytest.raises(NotImplementedError):
        importers.import_file(str(path))


def test_import_file_dispatches_csv(tmp_path):
    path = tmp_path / "spec.csv"
    path.write_text("wavelength,reflectance\n400,0.1\n500,0.2\n")
    result = importers.import_file(str(path))
    assert result.n_imported == 1


def _write_envi_library(tmp_path, *, interleave="bsq", dtype="f4", scale_factor=None):
    wavelengths = [500.0, 600.0, 700.0, 800.0]
    spectra = {
        "sample_A": [0.10, 0.15, 0.20, 0.25],
        "sample_B": [0.30, 0.28, 0.26, 0.24],
    }
    names = list(spectra.keys())
    bands = len(wavelengths)
    lines = len(names)

    np_dtype = np.dtype(dtype)
    matrix = np.array([spectra[n] for n in names], dtype=np.float64)
    if scale_factor:
        matrix = matrix * scale_factor

    if interleave == "bsq":
        cube = np.transpose(matrix, (1, 0)).reshape(bands, lines, 1)
        raw = cube.astype(np_dtype).tobytes()
    else:  # bil/bip with samples=1 are both (lines, bands) row-major
        raw = matrix.astype(np_dtype).tobytes()

    hdr_lines = [
        "ENVI",
        "samples = 1",
        f"lines = {lines}",
        f"bands = {bands}",
        "header offset = 0",
        f"interleave = {interleave}",
        "data type = 4",
        "byte order = 0",
        "wavelength units = Nanometers",
        "wavelength = {" + ", ".join(str(w) for w in wavelengths) + "}",
        "spectra names = {" + ", ".join(names) + "}",
    ]
    if scale_factor:
        hdr_lines.append(f"reflectance scale factor = {scale_factor}")
    hdr_path = tmp_path / "lib.hdr"
    sli_path = tmp_path / "lib.sli"
    hdr_path.write_text("\n".join(hdr_lines))
    sli_path.write_bytes(raw)
    return str(hdr_path), str(sli_path)


@pytest.mark.parametrize("interleave", ["bsq", "bil"])
def test_import_envi_library(tmp_path, interleave):
    hdr_path, sli_path = _write_envi_library(tmp_path, interleave=interleave)
    result = importers.import_file(hdr_path)
    assert result.n_imported == 2
    by_code = {s.sample_code: sp for s, sp in zip(result.samples, result.spectra)}
    assert by_code["sample_A"].wavelengths_nm == (500.0, 600.0, 700.0, 800.0)
    assert pytest.approx(by_code["sample_A"].values[0], abs=1e-5) == 0.10
    assert pytest.approx(by_code["sample_B"].values[0], abs=1e-5) == 0.30


def test_import_envi_library_applies_reflectance_scale_factor(tmp_path):
    hdr_path, _ = _write_envi_library(tmp_path, scale_factor=10000.0)
    result = importers.import_file(hdr_path)
    values = dict(zip((s.sample_code for s in result.samples), result.spectra))["sample_A"].values
    assert pytest.approx(values[0], abs=1e-5) == 0.10  # de-scaled back to 0-1 reflectance


def test_import_envi_library_rejects_multi_sample_header(tmp_path):
    hdr_path, sli_path = _write_envi_library(tmp_path)
    text = open(hdr_path).read().replace("samples = 1", "samples = 2")
    open(hdr_path, "w").write(text)
    with pytest.raises(ValueError):
        importers.import_file(hdr_path)


def test_import_envi_library_missing_binary_raises(tmp_path):
    hdr_path, sli_path = _write_envi_library(tmp_path)
    import os

    os.remove(sli_path)
    with pytest.raises(FileNotFoundError):
        importers.import_file(hdr_path)
