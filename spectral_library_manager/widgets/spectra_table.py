"""Center panel: the spectra table with metadata, search, and the
right-click processing menu (resample/continuum-removal/normalize/smooth)."""

from __future__ import annotations

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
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

from . import theme
from ..core.models import Sample, Spectrum

_COLUMNS = (
    "Sample code",
    "Type",
    "Instrument",
    "Illumination",
    "Measured at",
    "Quality",
    "Bands",
    "Range (nm)",
    "Linked feature",
)

_QUALITY_COLORS = {"good": "#c8e6c9", "warn": "#ffe0b2", "bad": "#ffcdd2", "unverified": "#eeeeee"}


class SpectraTablePanel(QWidget):
    selectionChanged = pyqtSignal(list)  # list[tuple[Sample, Spectrum]]
    linkRequested = pyqtSignal()
    deleteRequested = pyqtSignal(list)  # list[tuple[Sample, Spectrum]]
    resampleRequested = pyqtSignal(list)
    continuumRemovalRequested = pyqtSignal(list)
    normalizeRequested = pyqtSignal(list)
    smoothRequested = pyqtSignal(list)
    exportRequested = pyqtSignal(list)
    addToMapRequested = pyqtSignal()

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
        layout.addWidget(header)

        search_row = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter by sample code…")
        self.search_box.addAction(theme.icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search_box.textChanged.connect(self._apply_filter)
        search_row.addWidget(self.search_box)
        layout.addLayout(search_row)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setToolTip("Right-click selected rows for processing, export and linking actions")
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        layout.addWidget(self.table, stretch=1)

    def set_pairs(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        self._pairs = pairs
        self.table.setRowCount(len(pairs))
        for row, (sample, spectrum) in enumerate(pairs):
            lo, hi = spectrum.wavelength_range_nm
            values = [
                sample.sample_code,
                sample.sample_type,
                spectrum.instrument,
                spectrum.illumination,
                spectrum.measured_at or "",
                spectrum.quality_flag,
                str(spectrum.n_bands),
                f"{lo:.0f}-{hi:.0f}",
                f"{sample.layer_id}:{sample.feature_fid}" if sample.is_linked else "",
            ]
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, row)
                if col == 5:
                    color = _QUALITY_COLORS.get(spectrum.quality_flag)
                    if color:
                        item.setBackground(QColor(color))
                self.table.setItem(row, col, item)
        self._apply_filter(self.search_box.text())

    def selected_pairs(self) -> list[tuple[Sample, Spectrum]]:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        return [self._pairs[r] for r in rows if r < len(self._pairs)]

    def _apply_filter(self, text: str) -> None:
        text = text.strip().lower()
        for row in range(self.table.rowCount()):
            code = self._pairs[row][0].sample_code.lower() if row < len(self._pairs) else ""
            self.table.setRowHidden(row, bool(text) and text not in code)

    def _on_selection_changed(self) -> None:
        self.selectionChanged.emit(self.selected_pairs())

    def _show_context_menu(self, pos) -> None:
        pairs = self.selected_pairs()
        if not pairs:
            return
        menu = QMenu(self)
        menu.addAction(theme.icon("link"), "Link to layer feature…", self.linkRequested.emit)
        menu.addSeparator()
        menu.addAction(theme.icon("resample"), "Resample to sensor…", lambda: self.resampleRequested.emit(pairs))
        menu.addAction("Continuum removal (save as new)", lambda: self.continuumRemovalRequested.emit(pairs))
        menu.addAction("Normalize (save as new)…", lambda: self.normalizeRequested.emit(pairs))
        menu.addAction("Savitzky-Golay smooth (save as new)…", lambda: self.smoothRequested.emit(pairs))
        menu.addSeparator()
        menu.addAction(theme.icon("export"), "Export selected…", lambda: self.exportRequested.emit(pairs))
        menu.addAction(theme.icon("map-pin"), "Add sample locations to map", self.addToMapRequested.emit)
        menu.addSeparator()
        delete_action = menu.addAction(theme.icon("trash"), "Delete selected", lambda: self.deleteRequested.emit(pairs))
        delete_action.setIconVisibleInMenu(True)
        menu.exec(self.table.viewport().mapToGlobal(pos))
