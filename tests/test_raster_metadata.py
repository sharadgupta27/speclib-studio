"""Per-format rules that turn raw raster metadata into band wavelengths,
spectral-band selection and reflectance scaling (core.raster_metadata).

Each fixture mirrors what GDAL really reports for that format. The values
were checked against real files in QGIS 4 / GDAL 3.13: ENVI, NetCDF,
RGBA PNG/GeoTIFF, Sentinel-2 earth-search COGs and EnMAP-Box GeoTIFFs."""

import math

import pytest

from spectral_library_manager.core import raster_metadata as rm


def bands(n, **kw):
    return [rm.BandInfo(number=i + 1, **{k: (v[i] if isinstance(v, list) else v) for k, v in kw.items()}) for i in range(n)]


# ------------------------------------------------------------------ wavelengths
def test_imagery_domain_wins_and_gives_fwhm():
    desc = rm.RasterDescription(bands(2, imagery=[{"CENTRAL_WAVELENGTH_UM": "0.45", "FWHM_UM": "0.01"},
                                                  {"CENTRAL_WAVELENGTH_UM": "0.55", "FWHM_UM": "0.012"}]))
    found = rm.resolve_wavelengths(desc)
    assert found.centers_nm == pytest.approx((450.0, 550.0))
    assert found.fwhms_nm == pytest.approx((10.0, 12.0))


def test_envi_band_items_in_micrometres():
    md = [{"wavelength": "0.400", "wavelength_units": "Micrometers", "fwhm": "0.010"},
          {"wavelength": "0.686", "wavelength_units": "Micrometers", "fwhm": "0.010"}]
    found = rm.resolve_wavelengths(rm.RasterDescription(bands(2, metadata=md)))
    assert found.centers_nm == pytest.approx((400.0, 686.0))
    assert found.fwhms_nm == pytest.approx((10.0, 10.0))


def test_sentinel2_driver_wavelength_and_bandwidth_items():
    md = [{"WAVELENGTH": "665", "WAVELENGTH_UNIT": "nm", "BANDWIDTH": "30", "BANDWIDTH_UNIT": "nm"},
          {"WAVELENGTH": "842", "WAVELENGTH_UNIT": "nm", "BANDWIDTH": "115", "BANDWIDTH_UNIT": "nm"}]
    found = rm.resolve_wavelengths(rm.RasterDescription(bands(2, metadata=md)))
    assert found.centers_nm == (665.0, 842.0)
    assert found.fwhms_nm == (30.0, 115.0)


def test_netcdf_wavelength_dimension_with_units():
    md = [{"NETCDF_DIM_wavelength": "400", "NETCDF_VARNAME": "reflectance"},
          {"NETCDF_DIM_wavelength": "685.71", "NETCDF_VARNAME": "reflectance"}]
    desc = rm.RasterDescription(bands(2, metadata=md), dataset_metadata={"wavelength#units": "nm"})
    found = rm.resolve_wavelengths(desc)
    assert found.centers_nm == pytest.approx((400.0, 685.71))
    assert "NetCDF" in found.source


def test_netcdf_time_dimension_is_not_a_wavelength():
    md = [{"NETCDF_DIM_time": "1700000000"}, {"NETCDF_DIM_time": "1700086400"}]
    assert rm.resolve_wavelengths(rm.RasterDescription(bands(2, metadata=md))) is None


def test_dataset_level_envi_header_lists():
    envi = {"wavelength": "{0.45, 0.55, 0.65}", "wavelength_units": "Micrometers", "fwhm": "{0.01,0.01,0.01}"}
    found = rm.resolve_wavelengths(rm.RasterDescription(bands(3), envi=envi))
    assert found.centers_nm == pytest.approx((450.0, 550.0, 650.0))


@pytest.mark.parametrize("text,nm", [
    ("Band 1 (0.400 Micrometers)", 400.0),
    ("wavelength=685.71 (nm)", 685.71),
    ("band 1 (418.24 Nanometers)", 418.24),
    ("482nm", 482.0),
    ("B02 10m", None),
])
def test_wavelength_from_text(text, nm):
    value = rm.wavelength_from_text(text)
    assert (value is None) if nm is None else value == pytest.approx(nm)


