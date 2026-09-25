"""Assembles the Spectral Manager dock: a header naming the open store, one
toolbar of grouped actions, a context-sensitive hint line, and a 3-pane
splitter (libraries | spectra table | plot), wiring every widget's signals
to the :class:`SpectralLibraryStore` and to QGIS itself (map tool, layer
linkage, adding a samples layer to the project).
"""

from __future__ import annotations

import os
import sqlite3

import numpy as np
from qgis.core import QgsApplication, QgsRasterLayer, QgsSettings
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .core import examples, processing
from .core.db import BulkAddReport, SpectralLibraryStore
from .core.models import ImportResult, Library, Sample, SensorProfile, Spectrum
from .gis import layers as gis_layers
from .gis.linkage import apply_links
from .gis.map_tool import PixelPickMapTool
from .gis.pixel_extraction import candidate_sensors, extract_pixel_spectrum, read_band_wavelengths, to_layer_crs
from .gis.tasks import RankLibraryTask
from .widgets import theme
from .widgets.export_dialog import MLExportDialog
from .widgets.import_dialog import ImportDialog
from .widgets.library_panel import LibraryPanel
from .widgets.library_resample_dialog import LibraryResampleDialog
from .widgets.link_wizard import LinkSpectraWizard
from .widgets.online_libraries_dialog import OnlineLibrariesDialog
from .widgets.plot_panel import PlotPanel
from .widgets.sensor_editor import SensorProfileEditorDialog
from .widgets.smooth_dialog import SmoothDialog
from .widgets.spectra_table import NORMALIZE_METHODS, SpectraTablePanel

SETTINGS_KEY_LAST_STORE = "spectral_manager/last_store_path"
# Unchanged since 1.0 so existing stores reuse their example library instead of gaining a second one.
QUICK_START_LIBRARY_NAME = "Quick start (soil & vegetation)"
PLUGIN_DIR = os.path.dirname(__file__)


def _plural(n: int, singular: str, plural: str | None = None) -> str:
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


