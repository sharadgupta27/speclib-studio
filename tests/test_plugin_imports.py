"""Import- and construction-checks for every QGIS-dependent module.

Uses a stub ``qgis.core``/``qgis.gui`` (see qgis_stub.py) but a *real* Qt
binding (PyQt5 or PyQt6) for ``qgis.PyQt.*``, so plain-QtWidgets-based
widgets are actually instantiated under a real (offscreen) QApplication.
Widgets that embed a genuine QGIS GUI widget (e.g. the link wizard's
QgsMapLayerComboBox) are import-checked only — see qgis_stub.py's
docstring and docs/MANUAL_TEST_CHECKLIST.md.
"""

from __future__ import annotations

import importlib
import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests import qgis_stub

qgis_stub.install()

QApplication = importlib.import_module("qgis.PyQt.QtWidgets").QApplication

_MODULES = [
    "spectral_library_manager.gis.layers",
    "spectral_library_manager.gis.linkage",
    "spectral_library_manager.gis.pixel_extraction",
    "spectral_library_manager.gis.map_tool",
    "spectral_library_manager.gis.tasks",
    "spectral_library_manager.widgets.library_picker",
    "spectral_library_manager.widgets.smooth_dialog",
    "spectral_library_manager.widgets.plots",
    "spectral_library_manager.widgets.library_panel",
    "spectral_library_manager.widgets.spectra_table",
    "spectral_library_manager.widgets.plot_panel",
    "spectral_library_manager.widgets.import_dialog",
    "spectral_library_manager.widgets.link_wizard",
    "spectral_library_manager.widgets.sensor_editor",
    "spectral_library_manager.widgets.export_dialog",
    "spectral_library_manager.widgets.online_libraries_dialog",
    "spectral_library_manager.widgets.library_resample_dialog",
    "spectral_library_manager.widgets.settings_dialog",
    "spectral_library_manager.widgets.flow_layout",
    "spectral_library_manager.widgets.raster_settings_dialog",
    "spectral_library_manager.widgets.save_pixel_dialog",
    "spectral_library_manager.dockwidget",
    "spectral_library_manager.plugin",
    "spectral_library_manager.python_manager",
    "spectral_library_manager.venv_manager",
]


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.mark.parametrize("module_name", _MODULES)
def test_module_imports_cleanly(module_name):
    importlib.import_module(module_name)


def test_library_panel_constructs_and_refreshes(qapp):
    from spectral_library_manager.core.models import Library
    from spectral_library_manager.widgets.library_panel import LibraryPanel

    panel = LibraryPanel()
    libs = [Library(id=1, name="A", description="", created_at=""), Library(id=2, name="B", description="", created_at="")]
    panel.refresh(libs, {1: 3, 2: 0})
    assert panel.selected_library_id() == 1
    assert not panel.quick_start_button.isVisibleTo(panel)  # only offered while the store is empty
    panel.refresh(libs, {1: 3, 2: 0}, select_id=2)
    assert panel.selected_library_id() == 2
    panel.refresh([], {})
    assert panel.selected_library_id() is None
    assert panel.quick_start_button.isVisibleTo(panel)


def test_spectra_table_panel_constructs_and_sets_pairs(qapp):
    from spectral_library_manager.core.models import Sample, Spectrum
    from spectral_library_manager.widgets.spectra_table import SpectraTablePanel

    panel = SpectraTablePanel()
    sample = Sample(id=1, library_id=1, sample_code="S1", sample_type="soil")
    spectrum = Spectrum(id=1, sample_id=1, wavelengths_nm=(400.0, 500.0), values=(0.1, 0.2))
    panel.set_pairs([(sample, spectrum)])
    assert panel.table.rowCount() == 1
    panel.table.selectRow(0)
    assert panel.selected_pairs() == [(sample, spectrum)]


