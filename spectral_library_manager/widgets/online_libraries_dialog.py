""""External Libraries" dialog: live search/import from ecosis.org, plus
local-archive import for JHU/ASTER/ECOSTRESS and USGS SP07 (see
core/ecosis_client.py and core/external_libraries.py module docstrings for
why these two integration modes differ).

The target library is chosen once, in a bar shared by all three tabs.
"""

from __future__ import annotations

import os
from typing import Callable

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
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

from ..core import ecosis_client, external_libraries
from ..core.importers import ImportDefaults
from ..core.models import SAMPLE_TYPES, ImportResult, Library
from ..gis.tasks import EcosisSearchTask, ExternalArchiveImportTask
from . import theme
from .library_picker import LibraryPicker

ECOSTRESS_DOWNLOAD_URL = "https://speclib.jpl.nasa.gov/download"
USGS_DOWNLOAD_URL = "https://www.sciencebase.gov/catalog/item/5807a2a2e4b0841e59e3a18d"

_USGS_LABELS = {
    "ArtificialMaterials": "Artificial materials",
    "Coatings": "Coatings",
    "Liquids": "Liquids",
    "Minerals": "Minerals",
    "OrganicCompounds": "Organic compounds",
    "SoilsAndMixtures": "Soils && mixtures",  # "&&" = a literal "&" in a Qt label
    "Vegetation": "Vegetation",
}
_ECOSTRESS_LABELS = {"nonphotosyntheticvegetation": "Non-photosynthetic veg.", "manmade": "Man-made"}


class _EcosisTab(QWidget):
    importReady = pyqtSignal(object)  # ImportResult (library/sample type applied by the dialog)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._task: EcosisSearchTask | None = None
        self._start = 0
        self._page_size = 25

        layout = QVBoxLayout(self)
        info = QLabel(
            "Searches the public <a href=\"https://ecosis.org\">ecosis.org</a> spectral library live: "
            "mostly leaf and canopy vegetation spectra with species and trait metadata."
        )
        info.setWordWrap(True)
        info.setOpenExternalLinks(True)
        layout.addWidget(info)

        search_row = QHBoxLayout()
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Search, e.g. quercus, maize, canopy, chlorophyll…")
        self.query_edit.setClearButtonEnabled(True)
        self.query_edit.returnPressed.connect(self._search_from_start)
        self.page_size_spin = QSpinBox()
        self.page_size_spin.setRange(5, ecosis_client.MAX_PAGE_SIZE)
        self.page_size_spin.setValue(25)
        self.page_size_spin.setSuffix(" per page")
        self.search_button = QPushButton(theme.icon("search"), "Search")
        self.search_button.clicked.connect(self._search_from_start)
        search_row.addWidget(self.query_edit, stretch=1)
        search_row.addWidget(self.page_size_spin)
        search_row.addWidget(self.search_button)
        layout.addLayout(search_row)

        self.status_label = QLabel("")
        self.status_label.setObjectName("FieldHint")
        layout.addWidget(self.status_label)

        self.results_list = QListWidget()
        self.results_list.setToolTip("Tick the spectra to import")
        self.results_list.itemChanged.connect(lambda _i: self._update_import_button())
        layout.addWidget(self.results_list, stretch=1)

        page_row = QHBoxLayout()
        self.check_all_button = QPushButton("Select all")
        self.check_none_button = QPushButton("Select none")
        self.check_all_button.clicked.connect(lambda: self._set_all_checked(True))
        self.check_none_button.clicked.connect(lambda: self._set_all_checked(False))
        self.prev_button = QPushButton("◀ Previous")
        self.next_button = QPushButton("Next ▶")
        self.prev_button.clicked.connect(lambda: self._search(self._start - self._page_size))
        self.next_button.clicked.connect(lambda: self._search(self._start + self._page_size))
        for b in (self.check_all_button, self.check_none_button, self.prev_button, self.next_button):
            b.setEnabled(False)
        page_row.addWidget(self.check_all_button)
        page_row.addWidget(self.check_none_button)
        page_row.addStretch(1)
        page_row.addWidget(self.prev_button)
        page_row.addWidget(self.next_button)
        layout.addLayout(page_row)

        self.import_button = QPushButton(theme.icon("import-white"), "Import selected spectra")
        self.import_button.setObjectName("PrimaryButton")
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(self._import_checked)
        layout.addWidget(self.import_button)

    def _search_from_start(self) -> None:
        self._search(0)

    def _search(self, start: int) -> None:
        query = self.query_edit.text().strip()
        if not query:
            self.status_label.setText("Enter a search term first.")
            return
        if self._task is not None:
            return
        start = max(start, 0)
        self.search_button.setEnabled(False)
        self.status_label.setText(f"Searching ecosis.org for “{query}”…")

        task = EcosisSearchTask(query, start, start + self.page_size_spin.value(), ImportDefaults())
        task.taskCompleted.connect(lambda: self._on_search_finished(task))
        task.taskTerminated.connect(lambda: self._on_search_finished(task))
        self._task = task
        QgsApplication.taskManager().addTask(task)

    def _on_search_finished(self, task: EcosisSearchTask) -> None:
        if task is not self._task:
            return
        self.search_button.setEnabled(True)
        self._task = None
        if task.error:
            self.status_label.setText(f"Search failed: {task.error}")
            return
        if task.search_result is None or task.import_result is None:
            self.status_label.setText("Search was cancelled.")
            return

        self._start = task.search_result.start
        self._page_size = max(len(task.search_result.items), 1)
        total = task.search_result.total
        shown_to = self._start + len(task.search_result.items)
        skipped = len(task.import_result.warnings)
        text = f"{total} matching spectra: showing {self._start + 1 if total else 0}–{shown_to}"
        if skipped:
            text += f" ({skipped} without usable data hidden)"
        self.status_label.setText(text)
        self.prev_button.setEnabled(self._start > 0)
        self.next_button.setEnabled(shown_to < total)

        self.results_list.blockSignals(True)
        self.results_list.clear()
        for sample, spectrum in zip(task.import_result.samples, task.import_result.spectra):
            lo, hi = spectrum.wavelength_range_nm
            item = QListWidgetItem(f"{sample.sample_code}    ·  {spectrum.n_bands} bands, {lo:.0f}–{hi:.0f} nm")
            item.setToolTip(sample.notes or sample.sample_code)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, (sample, spectrum))
            self.results_list.addItem(item)
        self.results_list.blockSignals(False)
        has_results = self.results_list.count() > 0
        self.check_all_button.setEnabled(has_results)
        self.check_none_button.setEnabled(has_results)
        self._update_import_button()

    def _set_all_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.results_list.blockSignals(True)
        for i in range(self.results_list.count()):
            self.results_list.item(i).setCheckState(state)
        self.results_list.blockSignals(False)
        self._update_import_button()

    def _checked_pairs(self) -> list:
        return [
            self.results_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.results_list.count())
            if self.results_list.item(i).checkState() == Qt.CheckState.Checked
        ]

    def _update_import_button(self) -> None:
        n = len(self._checked_pairs())
        self.import_button.setEnabled(n > 0)
        self.import_button.setText(f"Import {n} selected spectr{'um' if n == 1 else 'a'}" if n else "Import selected spectra")

    def _import_checked(self) -> None:
        pairs = self._checked_pairs()
        if not pairs:
            QMessageBox.information(self, "Nothing selected", "Tick at least one spectrum to import.")
            return
        samples = [s for s, _ in pairs]
        spectra = [sp for _, sp in pairs]
        self.importReady.emit(ImportResult(samples=samples, spectra=spectra))