class SpectralManagerDockWidget(QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__("Spectral Manager", parent)
        self.setObjectName("SpectralManagerDockWidget")
        self._iface = iface
        self._store: SpectralLibraryStore | None = None
        self._current_library_id: int | None = None
        self._pixel_tool: PixelPickMapTool | None = None
        self._last_pixel: tuple[Spectrum, SensorProfile | None] | None = None
        self._rank_task: RankLibraryTask | None = None
        self._online_dialog: OnlineLibrariesDialog | None = None
        self._layer_sensors: dict[str, SensorProfile] = {}  # raster layer id -> sensor the user confirmed

        self._build_ui()
        self._apply_stylesheet()
        self._wire_signals()
        self._refresh_recent_store_chip()

    # -- construction --------------------------------------------------
    def _build_ui(self) -> None:
        outer = QWidget()
        outer_layout = QVBoxLayout(outer)
        outer_layout.setContentsMargins(6, 6, 6, 6)

        self.stacked = QStackedWidget()
        outer_layout.addWidget(self.stacked)

        self.stacked.addWidget(self._build_empty_state_page())
        self.stacked.addWidget(self._build_main_page())

        self.setWidget(outer)

    def _build_empty_state_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addStretch(2)

        icon_label = QLabel()
        icon_path = os.path.join(PLUGIN_DIR, "resources", "icon.svg")
        icon_label.setPixmap(theme.icon_pixmap(icon_path, 72))
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon_label)
        layout.addSpacing(10)

        heading = QLabel("Open a spectral library store")
        heading.setObjectName("EmptyStateHeading")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(heading)

        body = QLabel(
            "A store is one GeoPackage file that holds all your spectral libraries, samples and "
            "spectra. It also opens in QGIS's Browser, like any GeoPackage."
        )
        body.setObjectName("EmptyStateBody")
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(body)
        layout.addSpacing(16)

        buttons = QHBoxLayout()
        self.new_store_button = QPushButton(theme.icon("new-database-white"), "Create new store…")
        self.new_store_button.setObjectName("PrimaryButton")
        self.new_store_button.setToolTip("Create a new, empty GeoPackage-backed spectral library store")
        self.open_store_button = QPushButton(theme.icon("folder-open"), "Open existing store…")
        self.open_store_button.setToolTip("Open a spectral library store (.gpkg/.sqlite/.db) you already have")
        buttons.addStretch(1)
        buttons.addWidget(self.new_store_button)
        buttons.addWidget(self.open_store_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.recent_store_chip = self._build_recent_store_chip()
        layout.addSpacing(12)
        layout.addWidget(self.recent_store_chip)

        layout.addStretch(3)
        return page

    def _build_recent_store_chip(self) -> QFrame:
        chip = QFrame()
        chip.setObjectName("RecentStoreChip")
        chip_layout = QHBoxLayout(chip)
        chip_layout.setContentsMargins(12, 8, 8, 8)

        self.recent_store_label = QLabel()
        self.recent_store_label.setWordWrap(True)
        chip_layout.addWidget(self.recent_store_label, stretch=1)

        self.reopen_store_button = QPushButton(theme.icon("history"), "Reopen")
        self.reopen_store_button.setToolTip("Reopen the last spectral library store you used")
        self.reopen_store_button.clicked.connect(self._reopen_last_store)
        chip_layout.addWidget(self.reopen_store_button)

        chip.setVisible(False)
        return chip

    def _refresh_recent_store_chip(self) -> None:
        path = QgsSettings().value(SETTINGS_KEY_LAST_STORE, "", type=str)
        available = bool(path) and os.path.isfile(path)
        self.recent_store_chip.setVisible(available)
        if available:
            self.recent_store_label.setText(f"<b>Last used:</b> {os.path.basename(path)}<br><small>{path}</small>")

    def _reopen_last_store(self) -> None:
        path = QgsSettings().value(SETTINGS_KEY_LAST_STORE, "", type=str)
        if path and os.path.isfile(path):
            self._open_store(path)

    def _toolbar_button(self, icon_name: str, text: str, tooltip: str, menu: QMenu | None = None) -> QToolButton:
        button = QToolButton()
        button.setObjectName("ToolbarButton")
        button.setIcon(theme.icon(icon_name))
        button.setText(text)
        button.setToolTip(tooltip)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        if menu is not None:
            button.setMenu(menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        return button

    def _build_main_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.setSpacing(6)

        # Header: which store is open, what's in it, and how to change it.
        header = QFrame()
        header.setObjectName("HeaderBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(10, 6, 6, 6)
        store_icon = QLabel()
        store_icon.setPixmap(theme.icon("library-stack").pixmap(20, 20))
        header_layout.addWidget(store_icon)
        name_col = QVBoxLayout()
        name_col.setSpacing(0)
        self.store_name_label = QLabel("")
        self.store_name_label.setObjectName("HeaderStoreName")
        self.store_counts_label = QLabel("")
        self.store_counts_label.setObjectName("HeaderCounts")
        name_col.addWidget(self.store_name_label)
        name_col.addWidget(self.store_counts_label)
        header_layout.addLayout(name_col, stretch=1)
        self.switch_store_button = QPushButton(theme.icon("swap-database"), "Change store…")
        self.switch_store_button.setObjectName("FlatIconButton")
        self.switch_store_button.setToolTip("Close this store and open or create another one")
        header_layout.addWidget(self.switch_store_button)
        layout.addWidget(header)

        # One toolbar, grouped by task.
        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)
        import_menu = QMenu(self)
        self.import_files_action = import_menu.addAction(theme.icon("folder-open"), "Spectra files (CSV, ENVI, ASD)…")
        self.import_external_action = import_menu.addAction(
            theme.icon("globe"), "External libraries (ecosis.org, ECOSTRESS, USGS)…"
        )
        import_menu.addSeparator()
        self.quick_start_action = import_menu.addAction(theme.icon("leaf"), "Example soil && vegetation spectra")
        self.import_button = self._toolbar_button("import", "Import", "Add spectra to the store", import_menu)

        self.pixel_button = self._toolbar_button(
            "crosshair", "Pick pixel", "Click a raster pixel on the map to compare its spectrum with your library"
        )
        self.pixel_button.setCheckable(True)

        map_menu = QMenu(self)
        self.link_action = map_menu.addAction(theme.icon("link"), "Link samples to layer features…")
        self.show_on_map_action = map_menu.addAction(theme.icon("map-pin"), "Show sample locations on the map")
        self.map_button = self._toolbar_button("map-pin", "Map", "Connect samples with vector layers", map_menu)

        self.export_button = self._toolbar_button(
            "export", "Export…", "Export the selected library as an ML-ready CSV/Parquet table"
        )

        tools_menu = QMenu(self)
        self.resample_library_action = tools_menu.addAction(
            theme.icon("resample"), "Resample a library onto another's wavelengths…"
        )
        self.sensors_action = tools_menu.addAction(theme.icon("sensor"), "Sensor profiles…")
        self.tools_button = self._toolbar_button("sensor", "Tools", "Cross-library resampling and sensor profiles", tools_menu)

        for button in (self.import_button, self.pixel_button, self.map_button, self.export_button, self.tools_button):
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        layout.addLayout(toolbar)

        self.hint_label = QLabel("")
        self.hint_label.setObjectName("HintBar")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.library_panel = LibraryPanel()
        self.spectra_table = SpectraTablePanel()
        self.plot_panel = PlotPanel()
        splitter.addWidget(self.library_panel)
        splitter.addWidget(self.spectra_table)
        splitter.addWidget(self.plot_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 1)
        splitter.setSizes([180, 460, 440])
        layout.addWidget(splitter, stretch=1)
        return page

    def _apply_stylesheet(self) -> None:
        theme.apply_stylesheet(self)

    def _wire_signals(self) -> None:
        self.new_store_button.clicked.connect(lambda: self._choose_store(create=True))
        self.open_store_button.clicked.connect(lambda: self._choose_store(create=False))
        self.switch_store_button.clicked.connect(self._close_store)

        self.library_panel.librarySelected.connect(self._on_library_selected)
        self.library_panel.newLibraryRequested.connect(self._on_new_library_requested)
        self.library_panel.deleteLibraryRequested.connect(self._on_delete_library_requested)
        self.library_panel.quickStartRequested.connect(self._on_quick_start_requested)

        self.spectra_table.selectionChanged.connect(self._on_table_selection_changed)
        self.spectra_table.linkRequested.connect(self._on_link_selected_requested)
        self.spectra_table.deleteRequested.connect(self._on_delete_spectra_requested)
        self.spectra_table.resampleRequested.connect(self._on_resample_requested)
        self.spectra_table.continuumRemovalRequested.connect(self._on_continuum_removal_requested)
        self.spectra_table.normalizeRequested.connect(self._on_normalize_requested)
        self.spectra_table.smoothRequested.connect(self._on_smooth_requested)
        self.spectra_table.exportRequested.connect(self._on_export_selected_requested)

        self.plot_panel.matchSettingsChanged.connect(self._rerank_last_pixel)

        self.import_files_action.triggered.connect(self._on_import_clicked)
        self.import_external_action.triggered.connect(self._on_online_libraries_clicked)
        self.quick_start_action.triggered.connect(self._on_quick_start_requested)
        self.link_action.triggered.connect(self._on_link_library_requested)
        self.show_on_map_action.triggered.connect(self._on_add_to_map)
        self.export_button.clicked.connect(self._on_export_library_requested)
        self.resample_library_action.triggered.connect(self._on_resample_library_clicked)
        self.sensors_action.triggered.connect(self._on_sensors_clicked)
        self.pixel_button.toggled.connect(self._on_pixel_tool_toggled)

    # -- store lifecycle --------------------------------------------------
    def _choose_store(self, create: bool) -> None:
        if create:
            path, _ = QFileDialog.getSaveFileName(self, "Create spectral library store", "", "GeoPackage (*.gpkg)")
            if not path:
                return
            if not path.lower().endswith(".gpkg"):
                path += ".gpkg"
            if os.path.exists(path):
                # The save dialog already asked "replace?"; release our own handle first.
                if self._store is not None and os.path.abspath(self._store.path) == os.path.abspath(path):
                    self._close_store()
                try:
                    os.remove(path)
                except OSError as exc:
                    QMessageBox.critical(
                        self, "Could not replace file",
                        f"{path} is in use (perhaps loaded as a layer) and can't be replaced:\n{exc}",
                    )
                    return
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "Open spectral library store", "", "GeoPackage/SQLite (*.gpkg *.sqlite *.db)"
            )
            if not path:
                return
        self._open_store(path)

    def _close_store(self) -> None:
        """Closes the open store and resets every piece of state tied to it
        (previously the pixel tool stayed armed and fired against a closed
        store after "Change store")."""

        self.pixel_button.setChecked(False)
        self._rank_task = None
        self._last_pixel = None
        self._layer_sensors.clear()
        if self._online_dialog is not None:
            self._online_dialog.close()
            self._online_dialog = None
        if self._store is not None:
            self._store.close()
            self._store = None
        self._current_library_id = None
        self.spectra_table.set_pairs([])
        self.plot_panel.show_pairs([])
        self.plot_panel.show_match_controls(False)
        self._refresh_recent_store_chip()
        self.stacked.setCurrentIndex(0)

    def _open_store(self, path: str) -> None:
        try:
            store = SpectralLibraryStore(path)
            store.list_libraries()  # fails fast on a non-store SQLite file
        except Exception as exc:  # noqa: BLE001 - surfaced directly to the user
            QMessageBox.critical(self, "Could not open store", f"{path}\n\n{exc}")
            return
        if self._store is not None:
            self._close_store()
        self._store = store
        self._current_library_id = None
        QgsSettings().setValue(SETTINGS_KEY_LAST_STORE, path)
        self.store_name_label.setText(os.path.basename(path))
        self.store_name_label.setToolTip(path)
        self.stacked.setCurrentIndex(1)
        self._refresh_libraries()

    def _create_library(self, name: str, description: str = "") -> Library:
        """Used by dialogs' "New…" buttons; refreshes the list right away."""

        library = self._store.create_library(name, description)
        self._refresh_libraries()
        return library

    # -- library list -------------------------------------------------------
    def _refresh_libraries(self, select_id: int | None = None) -> None:
        if self._store is None:
            return
        libraries = self._store.list_libraries()
        counts = self._store.library_sample_counts()
        n_spectra = self._store.count_spectra()
        self.store_counts_label.setText(
            f"{_plural(len(libraries), 'library', 'libraries')} · {_plural(sum(counts.values()), 'sample')} · "
            f"{_plural(n_spectra, 'spectrum', 'spectra')}"
        )
        # refresh() emits librarySelected only when the selection changes;
        # reload the table ourselves when it doesn't.
        before = self._current_library_id
        self.library_panel.refresh(libraries, counts, select_id=select_id)
        if self.library_panel.selected_library_id() == before:
            self._reload_table()
        self._update_hint()

    def _on_library_selected(self, library_id) -> None:
        self._current_library_id = library_id
        self._reload_table()
        self._update_hint()

    def _reload_table(self) -> None:
        if self._store is None or self._current_library_id is None:
            self.spectra_table.set_pairs([])
            self.plot_panel.show_pairs([])
            return
        self.spectra_table.set_pairs(self._store.library_pairs(self._current_library_id))
        if self._last_pixel is None:
            self.plot_panel.show_pairs([])

    def _on_table_selection_changed(self, pairs) -> None:
        self._last_pixel = None
        self.plot_panel.show_pairs(pairs)

    def _on_new_library_requested(self, name: str, description: str) -> None:
        try:
            library = self._store.create_library(name, description)
        except sqlite3.IntegrityError:
            QMessageBox.warning(self, "Name in use", f"A library named “{name}” already exists.")
            return
        self._refresh_libraries(select_id=library.id)

    def _on_delete_library_requested(self, library_id: int) -> None:
        self._store.delete_library(library_id)
        if self._current_library_id == library_id:
            self._current_library_id = None
        self._refresh_libraries()

    def _update_hint(self) -> None:
        if self._store is None:
            return
        if self.pixel_button.isChecked():
            scope = "all libraries" if self.plot_panel.search_all_libraries() else f"“{self.library_panel.selected_library_name()}”"
            text = (
                f"<b>Pick pixel is on.</b> Click a raster pixel on the map — its spectrum is compared with {scope}. "
                "Click the button again to stop."
            )
        elif self.library_panel.list_widget.count() == 0:
            text = "Start with <b>Import</b>: bring in your own spectra files, an external library, or the example spectra."
        elif self._current_library_id is not None and self.spectra_table.pair_count() == 0:
            text = f"“{self.library_panel.selected_library_name()}” is empty — use <b>Import</b> to add spectra to it."
        else:
            text = (
                "Click spectra to plot them (Ctrl/Shift for several) · right-click for processing and export · "
                "<b>Pick pixel</b> compares imagery with this library."
            )
        self.hint_label.setText(text)

    # -- persisting imported spectra -------------------------------------------------
    def _persist(self, pairs: list[tuple[Sample, Spectrum]], library_id: int) -> BulkAddReport:
        return self._store.add_pairs(pairs, library_id)

    def _report_import(self, title: str, report: BulkAddReport, warnings: list[str], errors: dict | None = None) -> None:
        lines = [f"Added {_plural(report.new_spectra, 'spectrum', 'spectra')}"]
        if report.repeat_measurements:
            lines[0] += f", {report.repeat_measurements} of them as repeat measurements of existing samples"
        lines[0] += "."
        if report.duplicates_skipped:
            lines.append(f"Skipped {_plural(len(report.duplicates_skipped), 'spectrum', 'spectra')} already in the library.")
        if errors:
            lines.append(f"{_plural(len(errors), 'file')} could not be read (see details).")
        details = []
        if errors:
            details += ["Files that could not be read:"] + [f"  • {os.path.basename(p)}: {e}" for p, e in errors.items()] + [""]
        if warnings:
            details += ["Notes:"] + [f"  • {w}" for w in warnings]
        if report.duplicates_skipped:
            details += ["", "Already present:"] + [f"  • {c}" for c in report.duplicates_skipped]

        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Warning if errors and not report.new_spectra else QMessageBox.Icon.Information)
        box.setText("\n".join(lines))
        if details:
            box.setInformativeText("Click “Show Details…” for per-file notes.")
            box.setDetailedText("\n".join(details))
        box.exec()

    # -- quick start ---------------------------------------------------------
    def _on_quick_start_requested(self) -> None:
        if self._store is None:
            return
        library = next((l for l in self._store.list_libraries() if l.name == QUICK_START_LIBRARY_NAME), None)
        if library is None:
            library = self._store.create_library(
                QUICK_START_LIBRARY_NAME,
                "Synthetic, physically-plausible soil & vegetation spectra for exploring the plugin "
                "(not measurements — see core/examples.py).",
            )
        report = self._persist(examples.build_example_pairs(), library.id)
        self._refresh_libraries(select_id=library.id)
        if report.duplicates_skipped and not report.new_spectra:
            self._iface.messageBar().pushInfo("Spectral Manager", "The example spectra are already in this store.")

    # -- import --------------------------------------------------------
    def _on_import_clicked(self) -> None:
        if self._store is None:
            return
        dlg = ImportDialog(
            self._store.list_libraries(), self._current_library_id, parent=self, create_library=self._create_library
        )
        dlg.importCompleted.connect(self._on_import_completed)
        dlg.exec()

    def _on_import_completed(self, results: dict, errors: dict, library_id: int) -> None:
        pairs, warnings = [], []
        for path, result in results.items():
            pairs.extend(zip(result.samples, result.spectra))
            warnings.extend(f"{os.path.basename(path)}: {w}" for w in result.warnings)
        report = self._persist(pairs, library_id)
        self._refresh_libraries(select_id=library_id)
        self._report_import("Import finished", report, warnings, errors)

    # -- external libraries (ecosis.org / JHU-ASTER-ECOSTRESS / USGS SP07) --
    def _on_online_libraries_clicked(self) -> None:
        if self._store is None:
            return
        if self._online_dialog is None or not self._online_dialog.isVisible():
            # Rebuilt (rather than reused) whenever it isn't already open, so its
            # library picker reflects any libraries created since last time.
            self._online_dialog = OnlineLibrariesDialog(
                self._store.list_libraries(), self._current_library_id, parent=self, create_library=self._create_library
            )
            self._online_dialog.importReady.connect(self._on_online_import_ready)
        self._online_dialog.show()
        self._online_dialog.raise_()
        self._online_dialog.activateWindow()

    def _on_online_import_ready(self, result: ImportResult, library_id: int) -> None:
        report = self._persist(list(zip(result.samples, result.spectra)), library_id)
        self._refresh_libraries(select_id=library_id)
        self._report_import("Import finished", report, list(result.warnings))

    # -- linking ------------------------------------------------------------
    def _on_link_library_requested(self) -> None:
        if self._store is None or self._current_library_id is None:
            QMessageBox.information(self, "No library selected", "Select a library first.")
            return
        self._open_link_wizard(self._store.list_samples(library_id=self._current_library_id))

    def _on_link_selected_requested(self) -> None:
        pairs = self.spectra_table.selected_pairs()
        if not pairs:
            return
        unique = {sample.id: sample for sample, _spectrum in pairs}
        self._open_link_wizard(list(unique.values()))

    def _open_link_wizard(self, samples: list[Sample]) -> None:
        if not samples:
            QMessageBox.information(self, "No samples", "This library has no samples to link yet.")
            return
        wizard = LinkSpectraWizard(samples, parent=self)
        if wizard.exec() != QDialog.DialogCode.Accepted:
            return
        layer = wizard.result_layer()
        preview = wizard.result_preview()
        if layer is None or preview is None:
            return
        n_linked = apply_links(
            self._store, preview, layer, layer.id(), populate_location=wizard.result_populate_location()
        )
        self._iface.messageBar().pushSuccess(
            "Spectral Manager", f"Linked {_plural(n_linked, 'sample')} to features of “{layer.name()}”."
        )
        self._reload_table()

    # -- sensors ----------------------------------------------------------
    def _on_sensors_clicked(self) -> None:
        SensorProfileEditorDialog(self._store, parent=self).exec()

    def _pick_sensor(self, prompt: str, band_count: int | None = None) -> SensorProfile | None:
        dlg = SensorProfileEditorDialog(self._store, parent=self, pick_mode=True, band_count=band_count, prompt=prompt)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        return dlg.selected_sensor()

    # -- cross-library resampling --------------------------------------------
    def _on_resample_library_clicked(self) -> None:
        if self._store is None:
            return
        libraries = self._store.list_libraries()
        if len(libraries) < 2:
            QMessageBox.information(
                self, "Need two libraries", "Create or import at least two libraries first: one to "
                "resample, and one whose wavelengths to resample onto."
            )
            return
        dlg = LibraryResampleDialog(libraries, self._store, self._current_library_id, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._refresh_libraries(select_id=dlg.created_library_id)

    # -- processing actions on selected spectra -----------------------------
    def _save_derived(self, derived: list[Spectrum], failed: list[str], what: str) -> None:
        if derived:
            self._store.add_spectra(derived)
        self._refresh_libraries()
        message = f"{what}: saved {_plural(len(derived), 'new spectrum', 'new spectra')}."
        if failed:
            box = QMessageBox(self)
            box.setWindowTitle("Processing finished")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(message + f"\n{_plural(len(failed), 'spectrum', 'spectra')} could not be processed.")
            box.setDetailedText("\n".join(failed))
            box.exec()
        else:
            self._iface.messageBar().pushSuccess("Spectral Manager", message)

    def _on_resample_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        sensor = self._pick_sensor(
            f"Simulate a sensor's bands for {_plural(len(pairs), 'spectrum', 'spectra')}: each spectrum is "
            "convolved with the sensor's band response functions."
        )
        if sensor is None:
            return
        derived, failed = [], []
        for sample, spectrum in pairs:
            try:
                new_spectrum = processing.resample_spectrum_to_sensor(spectrum, sensor)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum.sample_id = sample.id
            derived.append(new_spectrum)
        self._save_derived(derived, failed, f"Resampled to {sensor.label}")

    def _on_continuum_removal_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        derived, failed = [], []
        for sample, spectrum in pairs:
            w, v = spectrum.as_arrays()
            try:
                removed = processing.continuum_removed(w, v)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum = spectrum.replace_values(
                w, removed, instrument=f"{spectrum.instrument} [continuum removed]".strip()
            )
            new_spectrum.sample_id = sample.id
            derived.append(new_spectrum)
        self._save_derived(derived, failed, "Continuum removal")

    def _on_normalize_requested(self, pairs: list[tuple[Sample, Spectrum]], method: str) -> None:
        label = next((lbl for lbl, m, _tip in NORMALIZE_METHODS if m == method), method)
        derived, failed = [], []
        for sample, spectrum in pairs:
            w, v = spectrum.as_arrays()
            try:
                normalized = processing.normalize(v, wavelengths_nm=w, method=method)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum = spectrum.replace_values(
                w, normalized, instrument=f"{spectrum.instrument} [normalized: {method}]".strip()
            )
            new_spectrum.sample_id = sample.id
            derived.append(new_spectrum)
        self._save_derived(derived, failed, f"Normalize ({label.lower()})")

    def _on_smooth_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        w0 = np.asarray(pairs[0][1].wavelengths_nm)
        median_step = float(np.median(np.diff(w0))) if w0.size > 1 else None
        dlg = SmoothDialog(len(pairs), median_step, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        window, polyorder = dlg.window_length(), dlg.polyorder()
        derived, failed = [], []
        for sample, spectrum in pairs:
            try:
                new_spectrum = processing.smooth_spectrum(spectrum, window_length=window, polyorder=polyorder)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum = new_spectrum.replace_values(
                new_spectrum.wavelengths_nm, new_spectrum.values,
                instrument=f"{spectrum.instrument} [Savitzky-Golay {window}/{polyorder}]".strip(),
            )
            new_spectrum.sample_id = sample.id
            derived.append(new_spectrum)
        self._save_derived(derived, failed, "Smoothing")

    def _on_delete_spectra_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        noun = _plural(len(pairs), "spectrum", "spectra")
        reply = QMessageBox.question(
            self,
            "Delete spectra",
            f"Delete {noun}? Samples left without any spectrum are removed too.\n\nThis cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._store.delete_spectra([spectrum.id for _sample, spectrum in pairs])
        self._refresh_libraries()

    # -- export -----------------------------------------------------------
    def _on_export_library_requested(self) -> None:
        if self._store is None or self._current_library_id is None:
            QMessageBox.information(self, "No library selected", "Select a library first.")
            return
        pairs = self._store.library_pairs(self._current_library_id)
        self._open_export_dialog(pairs, self.library_panel.selected_library_name())

    def _on_export_selected_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        self._open_export_dialog(pairs, f"{self.library_panel.selected_library_name()}_selection")

    def _open_export_dialog(self, pairs: list[tuple[Sample, Spectrum]], name: str) -> None:
        if not pairs:
            QMessageBox.information(self, "Nothing to export", "This library has no spectra yet.")
            return
        MLExportDialog(pairs, self._store, parent=self, default_name=name).exec()

    # -- add samples to map -------------------------------------------------
    def _on_add_to_map(self) -> None:
        if self._store is None or self._current_library_id is None:
            QMessageBox.information(self, "No library selected", "Select a library first.")
            return
        library = self._store.get_library(self._current_library_id)
        samples = self._store.list_samples(library_id=self._current_library_id)
        try:
            layer = gis_layers.add_samples_layer_to_project(samples, name=f"Spectral samples - {library.name}")
        except ValueError:
            QMessageBox.information(
                self, "No sample locations",
                "None of this library's samples has coordinates yet.\n\nUse Map ▸ Link samples to layer "
                "features… — it can copy each sample's location from its feature.",
            )
            return
        except RuntimeError as exc:
            QMessageBox.warning(self, "Could not add layer", str(exc))
            return
        self._iface.messageBar().pushSuccess(
            "Spectral Manager", f"Added {_plural(layer.featureCount(), 'sample location')} to the map."
        )

    # -- pixel picking -------------------------------------------------------
    def _on_pixel_tool_toggled(self, checked: bool) -> None:
        canvas = self._iface.mapCanvas()
        if checked:
            if self._store is None or (self._current_library_id is None and not self.plot_panel.search_all_libraries()):
                self.pixel_button.blockSignals(True)
                self.pixel_button.setChecked(False)
                self.pixel_button.blockSignals(False)
                QMessageBox.information(self, "No library selected", "Select the library to compare pixels with first.")
                return
            self._pixel_tool = PixelPickMapTool(canvas, self._on_pixel_picked)
            self._pixel_tool.deactivated.connect(self._on_pixel_tool_deactivated)
            canvas.setMapTool(self._pixel_tool)
            self.plot_panel.show_match_controls(True)
        elif self._pixel_tool is not None:
            tool, self._pixel_tool = self._pixel_tool, None
            canvas.unsetMapTool(tool)
        self._update_hint()

    def _on_pixel_tool_deactivated(self) -> None:
        # Another map tool was chosen in QGIS: reflect that on our button.
        self._pixel_tool = None
        self.pixel_button.blockSignals(True)
        self.pixel_button.setChecked(False)
        self.pixel_button.blockSignals(False)
        self._update_hint()

    def _raster_under_click(self, point) -> QgsRasterLayer | None:
        """The active layer if it is a raster; otherwise the topmost visible
        raster whose footprint contains the click — so users don't have to
        select the layer in the Layers panel first."""

        canvas = self._iface.mapCanvas()
        active = self._iface.activeLayer()
        if isinstance(active, QgsRasterLayer):
            return active
        canvas_crs = canvas.mapSettings().destinationCrs()
        for layer in canvas.layers():
            if isinstance(layer, QgsRasterLayer):
                try:
                    if layer.extent().contains(to_layer_crs(layer, point, canvas_crs)):
                        return layer
                except Exception:  # noqa: BLE001 - a failed reprojection just rules the layer out
                    continue
        return None

    def _sensor_for_layer(self, layer: QgsRasterLayer) -> tuple[SensorProfile | None, bool]:
        """``(sensor, ok)``: the sensor that labels this raster's bands
        (``None`` when the raster carries its own wavelengths), or
        ``ok=False`` if the user cancelled."""

        found = read_band_wavelengths(layer)
        n_bands = layer.dataProvider().bandCount()
        if found is not None and len(found.centers_nm) == n_bands:
            return found.as_sensor(layer.name()), True
        if layer.id() in self._layer_sensors:
            return self._layer_sensors[layer.id()], True
        custom = self._store.list_sensors() if self._store is not None else []
        candidates = candidate_sensors(layer, custom)
        if len(candidates) == 1:
            sensor = candidates[0]
            self._iface.messageBar().pushInfo(
                "Spectral Manager",
                f"“{layer.name()}” has no wavelength metadata; its {n_bands} bands are read as {sensor.label}.",
            )
        else:
            sensor = self._pick_sensor(
                f"“{layer.name()}” has {n_bands} bands but no wavelength metadata. Which sensor's bands are they?",
                band_count=n_bands,
            )
            if sensor is None:
                return None, False
        self._layer_sensors[layer.id()] = sensor
        return sensor, True

    def _on_pixel_picked(self, point) -> None:
        if self._store is None:
            return
        layer = self._raster_under_click(point)
        if layer is None:
            QMessageBox.information(
                self, "No raster here", "There is no visible raster layer under that point. Add or show a "
                "hyperspectral/multispectral raster, or select it in the Layers panel."
            )
            return
        sensor, ok = self._sensor_for_layer(layer)
        if not ok:
            return
        canvas_crs = self._iface.mapCanvas().mapSettings().destinationCrs()
        try:
            spectrum = extract_pixel_spectrum(layer, point, sensor=sensor, point_crs=canvas_crs)
        except ValueError as exc:
            self._iface.messageBar().pushWarning("Spectral Manager", str(exc))
            return
        self._last_pixel = (spectrum, sensor)
        self._rank_pixel(spectrum, sensor)

    def _rerank_last_pixel(self) -> None:
        self._update_hint()
        if self._last_pixel is not None:
            self._rank_pixel(*self._last_pixel)

    def _rank_pixel(self, spectrum: Spectrum, sensor: SensorProfile | None) -> None:
        if self.plot_panel.search_all_libraries():
            pairs = [p for lib in self._store.list_libraries() for p in self._store.library_pairs(lib.id)]
        elif self._current_library_id is not None:
            pairs = self._store.library_pairs(self._current_library_id)
        else:
            return
        metric = self.plot_panel.current_metric()
        query_w, query_v = spectrum.as_arrays()
        task = RankLibraryTask(query_w, query_v, pairs, metric=metric, top_n=25, sensor=sensor)
        task.taskCompleted.connect(lambda: self._on_ranking_finished(task, spectrum))
        task.taskTerminated.connect(lambda: self._on_ranking_failed(task))
        self._rank_task = task
        QgsApplication.taskManager().addTask(task)

    def _on_ranking_finished(self, task: RankLibraryTask, spectrum: Spectrum) -> None:
        if task is not self._rank_task:
            return  # superseded by a newer click
        self._rank_task = None
        w, v = spectrum.as_arrays()
        self.plot_panel.show_pixel_comparison(w, v, task.ranked, metric=task.metric)

    def _on_ranking_failed(self, task: RankLibraryTask) -> None:
        if task is not self._rank_task:
            return
        self._rank_task = None
        if task.error:
            self._iface.messageBar().pushWarning("Spectral Manager", f"Could not rank the library: {task.error}")

    # -- lifecycle -----------------------------------------------------------
    def closeEvent(self, event) -> None:
        # QDockWidget's own title-bar "x" fires this exact same closeEvent
        # as a genuine teardown would, but QGIS doesn't destroy the widget
        # on that close — it's just hidden, and plugin.py's _toggle_dock
        # reuses this same instance on the next open (setVisible(True)).
        # Closing the store's sqlite connection here left it permanently
        # unusable after a close-then-reopen; only unset the map tool
        # (cheap to recreate) and leave the store connection alone — see
        # shutdown() for the actual plugin-unload teardown.
        self.pixel_button.setChecked(False)
        super().closeEvent(event)

    def shutdown(self) -> None:
        """Real teardown, called once from ``plugin.py``'s ``unload()`` —
        unlike :meth:`closeEvent`, which fires on every dock close/hide and
        must not touch the store (see its docstring)."""

        if self._pixel_tool is not None:
            self._iface.mapCanvas().unsetMapTool(self._pixel_tool)
            self._pixel_tool = None
        if self._online_dialog is not None:
            self._online_dialog.close()
            self._online_dialog = None
        if self._store is not None:
            self._store.close()
            self._store = None