def test_spectra_table_filter_and_sort_keep_selection_correct(qapp):
    from spectral_library_manager.core.models import Sample, Spectrum
    from spectral_library_manager.widgets.spectra_table import SpectraTablePanel

    panel = SpectraTablePanel()
    pairs = []
    for i, (code, stype) in enumerate([("zeta", "soil"), ("alpha", "vegetation"), ("mid", "soil")]):
        s = Sample(id=i + 1, library_id=1, sample_code=code, sample_type=stype)
        sp = Spectrum(id=i + 1, sample_id=i + 1, wavelengths_nm=(400.0, 500.0 + i), values=(0.1, 0.2))
        pairs.append((s, sp))
    panel.set_pairs(pairs)

    # sorting by code must not break the row -> pair mapping
    panel.table.sortItems(0)
    panel.table.selectRow(0)
    assert [s.sample_code for s, _ in panel.selected_pairs()] == ["alpha"]

    # select-all with a type filter active only returns the visible rows
    panel.type_filter.setCurrentIndex(panel.type_filter.findData("soil"))
    panel.table.selectAll()
    assert sorted(s.sample_code for s, _ in panel.selected_pairs()) == ["mid", "zeta"]
    assert "2 of 3" in panel.count_label.text()

    panel.search_box.setText("zet")
    panel.table.selectAll()
    assert [s.sample_code for s, _ in panel.selected_pairs()] == ["zeta"]


def test_normalize_menu_passes_method_not_checked_flag(qapp):
    from spectral_library_manager.widgets.spectra_table import NORMALIZE_METHODS, SpectraTablePanel

    panel = SpectraTablePanel()
    received = []
    panel.normalizeRequested.connect(lambda pairs, method: received.append(method))
    # emulate what the context-menu lambda does when QAction.triggered(bool) fires
    for _label, method, _tip in NORMALIZE_METHODS:
        slot = lambda _checked=False, m=method: panel.normalizeRequested.emit([], m)  # noqa: E731
        slot(False)
    assert received == [m for _l, m, _t in NORMALIZE_METHODS]


def test_plot_panel_constructs_and_shows_empty_state(qapp):
    from spectral_library_manager.widgets.plot_panel import PlotPanel

    panel = PlotPanel()
    panel.show_pairs([])


def test_plot_panel_plots_pairs(qapp):
    from spectral_library_manager.core.models import Sample, Spectrum
    from spectral_library_manager.widgets.plot_panel import PlotPanel

    panel = PlotPanel()
    sample = Sample(id=1, library_id=1, sample_code="S1", sample_type="soil")
    spectrum = Spectrum(id=1, sample_id=1, wavelengths_nm=(400.0, 500.0, 600.0), values=(0.1, 0.2, 0.3))
    panel.show_pairs([(sample, spectrum)])


def test_sensor_profile_editor_constructs(qapp):
    from spectral_library_manager.widgets.sensor_editor import SensorProfileEditorDialog

    dlg = SensorProfileEditorDialog(store=None)
    assert dlg.table.rowCount() > 0  # a built-in sensor is preloaded


def test_import_dialog_constructs(qapp):
    from spectral_library_manager.widgets.import_dialog import ImportDialog

    dlg = ImportDialog(libraries=[], default_library_id=None)
    assert dlg.file_list.count() == 0
    assert not dlg.import_button.isEnabled()  # nothing to import yet
    assert dlg.unit_combo.currentData() == "auto"


def test_import_dialog_adds_files_and_maps_envi_binary_to_header(qapp, tmp_path):
    from spectral_library_manager.widgets.import_dialog import ImportDialog

    (tmp_path / "a.csv").write_text("wavelength,reflectance\n400,0.1\n500,0.2\n")
    (tmp_path / "lib.hdr").write_text("ENVI\n")
    (tmp_path / "lib.sli").write_bytes(b"\x00" * 8)
    (tmp_path / "notes.docx").write_bytes(b"x")
    dlg = ImportDialog(libraries=[], default_library_id=None)
    dlg._add_paths([str(tmp_path / "a.csv"), str(tmp_path / "lib.sli"), str(tmp_path / "notes.docx"), str(tmp_path / "a.csv")])
    assert dlg._paths() == [str(tmp_path / "a.csv"), str(tmp_path / "lib.hdr")]
    assert "notes.docx" in dlg.status_label.text()
    assert dlg.import_button.isEnabled()


