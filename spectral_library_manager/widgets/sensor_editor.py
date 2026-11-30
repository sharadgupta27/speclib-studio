"""Sensor profiles dialog, in two modes:

- **manage** (the "Sensor profiles…" tool): browse the built-in sensors
  (Sentinel-2, Landsat 8/9, EnMAP, PRISMA, EMIT) and create, edit,
  import/export or delete custom band tables. Built-ins are read-only;
  "Save as custom…" keeps an edited copy.
- **pick** (whenever an action needs a sensor, e.g. resampling or labelling
  a raster's bands): a read-only chooser, optionally limited to sensors
  with a given band count, with a single "Use this sensor" button.
"""

from __future__ import annotations

import re
import sqlite3

from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core.db import SpectralLibraryStore
from ..core.models import SensorProfile
from ..core.sensors import (
    BUILTIN_SENSORS,
    parse_sensor_bands_csv,
    sensor_bands_to_csv,
    sensor_from_rows,
)
from . import theme

_COLUMNS = ("Band name", "Center (nm)", "FWHM (nm)")


class SensorProfileEditorDialog(QDialog):
    def __init__(
        self,
        store: SpectralLibraryStore | None = None,
        parent=None,
        *,
        pick_mode: bool = False,
        band_count: int | None = None,
        prompt: str = "",
    ):
        super().__init__(parent)
        self.setWindowTitle("Choose a sensor" if pick_mode else "Sensor profiles")
        theme.apply_stylesheet(self)
        from .help_assistant import install_context_help

        install_context_help(self, "sensor_profiles")
        self.resize(560, 540)
        self._store = store
        self._pick_mode = pick_mode
        self._band_count = band_count
        self._dirty = False

        layout = QVBoxLayout(self)
        if prompt:
            prompt_label = QLabel(prompt)
            prompt_label.setWordWrap(True)
            layout.addWidget(prompt_label)

        top = QHBoxLayout()
        top.addWidget(QLabel("Sensor:"))
        self.sensor_combo = QComboBox()
        self._reload_sensor_list()
        self.sensor_combo.currentIndexChanged.connect(self._on_sensor_changed)
        top.addWidget(self.sensor_combo, stretch=1)
        layout.addLayout(top)

        self.info_label = QLabel("")
        self.info_label.setObjectName("FieldHint")
        self.info_label.setWordWrap(True)
        layout.addWidget(self.info_label)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.table, stretch=1)

        if pick_mode:
            self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
            self.use_button = QPushButton(theme.icon("sensor"), "Use this sensor")
            self.use_button.setObjectName("PrimaryButton")
            self.use_button.setDefault(True)
            self.button_box.addButton(self.use_button, QDialogButtonBox.ButtonRole.AcceptRole)
            self.use_button.clicked.connect(self.accept)
            self.button_box.rejected.connect(self.reject)
            self.use_button.setEnabled(self.sensor_combo.count() > 0)
            layout.addWidget(self.button_box)
        else:
            row_buttons = QHBoxLayout()
            self.add_row_button = QPushButton(theme.icon("plus"), "Add band")
            self.remove_row_button = QPushButton(theme.icon("trash"), "Remove band")
            self.add_row_button.clicked.connect(self._add_row)
            self.remove_row_button.clicked.connect(self._remove_row)
            import_button = QPushButton(theme.icon("import"), "Import CSV…")
            import_button.setToolTip("Load a band table from a CSV with columns name, center_nm, fwhm_nm")
            export_button = QPushButton(theme.icon("export"), "Export CSV…")
            import_button.clicked.connect(self._import_csv)
            export_button.clicked.connect(self._export_csv)
            for b in (self.add_row_button, self.remove_row_button, import_button, export_button):
                row_buttons.addWidget(b)
            row_buttons.addStretch(1)
            layout.addLayout(row_buttons)

            bottom = QHBoxLayout()
            self.delete_button = QPushButton(theme.icon("trash"), "Delete custom sensor")
            self.delete_button.setObjectName("DangerButton")
            self.delete_button.clicked.connect(self._delete_custom)
            bottom.addWidget(self.delete_button)
            bottom.addStretch(1)
            self.save_button = QPushButton(theme.icon("plus-white"), "Save as custom sensor…")
            self.save_button.setObjectName("PrimaryButton")
            self.save_button.clicked.connect(self._save_as_custom)
            bottom.addWidget(self.save_button)
            close_button = QPushButton("Close")
            close_button.clicked.connect(self.accept)
            bottom.addWidget(close_button)
            layout.addLayout(bottom)

        if self.sensor_combo.count():
            self._load_sensor_into_table(self.sensor_combo.currentData())
        elif pick_mode:
            self.info_label.setText(
                f"No sensor profile has {band_count} bands. Create one in Tools ▸ Sensor profiles "
                "(e.g. import the band table as CSV), then try again."
            )

    # -- sensor list / table sync ---------------------------------------
    def _all_sensors(self) -> list[SensorProfile]:
        sensors = list(BUILTIN_SENSORS.values())
        if self._store is not None:
            sensors += self._store.list_sensors()
        return sensors

    def _reload_sensor_list(self, select_key: str | None = None) -> None:
        self.sensor_combo.blockSignals(True)
        self.sensor_combo.clear()
        for sensor in self._all_sensors():
            if self._band_count is not None and sensor.n_bands != self._band_count:
                continue
            suffix = "" if sensor.is_builtin else "  (custom)"
            self.sensor_combo.addItem(f"{sensor.label}{suffix}", sensor)
            if sensor.key == select_key:
                self.sensor_combo.setCurrentIndex(self.sensor_combo.count() - 1)
        self.sensor_combo.blockSignals(False)

    def _on_sensor_changed(self, _index: int) -> None:
        sensor = self.sensor_combo.currentData()
        if sensor is not None:
            self._load_sensor_into_table(sensor)

    def _load_sensor_into_table(self, sensor: SensorProfile) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(sensor.n_bands)
        for row, band in enumerate(sensor.bands):
            self.table.setItem(row, 0, QTableWidgetItem(band.name))
            self.table.setItem(row, 1, QTableWidgetItem(f"{band.center_nm:g}"))
            self.table.setItem(row, 2, QTableWidgetItem(f"{band.fwhm_nm:g}"))
        self.table.blockSignals(False)
        self._dirty = False
        lo, hi = min(sensor.centers_nm), max(sensor.centers_nm)
        kind = "Built-in, read-only" if sensor.is_builtin else "Custom (stored in this spectral library store)"
        self.info_label.setText(f"{sensor.n_bands} bands, {lo:.0f}–{hi:.0f} nm · {kind}.")
        if not self._pick_mode:
            editable = not sensor.is_builtin
            self.table.setEditTriggers(
                QAbstractItemView.EditTrigger.AllEditTriggers if editable else QAbstractItemView.EditTrigger.NoEditTriggers
            )
            self.add_row_button.setEnabled(editable)
            self.remove_row_button.setEnabled(editable)
            self.delete_button.setEnabled(editable)
            self.save_button.setText("Save as custom sensor…" if sensor.is_builtin else "Save changes / save as…")
            if sensor.is_builtin:
                self.info_label.setText(self.info_label.text() + " Use “Save as custom sensor…” to make an editable copy.")

    def _on_item_changed(self, _item) -> None:
        self._dirty = True

    def _table_rows(self) -> list[tuple[str, float, float]]:
        """The band table as validated rows; raises ValueError naming the
        offending row on any non-numeric or non-positive entry."""

        rows = []
        for r in range(self.table.rowCount()):
            cells = [self.table.item(r, c) for c in range(3)]
            texts = [c.text().strip() if c is not None else "" for c in cells]
            if not any(texts):
                continue
            try:
                center, fwhm = float(texts[1]), float(texts[2])
            except ValueError:
                raise ValueError(f"row {r + 1}: center and FWHM must be numbers (got {texts[1]!r}, {texts[2]!r})") from None
            if center <= 0 or fwhm <= 0:
                raise ValueError(f"row {r + 1}: center and FWHM must be positive")
            rows.append((texts[0] or f"band_{r + 1}", center, fwhm))
        if not rows:
            raise ValueError("the band table is empty")
        return rows

    # -- row editing ------------------------------------------------------
    def _add_row(self) -> None:
        row = self.table.rowCount()
        last_center = 500.0
        if row:
            try:
                last_center = float(self.table.item(row - 1, 1).text()) + 50.0
            except (AttributeError, ValueError):
                pass
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(f"band_{row + 1}"))
        self.table.setItem(row, 1, QTableWidgetItem(f"{last_center:g}"))
        self.table.setItem(row, 2, QTableWidgetItem("20"))
        self.table.scrollToBottom()

    def _remove_row(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        self._dirty = True

    # -- CSV import/export -------------------------------------------------
    def _import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import sensor bands CSV", "", "CSV (*.csv);;All files (*)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                rows = parse_sensor_bands_csv(fh.read())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Import failed", str(exc))
            return
        # Imported bands are a new, unsaved custom profile.
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
        self.add_row_button.setEnabled(True)
        self.remove_row_button.setEnabled(True)
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for row, (name, center, fwhm) in enumerate(rows):
            self.table.setItem(row, 0, QTableWidgetItem(name))
            self.table.setItem(row, 1, QTableWidgetItem(f"{center:g}"))
            self.table.setItem(row, 2, QTableWidgetItem(f"{fwhm:g}"))
        self.table.blockSignals(False)
        self._dirty = True
        self.info_label.setText(f"Imported {len(rows)} bands: click “Save as custom sensor…” to keep them.")

    def _export_csv(self) -> None:
        try:
            sensor = sensor_from_rows("export", "export", self._table_rows())
        except ValueError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export sensor bands CSV", "", "CSV (*.csv)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(sensor_bands_to_csv(sensor))

    # -- custom sensor persistence -----------------------------------------
    def _save_as_custom(self) -> None:
        if self._store is None:
            QMessageBox.information(self, "No store open", "Open or create a spectral library store first.")
            return
        try:
            rows = self._table_rows()
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot save", str(exc))
            return
        current = self.sensor_combo.currentData()
        default_label = current.label if current is not None and not current.is_builtin else ""
        if current is not None and current.is_builtin:
            default_label = f"{current.label} (custom)"
        label, ok = QInputDialog.getText(self, "Save custom sensor", "Sensor name:", text=default_label)
        label = label.strip()
        if not ok or not label:
            return
        key = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "custom_sensor"
        try:
            sensor = sensor_from_rows(key, label, rows)
            if self._store.get_sensor_by_key(key) is not None:
                reply = QMessageBox.question(
                    self, "Replace sensor?", f"A custom sensor named “{label}” already exists. Replace it?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return
                self._store.delete_sensor_by_key(key)
            self._store.add_sensor(sensor)
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "Save failed", str(exc))
            return
        self._reload_sensor_list(select_key=key)
        self._load_sensor_into_table(self.sensor_combo.currentData())

    def _delete_custom(self) -> None:
        sensor = self.sensor_combo.currentData()
        if sensor is None or sensor.is_builtin or self._store is None:
            return
        reply = QMessageBox.question(
            self, "Delete sensor", f"Delete the custom sensor “{sensor.label}”?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._store.delete_sensor_by_key(sensor.key)
        self._reload_sensor_list()
        if self.sensor_combo.count():
            self._load_sensor_into_table(self.sensor_combo.currentData())

    def selected_sensor(self) -> SensorProfile | None:
        """The chosen sensor. In pick mode this is exactly the listed
        profile; in manage mode it reflects any unsaved table edits."""

        base = self.sensor_combo.currentData()
        if self._pick_mode or not self._dirty:
            return base
        try:
            rows = self._table_rows()
        except ValueError:
            return base
        return sensor_from_rows(base.key if base else "custom", base.label if base else "Custom", rows)
