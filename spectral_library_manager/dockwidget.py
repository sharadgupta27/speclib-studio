"""Assembles the Spectral Manager dock: a header stat bar, a toolbar row,
and a 3-pane splitter (libraries | spectra table | plot), wiring every
widget's signals to the :class:`SpectralLibraryStore` and to QGIS itself
(map tool, layer linkage, adding a samples layer to the project).
"""

from __future__ import annotations

import os
import sqlite3

from qgis.core import QgsApplication, QgsRasterLayer, QgsSettings
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .core import examples, processing
from .core.db import SpectralLibraryStore
from .core.models import Sample, Spectrum
from .gis import layers as gis_layers
from .gis.linkage import apply_links
from .gis.map_tool import PixelPickMapTool
from .gis.pixel_extraction import extract_pixel_spectrum
from .gis.tasks import RankLibraryTask
from .widgets import theme
from .widgets.cards import StatTile
from .widgets.export_dialog import MLExportDialog
from .widgets.import_dialog import ImportDialog
from .widgets.library_panel import LibraryPanel
from .widgets.library_resample_dialog import LibraryResampleDialog
from .widgets.link_wizard import LinkSpectraWizard
from .widgets.online_libraries_dialog import OnlineLibrariesDialog
from .widgets.plot_panel import PlotPanel
from .widgets.sensor_editor import SensorProfileEditorDialog
from .widgets.spectra_table import SpectraTablePanel

SETTINGS_KEY_LAST_STORE = "spectral_manager/last_store_path"
QUICK_START_LIBRARY_NAME = "Quick start (soil & vegetation)"
PLUGIN_DIR = os.path.dirname(__file__)


