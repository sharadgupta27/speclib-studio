"""Construction and behaviour checks for the 1.5 pixel-workflow widgets:
plot panel pixel inspector, Raster settings, Save pixel, responsive dock.

Same harness as test_plugin_imports.py: stub qgis.core/qgis.gui, real Qt
(PyQt5 or PyQt6, see SPECTRAL_MANAGER_QT_BINDING)."""

from __future__ import annotations

import importlib
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests import qgis_stub

qgis_stub.install()
QApplication = importlib.import_module("qgis.PyQt.QtWidgets").QApplication


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _fake_reading(window=3, kind="reflectance", confident=True):
    """A stand-in for gis.pixel_extraction.PixelReading (which needs real QGIS types)."""

    from spectral_library_manager.core import processing, sensors
    from spectral_library_manager.core.examples import build_example_pairs
    from spectral_library_manager.core.raster_metadata import Scaling

    veg = next(sp for s, sp in build_example_pairs() if s.sample_type == "vegetation")
    w, v = processing.resample_to_sensor(*veg.as_arrays(), sensors.get_sensor("sentinel2_msi_l2a"))
    spectrum = veg.replace_values(w, v, instrument="pixel @ test")
    source = SimpleNamespace(
        label="S2 test",
        scaling=Scaling(1e-4, 0.0, "DN / 10000", value_kind=kind, confident=confident),
        notes=[],
        summary=lambda: "12 bands",
        anchor=SimpleNamespace(source=lambda: "/x.tif"),
        wavelength_source="test",
    )
    return SimpleNamespace(
        spectrum=spectrum,
        std=np.full(len(w), 0.01) if window > 1 else None,
        n_pixels=window * window,
        window=window,
        lonlat=(-120.1, 36.4),
        position=SimpleNamespace(row=4, col=9),
        source=source,
        title="S2 test · row 5, col 10",
    )


def _chip_texts(panel):
    return [c.text() for c in panel.chips_host.findChildren(type(panel.pixel_title))]


def test_plot_panel_shows_a_pixel_with_chips_pins_and_matches(qapp):
    from spectral_library_manager.core.examples import build_example_pairs
    from spectral_library_manager.core.similarity import rank_library
    from spectral_library_manager.widgets.plot_panel import PlotPanel
    from spectral_library_manager.widgets.plots import PinnedSpectrum

    panel = PlotPanel()
    reading = _fake_reading(confident=False)
    panel.show_pixel(reading, ranking=True)
    assert panel.in_pixel_mode()
    assert not panel.pixel_card.isHidden()
    assert panel.matches_list.item(0).text() == "Ranking…"
    chips = _chip_texts(panel)
    assert any("vegetation" in c for c in chips)
    assert any("NDVI" in c for c in chips)
    assert any("Scaling assumed" in c for c in chips)

    pairs = build_example_pairs()
    for i, (s, sp) in enumerate(pairs):
        sp.id, s.id = i + 1, i + 1
    w, v = reading.spectrum.as_arrays()
    matches = rank_library(w, v, pairs, top_n=5)
    panel.set_matches(matches, "spectral_angle_deg")
    assert panel.matches_list.count() == 5
    assert matches[0].sample.sample_type == "vegetation"

    panel.set_pins([PinnedSpectrum("pin", reading.spectrum)])
    assert any(s.label.startswith("◆") for s in panel.canvas.series)
    for mode_index in range(panel.mode_combo.count()):  # every display mode redraws
        panel.mode_combo.setCurrentIndex(mode_index)
    panel.regions_button.setChecked(False)
    panel.show_pairs([])
    assert not panel.in_pixel_mode()
    assert panel.pixel_card.isHidden()
    # regression: no stale ranked matches next to library spectra
    assert panel.matches_container.isHidden()
    assert panel.matches_list.count() == 0


def test_relative_8bit_pixel_gets_a_warning_chip(qapp):
    from spectral_library_manager.widgets.plot_panel import PlotPanel

    panel = PlotPanel()
    panel.show_pixel(_fake_reading(kind="relative"))
    assert any("8-bit" in c for c in _chip_texts(panel))


