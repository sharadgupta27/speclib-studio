"""A "target library" chooser shared by every import dialog: a dropdown of
the store's libraries plus a "New…" button, so importing into a fresh store
(or a new campaign) never dead-ends at an empty dropdown."""

from __future__ import annotations

import sqlite3
from typing import Callable

from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import QComboBox, QHBoxLayout, QInputDialog, QMessageBox, QPushButton, QWidget

from ..core.models import Library
from . import theme


class LibraryPicker(QWidget):
    libraryCreated = pyqtSignal(object)  # Library

    def __init__(
        self,
        libraries: list[Library],
        selected_id: int | None = None,
        create_library: Callable[[str], Library] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._create_library = create_library

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.combo = QComboBox()
        self.combo.setMinimumContentsLength(18)
        self.combo.setToolTip("The library the imported spectra are added to")
        for lib in libraries:
            self.combo.addItem(lib.name, lib.id)
        if selected_id is not None:
            idx = self.combo.findData(selected_id)
            if idx >= 0:
                self.combo.setCurrentIndex(idx)
        layout.addWidget(self.combo, stretch=1)

        self.new_button = QPushButton(theme.icon("plus"), "New…")
        self.new_button.setToolTip("Create a new, empty library and import into it")
        self.new_button.setVisible(create_library is not None)
        self.new_button.clicked.connect(self._prompt_new)
        layout.addWidget(self.new_button)

        if self.combo.count() == 0:
            self.combo.setPlaceholderText("No libraries yet — click New…")

    def library_id(self) -> int | None:
        return self.combo.currentData()

    def library_name(self) -> str:
        return self.combo.currentText()

    def count(self) -> int:
        return self.combo.count()

    def _prompt_new(self) -> None:
        name, ok = QInputDialog.getText(self, "New library", "Name of the new library:")
        name = name.strip()
        if not ok or not name:
            return
        try:
            library = self._create_library(name)
        except (sqlite3.IntegrityError, ValueError):
            QMessageBox.warning(self, "Name in use", f"A library named {name!r} already exists.")
            return
        self.combo.addItem(library.name, library.id)
        self.combo.setCurrentIndex(self.combo.count() - 1)
        self.libraryCreated.emit(library)