def test_library_picker_creates_library(qapp, tmp_path, monkeypatch):
    from qgis.PyQt.QtWidgets import QInputDialog

    from spectral_library_manager.core.db import SpectralLibraryStore
    from spectral_library_manager.widgets.library_picker import LibraryPicker

    store = SpectralLibraryStore(str(tmp_path / "s.gpkg"))
    picker = LibraryPicker([], None, create_library=store.create_library)
    assert picker.library_id() is None
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("Campaign 2024", True)))
    picker._prompt_new()
    assert picker.library_name() == "Campaign 2024"
    assert picker.library_id() == store.list_libraries()[0].id
    store.close()


def test_ml_export_dialog_constructs_with_no_pairs(qapp):
    from spectral_library_manager.widgets.export_dialog import MLExportDialog

    dlg = MLExportDialog(pairs=[], store=None)
    assert dlg.grid_combo.count() >= 1
    assert not dlg.export_button.isEnabled()


def test_ml_export_dialog_balancing_summary_and_extension(qapp):
    from spectral_library_manager.core.models import Sample, Spectrum
    from spectral_library_manager.widgets.export_dialog import MLExportDialog

    pairs = []
    for i, stype in enumerate(["soil"] * 5 + ["vegetation"] * 2):
        s = Sample(id=i + 1, library_id=1, sample_code=f"s{i}", sample_type=stype)
        pairs.append((s, Spectrum(id=i + 1, sample_id=i + 1, wavelengths_nm=(400.0, 500.0), values=(0.1, 0.2))))
    dlg = MLExportDialog(pairs, store=None, default_name="my lib")
    assert not dlg.n_per_class_spin.isEnabled()
    assert "7 rows" in dlg.status_label.text()
    dlg.balance_check.setChecked(True)
    assert dlg.n_per_class_spin.isEnabled()
    assert "4 rows" in dlg.status_label.text()  # 2 soil + 2 vegetation
    assert dlg.path_edit.text().endswith("my_lib.csv")
    dlg.format_combo.setCurrentIndex(dlg.format_combo.findData("parquet"))
    assert dlg.path_edit.text().endswith("my_lib.parquet")


def test_sensor_dialog_pick_mode_filters_by_band_count(qapp):
    from spectral_library_manager.widgets.sensor_editor import SensorProfileEditorDialog

    dlg = SensorProfileEditorDialog(store=None, pick_mode=True, band_count=12)
    assert dlg.sensor_combo.count() == 1
    assert dlg.selected_sensor().key == "sentinel2_msi_l2a"
    none = SensorProfileEditorDialog(store=None, pick_mode=True, band_count=9)  # no built-in sensor has 9 bands
    assert none.sensor_combo.count() == 0 and not none.use_button.isEnabled()


def test_sensor_dialog_rejects_bad_band_rows(qapp):
    from qgis.PyQt.QtWidgets import QTableWidgetItem

    from spectral_library_manager.widgets.sensor_editor import SensorProfileEditorDialog

    dlg = SensorProfileEditorDialog(store=None)
    dlg.table.setItem(0, 1, QTableWidgetItem("not a number"))
    with pytest.raises(ValueError, match="row 1"):
        dlg._table_rows()


def test_smooth_dialog_keeps_window_odd_and_above_order(qapp):
    from spectral_library_manager.widgets.smooth_dialog import SmoothDialog

    dlg = SmoothDialog(3, median_step_nm=1.0)
    dlg.window_spin.setValue(8)
    assert dlg.window_length() % 2 == 1
    dlg.window_spin.setValue(3)
    assert dlg.order_spin.maximum() == 2


