"""Right panel: the plot, a display-transform choice, and — after a raster
pixel is clicked — how to rank library matches plus the ranked list."""

from __future__ import annotations

from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
from qgis.PyQt.QtCore import QSize, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..core.similarity import ALL_METRICS, METRIC_LABELS, RankedMatch
from . import theme
from .plots import DISPLAY_MODES, SpectralCanvas, format_score

_MODE_LABELS = {
    "raw": "Reflectance",
    "continuum_removed": "Continuum removed",
    "normalized_max": "Normalized (÷ max)",
}
_MODE_TIPS = (
    "Reflectance: values as stored.\n"
    "Continuum removed: divides by the convex-hull envelope so absorption features "
    "(clay 2200 nm, water 1450/1940 nm, chlorophyll 670 nm) can be compared in depth and shape.\n"
    "Normalized: divides by the maximum, removing brightness differences."
)
_METRIC_TIPS = {
    "spectral_angle_deg": "Angle between spectra as vectors — ignores overall brightness (illumination, albedo). Lower is closer.",
    "correlation": "Pearson correlation of the spectral shapes. Higher is closer.",
    "rmse": "Root-mean-square difference in absolute reflectance — sensitive to brightness. Lower is closer.",
    "sid": "Spectral information divergence (Chang 2000) — compares spectra as probability distributions. Lower is closer.",
}


class _CompactToolbar(NavigationToolbar2QT):
    # Keep only the tools a spectral plot needs: reset, pan, zoom, save.
    toolitems = [t for t in NavigationToolbar2QT.toolitems if t[0] in ("Home", "Pan", "Zoom", "Save")]


class PlotPanel(QWidget):
    displayModeChanged = pyqtSignal(str)
    matchSettingsChanged = pyqtSignal()  # metric or scope changed: re-rank the last pixel

    def __init__(self, parent=None):
        super().__init__(parent)
        self._last_pairs = []
        self._last_pixel = None  # (w, v, matches, metric)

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
        title = QLabel("Plot")
        title.setObjectName("PanelHeaderTitle")
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        header_layout.addWidget(QLabel("Show:"))
        self.mode_combo = QComboBox()
        self.mode_combo.setToolTip(_MODE_TIPS)
        for mode in DISPLAY_MODES:
            self.mode_combo.addItem(_MODE_LABELS[mode], mode)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        header_layout.addWidget(self.mode_combo)
        layout.addWidget(header)

        splitter = QSplitter(Qt.Orientation.Vertical)
        plot_container = QWidget()
        plot_layout = QVBoxLayout(plot_container)
        plot_layout.setContentsMargins(0, 0, 0, 0)
        plot_layout.setSpacing(0)
        self.canvas = SpectralCanvas()
        self.toolbar = _CompactToolbar(self.canvas, plot_container)
        self.toolbar.setIconSize(QSize(16, 16))
        plot_layout.addWidget(self.toolbar)
        plot_layout.addWidget(self.canvas, stretch=1)
        splitter.addWidget(plot_container)

        self.matches_container = QWidget()
        matches_layout = QVBoxLayout(self.matches_container)
        matches_layout.setContentsMargins(0, 4, 0, 0)
        matches_layout.setSpacing(4)
        match_row = QHBoxLayout()
        matches_label = QLabel("Closest library spectra")
        matches_label.setObjectName("PanelHeaderTitle")
        match_row.addWidget(matches_label)
        match_row.addStretch(1)
        match_row.addWidget(QLabel("Match by:"))
        self.metric_combo = QComboBox()
        for metric in ALL_METRICS:
            self.metric_combo.addItem(METRIC_LABELS[metric][0], metric)
            self.metric_combo.setItemData(self.metric_combo.count() - 1, _METRIC_TIPS[metric], Qt.ItemDataRole.ToolTipRole)
        self.metric_combo.setToolTip("How library spectra are ranked against the clicked pixel")
        self.metric_combo.currentIndexChanged.connect(lambda _i: self.matchSettingsChanged.emit())
        match_row.addWidget(self.metric_combo)
        matches_layout.addLayout(match_row)
        self.all_libraries_check = QCheckBox("Search all libraries, not just the selected one")
        self.all_libraries_check.toggled.connect(lambda _c: self.matchSettingsChanged.emit())
        matches_layout.addWidget(self.all_libraries_check)
        self.matches_list = QListWidget()
        self.matches_list.setToolTip("Library spectra ranked against the last clicked pixel")
        matches_layout.addWidget(self.matches_list)
        splitter.addWidget(self.matches_container)
        splitter.setSizes([520, 170])
        layout.addWidget(splitter, stretch=1)
        self.matches_container.setVisible(False)

    # -- state ------------------------------------------------------------------
    def current_mode(self) -> str:
        return self.mode_combo.currentData()

    def current_metric(self) -> str:
        return self.metric_combo.currentData()

    def search_all_libraries(self) -> bool:
        return self.all_libraries_check.isChecked()

    def show_match_controls(self, visible: bool) -> None:
        self.matches_container.setVisible(visible)

    # -- plotting ---------------------------------------------------------------
    def show_pairs(self, pairs) -> None:
        self._last_pairs = pairs
        self._last_pixel = None
        self.canvas.plot_pairs(pairs, mode=self.current_mode())

    def show_pixel_comparison(self, pixel_w, pixel_v, matches: list[RankedMatch], metric: str = "") -> None:
        self._last_pixel = (pixel_w, pixel_v, matches, metric)
        self.show_match_controls(True)
        self.canvas.plot_pixel_comparison(pixel_w, pixel_v, matches, mode=self.current_mode(), metric=metric)
        self.matches_list.clear()
        if not matches:
            self.matches_list.addItem("No library spectrum overlaps this pixel's wavelengths.")
        for i, match in enumerate(matches):
            item_text = (
                f"#{i + 1}   {match.sample.sample_code}   ·   {match.sample.sample_type.replace('_', ' ')}"
                f"   ·   {format_score(match.score.metric, match.score.score)}"
            )
            self.matches_list.addItem(item_text)

    def _on_mode_changed(self, _index: int) -> None:
        if self._last_pixel is not None:
            w, v, matches, metric = self._last_pixel
            self.canvas.plot_pixel_comparison(w, v, matches, mode=self.current_mode(), metric=metric)
        else:
            self.canvas.plot_pairs(self._last_pairs, mode=self.current_mode())
        self.displayModeChanged.emit(self.current_mode())
