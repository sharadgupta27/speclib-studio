"""Center panel: the spectra table with metadata, search/type filter, and
the right-click menu (processing, linking, export, delete)."""

from __future__ import annotations

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QKeySequence
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    from qgis.PyQt.QtGui import QShortcut  # Qt6
except ImportError:  # Qt5
    from qgis.PyQt.QtWidgets import QShortcut

from ..core.models import SAMPLE_TYPES, Sample, Spectrum
from . import theme

_COLUMNS = (
    "Sample code",
    "Type",
    "Instrument / processing",
    "Quality",
    "Bands",
    "Range (nm)",
    "Linked",
)

# Light fills with an explicit dark text colour, so the cells stay readable
# under QGIS's dark theme too (whose default text colour is near-white).
_QUALITY_COLORS = {"good": "#c8e6c9", "warn": "#ffe0b2", "bad": "#ffcdd2", "unverified": "#eceff1"}
_QUALITY_TEXT = QColor("#263238")

# (label, method, tooltip) for the "Normalize" submenu.
NORMALIZE_METHODS = (
    ("Divide by maximum", "max", "Scales each spectrum so its largest value is 1 — keeps shape, removes brightness"),
    ("Unit vector (L2)", "l2", "Scales each spectrum to unit Euclidean length"),
    ("Min–max to 0–1", "minmax", "Stretches each spectrum to span exactly 0 to 1"),
    ("Unit area", "area", "Scales each spectrum so the area under the curve is 1"),
)


class _SortItem(QTableWidgetItem):
    """Sorts by a numeric key when one is set (bands, range) instead of text."""

    def __init__(self, text: str, sort_key=None):
        super().__init__(text)
        self._sort_key = sort_key

    def __lt__(self, other):
        if isinstance(other, _SortItem) and self._sort_key is not None and other._sort_key is not None:
            return self._sort_key < other._sort_key
        return super().__lt__(other)