def test_online_libraries_dialog_constructs(qapp):
    from spectral_library_manager.core.models import Library
    from spectral_library_manager.widgets.online_libraries_dialog import OnlineLibrariesDialog

    libs = [Library(id=1, name="A", description="", created_at="")]
    dlg = OnlineLibrariesDialog(libs, default_library_id=1)
    assert dlg.library_picker.count() == 1  # one shared target for all three tabs
    assert dlg.library_picker.library_id() == 1
    assert dlg.ecosis_tab.page_size_spin.maximum() == 100  # the live API's real per-page cap
    labels = [box.text() for box in dlg.usgs_tab.category_checks.values()]
    assert "Soils && mixtures" in labels  # "&&" renders as a literal "&"
    assert "Rocks" not in "".join(labels)  # splib07 has no Rocks chapter


def test_online_dialog_applies_target_library_and_sample_type(qapp):
    from spectral_library_manager.core.models import ImportResult, Library, Sample, Spectrum
    from spectral_library_manager.widgets.online_libraries_dialog import OnlineLibrariesDialog

    dlg = OnlineLibrariesDialog([Library(id=7, name="L", description="", created_at="")], default_library_id=7)
    got = []
    dlg.importReady.connect(lambda result, lib_id: got.append((result, lib_id)))
    sample = Sample(id=None, library_id=None, sample_code="x", sample_type="other")
    spectrum = Spectrum(id=None, sample_id=None, wavelengths_nm=(400.0, 500.0), values=(0.1, 0.2))
    dlg.sample_type_combo.setCurrentIndex(dlg.sample_type_combo.findData("soil"))
    dlg.ecostress_tab.importReady.emit(ImportResult(samples=[sample], spectra=[spectrum]))
    assert got and got[0][1] == 7
    assert got[0][0].samples[0].sample_type == "soil" and got[0][0].samples[0].library_id == 7


def test_library_resample_dialog_constructs(qapp, tmp_path):
    from spectral_library_manager.core.db import SpectralLibraryStore
    from spectral_library_manager.core.models import Sample, Spectrum
    from spectral_library_manager.widgets.library_resample_dialog import LibraryResampleDialog

    store = SpectralLibraryStore.create(str(tmp_path / "store.gpkg"))
    lib_a = store.create_library("A")
    lib_b = store.create_library("B")
    sample = store.add_sample(Sample(id=None, library_id=lib_b.id, sample_code="ref", sample_type="soil"))
    store.add_spectrum(
        Spectrum(id=None, sample_id=sample.id, wavelengths_nm=(400.0, 500.0), values=(0.1, 0.2))
    )

    dlg = LibraryResampleDialog([lib_a, lib_b], store, source_library_id=lib_a.id)
    assert dlg.target_spectrum_combo.count() == 0  # library A (first in combo order) has no spectra yet
    idx = dlg.target_library_combo.findData(lib_b.id)
    dlg.target_library_combo.setCurrentIndex(idx)
    assert dlg.target_spectrum_combo.count() == 1
    store.close()


def test_settings_dialog_constructs_and_shows_package_table(qapp):
    from spectral_library_manager.widgets.settings_dialog import SpectralManagerSettingsDialog

    dlg = SpectralManagerSettingsDialog()
    from spectral_library_manager.core.dependencies import ALL_PACKAGES

    assert dlg.table.rowCount() == len(ALL_PACKAGES)
    dlg.refresh()  # must be callable repeatedly without erroring
    assert dlg.table.rowCount() == len(ALL_PACKAGES)


def test_dock_widget_constructs(qapp):
    from spectral_library_manager.dockwidget import SpectralManagerDockWidget

    dock = SpectralManagerDockWidget(MagicMock())
    assert dock.stacked.currentIndex() == 0  # empty-state page until a store is opened


def _dock_with_store(tmp_path):
    from spectral_library_manager.dockwidget import SpectralManagerDockWidget

    dock = SpectralManagerDockWidget(MagicMock())
    dock._open_store(str(tmp_path / "store.gpkg"))
    return dock


