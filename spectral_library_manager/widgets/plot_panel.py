"""Right panel: the plot area, a raw/continuum-removed/normalized display
toggle, and (when a raster pixel was clicked) the ranked list of library
matches."""

from __future__ import annotations

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget, QSplitter, QVBoxLayout, QWidget

from ..core.similarity import RankedMatch
from . import theme
from .plots import DISPLAY_MODES, SpectralCanvas

_MODE_LABELS = {
    "raw": "Raw",
    "continuum_removed": "Continuum-removed",
    "normalized_max": "Normalized (max)",
}


class PlotPanel(QWidget):
    displayModeChanged = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._last_pairs = []
        self._last_pixel = None  # (w, v, matches, metric_label)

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
        layout.addWidget(header)

        top = QHBoxLayout()
        top.addWidget(QLabel("Display:"))
        self.mode_combo = QComboBox()
        self.mode_combo.setToolTip("Raw values, continuum-removed reflectance, or max-normalized")
        for mode in DISPLAY_MODES:
            self.mode_combo.addItem(_MODE_LABELS[mode], mode)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        top.addWidget(self.mode_combo)
        top.addStretch(1)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.canvas = SpectralCanvas()
        splitter.addWidget(self.canvas)

        matches_container = QWidget()
        matches_layout = QVBoxLayout(matches_container)
        matches_layout.setContentsMargins(0, 0, 0, 0)
        matches_label = QLabel("Top matches (pixel comparison)")
        matches_label.setStyleSheet("font-weight: 600; color: palette(dark); font-size: 8.5pt;")
        matches_layout.addWidget(matches_label)
        self.matches_list = QListWidget()
        self.matches_list.setToolTip("Library spectra ranked against the last clicked pixel")
        matches_layout.addWidget(self.matches_list)
        splitter.addWidget(matches_container)
        splitter.setSizes([500, 120])
        layout.addWidget(splitter, stretch=1)

    def current_mode(self) -> str:
        return self.mode_combo.currentData()

    def show_pairs(self, pairs) -> None:
        self._last_pairs = pairs
        self._last_pixel = None
        self.matches_list.clear()
        self.canvas.plot_pairs(pairs, mode=self.current_mode())

    def show_pixel_comparison(self, pixel_w, pixel_v, matches: list[RankedMatch], metric_label: str = "") -> None:
        self._last_pixel = (pixel_w, pixel_v, matches, metric_label)
        self.canvas.plot_pixel_comparison(pixel_w, pixel_v, matches, mode=self.current_mode(), metric_label=metric_label)
        self.matches_list.clear()
        for i, match in enumerate(matches[:25]):
            self.matches_list.addItem(
                f"#{i + 1}  {match.sample.sample_code}  ({match.sample.sample_type})  "
                f"{match.score.metric}={match.score.score:.3f}"
            )

    def _on_mode_changed(self, _index: int) -> None:
        if self._last_pixel is not None:
            w, v, matches, metric_label = self._last_pixel
            self.canvas.plot_pixel_comparison(w, v, matches, mode=self.current_mode(), metric_label=metric_label)
        else:
            self.canvas.plot_pairs(self._last_pairs, mode=self.current_mode())
        self.displayModeChanged.emit(self.current_mode())