class SpectralManagerDockWidget(QDockWidget):
    def __init__(self, iface, parent=None):
        super().__init__("Spectral Manager", parent)
        self.setObjectName("SpectralManagerDockWidget")
        self._iface = iface
        self._store: SpectralLibraryStore | None = None
        self._current_library_id: int | None = None
        self._pixel_tool: PixelPickMapTool | None = None
        self._last_pixel_spectrum: Spectrum | None = None
        self._rank_task: RankLibraryTask | None = None
        self._online_dialog: OnlineLibrariesDialog | None = None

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

        heading = QLabel("No spectral library store open")
        heading.setObjectName("EmptyStateHeading")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(heading)

        body = QLabel(
            "A store is a single GeoPackage file holding your libraries,\n"
            "samples and spectra — create one to get started, or open one\n"
            "you've used before."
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

    @staticmethod
    def _toolbar_separator() -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.Shape.VLine)
        line.setFrameShadow(QFrame.Shadow.Plain)
        line.setStyleSheet("color: palette(mid);")
        return line

    def _build_main_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.stat_libraries = StatTile("Libraries", accent=theme.TEAL, icon_name="library-stack")
        self.stat_samples = StatTile("Samples", accent=theme.BLUE, icon_name="beaker")
        self.stat_spectra = StatTile("Spectra", accent=theme.PURPLE, icon_name="spectrum-wave")
        header.addWidget(self.stat_libraries)
        header.addWidget(self.stat_samples)
        header.addWidget(self.stat_spectra)
        layout.addLayout(header)

        toolbar_row1 = QHBoxLayout()
        toolbar_row1.setSpacing(6)
        self.import_button = QPushButton(theme.icon("import"), "Import…")
        self.import_button.setToolTip("Import spectra from CSV/TSV, an ENVI spectral library, or ASD text exports")
        self.online_button = QPushButton(theme.icon("globe"), "External libraries…")
        self.online_button.setToolTip("Search ecosis.org, or index a local JHU/ASTER/ECOSTRESS or USGS SP07 archive")
        self.link_button = QPushButton(theme.icon("link"), "Link to layer…")
        self.link_button.setToolTip("Match sample codes to features in a vector layer")
        self.map_button = QPushButton(theme.icon("map-pin"), "Add samples to map")
        self.map_button.setToolTip("Add linked sample locations to the map as a styled point layer")
        self.export_button = QPushButton(theme.icon("export"), "Export ML dataset…")
        self.export_button.setToolTip("Export a library to a class-balanced CSV/Parquet table for ML training")
        for b in (self.import_button, self.online_button):
            toolbar_row1.addWidget(b)
        toolbar_row1.addWidget(self._toolbar_separator())
        for b in (self.link_button, self.map_button):
            toolbar_row1.addWidget(b)
        toolbar_row1.addWidget(self._toolbar_separator())
        toolbar_row1.addWidget(self.export_button)
        toolbar_row1.addStretch(1)
        layout.addLayout(toolbar_row1)

        toolbar_row2 = QHBoxLayout()
        toolbar_row2.setSpacing(6)
        self.sensors_button = QPushButton(theme.icon("sensor"), "Sensor profiles…")
        self.sensors_button.setToolTip("Browse/edit sensor bandpass profiles (Sentinel-2, Landsat, EnMAP, PRISMA, EMIT, custom)")
        self.resample_library_button = QPushButton(theme.icon("resample"), "Resample library…")
        self.resample_library_button.setToolTip("Resample one library's spectra onto another library's wavelength grid")
        self.pixel_button = QPushButton(theme.icon("crosshair"), "Pick pixel spectrum")
        self.pixel_button.setCheckable(True)
        self.pixel_button.setToolTip("Click a raster pixel on the map to compare its spectrum against this library")
        for b in (self.sensors_button, self.resample_library_button, self.pixel_button):
            toolbar_row2.addWidget(b)
        toolbar_row2.addStretch(1)
        self.switch_store_button = QPushButton(theme.icon("swap-database"), "Switch store…")
        self.switch_store_button.setObjectName("FlatIconButton")
        self.switch_store_button.setToolTip("Close this store and open or create a different one")
        toolbar_row2.addWidget(self.switch_store_button)
        layout.addLayout(toolbar_row2)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.library_panel = LibraryPanel()
        self.spectra_table = SpectraTablePanel()
        self.plot_panel = PlotPanel()
        splitter.addWidget(self.library_panel)
        splitter.addWidget(self.spectra_table)
        splitter.addWidget(self.plot_panel)
        splitter.setSizes([200, 480, 420])
        layout.addWidget(splitter, stretch=1)
        return page

    def _apply_stylesheet(self) -> None:
        theme.apply_stylesheet(self)

    def _wire_signals(self) -> None:
        self.new_store_button.clicked.connect(lambda: self._choose_store(create=True))
        self.open_store_button.clicked.connect(lambda: self._choose_store(create=False))
        self.switch_store_button.clicked.connect(self._prompt_switch_store)

        self.library_panel.librarySelected.connect(self._on_library_selected)
        self.library_panel.sampleTypeFilterChanged.connect(lambda _t: self._reload_table())
        self.library_panel.newLibraryRequested.connect(self._on_new_library_requested)
        self.library_panel.deleteLibraryRequested.connect(self._on_delete_library_requested)
        self.library_panel.quickStartRequested.connect(self._on_quick_start_requested)

        self.spectra_table.selectionChanged.connect(self.plot_panel.show_pairs)
        self.spectra_table.linkRequested.connect(self._on_link_selected_requested)
        self.spectra_table.deleteRequested.connect(self._on_delete_spectra_requested)
        self.spectra_table.resampleRequested.connect(self._on_resample_requested)
        self.spectra_table.continuumRemovalRequested.connect(self._on_continuum_removal_requested)
        self.spectra_table.normalizeRequested.connect(self._on_normalize_requested)
        self.spectra_table.smoothRequested.connect(self._on_smooth_requested)
        self.spectra_table.exportRequested.connect(self._on_export_selected_requested)
        self.spectra_table.addToMapRequested.connect(self._on_add_to_map)

        self.import_button.clicked.connect(self._on_import_clicked)
        self.online_button.clicked.connect(self._on_online_libraries_clicked)
        self.link_button.clicked.connect(self._on_link_library_requested)
        self.sensors_button.clicked.connect(self._on_sensors_clicked)
        self.resample_library_button.clicked.connect(self._on_resample_library_clicked)
        self.export_button.clicked.connect(self._on_export_library_requested)
        self.map_button.clicked.connect(self._on_add_to_map)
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
                os.remove(path)
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "Open spectral library store", "", "GeoPackage/SQLite (*.gpkg *.sqlite *.db)"
            )
            if not path:
                return
        self._open_store(path)

    def _prompt_switch_store(self) -> None:
        if self._online_dialog is not None:
            self._online_dialog.close()
            self._online_dialog = None
        if self._store is not None:
            self._store.close()
            self._store = None
        self._refresh_recent_store_chip()
        self.stacked.setCurrentIndex(0)

    def _open_store(self, path: str) -> None:
        try:
            store = SpectralLibraryStore(path)
        except Exception as exc:  # noqa: BLE001 - surfaced directly to the user
            QMessageBox.critical(self, "Could not open store", str(exc))
            return
        if self._store is not None:
            self._store.close()
        self._store = store
        self._current_library_id = None
        QgsSettings().setValue(SETTINGS_KEY_LAST_STORE, path)
        self.stacked.setCurrentIndex(1)
        self._refresh_libraries()

    # -- library list -------------------------------------------------------
    def _refresh_libraries(self) -> None:
        if self._store is None:
            return
        libraries = self._store.list_libraries()
        counts = self._store.library_sample_counts()
        self.library_panel.refresh(libraries, counts)
        self.stat_libraries.set_value(len(libraries))
        self.stat_samples.set_value(sum(counts.values()))
        self.stat_spectra.set_value(len(self._store.list_spectra()))

    def _on_library_selected(self, library_id) -> None:
        self._current_library_id = library_id
        self._reload_table()

    def _reload_table(self) -> None:
        if self._store is None or self._current_library_id is None:
            self.spectra_table.set_pairs([])
            return
        pairs = self._store.library_pairs(self._current_library_id)
        sample_type = self.library_panel.selected_sample_type()
        if sample_type:
            pairs = [p for p in pairs if p[0].sample_type == sample_type]
        self.spectra_table.set_pairs(pairs)

    def _on_new_library_requested(self, name: str, description: str) -> None:
        try:
            self._store.create_library(name, description)
        except sqlite3.IntegrityError:
            QMessageBox.warning(self, "Name in use", f"A library named {name!r} already exists.")
            return
        self._refresh_libraries()

    def _on_delete_library_requested(self, library_id: int) -> None:
        self._store.delete_library(library_id)
        if self._current_library_id == library_id:
            self._current_library_id = None
        self._refresh_libraries()
        self._reload_table()

    def _on_quick_start_requested(self) -> None:
        library = next((l for l in self._store.list_libraries() if l.name == QUICK_START_LIBRARY_NAME), None)
        if library is None:
            library = self._store.create_library(
                QUICK_START_LIBRARY_NAME,
                "Physically-plausible synthetic soil & vegetation spectra for exploring the plugin "
                "(see core/examples.py for how they were generated).",
            )
        added, skipped = 0, 0
        for sample, spectrum in examples.build_example_pairs():
            sample.library_id = library.id
            try:
                saved_sample = self._store.add_sample(sample)
            except sqlite3.IntegrityError:
                skipped += 1
                continue
            spectrum.sample_id = saved_sample.id
            self._store.add_spectrum(spectrum)
            added += 1
        self._refresh_libraries()
        idx = next(
            (i for i in range(self.library_panel.list_widget.count())
             if self.library_panel.list_widget.item(i).data(Qt.ItemDataRole.UserRole) == library.id),
            None,
        )
        if idx is not None:
            self.library_panel.list_widget.setCurrentRow(idx)
        if skipped:
            QMessageBox.information(
                self, "Quick start", f"Added {added} example spectra ({skipped} already present)."
            )

    # -- import --------------------------------------------------------
    def _on_import_clicked(self) -> None:
        if self._store is None:
            return
        dlg = ImportDialog(self._store.list_libraries(), self._current_library_id, parent=self)
        dlg.importCompleted.connect(self._on_import_completed)
        dlg.exec()

    def _on_import_completed(self, results: dict, errors: dict, library_id: int) -> None:
        imported, warnings = 0, []
        for path, result in results.items():
            for sample, spectrum in zip(result.samples, result.spectra):
                sample.library_id = library_id
                try:
                    saved_sample = self._store.add_sample(sample)
                except sqlite3.IntegrityError:
                    warnings.append(f"{os.path.basename(path)}: sample {sample.sample_code!r} already exists, skipped")
                    continue
                spectrum.sample_id = saved_sample.id
                self._store.add_spectrum(spectrum)
                imported += 1
            warnings.extend(f"{os.path.basename(path)}: {w}" for w in result.warnings)

        message = f"Imported {imported} spectrum/spectra."
        if errors:
            message += "\n\nFailed:\n" + "\n".join(f"- {os.path.basename(p)}: {e}" for p, e in errors.items())
        if warnings:
            shown = warnings[:15]
            message += "\n\nWarnings:\n" + "\n".join(f"- {w}" for w in shown)
            if len(warnings) > len(shown):
                message += f"\n... and {len(warnings) - len(shown)} more"
        QMessageBox.information(self, "Import finished", message)

        self._current_library_id = library_id
        self._refresh_libraries()
        self._reload_table()

    # -- external libraries (ecosis.org / JHU-ASTER-ECOSTRESS / USGS SP07) --
    def _on_online_libraries_clicked(self) -> None:
        if self._store is None:
            return
        if self._online_dialog is None or not self._online_dialog.isVisible():
            # Rebuilt (rather than reused) whenever it isn't already open, so its
            # library-picker dropdowns reflect any libraries created since last time.
            self._online_dialog = OnlineLibrariesDialog(
                self._store.list_libraries(), self._current_library_id, parent=self
            )
            self._online_dialog.importReady.connect(self._on_online_import_ready)
        self._online_dialog.show()
        self._online_dialog.raise_()
        self._online_dialog.activateWindow()

    def _on_online_import_ready(self, result, library_id: int) -> None:
        imported, warnings = 0, list(result.warnings)
        for sample, spectrum in zip(result.samples, result.spectra):
            sample.library_id = library_id
            try:
                saved_sample = self._store.add_sample(sample)
            except sqlite3.IntegrityError:
                warnings.append(f"sample {sample.sample_code!r} already exists in this library, skipped")
                continue
            spectrum.sample_id = saved_sample.id
            self._store.add_spectrum(spectrum)
            imported += 1

        message = f"Imported {imported} spectrum/spectra."
        if warnings:
            shown = warnings[:15]
            message += "\n\nWarnings:\n" + "\n".join(f"- {w}" for w in shown)
            if len(warnings) > len(shown):
                message += f"\n... and {len(warnings) - len(shown)} more"
        QMessageBox.information(self, "Import finished", message)

        self._current_library_id = library_id
        self._refresh_libraries()
        self._reload_table()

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
        seen = {}
        for sample, _spectrum in pairs:
            seen[sample.id] = sample
        self._open_link_wizard(list(seen.values()))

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
        QMessageBox.information(self, "Linked", f"Linked {n_linked} sample(s) to {layer.name()!r}.")
        self._reload_table()

    # -- sensor editor --------------------------------------------------
    def _on_sensors_clicked(self) -> None:
        dlg = SensorProfileEditorDialog(self._store, parent=self)
        dlg.exec()

    def _pick_sensor(self, title: str):
        dlg = SensorProfileEditorDialog(self._store, parent=self)
        dlg.setWindowTitle(title)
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
                "resample, and one whose grid to resample onto."
            )
            return
        dlg = LibraryResampleDialog(libraries, self._store, self._current_library_id, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._refresh_libraries()
            self._reload_table()

    # -- processing actions on selected spectra -----------------------------
    def _on_resample_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        sensor = self._pick_sensor("Choose sensor to resample to")
        if sensor is None:
            return
        created, failed = 0, []
        for sample, spectrum in pairs:
            try:
                new_spectrum = processing.resample_spectrum_to_sensor(spectrum, sensor)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum.sample_id = sample.id
            self._store.add_spectrum(new_spectrum)
            created += 1
        self._finish_processing_action(created, failed)

    def _on_continuum_removal_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        created, failed = 0, []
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
            self._store.add_spectrum(new_spectrum)
            created += 1
        self._finish_processing_action(created, failed)

    def _on_normalize_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        method, ok = QInputDialog.getItem(self, "Normalize", "Method:", ["max", "l2", "minmax", "area"], 0, False)
        if not ok:
            return
        created, failed = 0, []
        for sample, spectrum in pairs:
            w, v = spectrum.as_arrays()
            try:
                normalized = processing.normalize(v, wavelengths_nm=w, method=method)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum = spectrum.replace_values(
                w, normalized, instrument=f"{spectrum.instrument} [normalized:{method}]".strip()
            )
            new_spectrum.sample_id = sample.id
            self._store.add_spectrum(new_spectrum)
            created += 1
        self._finish_processing_action(created, failed)

    def _on_smooth_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        window, ok = QInputDialog.getInt(self, "Savitzky-Golay smoothing", "Window length (odd):", 11, 3, 501, 2)
        if not ok:
            return
        polyorder, ok = QInputDialog.getInt(self, "Savitzky-Golay smoothing", "Polynomial order:", 2, 1, 6, 1)
        if not ok:
            return
        created, failed = 0, []
        for sample, spectrum in pairs:
            try:
                new_spectrum = processing.smooth_spectrum(spectrum, window_length=window, polyorder=polyorder)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum.sample_id = sample.id
            self._store.add_spectrum(new_spectrum)
            created += 1
        self._finish_processing_action(created, failed)

    def _finish_processing_action(self, created: int, failed: list[str]) -> None:
        message = f"Created {created} new spectrum/spectra."
        if failed:
            message += "\n\nSkipped:\n" + "\n".join(f"- {f}" for f in failed[:15])
        QMessageBox.information(self, "Processing finished", message)
        self._refresh_libraries()
        self._reload_table()

    def _on_delete_spectra_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        reply = QMessageBox.question(
            self,
            "Delete spectra",
            f"Delete {len(pairs)} spectrum/spectra? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        for _sample, spectrum in pairs:
            self._store.delete_spectrum(spectrum.id)
        self._refresh_libraries()
        self._reload_table()

    # -- export -----------------------------------------------------------
    def _on_export_library_requested(self) -> None:
        if self._store is None or self._current_library_id is None:
            QMessageBox.information(self, "No library selected", "Select a library first.")
            return
        pairs = self._store.library_pairs(self._current_library_id)
        self._open_export_dialog(pairs)

    def _on_export_selected_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        self._open_export_dialog(pairs)

    def _open_export_dialog(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        if not pairs:
            QMessageBox.information(self, "Nothing to export", "No spectra available to export.")
            return
        dlg = MLExportDialog(pairs, self._store, parent=self)
        dlg.exec()

    # -- add samples to map -------------------------------------------------
    def _on_add_to_map(self) -> None:
        if self._store is None or self._current_library_id is None:
            QMessageBox.information(self, "No library selected", "Select a library first.")
            return
        library = self._store.get_library(self._current_library_id)
        samples = self._store.list_samples(library_id=self._current_library_id)
        try:
            gis_layers.add_samples_layer_to_project(samples, name=f"Spectral samples - {library.name}")
        except ValueError as exc:
            QMessageBox.information(self, "No locations", str(exc))

    # -- pixel picking -------------------------------------------------------
    def _on_pixel_tool_toggled(self, checked: bool) -> None:
        canvas = self._iface.mapCanvas()
        if checked:
            self._pixel_tool = PixelPickMapTool(canvas, self._on_pixel_picked)
            self._pixel_tool.deactivated.connect(self._on_pixel_tool_deactivated)
            canvas.setMapTool(self._pixel_tool)
        elif self._pixel_tool is not None:
            canvas.unsetMapTool(self._pixel_tool)
            self._pixel_tool = None

    def _on_pixel_tool_deactivated(self) -> None:
        self._pixel_tool = None
        self.pixel_button.blockSignals(True)
        self.pixel_button.setChecked(False)
        self.pixel_button.blockSignals(False)

    def _on_pixel_picked(self, point) -> None:
        layer = self._iface.activeLayer()
        if not isinstance(layer, QgsRasterLayer):
            QMessageBox.information(self, "No raster selected", "Select a raster layer in the Layers panel first.")
            return

        try:
            spectrum = extract_pixel_spectrum(layer, point)
        except ValueError:
            sensor = self._pick_sensor(f"{layer.bandCount()}-band raster has no wavelength metadata — choose a sensor")
            if sensor is None:
                return
            try:
                spectrum = extract_pixel_spectrum(layer, point, sensor=sensor)
            except ValueError as exc:
                QMessageBox.warning(self, "Extraction failed", str(exc))
                return

        if self._current_library_id is None:
            QMessageBox.information(self, "No library selected", "Select a library to compare this pixel against.")
            return

        self._last_pixel_spectrum = spectrum
        pairs = self._store.library_pairs(self._current_library_id)
        metric = "spectral_angle_deg"
        query_w, query_v = spectrum.as_arrays()
        task = RankLibraryTask(query_w, query_v, pairs, metric=metric, top_n=25)
        task.taskCompleted.connect(lambda: self._on_ranking_finished(task, metric))
        self._rank_task = task
        QgsApplication.taskManager().addTask(task)

    def _on_ranking_finished(self, task: RankLibraryTask, metric: str) -> None:
        if self._last_pixel_spectrum is None:
            return
        w, v = self._last_pixel_spectrum.as_arrays()
        self.plot_panel.show_pixel_comparison(w, v, task.ranked, metric_label=metric)
        self._rank_task = None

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
        if self._pixel_tool is not None:
            self._iface.mapCanvas().unsetMapTool(self._pixel_tool)
        super().closeEvent(event)

    def shutdown(self) -> None:
        """Real teardown, called once from ``plugin.py``'s ``unload()`` —
        unlike :meth:`closeEvent`, which fires on every dock close/hide and
        must not touch the store (see its docstring)."""

        if self._pixel_tool is not None:
            self._iface.mapCanvas().unsetMapTool(self._pixel_tool)
        if self._online_dialog is not None:
            self._online_dialog.close()
        if self._store is not None:
            self._store.close()
            self._store = None