class _LocalArchiveTab(QWidget):
    importReady = pyqtSignal(object)  # ImportResult

    def __init__(self, *, info_text: str, category_options: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self._task: ExternalArchiveImportTask | None = None

        layout = QVBoxLayout(self)
        info = QLabel(info_text)
        info.setWordWrap(True)
        info.setOpenExternalLinks(True)
        layout.addWidget(info)

        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("Folder of the extracted archive…")
        browse_button = QPushButton(theme.icon("folder-open"), "Browse…")
        browse_button.clicked.connect(self._browse_folder)
        folder_row.addWidget(self.folder_edit, stretch=1)
        folder_row.addWidget(browse_button)
        layout.addLayout(folder_row)

        layout.addWidget(QLabel("Import only these categories (leave all unticked to import everything):"))
        self.category_checks: dict[str, QCheckBox] = {}
        cat_grid = QGridLayout()
        for i, (value, label) in enumerate(category_options):
            box = QCheckBox(label)
            self.category_checks[value] = box
            cat_grid.addWidget(box, i // 3, i % 3)
        layout.addLayout(cat_grid)
        layout.addStretch(1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("FieldHint")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.import_button = QPushButton(theme.icon("import-white"), "Index && import")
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
        if not os.path.isdir(data_dir):
            self.status_label.setText("That folder does not exist.")
            return

        import_fn = self._build_import_fn(data_dir, self._selected_categories())
        self.import_button.setEnabled(False)
        self.status_label.setText("Indexing and reading spectra: this can take a minute for a full archive…")

        task = ExternalArchiveImportTask(f"Importing {data_dir}", import_fn)
        task.taskCompleted.connect(lambda: self._on_finished(task))
        task.taskTerminated.connect(lambda: self._on_finished(task))
        self._task = task
        QgsApplication.taskManager().addTask(task)

    def _on_finished(self, task: ExternalArchiveImportTask) -> None:
        if task is not self._task:
            return
        self.import_button.setEnabled(True)
        self._task = None
        if task.error:
            self.status_label.setText(f"Import failed: {task.error}")
            return
        if task.result is None:
            self.status_label.setText("Import was cancelled.")
            return
        if task.result.n_imported == 0:
            self.status_label.setText(
                "No spectra found: check that this is the extracted archive folder and the category filter."
            )
            return
        self.status_label.setText(f"Read {task.result.n_imported} spectra.")
        self.importReady.emit(task.result)


class _EcostressTab(_LocalArchiveTab):
    def _build_import_fn(self, data_dir: str, categories):
        def _run():
            return external_libraries.import_jhu_aster_ecostress_directory(data_dir, ImportDefaults(), categories=categories)

        return _run


class _UsgsTab(_LocalArchiveTab):
    def _build_import_fn(self, data_dir: str, categories):
        def _run():
            return external_libraries.import_usgs_splib07_directory(data_dir, ImportDefaults(), chapters=categories)

        return _run


class OnlineLibrariesDialog(QDialog):
    """Non-modal (``show()``, not ``exec()``) tabbed dialog hosting all
    three integrations, so the user can keep working in QGIS while a
    background search/import task runs."""

    importReady = pyqtSignal(object, int)  # ImportResult, library_id

    def __init__(
        self,
        libraries: list[Library],
        default_library_id: int | None,
        parent=None,
        create_library: Callable[[str], Library] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("External spectral libraries")
        theme.apply_stylesheet(self)
        from .help_assistant import install_context_help

        install_context_help(self, "import_external")
        self.resize(680, 600)
        self.setModal(False)
        layout = QVBoxLayout(self)

        self.tabs = QTabWidget()
        self.ecosis_tab = _EcosisTab()
        self.tabs.addTab(self.ecosis_tab, theme.icon("globe"), "ecosis.org (online)")

        self.ecostress_tab = _EcostressTab(
            info_text=(
                "JHU / ASTER / ECOSTRESS spectral library (JPL): ~3,400 minerals, rocks, soils, vegetation "
                f'and man-made materials. <a href="{ECOSTRESS_DOWNLOAD_URL}">Request the archive</a> from JPL '
                "(an e-mailed download, so it can't be fetched automatically), extract it once, then choose "
                "the folder of <i>*.spectrum.txt</i> files. Needs the optional <i>spectral</i> package."
            ),
            category_options=[
                (c, _ECOSTRESS_LABELS.get(c, c.title())) for c in external_libraries.ECOSTRESS_CATEGORIES
            ],
        )
        self.tabs.addTab(self.ecostress_tab, "ECOSTRESS (local archive)")

        self.usgs_tab = _UsgsTab(
            info_text=(
                "USGS Spectral Library Version 7 (splib07). "
                f'<a href="{USGS_DOWNLOAD_URL}">Download the ASCII data</a> from ScienceBase in your browser '
                "(it blocks scripted downloads), extract it, then choose the <i>ASCIIdata_splib07b</i> "
                "(or <i>splib07a</i>) folder. Needs the optional <i>spectral</i> package."
            ),
            category_options=[(c, _USGS_LABELS.get(c, c)) for c in external_libraries.USGS_CHAPTER_HINTS],
        )
        self.tabs.addTab(self.usgs_tab, "USGS splib07 (local archive)")
        layout.addWidget(self.tabs, stretch=1)

        target = QFormLayout()
        self.library_picker = LibraryPicker(libraries, default_library_id, create_library)
        target.addRow("Import into library", self.library_picker)
        self.sample_type_combo = QComboBox()
        self.sample_type_combo.addItem("Detect from the archive's categories", None)
        for t in sorted(SAMPLE_TYPES):
            self.sample_type_combo.addItem(t.replace("_", " ").title(), t)
        self.sample_type_combo.setToolTip(
            "ECOSTRESS/USGS spectra carry their own category (soil, vegetation, mineral…); ecosis.org "
            "results are treated as vegetation unless you choose otherwise."
        )
        target.addRow("Sample type", self.sample_type_combo)
        layout.addLayout(target)

        for tab in (self.ecosis_tab, self.ecostress_tab, self.usgs_tab):
            tab.importReady.connect(self._forward_import)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.close)
        button_row.addWidget(self.close_button)
        layout.addLayout(button_row)

    def _forward_import(self, result: ImportResult) -> None:
        library_id = self.library_picker.library_id()
        if library_id is None:
            QMessageBox.information(self, "No library", "Choose a target library first (or create one with “New…”).")
            return
        chosen_type = self.sample_type_combo.currentData()
        is_ecosis = self.sender() is self.ecosis_tab
        for sample in result.samples:
            sample.library_id = library_id
            if chosen_type is not None:
                sample.sample_type = chosen_type
            elif is_ecosis:
                sample.sample_type = "vegetation"
        self.importReady.emit(result, library_id)
