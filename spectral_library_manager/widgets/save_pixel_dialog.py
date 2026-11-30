"""Save a picked image pixel (and optionally the pinned ones) as samples
in a library: for building image endmember and training libraries straight
from imagery. The location is stored as WGS84 longitude/latitude, so the
samples can be shown on the map and exported with coordinates. The sample
type is pre-selected from a transparent spectral-index rule (see
:func:`core.indices.suggest_sample_type`) and can always be changed."""

from __future__ import annotations

import re
from typing import Callable

from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from ..core import indices
from ..core.models import SAMPLE_TYPES, Library
from . import theme
from .library_picker import LibraryPicker


def default_sample_code(layer_name: str, row: int | None, col: int | None) -> str:
    stem = re.sub(r"[^A-Za-z0-9]+", "_", layer_name).strip("_")[:24] or "pixel"
    if row is None or col is None:
        return f"px_{stem}"
    return f"px_{stem}_r{row + 1}_c{col + 1}"


class SavePixelDialog(QDialog):
    def __init__(
        self,
        reading,
        libraries: list[Library],
        selected_library_id: int | None,
        *,
        n_pins: int = 0,
        create_library: Callable[[str], Library] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Save pixel spectrum to a library")
        theme.apply_stylesheet(self)
        from .help_assistant import install_context_help

        install_context_help(self, "save_pixel")
        self.resize(480, 420)
        layout = QVBoxLayout(self)

        intro = QLabel(
            "Stores the picked spectrum as a new sample, with its location, so it can be plotted, compared, "
            "mapped and exported like any measured spectrum."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.library_picker = LibraryPicker(libraries, selected_library_id, create_library=create_library)
        self.library_picker.combo.setToolTip("The library the pixel spectrum is added to")
        form.addRow("Library", self.library_picker)
        pos = reading.position
        self.code_edit = QLineEdit(default_sample_code(reading.source.label, pos.row if pos else None, pos.col if pos else None))
        self.code_edit.setToolTip("A unique code for the new sample")
        form.addRow("Sample code", self.code_edit)

        self.type_combo = QComboBox()
        for t in sorted(SAMPLE_TYPES):
            self.type_combo.addItem(t.replace("_", " ").title(), t)
        w, v = reading.spectrum.as_arrays()
        suggested, reason = indices.suggest_sample_type(w, v)
        idx = self.type_combo.findData(suggested)
        if idx >= 0:
            self.type_combo.setCurrentIndex(idx)
        form.addRow("Sample type", self.type_combo)
        hint = QLabel(f"Suggested from the spectrum: {reason}.")
        hint.setObjectName("FieldHint")
        hint.setWordWrap(True)
        form.addRow("", hint)

        if reading.lonlat:
            lon, lat = reading.lonlat
            location = f"{lat:.6f}, {lon:.6f} (lat, lon WGS84)"
        else:
            location = "unknown (the layer has no valid CRS)"
        form.addRow("Location", QLabel(location))
        self.notes_edit = QPlainTextEdit()
        notes = [reading.title, reading.source.summary()]
        if reading.window > 1:
            notes.append(f"{reading.window}×{reading.window} window mean of {reading.n_pixels} pixels")
        self.notes_edit.setPlainText("\n".join(notes))
        self.notes_edit.setMaximumHeight(90)
        form.addRow("Notes", self.notes_edit)
        layout.addLayout(form)

        self.include_pins = QCheckBox(f"Also save the {n_pins} pinned pixel{'s' if n_pins != 1 else ''} (codes get a suffix)")
        self._n_pins = n_pins
        self.include_pins.setVisible(n_pins > 0)
        layout.addWidget(self.include_pins)

        self.error_label = QLabel("")
        self.error_label.setObjectName("FieldHint")
        layout.addWidget(self.error_label)
        layout.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.save_button = QPushButton(theme.icon("save-white"), "Save")
        self.save_button.setObjectName("PrimaryButton")
        self.save_button.setDefault(True)
        buttons.addButton(self.save_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.save_button.clicked.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_save(self) -> None:
        if self.library_picker.library_id() is None:
            self.error_label.setText("Choose a library, or create one with New….")
            return
        if not self.code_edit.text().strip():
            self.error_label.setText("Enter a sample code.")
            return
        self.accept()

    def library_id(self) -> int | None:
        return self.library_picker.library_id()

    def sample_code(self) -> str:
        return self.code_edit.text().strip()

    def sample_type(self) -> str:
        return self.type_combo.currentData()

    def notes(self) -> str:
        return self.notes_edit.toPlainText().strip()

    def save_pins(self) -> bool:
        return self._n_pins > 0 and self.include_pins.isChecked()
