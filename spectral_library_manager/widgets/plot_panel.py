"""Right panel: the spectral plot, organised top to bottom.

- a header with the display transform,
- a compact plot toolbar (reset, zoom, pan, spectral regions, copy and
  save the image, export the plotted values as CSV),
- the **pixel inspector**, shown after a raster pixel is picked: where it
  was read, how (bands, wavelengths, scaling), the averaging window, and
  actions (save the pixel to a library, pin it for comparison, open the
  layer's Raster settings),
- spectral-index chips for the current pixel or single spectrum,
- the plot itself,
- the closest library spectra, ranked by a selectable metric.
"""

from __future__ import annotations

import csv

from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
from qgis.PyQt.QtCore import QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon, QPainter, QPixmap
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import indices as spectral_indices
from ..core.similarity import ALL_METRICS, METRIC_LABELS, RankedMatch
from . import theme
from .flow_layout import FlowLayout, chip_policy
from .plots import DISPLAY_MODES, MATCH_COLORS, PinnedSpectrum, SpectralCanvas, format_score, transform_values

_MODE_LABELS = {
    "raw": "Reflectance",
    "continuum_removed": "Continuum removed",
    "normalized_max": "Normalized (÷ max)",
    "first_derivative": "1st derivative",
}
_MODE_TIPS = (
    "Reflectance: values as stored.\n"
    "Continuum removed: divides by the convex-hull envelope so absorption features "
    "(clay 2200 nm, water 1450/1940 nm, chlorophyll 670 nm) can be compared in depth and shape.\n"
    "Normalized: divides by the maximum, removing brightness differences.\n"
    "1st derivative (dR/dλ): highlights the red edge and absorption-feature shoulders."
)
_METRIC_TIPS = {
    "spectral_angle_deg": "Angle between spectra as vectors: ignores overall brightness (illumination, albedo). Lower is closer.",
    "correlation": "Pearson correlation of the spectral shapes. Higher is closer.",
    "rmse": "Root-mean-square difference in absolute reflectance: sensitive to brightness. Lower is closer.",
    "sid": "Spectral information divergence (Chang 2000): compares spectra as probability distributions. Lower is closer.",
}
WINDOW_SIZES = ((1, "1 px"), (3, "3×3"), (5, "5×5"))


def _swatch(color: str, size: int = 12) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(1, 1, size - 2, size - 2, 3, 3)
    painter.end()
    return QIcon(pix)


def _shrinkable(combo: QComboBox, chars: int) -> None:
    """Sizes a combo box for ``chars`` characters (its longest label)
    instead of its longest item plus padding, so it never holds a narrow
    window wider than needed; the popup still shows full entries."""

    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(chars)


def _tool_button(icon_name: str, tip: str, checkable: bool = False) -> QToolButton:
    b = QToolButton()
    b.setObjectName("PlotToolButton")
    b.setIcon(theme.icon(icon_name))
    b.setIconSize(QSize(16, 16))
    b.setToolTip(tip)
    b.setAutoRaise(True)
    b.setCheckable(checkable)
    return b


