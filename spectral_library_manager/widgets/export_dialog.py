"""ML export dialog: builds a metadata + reflectance-column CSV/Parquet
table from a library, with optional class-balanced sampling."""

from __future__ import annotations

import numpy as np
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..core.db import SpectralLibraryStore
from ..core.exporters import balanced_sample, build_ml_table, class_counts, export_csv, export_parquet
from ..core.models import Sample, Spectrum
from ..core.sensors import BUILTIN_SENSORS
from . import theme


class MLExportDialog(QDialog):
    def __init__(self, pairs: list[tuple[Sample, Spectrum]], store: SpectralLibraryStore | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export ML dataset")
        theme.apply_stylesheet(self)
        self.resize(480, 360)
        self._pairs = pairs

        layout = QVBoxLayout(self)
        counts = class_counts(pairs)
        summary = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
        layout.addWidget(QLabel(f"{len(pairs)} spectra available — {summary}"))

        form = QFormLayout()

        self.grid_combo = QComboBox()
        self.grid_combo.addItem("Native (first spectrum's own grid)", None)
        for sensor in BUILTIN_SENSORS.values():
            self.grid_combo.addItem(f"Resample to {sensor.label}", sensor)
        if store is not None:
            for sensor in store.list_sensors():
                self.grid_combo.addItem(f"Resample to {sensor.label} (custom)", sensor)
        form.addRow("Wavelength grid", self.grid_combo)

        self.balance_check = QCheckBox("Class-balance by sample type")
        form.addRow(self.balance_check)

        self.n_per_class_spin = QSpinBox()
        self.n_per_class_spin.setRange(0, 100000)
        self.n_per_class_spin.setSpecialValueText("Smallest class")
        form.addRow("Examples per class (0 = smallest class)", self.n_per_class_spin)

        self.format_combo = QComboBox()
        self.format_combo.addItem("CSV", "csv")
        self.format_combo.addItem("Parquet", "parquet")
        form.addRow("Format", self.format_combo)

        self.path_edit = QLineEdit()
        browse_button = QPushButton(theme.icon("folder-open"), "Browse…")
        browse_button.clicked.connect(self._browse)
        form.addRow("Output file", self.path_edit)
        form.addRow("", browse_button)

        layout.addLayout(form)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.export_button = QPushButton(theme.icon("export-white"), "Export")
        self.export_button.setObjectName("PrimaryButton")
        self.button_box.addButton(self.export_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.export_button.clicked.connect(self._do_export)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def _browse(self) -> None:
        fmt = self.format_combo.currentData()
        filt = "CSV (*.csv)" if fmt == "csv" else "Parquet (*.parquet)"
        path, _ = QFileDialog.getSaveFileName(self, "Export dataset", "", filt)
        if path:
            self.path_edit.setText(path)

    def _do_export(self) -> None:
        if not self._pairs:
            self.status_label.setText("No spectra to export.")
            return
        path = self.path_edit.text().strip()
        if not path:
            self.status_label.setText("Choose an output file first.")
            return

        pairs = self._pairs
        if self.balance_check.isChecked():
            n = self.n_per_class_spin.value() or None
            pairs = balanced_sample(pairs, n_per_class=n, random_state=0)
            if not pairs:
                self.status_label.setText("Balanced sampling produced an empty dataset.")
                return

        sensor = self.grid_combo.currentData()
        wavelengths = np.asarray(sensor.centers_nm) if sensor is not None else None

        try:
            df = build_ml_table(pairs, wavelengths_nm=wavelengths)
            if self.format_combo.currentData() == "csv":
                export_csv(df, path)
            else:
                export_parquet(df, path)
        except (ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return

        QMessageBox.information(self, "Export complete", f"Wrote {len(df)} rows to:\n{path}")
        self.accept()