def test_dock_import_selects_target_library_and_reports(qapp, tmp_path, monkeypatch):
    from qgis.PyQt.QtWidgets import QMessageBox

    from spectral_library_manager.core.importers import import_generic_csv

    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    dock = _dock_with_store(tmp_path)
    assert dock.stacked.currentIndex() == 1
    first = dock._store.create_library("First")
    target = dock._store.create_library("Target")
    dock._refresh_libraries(select_id=first.id)
    assert dock.library_panel.selected_library_id() == first.id

    csv_text = "wavelength,a,b\n400,0.1,0.2\n500,0.2,0.3\n"
    dock._on_import_completed({"m.csv": import_generic_csv(csv_text, "m.csv")}, {}, target.id)
    # the list highlights the library the table shows (previously it kept the old one)
    assert dock.library_panel.selected_library_id() == target.id == dock._current_library_id
    assert dock.spectra_table.pair_count() == 2
    assert "2 spectra" in dock.store_counts_label.text()

    # re-importing the same file is a no-op
    dock._on_import_completed({"m.csv": import_generic_csv(csv_text, "m.csv")}, {}, target.id)
    assert dock.spectra_table.pair_count() == 2
    dock.shutdown()


def test_dock_processing_and_delete_round_trip(qapp, tmp_path, monkeypatch):
    from qgis.PyQt.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    dock = _dock_with_store(tmp_path)
    dock._on_quick_start_requested()
    n0 = dock.spectra_table.pair_count()
    assert n0 == 8
    pairs = dock._store.library_pairs(dock._current_library_id)[:3]
    dock._on_normalize_requested(pairs, "max")
    dock._on_continuum_removal_requested(pairs)
    assert dock.spectra_table.pair_count() == n0 + 6
    derived = [p for p in dock._store.library_pairs(dock._current_library_id) if "normalized" in p[1].instrument]
    assert len(derived) == 3 and all(abs(max(sp.values) - 1.0) < 1e-9 for _s, sp in derived)

    # deleting every spectrum of a sample removes the now-empty sample too
    sample = pairs[0][0]
    all_of_sample = [p for p in dock._store.library_pairs(dock._current_library_id) if p[0].id == sample.id]
    dock._on_delete_spectra_requested(all_of_sample)
    assert sample.id not in {s.id for s in dock._store.list_samples(library_id=dock._current_library_id)}
    dock.shutdown()


def test_dock_change_store_resets_state(qapp, tmp_path):
    dock = _dock_with_store(tmp_path)
    dock._on_quick_start_requested()
    assert dock._current_library_id is not None
    dock._close_store()
    assert dock._store is None and dock._current_library_id is None
    assert dock.stacked.currentIndex() == 0
    assert dock.spectra_table.pair_count() == 0
    assert not dock.pixel_button.isChecked()


def test_dock_close_event_does_not_close_the_store(qapp, tmp_path):
    # QDockWidget's own title-bar "x" fires the same closeEvent as any
    # other close, but QGIS doesn't destroy the widget on that close -- it
    # stays alive and plugin.py's _toggle_dock reuses it on the next open.
    # closeEvent must therefore never tear down the store's sqlite
    # connection (regression test for the "Cannot operate on a closed
    # database" crash this previously caused).
    from spectral_library_manager.core.db import SpectralLibraryStore
    from spectral_library_manager.dockwidget import SpectralManagerDockWidget

    dock = SpectralManagerDockWidget(MagicMock())
    store = SpectralLibraryStore(str(tmp_path / "store.gpkg"))
    dock._store = store

    dock.close()

    assert dock._store.list_sensors() == []  # still usable after close-then-reopen

    dock.shutdown()

    assert dock._store is None
    with pytest.raises(Exception):
        store.list_sensors()  # real teardown does close the connection


def test_plugin_constructs_without_touching_iface():
    from spectral_library_manager.plugin import SpectralManagerPlugin

    plugin = SpectralManagerPlugin(MagicMock())
    assert plugin.dock_widget is None
