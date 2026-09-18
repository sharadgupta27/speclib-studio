""""External Libraries" dialog: live search/import from ecosis.org, plus
local-archive import for JHU/ASTER/ECOSTRESS and USGS SP07 (see
core/ecosis_client.py and core/external_libraries.py module docstrings for
why these two integration modes differ).
"""

from __future__ import annotations

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import external_libraries
from ..core.importers import ImportDefaults
from ..core.models import SAMPLE_TYPES, ImportResult, Library
from ..gis.tasks import EcosisSearchTask, ExternalArchiveImportTask
from . import theme

ECOSTRESS_DOWNLOAD_URL = "https://speclib.jpl.nasa.gov/download"
USGS_DOWNLOAD_URL = "https://www.sciencebase.gov/catalog/item/5807a2a2e4b0841e59e3a18d"


class _LibraryComboMixin:
    def _populate_library_combo(self, combo: QComboBox, libraries: list[Library], selected: int | None) -> None:
        for lib in libraries:
            combo.addItem(lib.name, lib.id)
        if selected is not None:
            idx = combo.findData(selected)
            if idx >= 0:
                combo.setCurrentIndex(idx)


class _EcosisTab(QWidget, _LibraryComboMixin):
    importReady = pyqtSignal(object, int)  # ImportResult, library_id

    def __init__(self, libraries: list[Library], default_library_id: int | None, parent=None):
        super().__init__(parent)
        self._task: EcosisSearchTask | None = None
        self._start = 0
        self._page_size = 25
        self._query = ""

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                "Live search against ecosis.org's public API — nothing is downloaded "
                "ahead of time, every search hits the real service."
            )
        )

        search_row = QHBoxLayout()
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("e.g. quercus, soil, chlorophyll…")
        self.query_edit.returnPressed.connect(self._search_from_start)
        self.page_size_spin = QSpinBox()
        self.page_size_spin.setRange(1, 200)
        self.page_size_spin.setValue(25)
        self.search_button = QPushButton(theme.icon("search"), "Search")
        self.search_button.clicked.connect(self._search_from_start)
        search_row.addWidget(self.query_edit, stretch=1)
        search_row.addWidget(QLabel("Page size:"))
        search_row.addWidget(self.page_size_spin)
        search_row.addWidget(self.search_button)
        layout.addLayout(search_row)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        self.results_list = QListWidget()
        layout.addWidget(self.results_list, stretch=1)

        page_row = QHBoxLayout()
        self.prev_button = QPushButton("< Previous page")
        self.next_button = QPushButton("Next page >")
        self.prev_button.clicked.connect(lambda: self._search(self._start - self._page_size))
        self.next_button.clicked.connect(lambda: self._search(self._start + self._page_size))
        self.prev_button.setEnabled(False)
        self.next_button.setEnabled(False)
        page_row.addWidget(self.prev_button)
        page_row.addWidget(self.next_button)
        layout.addLayout(page_row)

        bottom = QGridLayout()
        bottom.addWidget(QLabel("Default sample type:"), 0, 0)
        self.sample_type_combo = QComboBox()
        for t in sorted(SAMPLE_TYPES):
            self.sample_type_combo.addItem(t.replace("_", " ").title(), t)
        self.sample_type_combo.setCurrentIndex(self.sample_type_combo.findData("vegetation"))
        bottom.addWidget(self.sample_type_combo, 0, 1)

        bottom.addWidget(QLabel("Import into library:"), 1, 0)
        self.library_combo = QComboBox()
        self._populate_library_combo(self.library_combo, libraries, default_library_id)
        bottom.addWidget(self.library_combo, 1, 1)
        layout.addLayout(bottom)

        self.import_button = QPushButton(theme.icon("import-white"), "Import checked spectra")
        self.import_button.setObjectName("PrimaryButton")
        self.import_button.clicked.connect(self._import_checked)
        layout.addWidget(self.import_button)

    def _search_from_start(self) -> None:
        self._search(0)

    def _search(self, start: int) -> None:
        query = self.query_edit.text().strip()
        if not query:
            self.status_label.setText("Enter a search term first.")
            return
        start = max(start, 0)
        self._query = query
        self.search_button.setEnabled(False)
        self.status_label.setText(f"Searching ecosis.org for {query!r}…")

        task = EcosisSearchTask(query, start, start + self.page_size_spin.value(), ImportDefaults())
        task.taskCompleted.connect(lambda: self._on_search_finished(task))
        task.taskTerminated.connect(lambda: self._on_search_finished(task))
        self._task = task
        QgsApplication.taskManager().addTask(task)

    def _on_search_finished(self, task: EcosisSearchTask) -> None:
        self.search_button.setEnabled(True)
        self._task = None
        if task.error:
            self.status_label.setText(f"Search failed: {task.error}")
            return
        if task.search_result is None or task.import_result is None:
            self.status_label.setText("Search was canceled.")
            return

        self._start = task.search_result.start
        self._page_size = max(task.search_result.stop - task.search_result.start, 1)
        total = task.search_result.total
        self.status_label.setText(
            f"{total} matching spectra — showing {self._start + 1}-{min(self._start + self._page_size, total)}"
            f" ({len(task.import_result.warnings)} skipped, no usable datapoints)"
        )
        self.prev_button.setEnabled(self._start > 0)
        self.next_button.setEnabled(self._start + self._page_size < total)

        self.results_list.clear()
        for sample, spectrum in zip(task.import_result.samples, task.import_result.spectra):
            item = QListWidgetItem(f"{sample.sample_code}  ({spectrum.n_bands} bands)  {sample.notes}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, (sample, spectrum))
            self.results_list.addItem(item)

    def _import_checked(self) -> None:
        library_id = self.library_combo.currentData()
        if library_id is None:
            QMessageBox.information(self, "No library", "Choose a target library first.")
            return
        sample_type = self.sample_type_combo.currentData()

        checked_pairs = []
        for i in range(self.results_list.count()):
            item = self.results_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                checked_pairs.append(item.data(Qt.ItemDataRole.UserRole))
        if not checked_pairs:
            QMessageBox.information(self, "Nothing checked", "Check at least one spectrum to import.")
            return

        samples, spectra = [], []
        for sample, spectrum in checked_pairs:
            sample.library_id = library_id
            sample.sample_type = sample_type
            samples.append(sample)
            spectra.append(spectrum)
        self.importReady.emit(ImportResult(samples=samples, spectra=spectra), library_id)


class _LocalArchiveTab(QWidget, _LibraryComboMixin):
    importReady = pyqtSignal(object, int)  # ImportResult, library_id

    def __init__(
        self,
        libraries: list[Library],
        default_library_id: int | None,
        *,
        info_text: str,
        category_options: list[tuple[str, str]],
        parent=None,
    ):
        super().__init__(parent)
        self._task: ExternalArchiveImportTask | None = None

        layout = QVBoxLayout(self)
        info = QLabel(info_text)
        info.setWordWrap(True)
        info.setOpenExternalLinks(True)
        layout.addWidget(info)

        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("Path to the extracted archive folder…")
        browse_button = QPushButton(theme.icon("folder-open"), "Browse…")
        browse_button.clicked.connect(self._browse_folder)
        folder_row.addWidget(self.folder_edit, stretch=1)
        folder_row.addWidget(browse_button)
        layout.addLayout(folder_row)

        layout.addWidget(QLabel("Categories to import (none checked = import all):"))
        self.category_checks: dict[str, QCheckBox] = {}
        cat_grid = QGridLayout()
        for i, (value, label) in enumerate(category_options):
            box = QCheckBox(label)
            self.category_checks[value] = box
            cat_grid.addWidget(box, i // 3, i % 3)
        layout.addLayout(cat_grid)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Import into library:"))
        self.library_combo = QComboBox()
        self._populate_library_combo(self.library_combo, libraries, default_library_id)
        bottom.addWidget(self.library_combo, stretch=1)
        layout.addLayout(bottom)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        self.import_button = QPushButton(theme.icon("import-white"), "Index && Import")
        self.import_button.setObjectName("PrimaryButton")
        self.import_button.clicked.connect(self._start_import)
        layout.addWidget(self.import_button)

    def _browse_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose the extracted archive folder")
        if path:
            self.folder_edit.setText(path)

    def _selected_categories(self) -> set[str] | None:
        selected = {value for value, box in self.category_checks.items() if box.isChecked()}
        return selected or None

    def _build_import_fn(self, data_dir: str, categories: set[str] | None):
        raise NotImplementedError

    def _start_import(self) -> None:
        data_dir = self.folder_edit.text().strip()
        if not data_dir:
            self.status_label.setText("Choose the archive folder first.")
            return
        library_id = self.library_combo.currentData()
        if library_id is None:
            QMessageBox.information(self, "No library", "Choose a target library first.")
            return

        import_fn = self._build_import_fn(data_dir, self._selected_categories(), library_id)
        self.import_button.setEnabled(False)
        self.status_label.setText("Indexing and importing — this can take a while for a large archive…")

        task = ExternalArchiveImportTask(f"Importing {data_dir}", import_fn)
        task.taskCompleted.connect(lambda: self._on_finished(task, library_id))
        task.taskTerminated.connect(lambda: self._on_finished(task, library_id))
        self._task = task
        QgsApplication.taskManager().addTask(task)

    def _on_finished(self, task: ExternalArchiveImportTask, library_id: int) -> None:
        self.import_button.setEnabled(True)
        self._task = None
        if task.error:
            if isinstance(task.error, str) and "spectral" in task.error.lower():
                self.status_label.setText(task.error)
            else:
                self.status_label.setText(f"Import failed: {task.error}")
            return
        if task.result is None:
            self.status_label.setText("Import was canceled.")
            return
        self.status_label.setText(f"Imported {task.result.n_imported} spectra.")
        self.importReady.emit(task.result, library_id)


class _EcostressTab(_LocalArchiveTab):
    def _build_import_fn(self, data_dir: str, categories, library_id: int):
        defaults = ImportDefaults(library_id=library_id)

        def _run():
            return external_libraries.import_jhu_aster_ecostress_directory(data_dir, defaults, categories=categories)

        return _run


class _UsgsTab(_LocalArchiveTab):
    def _build_import_fn(self, data_dir: str, categories, library_id: int):
        defaults = ImportDefaults(library_id=library_id)

        def _run():
            return external_libraries.import_usgs_splib07_directory(data_dir, defaults, chapters=categories)

        return _run


class OnlineLibrariesDialog(QDialog):
    """Non-modal (``show()``, not ``exec()``) tabbed dialog hosting all
    three integrations, so the user can keep working in QGIS while a
    background search/import task runs."""

    importReady = pyqtSignal(object, int)  # ImportResult, library_id

    def __init__(self, libraries: list[Library], default_library_id: int | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("External Libraries")
        theme.apply_stylesheet(self)
        self.resize(640, 560)
        self.setModal(False)
        layout = QVBoxLayout(self)

        tabs = QTabWidget()
        self.ecosis_tab = _EcosisTab(libraries, default_library_id)
        self.ecosis_tab.importReady.connect(self.importReady)
        tabs.addTab(self.ecosis_tab, "ecosis.org (live search)")

        self.ecostress_tab = _EcostressTab(
            libraries,
            default_library_id,
            info_text=(
                "JHU / ASTER / ECOSTRESS spectral library. JPL's bulk download "
                f'(<a href="{ECOSTRESS_DOWNLOAD_URL}">{ECOSTRESS_DOWNLOAD_URL}</a>) is an '
                "email-request \"order\" flow, not a direct download, so it can't be automated "
                "from inside this plugin — request and extract the archive yourself once, then "
                "point this at the extracted folder (a directory of *.spectrum.txt files)."
            ),
            category_options=[(c, c.title()) for c in external_libraries.ECOSTRESS_CATEGORIES],
        )
        self.ecostress_tab.importReady.connect(self.importReady)
        tabs.addTab(self.ecostress_tab, "JHU / ASTER / ECOSTRESS")

        self.usgs_tab = _UsgsTab(
            libraries,
            default_library_id,
            info_text=(
                "USGS Spectral Library Version 7 (SP07). USGS's ScienceBase catalog "
                f'(<a href="{USGS_DOWNLOAD_URL}">{USGS_DOWNLOAD_URL}</a>) blocks scripted downloads, '
                "so download and extract the ASCIIdata archive yourself once, then point this at the "
                "extracted ASCIIdata_splib07b folder."
            ),
            category_options=[(c, c.replace("And", " & ")) for c in external_libraries.USGS_CHAPTER_HINTS],
        )
        self.usgs_tab.importReady.connect(self.importReady)
        tabs.addTab(self.usgs_tab, "USGS Spectral Library (SP07)")

        layout.addWidget(tabs)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.close)
        button_row.addWidget(self.close_button)
        layout.addLayout(button_row)
