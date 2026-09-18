"""Sensor Profile Editor: view built-in sensors (Sentinel-2, Landsat 8/9,
EnMAP, PRISMA, EMIT), and create/edit/import/export custom band tables —
used both standalone and as a sensor picker for resampling."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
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
    def __init__(self, store: SpectralLibraryStore | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sensor Profile Editor")
        theme.apply_stylesheet(self)
        self.resize(520, 520)
        self._store = store
        self._is_builtin = True

        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Sensor:"))
        self.sensor_combo = QComboBox()
        self._reload_sensor_list()
        self.sensor_combo.currentIndexChanged.connect(self._on_sensor_changed)
        top.addWidget(self.sensor_combo, stretch=1)
        layout.addLayout(top)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        layout.addWidget(self.table, stretch=1)

        row_buttons = QHBoxLayout()
        add_row = QPushButton(theme.icon("plus"), "Add band")
        remove_row = QPushButton(theme.icon("trash"), "Remove band")
        add_row.clicked.connect(self._add_row)
        remove_row.clicked.connect(self._remove_row)
        row_buttons.addWidget(add_row)
        row_buttons.addWidget(remove_row)
        layout.addLayout(row_buttons)

        io_buttons = QHBoxLayout()
        import_button = QPushButton(theme.icon("import"), "Import CSV…")
        export_button = QPushButton(theme.icon("export"), "Export CSV…")
        save_button = QPushButton(theme.icon("plus-white"), "Save as custom sensor…")
        save_button.setObjectName("PrimaryButton")
        delete_button = QPushButton(theme.icon("trash"), "Delete custom sensor")
        delete_button.setObjectName("DangerButton")
        import_button.clicked.connect(self._import_csv)
        export_button.clicked.connect(self._export_csv)
        save_button.clicked.connect(self._save_as_custom)
        delete_button.clicked.connect(self._delete_custom)
        io_buttons.addWidget(import_button)
        io_buttons.addWidget(export_button)
        io_buttons.addWidget(save_button)
        io_buttons.addWidget(delete_button)
        layout.addLayout(io_buttons)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

        if self.sensor_combo.count():
            self._load_sensor_into_table(self.sensor_combo.currentData())

    # -- sensor list / table sync ---------------------------------------
    def _reload_sensor_list(self) -> None:
        self.sensor_combo.blockSignals(True)
        self.sensor_combo.clear()
        for sensor in BUILTIN_SENSORS.values():
            self.sensor_combo.addItem(f"{sensor.label} (built-in)", sensor)
        if self._store is not None:
            for sensor in self._store.list_sensors():
                self.sensor_combo.addItem(f"{sensor.label} (custom)", sensor)
        self.sensor_combo.blockSignals(False)

    def _on_sensor_changed(self, _index: int) -> None:
        self._load_sensor_into_table(self.sensor_combo.currentData())

    def _load_sensor_into_table(self, sensor: SensorProfile) -> None:
        self._is_builtin = sensor.is_builtin
        self.table.setRowCount(sensor.n_bands)
        for row, band in enumerate(sensor.bands):
            self.table.setItem(row, 0, QTableWidgetItem(band.name))
            self.table.setItem(row, 1, QTableWidgetItem(str(band.center_nm)))
            self.table.setItem(row, 2, QTableWidgetItem(str(band.fwhm_nm)))
        self.table.setEnabled(True)

    def _table_rows(self) -> list[tuple[str, float, float]]:
        rows = []
        for r in range(self.table.rowCount()):
            name_item = self.table.item(r, 0)
            center_item = self.table.item(r, 1)
            fwhm_item = self.table.item(r, 2)
            if name_item is None or center_item is None or fwhm_item is None:
                continue
            rows.append((name_item.text(), float(center_item.text()), float(fwhm_item.text())))
        return rows

    # -- row editing ------------------------------------------------------
    def _add_row(self) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(f"band_{row + 1}"))
        self.table.setItem(row, 1, QTableWidgetItem("500.0"))
        self.table.setItem(row, 2, QTableWidgetItem("20.0"))

    def _remove_row(self) -> None:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)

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
        self.table.setRowCount(len(rows))
        for row, (name, center, fwhm) in enumerate(rows):
            self.table.setItem(row, 0, QTableWidgetItem(name))
            self.table.setItem(row, 1, QTableWidgetItem(str(center)))
            self.table.setItem(row, 2, QTableWidgetItem(str(fwhm)))

    def _export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export sensor bands CSV", "", "CSV (*.csv)")
        if not path:
            return
        try:
            rows = self._table_rows()
            sensor = sensor_from_rows("export", "export", rows)
        except ValueError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(sensor_bands_to_csv(sensor))

    # -- custom sensor persistence -----------------------------------------
    def _save_as_custom(self) -> None:
        if self._store is None:
            QMessageBox.information(self, "No library open", "Open or create a library store first.")
            return
        key, ok = QInputDialog.getText(self, "Save custom sensor", "Unique sensor key (e.g. 'my_drone_cam'):")
        if not ok or not key.strip():
            return
        label, ok = QInputDialog.getText(self, "Save custom sensor", "Display label:", text=key)
        if not ok:
            return
        try:
            rows = self._table_rows()
            sensor = sensor_from_rows(key.strip(), label.strip() or key.strip(), rows)
            self._store.add_sensor(sensor)
        except Exception as exc:  # noqa: BLE001 - surfaced directly to the user
            QMessageBox.warning(self, "Save failed", str(exc))
            return
        self._reload_sensor_list()
        idx = self.sensor_combo.findText(f"{sensor.label} (custom)")
        if idx >= 0:
            self.sensor_combo.setCurrentIndex(idx)

    def _delete_custom(self) -> None:
        sensor = self.sensor_combo.currentData()
        if sensor is None or sensor.is_builtin or self._store is None:
            QMessageBox.information(self, "Cannot delete", "Only custom sensors can be deleted.")
            return
        self._store.delete_sensor_by_key(sensor.key)
        self._reload_sensor_list()
        if self.sensor_combo.count():
            self._load_sensor_into_table(self.sensor_combo.currentData())

    def selected_sensor(self) -> SensorProfile:
        rows = self._table_rows()
        base = self.sensor_combo.currentData()
        return sensor_from_rows(base.key if base else "custom", base.label if base else "Custom", rows)