def test_plotted_values_export_as_long_csv(qapp, tmp_path):
    from spectral_library_manager.widgets.plot_panel import PlotPanel, write_series_csv

    panel = PlotPanel()
    panel.show_pixel(_fake_reading())
    path = tmp_path / "plotted.csv"
    write_series_csv(str(path), panel.canvas.series, "Reflectance")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("series,wavelength_nm")
    assert len(lines) == 1 + 12


def test_wavelength_colour_strip_is_physical():
    from spectral_library_manager.widgets.plots import wavelength_to_rgb

    r, g, _b = wavelength_to_rgb(650)
    assert r > 0.9 and g < 0.1
    assert wavelength_to_rgb(460)[2] > 0.9
    assert wavelength_to_rgb(530)[1] > 0.9


def test_save_pixel_dialog_prefills_code_type_and_location(qapp):
    from spectral_library_manager.core.models import Library
    from spectral_library_manager.widgets.save_pixel_dialog import SavePixelDialog

    dlg = SavePixelDialog(_fake_reading(), [Library(1, "Field")], 1, n_pins=2)
    assert dlg.sample_code() == "px_S2_test_r5_c10"
    assert dlg.sample_type() == "vegetation"
    assert dlg.library_id() == 1
    assert not dlg.save_pins()
    dlg.include_pins.setChecked(True)
    assert dlg.save_pins()  # must not depend on the (closed) dialog being visible


def _inspection(n_bands=12, excluded=None):
    from spectral_library_manager.core import raster_metadata as rm
    from spectral_library_manager.core.sensors import sensors_with_band_count

    desc = rm.RasterDescription(
        [rm.BandInfo(number=i + 1, name=f"Band {i + 1}") for i in range(n_bands)], data_type="UInt16"
    )
    excluded = excluded or {}
    spectral = [b for b in range(1, n_bands + 1) if b not in excluded]
    return SimpleNamespace(
        desc=desc,
        driver="GeoTIFF",
        spectral_bands=spectral,
        auto_excluded=excluded,
        auto_wavelengths=None,
        auto_scaling=rm.Scaling(1e-4, 0.0, "integer-coded reflectance assumed", confident=False),
        candidates=sensors_with_band_count(len(spectral)),
    )


def test_raster_settings_dialog_picks_the_only_matching_sensor(qapp):
    from spectral_library_manager.core.sensors import BUILTIN_SENSORS
    from spectral_library_manager.gis.pixel_extraction import RasterSettings
    from spectral_library_manager.widgets.raster_settings_dialog import RasterSettingsDialog

    dlg = RasterSettingsDialog("stack", _inspection(12), RasterSettings(), list(BUILTIN_SENSORS.values()), prompt="needs it")
    kinds = [dlg.source_combo.itemData(i)[0] for i in range(dlg.source_combo.count())]
    assert kinds == ["sensor", "custom"]  # Sentinel-2 L2A is the only 12-band sensor
    dlg._on_save()
    result = dlg.result_settings()
    assert result.sensor_key == "sentinel2_msi_l2a"
    assert result.scale_factor is None


def test_raster_settings_dialog_band_switches_and_scaling_preset(qapp):
    from qgis.PyQt.QtCore import Qt

    from spectral_library_manager.core.sensors import BUILTIN_SENSORS
    from spectral_library_manager.gis.pixel_extraction import RasterSettings
    from spectral_library_manager.widgets.raster_settings_dialog import RasterSettingsDialog

    dlg = RasterSettingsDialog("stack", _inspection(12), RasterSettings(), list(BUILTIN_SENSORS.values()))
    dlg.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    dlg._apply_preset(1e-4, -0.1)
    dlg._on_save()
    result = dlg.result_settings()
    assert result.excluded_bands == [1]
    assert result.scale_factor == pytest.approx(1e-4)
    assert result.scale_offset == pytest.approx(-0.1)