class SpectraTablePanel(QWidget):
    selectionChanged = pyqtSignal(list)  # list[tuple[Sample, Spectrum]]
    linkRequested = pyqtSignal()
    deleteRequested = pyqtSignal(list)  # list[tuple[Sample, Spectrum]]
    resampleRequested = pyqtSignal(list)
    continuumRemovalRequested = pyqtSignal(list)
    normalizeRequested = pyqtSignal(list, str)  # pairs, method
    smoothRequested = pyqtSignal(list)
    exportRequested = pyqtSignal(list)
    sampleTypeFilterChanged = pyqtSignal(object)  # str sample_type, or None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pairs: list[tuple[Sample, Spectrum]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        header = QFrame()
        header.setObjectName("PanelHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        icon_label = QLabel()
        icon_label.setPixmap(theme.icon("spectrum-wave").pixmap(16, 16))
        header_layout.addWidget(icon_label)
        title = QLabel("Spectra")
        title.setObjectName("PanelHeaderTitle")
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setObjectName("PanelHeaderSubtitle")
        header_layout.addWidget(self.count_label)
        layout.addWidget(header)

        filter_row = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search code, instrument, notes…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.addAction(theme.icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search_box.textChanged.connect(lambda _t: self._apply_filter())
        filter_row.addWidget(self.search_box, stretch=1)
        self.type_filter = QComboBox()
        self.type_filter.setToolTip("Show only one sample type")
        self.type_filter.addItem("All types", None)
        for t in sorted(SAMPLE_TYPES):
            self.type_filter.addItem(t.replace("_", " ").title(), t)
        self.type_filter.currentIndexChanged.connect(self._on_type_filter_changed)
        filter_row.addWidget(self.type_filter)
        layout.addLayout(filter_row)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setToolTip(
            "Click to plot · Ctrl/Shift-click to compare several · right-click for processing, linking and export"
        )
        header_view = self.table.horizontalHeader()
        # Code and metadata columns fit their contents; the long
        # instrument/processing text takes the remaining width.
        for col in range(len(_COLUMNS)):
            header_view.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header_view.setMinimumSectionSize(40)
        self.table.verticalHeader().setVisible(False)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.table, stretch=1)

        delete_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.table)
        delete_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete_shortcut.activated.connect(self._delete_selected)

    # -- data ---------------------------------------------------------------
    def set_pairs(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        self._pairs = pairs
        self.table.setSortingEnabled(False)
        self.table.clearSelection()
        self.table.setRowCount(len(pairs))
        for row, (sample, spectrum) in enumerate(pairs):
            lo, hi = spectrum.wavelength_range_nm
            cells = [
                _SortItem(sample.sample_code),
                _SortItem(sample.sample_type.replace("_", " ")),
                _SortItem(spectrum.instrument or "—"),
                _SortItem(spectrum.quality_flag),
                _SortItem(str(spectrum.n_bands), spectrum.n_bands),
                _SortItem(f"{lo:.0f}–{hi:.0f}", (lo, hi)),
                _SortItem("✓" if sample.is_linked else "", 1 if sample.is_linked else 0),
            ]
            cells[0].setData(Qt.ItemDataRole.UserRole, row)
            tip = sample.sample_code + (f"\n{sample.notes}" if sample.notes else "")
            if spectrum.source_file:
                tip += f"\nSource: {spectrum.source_file}"
            cells[0].setToolTip(tip)
            cells[2].setToolTip(spectrum.instrument)
            color = _QUALITY_COLORS.get(spectrum.quality_flag)
            if color:
                cells[3].setBackground(QColor(color))
                cells[3].setForeground(_QUALITY_TEXT)
            if sample.is_linked:
                cells[6].setToolTip(f"Linked to feature {sample.feature_fid} of layer {sample.layer_id}")
            for col, item in enumerate(cells):
                self.table.setItem(row, col, item)
        self.table.setSortingEnabled(True)
        self._apply_filter()

    def selected_pairs(self) -> list[tuple[Sample, Spectrum]]:
        """Pairs for the selected *visible* rows, in on-screen order
        (Ctrl+A with a filter active must not act on hidden rows)."""

        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})
        result = []
        for view_row in rows:
            if self.table.isRowHidden(view_row):
                continue
            item = self.table.item(view_row, 0)
            if item is None:
                continue
            data_row = item.data(Qt.ItemDataRole.UserRole)
            if data_row is not None and data_row < len(self._pairs):
                result.append(self._pairs[data_row])
        return result

    def pair_count(self) -> int:
        return len(self._pairs)

    def set_compact(self, compact: bool) -> None:
        """Narrow dock: hide the long instrument and the linked columns."""

        for col in (2, 6):
            self.table.setColumnHidden(col, compact)

    def select_spectrum(self, spectrum_id: int | None) -> bool:
        """Selects (and scrolls to) the row of a stored spectrum, clearing
        filters that would hide it. Returns False if it is not in the table."""

        for view_row in range(self.table.rowCount()):
            pair = self._row_pair(view_row)
            if pair is None or pair[1].id != spectrum_id:
                continue
            if self.table.isRowHidden(view_row):
                self.search_box.clear()
                self.type_filter.setCurrentIndex(0)
            self.table.clearSelection()
            self.table.selectRow(view_row)
            self.table.scrollToItem(self.table.item(view_row, 0))
            return True
        return False

    def selected_sample_type(self) -> str | None:
        return self.type_filter.currentData()

    # -- filtering ------------------------------------------------------------
    def _row_pair(self, view_row: int):
        item = self.table.item(view_row, 0)
        if item is None:
            return None
        data_row = item.data(Qt.ItemDataRole.UserRole)
        return self._pairs[data_row] if data_row is not None and data_row < len(self._pairs) else None

    def _apply_filter(self) -> None:
        text = self.search_box.text().strip().lower()
        wanted_type = self.type_filter.currentData()
        shown = 0
        for view_row in range(self.table.rowCount()):
            pair = self._row_pair(view_row)
            if pair is None:
                continue
            sample, spectrum = pair
            haystack = f"{sample.sample_code} {spectrum.instrument} {sample.notes}".lower()
            hidden = (bool(text) and text not in haystack) or (wanted_type is not None and sample.sample_type != wanted_type)
            self.table.setRowHidden(view_row, hidden)
            shown += not hidden
        self._update_count(shown)

    def _update_count(self, shown: int | None = None) -> None:
        if shown is None:
            shown = sum(1 for r in range(self.table.rowCount()) if not self.table.isRowHidden(r))
        total = len(self._pairs)
        n_sel = len(self.selected_pairs())
        text = f"{shown} of {total}" if shown != total else f"{total}"
        text += " spectra" if total != 1 else " spectrum"
        if n_sel:
            text += f" · {n_sel} selected"
        self.count_label.setText(text)

    def _on_type_filter_changed(self, _index: int) -> None:
        self._apply_filter()
        self.sampleTypeFilterChanged.emit(self.type_filter.currentData())

    def _on_selection_changed(self) -> None:
        self._update_count()
        self.selectionChanged.emit(self.selected_pairs())

    # -- actions ---------------------------------------------------------------
    def _delete_selected(self) -> None:
        pairs = self.selected_pairs()
        if pairs:
            self.deleteRequested.emit(pairs)

    def _show_context_menu(self, pos) -> None:
        pairs = self.selected_pairs()
        if not pairs:
            return
        n = len(pairs)
        noun = "spectrum" if n == 1 else f"{n} spectra"
        menu = QMenu(self)
        header = menu.addAction(f"{noun} selected")
        header.setEnabled(False)
        menu.addSeparator()

        process = menu.addMenu(theme.icon("resample"), "Process (saved as new spectra)")
        process.setToolTipsVisible(True)
        process.addAction(theme.icon("sensor"), "Resample to a sensor's bands…", lambda: self.resampleRequested.emit(pairs))
        process.addAction("Continuum removal", lambda: self.continuumRemovalRequested.emit(pairs))
        normalize = process.addMenu("Normalize")
        normalize.setToolTipsVisible(True)
        for label, method, tip in NORMALIZE_METHODS:
            # `_checked` absorbs triggered(bool); without it PyQt would pass the bool as `m`.
            action = normalize.addAction(label, lambda _checked=False, m=method: self.normalizeRequested.emit(pairs, m))
            action.setToolTip(tip)
        process.addAction("Smooth (Savitzky–Golay)…", lambda: self.smoothRequested.emit(pairs))

        menu.addAction(theme.icon("link"), "Link to layer features…", self.linkRequested.emit)
        menu.addAction(theme.icon("export"), "Export as ML dataset…", lambda: self.exportRequested.emit(pairs))
        menu.addSeparator()
        delete_action = menu.addAction(theme.icon("trash"), f"Delete {noun}…\tDel", lambda: self.deleteRequested.emit(pairs))
        delete_action.setIconVisibleInMenu(True)
        menu.exec(self.table.viewport().mapToGlobal(pos))