class _FitScrollArea(QScrollArea):
    """Vertical scroll area that asks for exactly its content's height (at
    its current width, so wrapped text and chip rows are counted) but can
    shrink to a few lines: with enough room it shows everything without a
    scroll bar; on a short screen it scrolls on its own, so the plot below
    keeps its space instead of the whole window scrolling."""

    MIN_HEIGHT = 64

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._last_width = -1

    def _content_height(self) -> int:
        content = self.widget()
        if content is None:
            return 0
        width = self.viewport().width()
        height = content.heightForWidth(width) if content.hasHeightForWidth() and width > 0 else -1
        if height < 0:
            height = content.sizeHint().height()
        return height + 2 * self.frameWidth()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(super().sizeHint().width(), self._content_height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(0, min(self.MIN_HEIGHT, self._content_height()))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if event.size().width() != self._last_width:  # text re-wraps: new height
            self._last_width = event.size().width()
            self.updateGeometry()


class _Chip(QLabel):
    def __init__(self, text: str, tip: str = "", kind: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("Chip")
        if kind:
            self.setProperty("kind", kind)
        self.setToolTip(tip)
        self.setSizePolicy(chip_policy())
        self.setTextFormat(Qt.TextFormat.RichText)


class PlotPanel(QWidget):
    displayModeChanged = pyqtSignal(str)
    matchSettingsChanged = pyqtSignal()  # metric or scope changed: re-rank the last pixel
    windowSizeChanged = pyqtSignal(int)
    savePixelRequested = pyqtSignal()
    pinPixelRequested = pyqtSignal()
    clearPinsRequested = pyqtSignal()
    rasterSettingsRequested = pyqtSignal()
    closePixelRequested = pyqtSignal()
    matchActivated = pyqtSignal(object)  # RankedMatch

    def __init__(self, parent=None):
        super().__init__(parent)
        self._last_pairs = []
        self._last_pixel = None  # dict with w, v, std, matches, metric, label
        self._pins: list[PinnedSpectrum] = []
        self._matches: list[RankedMatch] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)

        # -- header ------------------------------------------------------------
        header = QFrame()
        header.setObjectName("PanelHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        icon_label = QLabel()
        icon_label.setPixmap(theme.icon("spectrum-wave").pixmap(16, 16))
        header_layout.addWidget(icon_label)
        title = QLabel("Spectrum")
        title.setObjectName("PanelHeaderTitle")
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        self.mode_combo = QComboBox()
        _shrinkable(self.mode_combo, chars=18)  # "Normalized (÷ max)"
        self.mode_combo.setToolTip(_MODE_TIPS)
        for mode in DISPLAY_MODES:
            self.mode_combo.addItem(_MODE_LABELS[mode], mode)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        header_layout.addWidget(self.mode_combo)
        layout.addWidget(header)

        # -- plot toolbar --------------------------------------------------------
        toolbar = QHBoxLayout()
        toolbar.setSpacing(2)
        self.home_button = _tool_button("home", "Reset the view")
        self.zoom_button = _tool_button("zoom", "Zoom: drag a rectangle on the plot", checkable=True)
        self.pan_button = _tool_button("pan", "Pan: drag the plot (right-drag to stretch an axis)", checkable=True)
        self.regions_button = _tool_button(
            "regions", "Show spectral regions (VIS/NIR/SWIR), the visible-colour strip and water-vapour absorption bands",
            checkable=True,
        )
        self.regions_button.setChecked(True)
        self.copy_button = _tool_button("copy", "Copy the plot image to the clipboard")
        self.save_button = _tool_button("image", "Save the plot as an image (PNG, SVG, PDF)…")
        self.csv_button = _tool_button("table", "Export the plotted values as CSV…")
        for b in (self.home_button, self.zoom_button, self.pan_button, self.regions_button):
            toolbar.addWidget(b)
        sep = QFrame()
        sep.setObjectName("ToolbarSeparator")
        sep.setFixedSize(1, 16)
        toolbar.addWidget(sep)
        for b in (self.copy_button, self.save_button, self.csv_button):
            toolbar.addWidget(b)
        toolbar.addStretch(1)
        self.hover_hint = QLabel("Hover the plot to read values")
        self.hover_hint.setObjectName("FieldHint")
        toolbar.addWidget(self.hover_hint)
        layout.addLayout(toolbar)

        # -- pixel inspector ------------------------------------------------------
        self.pixel_card = QFrame()
        self.pixel_card.setObjectName("PixelCard")
        card = QVBoxLayout(self.pixel_card)
        card.setContentsMargins(10, 8, 8, 8)
        card.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(6)
        pix_icon = QLabel()
        pix_icon.setPixmap(theme.icon("crosshair").pixmap(16, 16))
        top.addWidget(pix_icon)
        self.pixel_title = QLabel("")
        self.pixel_title.setObjectName("PixelTitle")
        self.pixel_title.setWordWrap(True)
        top.addWidget(self.pixel_title, stretch=1)
        top.addWidget(QLabel("Window"))
        self.window_combo = QComboBox()
        self.window_combo.setToolTip(
            "Average the spectrum over a window of pixels around the click.\n"
            "A 3×3 or 5×5 mean reduces sensor noise, and the plot shows its ±1σ spread."
        )
        for size, label in WINDOW_SIZES:
            self.window_combo.addItem(theme.icon("grid-window"), label, size)
        self.window_combo.currentIndexChanged.connect(lambda _i: self.windowSizeChanged.emit(self.window_size()))
        top.addWidget(self.window_combo)
        self.raster_settings_button = _tool_button("sliders", "Raster settings: band wavelengths, bands used and reflectance scaling for this layer")
        top.addWidget(self.raster_settings_button)
        self.close_pixel_button = _tool_button("close", "Close the pixel view and go back to the selected library spectra")
        top.addWidget(self.close_pixel_button)
        card.addLayout(top)
        self.pixel_detail = QLabel("")
        self.pixel_detail.setObjectName("FieldHint")
        self.pixel_detail.setWordWrap(True)
        self.pixel_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.addWidget(self.pixel_detail)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.save_pixel_button = QPushButton(theme.icon("save-white"), "Save to library…")
        self.save_pixel_button.setObjectName("PrimaryButton")
        self.save_pixel_button.setToolTip("Store this pixel spectrum, with its location, as a new sample in a library")
        self.pin_button = QPushButton(theme.icon("pin"), "Pin")
        self.pin_button.setToolTip("Keep this pixel on the plot while you click others, to compare them")
        self.clear_pins_button = QPushButton(theme.icon("eraser"), "Clear pins")
        self.clear_pins_button.setToolTip("Remove every pinned pixel from the plot")
        actions.addWidget(self.save_pixel_button)
        actions.addWidget(self.pin_button)
        actions.addWidget(self.clear_pins_button)
        actions.addStretch(1)
        card.addLayout(actions)
        self.pixel_card.setVisible(False)

        # -- index chips ----------------------------------------------------------
        self.chips_host = QWidget()
        self.chips = FlowLayout(self.chips_host, spacing=5)
        self.chips_host.setVisible(False)

        # Pixel details and chips share one area that scrolls on its own when
        # the window is short, so the plot and the match list keep their room.
        info = QWidget()
        info.setObjectName("PixelInfo")
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(6)
        info_layout.addWidget(self.pixel_card)
        info_layout.addWidget(self.chips_host)
        self.info_area = _FitScrollArea()
        self.info_area.setObjectName("PixelInfoScroll")
        self.info_area.setWidget(info)
        self.info_area.viewport().setAutoFillBackground(False)
        layout.addWidget(self.info_area)
        self.info_area.setVisible(False)

        # -- plot + matches ------------------------------------------------------
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        plot_container = QFrame()
        plot_container.setObjectName("PlotFrame")
        plot_layout = QVBoxLayout(plot_container)
        plot_layout.setContentsMargins(2, 2, 2, 2)
        self.canvas = SpectralCanvas()
        # Small enough for a 1280×680 laptop screen (1920×1080 at 150 %);
        # the plot grows with the window, and the window scrolls below this.
        self.canvas.setMinimumHeight(150)
        plot_layout.addWidget(self.canvas, stretch=1)
        self._nav = NavigationToolbar2QT(self.canvas, plot_container)
        self._nav.setVisible(False)  # its mechanics drive our own toolbar buttons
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
        self.metric_combo = QComboBox()
        _shrinkable(self.metric_combo, chars=20)  # "Spectral angle (SAM)"
        for metric in ALL_METRICS:
            self.metric_combo.addItem(METRIC_LABELS[metric][0], metric)
            self.metric_combo.setItemData(self.metric_combo.count() - 1, _METRIC_TIPS[metric], Qt.ItemDataRole.ToolTipRole)
        self.metric_combo.setToolTip("How library spectra are ranked against the picked pixel")
        self.metric_combo.currentIndexChanged.connect(lambda _i: self.matchSettingsChanged.emit())
        match_row.addWidget(QLabel("Match by"))
        match_row.addWidget(self.metric_combo)
        matches_layout.addLayout(match_row)
        self.all_libraries_check = QCheckBox("Search all libraries, not just the selected one")
        self.all_libraries_check.toggled.connect(lambda _c: self.matchSettingsChanged.emit())
        matches_layout.addWidget(self.all_libraries_check)
        self.matches_list = QListWidget()
        self.matches_list.setObjectName("MatchList")
        self.matches_list.setMinimumHeight(52)  # two rows; drag the splitter or enlarge the window for more
        self.matches_list.setIconSize(QSize(12, 12))
        self.matches_list.setToolTip("Library spectra ranked against the picked pixel · double-click to find it in the table")
        self.matches_list.itemDoubleClicked.connect(self._on_match_double_clicked)
        matches_layout.addWidget(self.matches_list)
        splitter.addWidget(self.matches_container)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, stretch=1)
        self.matches_container.setVisible(False)

        # -- wiring ---------------------------------------------------------------
        self.home_button.clicked.connect(self._nav.home)
        self.zoom_button.toggled.connect(self._on_zoom_toggled)
        self.pan_button.toggled.connect(self._on_pan_toggled)
        self.regions_button.toggled.connect(self._on_regions_toggled)
        self.copy_button.clicked.connect(self.copy_image)
        self.save_button.clicked.connect(self.save_image)
        self.csv_button.clicked.connect(self.export_csv)
        self.save_pixel_button.clicked.connect(self.savePixelRequested.emit)
        self.pin_button.clicked.connect(self.pinPixelRequested.emit)
        self.clear_pins_button.clicked.connect(self.clearPinsRequested.emit)
        self.raster_settings_button.clicked.connect(self.rasterSettingsRequested.emit)
        self.close_pixel_button.clicked.connect(self.closePixelRequested.emit)
        self._update_pin_buttons()

    # Share of the panel height the pixel details and index chips may use:
    # the plot and the match list always keep the rest.
    INFO_MAX_SHARE = 0.35

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        cap = max(_FitScrollArea.MIN_HEIGHT, int(event.size().height() * self.INFO_MAX_SHARE))
        if self.info_area.maximumHeight() != cap:
            self.info_area.setMaximumHeight(cap)

    # -- state ------------------------------------------------------------------
    def current_mode(self) -> str:
        return self.mode_combo.currentData()

    def current_metric(self) -> str:
        return self.metric_combo.currentData()

    def search_all_libraries(self) -> bool:
        return self.all_libraries_check.isChecked()

    def window_size(self) -> int:
        return int(self.window_combo.currentData() or 1)

    def set_window_size(self, size: int) -> None:
        idx = self.window_combo.findData(size)
        if idx >= 0:
            self.window_combo.blockSignals(True)
            self.window_combo.setCurrentIndex(idx)
            self.window_combo.blockSignals(False)

    def set_compact(self, compact: bool) -> None:
        """Narrow window: shorter match list, no hover hint, so the plot keeps its height."""

        self.matches_list.setMaximumHeight(110 if compact else 16777215)
        self.hover_hint.setVisible(not compact)
        self.all_libraries_check.setText("Search all libraries" if compact else "Search all libraries, not just the selected one")

    def show_match_controls(self, visible: bool) -> None:
        self.matches_container.setVisible(visible)

    def _sync_info_area(self) -> None:
        """Shows the pixel-info area only when it has something to show, and
        re-measures it (its content height changed)."""

        has_content = not self.pixel_card.isHidden() or not self.chips_host.isHidden()
        self.info_area.setVisible(has_content)
        self.info_area.widget().adjustSize()
        self.info_area.updateGeometry()

    def in_pixel_mode(self) -> bool:
        return self._last_pixel is not None

    # -- pins ---------------------------------------------------------------------
    def set_pins(self, pins: list[PinnedSpectrum]) -> None:
        self._pins = list(pins)
        self._update_pin_buttons()
        if self._last_pixel is not None:
            self._redraw_pixel()

    def _update_pin_buttons(self) -> None:
        n = len(self._pins)
        self.clear_pins_button.setVisible(n > 0)
        self.clear_pins_button.setText(f"Clear pins ({n})" if n else "Clear pins")
        if hasattr(self, "info_area"):
            self._sync_info_area()

    # -- plotting ---------------------------------------------------------------
    def show_pairs(self, pairs) -> None:
        self._last_pairs = pairs
        self._last_pixel = None
        self.pixel_card.setVisible(False)
        # Ranked matches belong to a picked pixel: never leave a stale list
        # next to library spectra.
        self._matches = []
        self.matches_list.clear()
        self.matches_container.setVisible(False)
        self.canvas.plot_pairs(pairs, mode=self.current_mode())
        self._after_plot()
        if len(pairs) == 1:
            w, v = pairs[0][1].as_arrays()
            self._show_indices(w, v, None)
        else:
            self._show_indices(None, None, None)

    def show_pixel(self, reading, matches: list[RankedMatch] | None = None, metric: str = "", ranking: bool = False) -> None:
        """Shows a :class:`gis.pixel_extraction.PixelReading` (``matches``
        may arrive later, from the ranking task)."""

        w, v = reading.spectrum.as_arrays()
        self._last_pixel = {
            "w": w, "v": v, "std": reading.std, "matches": list(matches or []), "metric": metric,
            "label": "Picked pixel" if reading.window == 1 else f"Picked pixel ({reading.window}×{reading.window} mean)",
            "ranking": ranking,
        }
        self._matches = list(matches or [])
        self.pixel_card.setVisible(True)
        self.pixel_title.setText(reading.title)
        bits = []
        if reading.lonlat:
            lon, lat = reading.lonlat
            bits.append(f"{abs(lat):.5f}°{'N' if lat >= 0 else 'S'}, {abs(lon):.5f}°{'E' if lon >= 0 else 'W'}")
        bits.append(reading.source.summary())
        if reading.source.notes:
            bits.append("; ".join(reading.source.notes))
        if reading.window > 1:
            bits.append(f"{reading.n_pixels} valid pixels in the window")
        self.pixel_detail.setText(" · ".join(bits))
        self.set_window_size(reading.window)
        self.show_match_controls(True)
        self._redraw_pixel()
        self._fill_matches()
        self._show_indices(w, v, reading)

    def set_matches(self, matches: list[RankedMatch], metric: str) -> None:
        if self._last_pixel is None:
            return
        self._last_pixel.update(matches=list(matches), metric=metric, ranking=False)
        self._matches = list(matches)
        self._redraw_pixel()
        self._fill_matches()

    def show_pixel_comparison(self, pixel_w, pixel_v, matches: list[RankedMatch], metric: str = "") -> None:
        """Backwards-compatible entry point: a bare pixel spectrum + matches."""

        self._last_pixel = {"w": pixel_w, "v": pixel_v, "std": None, "matches": list(matches), "metric": metric,
                            "label": "Clicked pixel", "ranking": False}
        self._matches = list(matches)
        self.show_match_controls(True)
        self._redraw_pixel()
        self._fill_matches()

    def _redraw_pixel(self) -> None:
        p = self._last_pixel
        if p is None:
            return
        title = None
        if p.get("ranking"):
            title = "Picked pixel · ranking the library…"
        self.canvas.plot_pixel_comparison(
            p["w"], p["v"], p["matches"], mode=self.current_mode(), metric=p["metric"], pixel_std=p["std"],
            pixel_label=p["label"], pins=self._pins, title=title,
        )
        self._after_plot()

    def _fill_matches(self) -> None:
        self.matches_list.clear()
        p = self._last_pixel or {}
        if p.get("ranking"):
            self.matches_list.addItem("Ranking…")
            return
        if not self._matches:
            self.matches_list.addItem("No library spectrum overlaps this pixel's wavelengths.")
            return
        for i, match in enumerate(self._matches):
            item = QListWidgetItem(
                f"{i + 1}.  {match.sample.sample_code}   ·   {match.sample.sample_type.replace('_', ' ')}"
                f"   ·   {format_score(match.score.metric, match.score.score)}"
            )
            if i < 5:
                item.setIcon(_swatch(MATCH_COLORS[i % len(MATCH_COLORS)]))
            item.setData(Qt.ItemDataRole.UserRole, i)
            item.setToolTip(f"{match.sample.sample_code}\n{match.spectrum.instrument}")
            self.matches_list.addItem(item)

    def _on_match_double_clicked(self, item) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if idx is not None and 0 <= idx < len(self._matches):
            self.matchActivated.emit(self._matches[idx])

    def _after_plot(self) -> None:
        # the figure was rebuilt: reset the navigation history to this view
        try:
            self._nav.update()
        except Exception:  # noqa: BLE001
            pass

    def _on_mode_changed(self, _index: int) -> None:
        if self._last_pixel is not None:
            self._redraw_pixel()
        else:
            self.canvas.plot_pairs(self._last_pairs, mode=self.current_mode())
            self._after_plot()
        self.displayModeChanged.emit(self.current_mode())

    # -- index chips --------------------------------------------------------------
    def _show_indices(self, w, v, reading) -> None:
        self.chips.clear()
        if w is None:
            self.chips_host.setVisible(False)
            self._sync_info_area()
            return
        found = spectral_indices.compute_indices(w, v)
        relative = reading is not None and reading.source.scaling.value_kind == "relative"
        if reading is not None:
            kind, reason = spectral_indices.suggest_sample_type(w, v)
            self.chips.addWidget(_Chip(f"Looks like <b>{kind.replace('_', ' ')}</b>", f"Suggestion only: {reason}", "suggest"))
        for idx in found:
            text = f"{idx.label} <b>{idx.value:.0f} nm</b>" if idx.key == "REP" else f"{idx.label} <b>{idx.value:.2f}</b>"
            self.chips.addWidget(_Chip(text, idx.description))
        if relative:
            self.chips.addWidget(_Chip("8-bit image: relative values", "Indices of uncalibrated photos describe colour, not reflectance", "warn"))
        if reading is not None and not reading.source.scaling.confident:
            self.chips.addWidget(_Chip(
                "Scaling assumed", f"{reading.source.scaling.note}. Check or set it in Raster settings.", "warn",
            ))
        self.chips_host.setVisible(self.chips.count() > 0)
        self.chips_host.updateGeometry()
        self._sync_info_area()

    # -- toolbar actions ------------------------------------------------------------
    def _on_zoom_toggled(self, checked: bool) -> None:
        if checked and self.pan_button.isChecked():
            self.pan_button.setChecked(False)
        if bool(self._nav.mode.name == "ZOOM") != checked:
            self._nav.zoom()

    def _on_pan_toggled(self, checked: bool) -> None:
        if checked and self.zoom_button.isChecked():
            self.zoom_button.setChecked(False)
        if bool(self._nav.mode.name == "PAN") != checked:
            self._nav.pan()

    def _on_regions_toggled(self, checked: bool) -> None:
        self.canvas.show_regions = checked
        if self._last_pixel is not None:
            self._redraw_pixel()
        else:
            self.canvas.plot_pairs(self._last_pairs, mode=self.current_mode())
            self._after_plot()

    def copy_image(self) -> None:
        QApplication.clipboard().setPixmap(self.canvas.grab())

    def save_image(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save plot", "spectrum.png", "PNG image (*.png);;SVG vector (*.svg);;PDF document (*.pdf)"
        )
        if path:
            self.canvas.figure.savefig(path, dpi=200, facecolor=self.canvas.figure.get_facecolor())

    def export_csv(self) -> None:
        series = [s for s in self.canvas.series if s.w.size]
        if not series:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export plotted spectra", "spectra.csv", "CSV (*.csv)")
        if not path:
            return
        write_series_csv(path, series, _MODE_LABELS.get(self.current_mode(), self.current_mode()))


def write_series_csv(path: str, series, mode_label: str) -> None:
    """Long-format CSV (``series,wavelength_nm,value``) of what is plotted:
    lossless for curves on different wavelength grids."""

    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["series", "wavelength_nm", f"value ({mode_label})"])
        for s in series:
            for w, y in zip(s.w, s.y):
                writer.writerow([s.label, f"{w:.4f}", f"{y:.6g}"])


__all__ = ["PlotPanel", "WINDOW_SIZES", "write_series_csv", "transform_values"]