def test_sentinel2_band_codes_in_descriptions():
    desc = rm.RasterDescription(bands(4, description=["B02", "B03", "B04", "B08"]))
    found = rm.resolve_wavelengths(desc)
    assert found.centers_nm == pytest.approx((492.4, 559.8, 664.6, 832.8))
    assert found.fwhms_nm is not None


def test_ambiguous_landsat_codes_need_a_product_id():
    names = ["B1", "B2", "B3", "B4", "B5", "B7"]
    assert rm.resolve_wavelengths(rm.RasterDescription(bands(6, description=names))) is None
    found = rm.resolve_wavelengths(rm.RasterDescription(bands(6, description=names), source="/x/LT05_L2SP_042034_19990701_stack.tif"))
    assert found.centers_nm[0] == pytest.approx(485.0)  # TM blue, not OLI coastal


def test_every_band_must_have_a_wavelength():
    md = [{"wavelength": "450"}, {}]
    assert rm.resolve_wavelengths(rm.RasterDescription(bands(2, metadata=md))) is None


# ------------------------------------------------------------------ band selection
def test_alpha_and_bad_bands_are_excluded():
    desc = rm.RasterDescription(bands(4, color_interp=["Red", "Green", "Blue", "Alpha"]))
    mask, notes = rm.spectral_band_mask(desc)
    assert mask == [True, True, True, False] and "alpha" in notes[0]
    gdal_envi = rm.RasterDescription(bands(3, metadata=[{"good_band": "true"}, {"good_band": "false"}, {}]))
    assert rm.spectral_band_mask(gdal_envi)[0] == [True, False, True]
    enmapbox = rm.RasterDescription(bands(3, metadata=[{"bbl": "1"}, {"bbl": "0"}, {"bbl": "1"}]))
    assert rm.spectral_band_mask(enmapbox)[0] == [True, False, True]
    header = rm.RasterDescription(bands(3), envi={"bbl": "{1, 1, 0}"})
    assert rm.spectral_band_mask(header)[0] == [True, True, False]


def test_palette_images_are_detected():
    assert rm.is_palette_image(rm.RasterDescription(bands(1, color_interp="Palette")))


# ------------------------------------------------------------------ scaling
def test_file_scale_offset_is_left_to_qgis():
    s = rm.decide_scaling(rm.RasterDescription(bands(2, scale=0.0001, offset=-0.1), data_type="UInt16"), [3000.0])
    assert s.is_identity and "applied by QGIS" in s.note


def test_envi_reflectance_scale_factor():
    s = rm.decide_scaling(rm.RasterDescription(bands(2), data_type="Int16", envi={"reflectance_scale_factor": "10000"}))
    assert s.factor == pytest.approx(1e-4) and s.confident


def test_landsat_c2_l2_product_scaling():
    s = rm.decide_scaling(rm.RasterDescription(bands(1), data_type="UInt16",
                                               source="LC09_L2SP_042034_20240701_20240703_02_T1_SR_B4.TIF"))
    assert (s.factor, s.offset) == (pytest.approx(2.75e-5), pytest.approx(-0.2))


@pytest.mark.parametrize("source,offset", [
    ("S2B_MSIL2A_20210610T183919_N0300_R070_T11SKA.SAFE/x/T11SKA_20210610T183919_B04_10m.jp2", 0.0),
    ("S2A_MSIL2A_20240610T183921_N0510_R070_T11SKA.SAFE/x/T11SKA_20240610T183921_B04_10m.jp2", -0.1),
    ("/cogs/S2A_10SGF_20240729_0_L2A/B04.tif", -0.1),
    ("/cogs/S2A_10SGF_20210729_0_L2A/B04.tif", 0.0),
])
def test_sentinel2_l2a_offset_by_baseline_or_date(source, offset):
    s = rm.product_scaling(rm.RasterDescription(bands(1), data_type="UInt16", source=source))
    assert s.factor == pytest.approx(1e-4) and s.offset == pytest.approx(offset)


