"""Left panel: the list of spectral libraries (with sample counts) and a
sample-type filter — the plan's "list of spectral libraries and sample
groups"."""

from __future__ import annotations

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import theme
from ..core.models import SAMPLE_TYPES, Library

_ALL_TYPES = "All sample types"


class LibraryPanel(QWidget):
    librarySelected = pyqtSignal(object)  # int library_id, or None
    newLibraryRequested = pyqtSignal(str, str)  # name, description
    deleteLibraryRequested = pyqtSignal(int)
    quickStartRequested = pyqtSignal()
    sampleTypeFilterChanged = pyqtSignal(object)  # str sample_type, or None

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        header = QFrame()
        header.setObjectName("PanelHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        icon_label = QLabel()
        icon_label.setPixmap(theme.icon("library-stack").pixmap(16, 16))
        header_layout.addWidget(icon_label)
        title = QLabel("Libraries")
        title.setObjectName("PanelHeaderTitle")
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        layout.addWidget(header)

        self.list_widget = QListWidget()
        self.list_widget.setToolTip("Select a library to browse its spectra")
        self.list_widget.currentItemChanged.connect(self._on_current_changed)
        layout.addWidget(self.list_widget, stretch=1)

        buttons = QHBoxLayout()
        self.new_button = QPushButton(theme.icon("plus"), "New…")
        self.new_button.setToolTip("Create a new, empty library in this store")
        self.delete_button = QPushButton(theme.icon("trash"), "Delete")
        self.delete_button.setObjectName("DangerButton")
        self.delete_button.setToolTip("Delete the selected library and everything in it")
        self.new_button.clicked.connect(self._prompt_new_library)
        self.delete_button.clicked.connect(self._prompt_delete_library)
        buttons.addWidget(self.new_button)
        buttons.addWidget(self.delete_button)
        layout.addLayout(buttons)

        self.quick_start_button = QPushButton(theme.icon("leaf"), "Add soil & vegetation quick-start examples")
        self.quick_start_button.setToolTip("Add a ready-made library of physically-plausible soil and vegetation spectra")
        self.quick_start_button.clicked.connect(self.quickStartRequested.emit)
        layout.addWidget(self.quick_start_button)

        layout.addWidget(QLabel("Filter by sample type"))
        self.type_filter = QComboBox()
        self.type_filter.addItem(_ALL_TYPES)
        for t in sorted(SAMPLE_TYPES):
            self.type_filter.addItem(t.replace("_", " ").title(), t)
        self.type_filter.currentIndexChanged.connect(self._on_filter_changed)
        layout.addWidget(self.type_filter)

    def refresh(self, libraries: list[Library], counts: dict[int, int]) -> None:
        previously_selected = self.selected_library_id()
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for library in libraries:
            n = counts.get(library.id, 0)
            item = QListWidgetItem(f"{library.name}  ({n})")
            item.setData(Qt.ItemDataRole.UserRole, library.id)
            item.setToolTip(library.description or library.name)
            self.list_widget.addItem(item)
            if library.id == previously_selected:
                self.list_widget.setCurrentItem(item)
        self.list_widget.blockSignals(False)
        if self.list_widget.currentItem() is None and self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)

    def selected_library_id(self) -> int | None:
        item = self.list_widget.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def selected_sample_type(self) -> str | None:
        return self.type_filter.currentData()

    def set_enabled(self, enabled: bool) -> None:
        self.setEnabled(enabled)

    def _on_current_changed(self, current, _previous) -> None:
        library_id = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        self.librarySelected.emit(library_id)

    def _on_filter_changed(self, _index: int) -> None:
        self.sampleTypeFilterChanged.emit(self.type_filter.currentData())

    def _prompt_new_library(self) -> None:
        name, ok = QInputDialog.getText(self, "New library", "Library name:")
        if not ok or not name.strip():
            return
        description, _ok = QInputDialog.getText(self, "New library", "Description (optional):")
        self.newLibraryRequested.emit(name.strip(), description.strip())

    def _prompt_delete_library(self) -> None:
        library_id = self.selected_library_id()
        if library_id is None:
            return
        item = self.list_widget.currentItem()
        reply = QMessageBox.question(
            self,
            "Delete library",
            f"Delete {item.text()!r} and every sample/spectrum it contains? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.deleteLibraryRequested.emit(library_id)
