"""Left panel: the list of spectral libraries in the open store, with their
sample counts, plus create/delete — and, while the store is still empty, a
one-click way to add example soil & vegetation spectra."""

from __future__ import annotations

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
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

from ..core.models import Library
from . import theme


class LibraryPanel(QWidget):
    librarySelected = pyqtSignal(object)  # int library_id, or None
    newLibraryRequested = pyqtSignal(str, str)  # name, description
    deleteLibraryRequested = pyqtSignal(int)
    quickStartRequested = pyqtSignal()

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

        self.empty_hint = QLabel(
            "This store has no libraries yet. Create one, import files "
            "(they can go into a new library), or start with the examples:"
        )
        self.empty_hint.setObjectName("FieldHint")
        self.empty_hint.setWordWrap(True)
        layout.addWidget(self.empty_hint)
        self.quick_start_button = QPushButton(theme.icon("leaf"), "Add example spectra")
        self.quick_start_button.setToolTip(
            "Adds a small library of synthetic, physically-plausible soil and vegetation spectra to explore with"
        )
        self.quick_start_button.clicked.connect(self.quickStartRequested.emit)
        layout.addWidget(self.quick_start_button)

        buttons = QHBoxLayout()
        self.new_button = QPushButton(theme.icon("plus"), "New…")
        self.new_button.setToolTip("Create a new, empty library in this store")
        self.delete_button = QPushButton(theme.icon("trash"), "Delete…")
        self.delete_button.setObjectName("DangerButton")
        self.delete_button.setToolTip("Delete the selected library and every sample and spectrum in it")
        self.new_button.clicked.connect(self._prompt_new_library)
        self.delete_button.clicked.connect(self._prompt_delete_library)
        buttons.addWidget(self.new_button)
        buttons.addWidget(self.delete_button)
        layout.addLayout(buttons)
        self._update_empty_state()

    def refresh(self, libraries: list[Library], counts: dict[int, int], select_id: int | None = None) -> None:
        """Repopulates the list, keeping (or moving to ``select_id``) the
        selection. Emits :attr:`librarySelected` only if the selected
        library actually changed."""

        previously_selected = self.selected_library_id()
        wanted = select_id if select_id is not None else previously_selected
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for library in libraries:
            n = counts.get(library.id, 0)
            item = QListWidgetItem(f"{library.name}\n{n} sample{'s' if n != 1 else ''}")
            item.setData(Qt.ItemDataRole.UserRole, library.id)
            item.setToolTip(library.description or library.name)
            self.list_widget.addItem(item)
            if library.id == wanted:
                self.list_widget.setCurrentItem(item)
        if self.list_widget.currentItem() is None and self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)
        self.list_widget.blockSignals(False)
        self._update_empty_state()
        if self.selected_library_id() != previously_selected:
            self.librarySelected.emit(self.selected_library_id())

    def select_library(self, library_id: int | None) -> None:
        for i in range(self.list_widget.count()):
            if self.list_widget.item(i).data(Qt.ItemDataRole.UserRole) == library_id:
                self.list_widget.setCurrentRow(i)
                return

    def selected_library_id(self) -> int | None:
        item = self.list_widget.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def selected_library_name(self) -> str:
        item = self.list_widget.currentItem()
        return item.text().split("\n")[0] if item is not None else ""

    def _update_empty_state(self) -> None:
        empty = self.list_widget.count() == 0
        self.empty_hint.setVisible(empty)
        self.quick_start_button.setVisible(empty)
        self.delete_button.setEnabled(not empty)

    def _on_current_changed(self, current, _previous) -> None:
        library_id = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        self.librarySelected.emit(library_id)

    def _prompt_new_library(self) -> None:
        name, ok = QInputDialog.getText(self, "New library", "Library name (e.g. field campaign or site):")
        if not ok or not name.strip():
            return
        description, _ok = QInputDialog.getText(self, "New library", "Description (optional):")
        self.newLibraryRequested.emit(name.strip(), description.strip())

    def _prompt_delete_library(self) -> None:
        library_id = self.selected_library_id()
        if library_id is None:
            return
        name = self.selected_library_name()
        reply = QMessageBox.question(
            self,
            "Delete library",
            f"Delete the library “{name}” and every sample and spectrum it contains?\n\nThis cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.deleteLibraryRequested.emit(library_id)
