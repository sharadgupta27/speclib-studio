"""The import dialog: pick files (generic CSV/TSV, ENVI ``.hdr`` + binary,
or ASD text exports), set defaults for anything the file itself doesn't
specify, and import in the background."""

from __future__ import annotations

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from ..core.importers import ImportDefaults
from ..core.models import SAMPLE_TYPES, VALUE_TYPES, Library
from ..gis.tasks import ImportFilesTask
from . import theme

_FILE_FILTER = "Spectral files (*.csv *.tsv *.txt *.hdr);;ENVI header (*.hdr);;CSV/TSV/text (*.csv *.tsv *.txt);;All files (*)"


class ImportDialog(QDialog):
    importCompleted = pyqtSignal(dict, dict, int)  # {path: ImportResult}, {path: error}, library_id

    def __init__(self, libraries: list[Library], default_library_id: int | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Import spectra")
        theme.apply_stylesheet(self)
        self.resize(560, 480)
        self._libraries = libraries
        self._task: ImportFilesTask | None = None

        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("Files to import"))
        self.file_list = QListWidget()
        layout.addWidget(self.file_list, stretch=1)

        file_buttons = QHBoxLayout()
        add_button = QPushButton(theme.icon("folder-open"), "Add files…")
        remove_button = QPushButton(theme.icon("trash"), "Remove selected")
        add_button.clicked.connect(self._add_files)
        remove_button.clicked.connect(self._remove_selected)
        file_buttons.addWidget(add_button)
        file_buttons.addWidget(remove_button)
        layout.addLayout(file_buttons)

        form = QFormLayout()
        self.library_combo = QComboBox()
        for lib in libraries:
            self.library_combo.addItem(lib.name, lib.id)
        if default_library_id is not None:
            idx = self.library_combo.findData(default_library_id)
            if idx >= 0:
                self.library_combo.setCurrentIndex(idx)
        form.addRow("Target library", self.library_combo)

        self.sample_type_combo = QComboBox()
        for t in sorted(SAMPLE_TYPES):
            self.sample_type_combo.addItem(t.replace("_", " ").title(), t)
        form.addRow("Default sample type", self.sample_type_combo)

        self.value_type_combo = QComboBox()
        for t in sorted(VALUE_TYPES):
            self.value_type_combo.addItem(t.title(), t)
        form.addRow("Value type", self.value_type_combo)

        self.unit_combo = QComboBox()
        self.unit_combo.addItem("Nanometers (nm)", "nm")
        self.unit_combo.addItem("Micrometers (um)", "um")
        form.addRow("Wavelength unit in file", self.unit_combo)

        self.instrument_edit = QLineEdit()
        form.addRow("Instrument (optional default)", self.instrument_edit)
        self.illumination_edit = QLineEdit()
        form.addRow("Illumination (optional default)", self.illumination_edit)
        layout.addLayout(form)

        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.import_button = QPushButton(theme.icon("import-white"), "Import")
        self.import_button.setObjectName("PrimaryButton")
        self.import_button.setDefault(True)
        self.button_box.addButton(self.import_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.import_button.clicked.connect(self._start_import)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def _add_files(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(self, "Select spectral files", "", _FILE_FILTER)
        for path in paths:
            self.file_list.addItem(path)

    def _remove_selected(self) -> None:
        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))

    def _paths(self) -> list[str]:
        return [self.file_list.item(i).text() for i in range(self.file_list.count())]

    def _start_import(self) -> None:
        paths = self._paths()
        if not paths:
            self.status_label.setText("Add at least one file first.")
            return
        library_id = self.library_combo.currentData()
        if library_id is None:
            self.status_label.setText("Choose a target library first.")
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
        self.status_label.setText(f"Importing {len(paths)} file(s)…")

        task = ImportFilesTask(paths, defaults)
        task.progressChanged.connect(self.progress_bar.setValue)
        task.taskCompleted.connect(lambda: self._on_finished(task, library_id))
        task.taskTerminated.connect(lambda: self._on_finished(task, library_id))
        self._task = task
        QgsApplication.taskManager().addTask(task)

    def _on_finished(self, task: ImportFilesTask, library_id: int) -> None:
        self.importCompleted.emit(task.results, task.errors, library_id)
        self._task = None
        self.accept()
