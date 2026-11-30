"""ML export dialog: builds a metadata + one-column-per-band CSV/Parquet
table from a library (or a selection), optionally simulating a sensor's
bands and class-balancing by sample type."""

from __future__ import annotations

import os

from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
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

_FORMATS = {"csv": ("CSV", ".csv", "CSV (*.csv)"), "parquet": ("Parquet", ".parquet", "Parquet (*.parquet)")}


class MLExportDialog(QDialog):
    def __init__(
        self,
        pairs: list[tuple[Sample, Spectrum]],
        store: SpectralLibraryStore | None = None,
        parent=None,
        default_name: str = "spectra",
    ):
        super().__init__(parent)
        self.setWindowTitle("Export ML dataset")
        theme.apply_stylesheet(self)
        from .help_assistant import install_context_help

        install_context_help(self, "ml_export")
        self.resize(520, 380)
        self._pairs = pairs
        self._counts = class_counts(pairs)

        layout = QVBoxLayout(self)
        summary = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(self._counts.items()))
        intro = QLabel(
            f"<b>{len(pairs)} spectra</b>{': ' + summary if summary else ''}.<br>"
            "One row per spectrum: sample metadata plus one column per band (<i>b_&lt;nm&gt;</i>)."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.grid_combo = QComboBox()
        self.grid_combo.addItem("Keep the native wavelengths (of the first spectrum)", None)
        for sensor in BUILTIN_SENSORS.values():
            self.grid_combo.addItem(f"Simulate {sensor.label}", sensor)
        if store is not None:
            for sensor in store.list_sensors():
                self.grid_combo.addItem(f"Simulate {sensor.label} (custom)", sensor)
        self.grid_combo.setToolTip(
            "Simulate: each spectrum is convolved with the sensor's band response functions, i.e. the table "
            "holds what that sensor would measure: use this to train models for that sensor's imagery."
        )
        form.addRow("Bands", self.grid_combo)

        self.balance_check = QCheckBox("Balance classes (same number of spectra per sample type)")
        self.balance_check.setEnabled(len(self._counts) > 1)
        if len(self._counts) <= 1:
            self.balance_check.setToolTip("Only one sample type is present: nothing to balance")
        form.addRow(self.balance_check)

        self.n_per_class_spin = QSpinBox()
        self.n_per_class_spin.setRange(0, 1_000_000)
        self.n_per_class_spin.setSpecialValueText("size of the smallest class")
        self.n_per_class_spin.setEnabled(False)
        self.n_per_class_spin.setToolTip("Classes smaller than this keep all their spectra")
        form.addRow("Spectra per class", self.n_per_class_spin)
        self.balance_check.toggled.connect(self.n_per_class_spin.setEnabled)
        self.balance_check.toggled.connect(self._update_summary)
        self.n_per_class_spin.valueChanged.connect(self._update_summary)

        self.format_combo = QComboBox()
        for key, (label, _ext, _filter) in _FORMATS.items():
            self.format_combo.addItem(label, key)
        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        form.addRow("Format", self.format_combo)

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(os.path.join(os.path.expanduser("~"), f"{_safe_filename(default_name)}.csv"))
        browse_button = QPushButton(theme.icon("folder-open"), "Browse…")
        browse_button.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, stretch=1)
        path_row.addWidget(browse_button)
        form.addRow("Save to", path_row)
        layout.addLayout(form)

        self.status_label = QLabel("")
        self.status_label.setObjectName("FieldHint")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.export_button = QPushButton(theme.icon("export-white"), "Export")
        self.export_button.setObjectName("PrimaryButton")
        self.export_button.setDefault(True)
        self.button_box.addButton(self.export_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.export_button.clicked.connect(self._do_export)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)
        self.export_button.setEnabled(bool(pairs))
        self._update_summary()

    def _rows_after_balancing(self) -> int:
        if not self.balance_check.isChecked() or not self._counts:
            return len(self._pairs)
        target = self.n_per_class_spin.value() or min(self._counts.values())
        return sum(min(target, n) for n in self._counts.values())

    def _update_summary(self, *_args) -> None:
        if not self._pairs:
            self.status_label.setText("Nothing to export.")
            return
        self.status_label.setText(f"Will write {self._rows_after_balancing()} rows.")

    def _on_format_changed(self, _index: int) -> None:
        ext = _FORMATS[self.format_combo.currentData()][1]
        path = self.path_edit.text().strip()
        if path:
            self.path_edit.setText(os.path.splitext(path)[0] + ext)

    def _browse(self) -> None:
        _label, ext, filt = _FORMATS[self.format_combo.currentData()]
        path, _ = QFileDialog.getSaveFileName(self, "Export dataset", self.path_edit.text(), filt)
        if path:
            if not path.lower().endswith(ext):
                path += ext
            self.path_edit.setText(path)

    def _do_export(self) -> None:
        if not self._pairs:
            self.status_label.setText("No spectra to export.")
            return
        path = self.path_edit.text().strip()
        if not path:
            self.status_label.setText("Choose where to save the file first.")
            return
        ext = _FORMATS[self.format_combo.currentData()][1]
        if not path.lower().endswith(ext):
            path += ext
        if not os.path.isdir(os.path.dirname(os.path.abspath(path))):
            self.status_label.setText("That folder does not exist.")
            return

        pairs = self._pairs
        if self.balance_check.isChecked():
            n = self.n_per_class_spin.value() or None
            pairs = balanced_sample(pairs, n_per_class=n, random_state=0)
            if not pairs:
                self.status_label.setText("Balanced sampling produced an empty dataset.")
                return

        try:
            df = build_ml_table(pairs, sensor=self.grid_combo.currentData())
            if self.format_combo.currentData() == "csv":
                export_csv(df, path)
            else:
                export_parquet(df, path)
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return

        n_bands = sum(1 for c in df.columns if c.startswith("b_"))
        QMessageBox.information(self, "Export complete", f"Wrote {len(df)} rows × {n_bands} bands to:\n{path}")
        self.accept()


def _safe_filename(name: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).strip()
    return cleaned.replace(" ", "_") or "spectra"