def test_raster_settings_dialog_custom_wavelengths_with_alpha_band(qapp):
    from spectral_library_manager.core.sensors import BUILTIN_SENSORS
    from spectral_library_manager.gis.pixel_extraction import RasterSettings
    from spectral_library_manager.widgets.raster_settings_dialog import RasterSettingsDialog

    inspection = _inspection(10, excluded={10: "alpha (transparency)"})
    dlg = RasterSettingsDialog("drone", inspection, RasterSettings(), list(BUILTIN_SENSORS.values()))
    assert [dlg.source_combo.itemData(i)[0] for i in range(dlg.source_combo.count())] == ["custom"]  # no 9-band sensor
    dlg._on_save()
    assert dlg.result_settings() is None  # wavelengths missing: refused, with a message
    for r in range(9):
        dlg.table.item(r, 3).setText(str(450 + 50 * r))
    dlg._on_save()
    result = dlg.result_settings()
    assert result.centers_nm == [450.0 + 50 * r for r in range(9)]
    assert result.fwhms_nm is None


def test_raster_settings_round_trip_json():
    from spectral_library_manager.gis.pixel_extraction import RasterSettings

    s = RasterSettings(sensor_key="planetscope_4", excluded_bands=[2], scale_factor=1e-4, scale_offset=-0.1)
    assert RasterSettings.from_json(s.to_json()) == s
    assert RasterSettings.from_json("not json").is_empty
    assert RasterSettings.from_json('{"bogus": 1}').is_empty


def _dock(tmp_path):
    from spectral_library_manager.dockwidget import SpectralManagerDockWidget

    dock = SpectralManagerDockWidget(MagicMock())
    dock._open_store(str(tmp_path / "store.gpkg"))
    return dock


def test_dock_layout_adapts_to_width(qapp, tmp_path):
    from qgis.PyQt.QtCore import Qt

    dock = _dock(tmp_path)
    dock.resize(1300, 800)
    dock._apply_responsive_layout()
    assert dock.layout_mode() == "wide"
    assert dock.main_splitter.orientation() == Qt.Orientation.Horizontal
    dock.resize(420, 1000)
    dock._apply_responsive_layout()
    assert dock.layout_mode() == "narrow"
    assert dock.main_splitter.orientation() == Qt.Orientation.Vertical
    assert dock.import_button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    assert dock.spectra_table.table.isColumnHidden(2)
    dock.shutdown()


def test_dock_saves_pixel_readings_with_unique_codes_and_location(qapp, tmp_path):
    from spectral_library_manager.dockwidget import SpectralManagerDockWidget

    dock = _dock(tmp_path)
    lib = dock._store.create_library("Image endmembers")
    reading = _fake_reading()
    taken: set[str] = set()
    pairs = []
    for _ in range(2):
        code = dock._unique_code(lib.id, "px_a", taken)
        taken.add(code)
        pairs.append(SpectralManagerDockWidget._reading_to_pair(reading, code, "vegetation", "note"))
    dock._persist(pairs, lib.id)
    samples = sorted(dock._store.list_samples(library_id=lib.id), key=lambda s: s.sample_code)
    assert [s.sample_code for s in samples] == ["px_a", "px_a_2"]
    assert samples[0].longitude == pytest.approx(-120.1)
    assert samples[0].metadata["window"] == 3
    assert len(samples[0].metadata["window_std"]) == 12
    dock.shutdown()


def test_same_pixel_is_keyed_on_layer_and_position():
    from spectral_library_manager.dockwidget import SpectralManagerDockWidget

    def reading(row, col, layer="L1"):
        r = _fake_reading()
        r.source.anchor = SimpleNamespace(id=lambda: layer, source=lambda: "/x.tif")
        r.position = SimpleNamespace(row=row, col=col)
        return r

    same = SpectralManagerDockWidget._same_pixel
    assert same(reading(1, 1), reading(1, 1))
    assert not same(reading(1, 1), reading(1, 2))  # identical values, different pixel
    assert not same(reading(1, 1), reading(1, 1, "L2"))
