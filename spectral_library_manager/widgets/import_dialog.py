"""The import dialog: drop or pick files (generic CSV/TSV, ENVI ``.hdr`` +
binary, or ASD text exports), choose the target library, and import in the
background. Units (nm vs um, percent vs fraction) are detected from the
data by default, so the common case needs no settings at all."""

from __future__ import annotations

import os
from typing import Callable

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from ..core.importers import SUPPORTED_EXTENSIONS, ImportDefaults
from ..core.models import SAMPLE_TYPES, VALUE_TYPES, Library
from ..gis.tasks import ImportFilesTask
from . import theme
from .library_picker import LibraryPicker

_FILE_FILTER = (
    "Spectral files (*.csv *.tsv *.txt *.hdr);;ENVI spectral library header (*.hdr);;"
    "CSV / TSV / ASD text export (*.csv *.tsv *.txt);;All files (*)"
)
_FORMAT_LABELS = {".hdr": "ENVI library", ".csv": "CSV", ".tsv": "TSV", ".txt": "Text / ASD export"}


class _DropList(QListWidget):
    """File list that also accepts files dragged from the OS file manager."""

    filesDropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class ImportDialog(QDialog):
    importCompleted = pyqtSignal(dict, dict, int)  # {path: ImportResult}, {path: error}, library_id

    def __init__(
        self,
        libraries: list[Library],
        default_library_id: int | None,
        parent=None,
        create_library: Callable[[str], Library] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Import spectra from files")
        theme.apply_stylesheet(self)
        from .help_assistant import install_context_help

        install_context_help(self, "import_files")
        self.resize(600, 540)
        self._task: ImportFilesTask | None = None

        layout = QVBoxLayout(self)

        intro = QLabel(
            "<b>1.</b> Add files: CSV/TSV (one spectrum, or a wavelength column plus one column per "
            "sample), ENVI spectral libraries (<i>.hdr</i> with its <i>.sli</i>), or ASD ViewSpecPro text "
            "exports. You can also drag files onto the list."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.file_list = _DropList()
        self.file_list.setToolTip("Drop spectral files here, or use “Add files…”")
        self.file_list.filesDropped.connect(self._add_paths)
        layout.addWidget(self.file_list, stretch=1)

        file_buttons = QHBoxLayout()
        add_button = QPushButton(theme.icon("folder-open"), "Add files…")
        self.remove_button = QPushButton(theme.icon("trash"), "Remove")
        self.remove_button.setEnabled(False)
        add_button.clicked.connect(self._add_files)
        self.remove_button.clicked.connect(self._remove_selected)
        self.file_list.itemSelectionChanged.connect(
            lambda: self.remove_button.setEnabled(bool(self.file_list.selectedItems()))
        )
        file_buttons.addWidget(add_button)
        file_buttons.addWidget(self.remove_button)
        file_buttons.addStretch(1)
        layout.addLayout(file_buttons)

        target = QFormLayout()
        target.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.library_picker = LibraryPicker(libraries, default_library_id, create_library)
        self.library_combo = self.library_picker.combo
        target.addRow("<b>2.</b> Into library", self.library_picker)
        self.sample_type_combo = QComboBox()
        for t in sorted(SAMPLE_TYPES):
            self.sample_type_combo.addItem(t.replace("_", " ").title(), t)
        self.sample_type_combo.setCurrentIndex(self.sample_type_combo.findData("other"))
        self.sample_type_combo.setToolTip("Applied to every imported sample; used for colouring, filtering and ML labels")
        target.addRow("Sample type", self.sample_type_combo)
        layout.addLayout(target)

        options = QGroupBox("Optional: only if auto-detection gets it wrong")
        options_form = QFormLayout(options)
        self.unit_combo = QComboBox()
        self.unit_combo.addItem("Detect automatically", "auto")
        self.unit_combo.addItem("Nanometres (nm)", "nm")
        self.unit_combo.addItem("Micrometres (µm)", "um")
        self.unit_combo.setToolTip(
            "Automatic: wavelengths below 30 are read as micrometres. Percent reflectance (0-100) is "
            "always converted to fractions (0-1)."
        )
        options_form.addRow("Wavelength unit", self.unit_combo)
        self.value_type_combo = QComboBox()
        for t in sorted(VALUE_TYPES):
            self.value_type_combo.addItem(t.title(), t)
        self.value_type_combo.setCurrentIndex(self.value_type_combo.findData("reflectance"))
        options_form.addRow("Measured quantity", self.value_type_combo)
        self.instrument_edit = QLineEdit()
        self.instrument_edit.setPlaceholderText("e.g. ASD FieldSpec 4 (used when the file doesn't say)")
        options_form.addRow("Instrument", self.instrument_edit)
        self.illumination_edit = QLineEdit()
        self.illumination_edit.setPlaceholderText("e.g. contact probe, sunlight, lamp")
        options_form.addRow("Illumination", self.illumination_edit)
        layout.addWidget(options)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.import_button = QPushButton(theme.icon("import-white"), "Import")
        self.import_button.setObjectName("PrimaryButton")
        self.import_button.setDefault(True)
        self.button_box.addButton(self.import_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.import_button.clicked.connect(self._start_import)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)
        self._update_import_button()

    # -- file list -----------------------------------------------------------
    def _add_files(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(self, "Select spectral files", "", _FILE_FILTER)
        self._add_paths(paths)

    def _add_paths(self, paths: list[str]) -> None:
        existing = set(self._paths())
        skipped = []
        for path in paths:
            ext = os.path.splitext(path)[1].lower()
            if ext in (".sli", ".esl"):
                # The user picked the ENVI binary: import via its header instead.
                hdr = os.path.splitext(path)[0] + ".hdr"
                if os.path.isfile(hdr):
                    path, ext = hdr, ".hdr"
            if ext not in SUPPORTED_EXTENSIONS or not os.path.isfile(path):
                skipped.append(os.path.basename(path))
                continue
            if path in existing:
                continue
            existing.add(path)
            item = QListWidgetItem(f"{os.path.basename(path)}: {_FORMAT_LABELS.get(ext, ext)}")
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            self.file_list.addItem(item)
        if skipped:
            self.status_label.setText(
                "Not a supported spectral file (use .csv, .tsv, .txt or an ENVI .hdr): " + ", ".join(skipped)
            )
        self._update_import_button()

    def _remove_selected(self) -> None:
        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))
        self._update_import_button()

    def _paths(self) -> list[str]:
        return [self.file_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.file_list.count())]

    def _update_import_button(self) -> None:
        n = self.file_list.count()
        self.import_button.setText(f"Import {n} file{'s' if n != 1 else ''}" if n else "Import")
        self.import_button.setEnabled(n > 0 and self._task is None)

    # -- import --------------------------------------------------------------
    def _start_import(self) -> None:
        paths = self._paths()
        if not paths:
            self.status_label.setText("Add at least one file first.")
            return
        library_id = self.library_picker.library_id()
        if library_id is None:
            self.status_label.setText("Choose a target library first (or create one with “New…”).")
            return

        defaults = ImportDefaults(
            library_id=library_id,
            sample_type=self.sample_type_combo.currentData(),
            value_type=self.value_type_combo.currentData(),
            instrument=self.instrument_edit.text().strip(),
            illumination=self.illumination_edit.text().strip(),
            wavelength_unit=self.unit_combo.currentData(),
        )

        self.import_button.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 100)
        self.status_label.setText(f"Reading {len(paths)} file(s)…")

        task = ImportFilesTask(paths, defaults)
        task.progressChanged.connect(lambda p: self.progress_bar.setValue(int(p)))
        task.taskCompleted.connect(lambda: self._on_finished(task, library_id))
        task.taskTerminated.connect(lambda: self._on_terminated(task))
        self._task = task
        QgsApplication.taskManager().addTask(task)

    def _on_finished(self, task: ImportFilesTask, library_id: int) -> None:
        if self._task is not task:
            return  # the user cancelled while it was running
        self._task = None
        self.importCompleted.emit(task.results, task.errors, library_id)
        self.accept()

    def _on_terminated(self, task: ImportFilesTask) -> None:
        if self._task is not task:
            return
        self._task = None
        self.progress_bar.setVisible(False)
        self.status_label.setText("Import cancelled: nothing was added.")
        self._update_import_button()

    def reject(self) -> None:
        # Cancelling must really cancel: without this the background task
        # kept running and its results were silently imported afterwards.
        if self._task is not None:
            task, self._task = self._task, None
            task.cancel()
        super().reject()