def test_offset_dropped_when_the_data_shows_it_is_already_removed():
    # Real earth-search COG (baseline 05.11, harmonised): vegetation red DN ~190.
    claimed = rm.Scaling(1e-4, -0.1, "Sentinel-2 L2A, acquired 2024-07-29: (DN − 1000) ÷ 10000")
    harmonised = [150.0, 190.0, 300.0, 2500.0, 5900.0] * 50
    fixed = rm.verify_offset(claimed, harmonised)
    assert fixed.offset == 0.0 and "already removed" in fixed.note
    with_offset = [1040.0, 1190.0, 1300.0, 3500.0, 6900.0] * 50
    assert rm.verify_offset(claimed, with_offset).offset == pytest.approx(-0.1)


def test_scaling_is_decided_per_layer_not_per_pixel():
    # A scene sample with bright soil and dark water: one factor for both.
    s = rm.decide_scaling(rm.RasterDescription(bands(3), data_type="UInt16"), [80.0, 120.0, 2500.0, 4200.0] * 30)
    assert s.factor == pytest.approx(1e-4) and not s.confident


def test_8bit_photo_is_relative_brightness():
    s = rm.decide_scaling(rm.RasterDescription(bands(3, color_interp=["Red", "Green", "Blue"]), data_type="Byte"))
    assert s.factor == pytest.approx(1 / 255) and s.value_kind == "relative"


def test_float_percent_and_fraction():
    assert rm.decide_scaling(rm.RasterDescription(bands(2)), [5.0, 45.0, 60.0]).factor == pytest.approx(0.01)
    assert rm.decide_scaling(rm.RasterDescription(bands(2)), [0.05, 0.45]).is_identity


# ------------------------------------------------------------------ per-band scenes
def test_landsat_scene_files_grouped_and_thermal_ignored():
    stem = "LC09_L2SP_042034_20240701_20240703_02_T1"
    files = [f"/d/{stem}_SR_B{i}.TIF" for i in (1, 2, 3, 4, 5, 6, 7)] + [f"/d/{stem}_ST_B10.TIF", "/d/other_SR_B4.TIF"]
    grouped = rm.group_scene_files(files[3], files)
    assert len(grouped) == 7
    assert [round(b.center_nm) for _p, b in grouped] == sorted(round(b.center_nm) for _p, b in grouped)


def test_sentinel2_safe_keeps_the_finest_resolution():
    stem = "T11SKA_20240610T183921"
    files = [f"/s/R10m/{stem}_B04_10m.jp2", f"/s/R20m/{stem}_B04_20m.jp2", f"/s/R20m/{stem}_B05_20m.jp2",
             f"/s/R10m/{stem}_B08_10m.jp2", f"/s/R60m/{stem}_B01_60m.jp2"]
    grouped = rm.group_scene_files(files[0], files)
    paths = [p for p, _b in grouped]
    assert f"/s/R10m/{stem}_B04_10m.jp2" in paths and f"/s/R20m/{stem}_B04_20m.jp2" not in paths
    assert len(grouped) == 4


def test_bare_band_files_grouped_by_folder_with_readable_label():
    files = [f"/data/S2A_10SGF_20240729_0_L2A/{b}.tif" for b in ("B02", "B03", "B04", "B8A")] + ["/elsewhere/B05.tif"]
    grouped = rm.group_scene_files(files[2], files)
    assert len(grouped) == 4
    assert rm.parse_scene_band_file(files[0]).scene_label == "S2A_10SGF_20240729_0_L2A"


def test_single_unrelated_file_is_not_a_scene():
    assert rm.group_scene_files("/x/dem.tif", ["/x/dem.tif"]) == []
    assert rm.parse_scene_band_file("/x/B04.tif") is not None
    assert math.isnan(rm.unit_to_nm_factor("cm-1"))
