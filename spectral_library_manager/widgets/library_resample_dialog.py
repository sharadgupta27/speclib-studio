"""Resample every spectrum in one library onto another library's (or one of
its reference spectra's) native wavelength grid — for direct cross-library
comparison when two libraries were measured on different instruments."""

from __future__ import annotations

import sqlite3

from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

from ..core import processing
from ..core.db import SpectralLibraryStore
from ..core.models import Library, Sample
from . import theme


class LibraryResampleDialog(QDialog):
    def __init__(
        self, libraries: list[Library], store: SpectralLibraryStore, source_library_id: int | None = None, parent=None
    ):
        super().__init__(parent)
        self.setWindowTitle("Resample library to another library's grid")
        theme.apply_stylesheet(self)
        self.resize(480, 320)
        self._store = store
        self._libraries = libraries

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                "Every spectrum in the source library is linearly interpolated onto the "
                "target's wavelength grid and saved as new spectra — the originals are untouched."
            )
        )

        form = QFormLayout()
        self.source_combo = QComboBox()
        for lib in libraries:
            self.source_combo.addItem(lib.name, lib.id)
        if source_library_id is not None:
            idx = self.source_combo.findData(source_library_id)
            if idx >= 0:
                self.source_combo.setCurrentIndex(idx)
        form.addRow("Source library", self.source_combo)

        self.target_library_combo = QComboBox()
        for lib in libraries:
            self.target_library_combo.addItem(lib.name, lib.id)
        self.target_library_combo.currentIndexChanged.connect(self._reload_target_spectra)
        form.addRow("Target library", self.target_library_combo)

        self.target_spectrum_combo = QComboBox()
        self.target_spectrum_combo.currentIndexChanged.connect(self._update_grid_preview)
        form.addRow("Target reference spectrum", self.target_spectrum_combo)

        self.grid_preview_label = QLabel("")
        form.addRow("", self.grid_preview_label)
        layout.addLayout(form)

        self.new_library_radio = QRadioButton("Save into a new library:")
        self.new_library_radio.setChecked(True)
        self.new_library_name_edit = QLineEdit()
        self.same_library_radio = QRadioButton("Save alongside the originals in the source library")
        layout.addWidget(self.new_library_radio)
        layout.addWidget(self.new_library_name_edit)
        layout.addWidget(self.same_library_radio)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.resample_button = QPushButton(theme.icon("resample-white"), "Resample")
        self.resample_button.setObjectName("PrimaryButton")
        self.button_box.addButton(self.resample_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.resample_button.clicked.connect(self._do_resample)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

        self._reload_target_spectra()

    def _reload_target_spectra(self) -> None:
        self.target_spectrum_combo.clear()
        target_id = self.target_library_combo.currentData()
        if target_id is None:
            return
        for sample, spectrum in self._store.library_pairs(target_id):
            self.target_spectrum_combo.addItem(f"{sample.sample_code} ({spectrum.n_bands} bands)", spectrum)
        self._update_grid_preview()

    def _update_grid_preview(self) -> None:
        spectrum = self.target_spectrum_combo.currentData()
        if spectrum is None:
            self.grid_preview_label.setText("(target library has no spectra)")
            return
        lo, hi = spectrum.wavelength_range_nm
        self.grid_preview_label.setText(f"Grid: {spectrum.n_bands} bands, {lo:.0f}-{hi:.0f} nm")

    def _do_resample(self) -> None:
        source_id = self.source_combo.currentData()
        target_spectrum = self.target_spectrum_combo.currentData()
        if source_id is None or target_spectrum is None:
            self.status_label.setText("Choose a source library and a target reference spectrum first.")
            return

        source_pairs = self._store.library_pairs(source_id)
        if not source_pairs:
            self.status_label.setText("The source library has no spectra to resample.")
            return

        resampled = processing.resample_pairs_to_grid(source_pairs, target_spectrum.wavelengths_nm)

        if self.new_library_radio.isChecked():
            name = self.new_library_name_edit.text().strip()
            if not name:
                self.status_label.setText("Enter a name for the new library.")
                return
            try:
                new_library = self._store.create_library(
                    name, f"Resampled from {self.source_combo.currentText()!r} onto the target grid."
                )
            except sqlite3.IntegrityError:
                self.status_label.setText(f"A library named {name!r} already exists.")
                return

            saved, skipped = 0, 0
            for sample, new_spectrum in resampled:
                new_sample = Sample(
                    id=None,
                    library_id=new_library.id,
                    sample_code=sample.sample_code,
                    sample_type=sample.sample_type,
                    collected_at=sample.collected_at,
                    longitude=sample.longitude,
                    latitude=sample.latitude,
                    layer_id=sample.layer_id,
                    feature_fid=sample.feature_fid,
                    notes=sample.notes,
                    metadata=dict(sample.metadata),
                )
                try:
                    saved_sample = self._store.add_sample(new_sample)
                except sqlite3.IntegrityError:
                    skipped += 1
                    continue
                new_spectrum.sample_id = saved_sample.id
                self._store.add_spectrum(new_spectrum)
                saved += 1
            message = f"Resampled {saved} spectrum/spectra into new library {name!r}."
            if skipped:
                message += f" ({skipped} skipped: duplicate sample code)"
        else:
            for sample, new_spectrum in resampled:
                new_spectrum.sample_id = sample.id
                self._store.add_spectrum(new_spectrum)
            message = f"Added {len(resampled)} resampled spectrum/spectra to the source library."

        QMessageBox.information(self, "Resample complete", message)
        self.accept()
