"""The Speclib Studio main window: assembles the interface and wires every
widget signal to the :class:`SpectralLibraryStore` and to QGIS itself (map
tool, layer linkage, samples layers, raster pixel reading).

It is a standalone top-level window, not a dock: it has its own taskbar
entry, can be minimised, maximised and resized freely, and never snaps
into the QGIS main window. Its size and position are remembered and
checked against the screens available at the next start.

Layout: a header naming the open store, one toolbar of grouped actions, a
context-sensitive hint line, and the work area. The work area adapts to
the window's width:

- **wide** (≥ 1050 px): three columns (libraries | spectra | plot),
- **medium**: libraries above spectra, the plot beside them,
- **narrow**: everything stacked, with icon-only toolbar buttons.

Everything sits in a scroll area: on a screen too small for the current
layout's minimum size, scroll bars appear instead of widgets being
squeezed or cut off.
"""

from __future__ import annotations

import os
import sqlite3

import numpy as np
from qgis.core import QgsApplication, QgsProject, QgsRasterLayer, QgsSettings
from qgis.PyQt.QtCore import QByteArray, QSize, Qt
from qgis.PyQt.QtGui import QColor, QIcon, QKeySequence
from qgis.PyQt.QtWidgets import (
    QBoxLayout,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

try:
    from qgis.PyQt.QtGui import QAction, QShortcut  # Qt6
except ImportError:  # Qt5
    from qgis.PyQt.QtWidgets import QAction, QShortcut

from .core import examples, processing
from .core.db import BulkAddReport, SpectralLibraryStore
from .core.models import ImportResult, Library, Sample, SensorProfile, Spectrum
from .core.sensors import BUILTIN_SENSORS
from .gis import layers as gis_layers
from .gis.linkage import apply_links
from .gis.map_tool import PixelPickMapTool
from .gis.pixel_extraction import (
    NeedsBandWavelengths,
    PixelReading,
    RasterSpectralSource,
    analyse_layer,
    extract_pixel,
    inspect_layer,
    load_settings,
    save_settings,
    to_layer_crs,
)
from .gis.tasks import RankLibraryTask
from .widgets import screen_fit, theme
from .widgets.export_dialog import MLExportDialog
from .widgets.import_dialog import ImportDialog
from .widgets.library_panel import LibraryPanel
from .widgets.library_resample_dialog import LibraryResampleDialog
from .widgets.link_wizard import LinkSpectraWizard
from .widgets.online_libraries_dialog import OnlineLibrariesDialog
from .widgets.plot_panel import PlotPanel
from .widgets.plots import PIN_COLORS, PinnedSpectrum
from .widgets.raster_settings_dialog import RasterSettingsDialog
from .widgets.save_pixel_dialog import SavePixelDialog
from .widgets.sensor_editor import SensorProfileEditorDialog
from .widgets.smooth_dialog import SmoothDialog
from .widgets.spectra_table import NORMALIZE_METHODS, SpectraTablePanel

SETTINGS_KEY_LAST_STORE = "spectral_manager/last_store_path"
SETTINGS_KEY_WINDOW = "spectral_manager/pixel_window"  # pixel averaging window (1/3/5), not the GUI window
SETTINGS_KEY_GEOMETRY = "spectral_manager/main_window_geometry"
SETTINGS_KEY_ON_TOP = "spectral_manager/keep_on_top"
# Unchanged since 1.0 so existing stores reuse their example library instead of gaining a second one.
QUICK_START_LIBRARY_NAME = "Quick start (soil & vegetation)"
PLUGIN_DIR = os.path.dirname(__file__)
MAX_PINS = 6
WINDOW_TITLE = "Speclib Studio"
DEFAULT_WINDOW_SIZE = QSize(1320, 860)
MIN_WINDOW_SIZE = QSize(400, 320)
_WIDE, _MEDIUM, _NARROW = "wide", "medium", "narrow"
WIDE_MIN_WIDTH, MEDIUM_MIN_WIDTH = 1050, 640
# Below this width the toolbar shows icons only (with tooltips), so the
# window can be made narrow enough to sit beside the QGIS map.
TOOLBAR_TEXT_MIN_WIDTH = 760


def _plural(n: int, singular: str, plural: str | None = None) -> str:
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def layout_mode_for_width(width: int) -> str:
    """The responsive layout used at a given window width."""

    return _WIDE if width >= WIDE_MIN_WIDTH else (_MEDIUM if width >= MEDIUM_MIN_WIDTH else _NARROW)


class _ContentLayout(QVBoxLayout):
    """Top-level layout of the scrolled content.

    A resizable QScrollArea gives content whose layout reports
    height-for-width (any word-wrapped label inside does) its *preferred*
    height for the current width, so it would scroll whenever the window is
    shorter than everything at full size. Hiding height-for-width here makes
    it use the true minimum size instead: the panels shrink first, and the
    window scrolls only below that minimum. Nested layouts still wrap text.
    """

    def hasHeightForWidth(self) -> bool:  # noqa: N802 - Qt API
        return False


def _real_message_bar():
    """A QGIS message bar for in-window notifications, or ``None`` when
    ``qgis.gui`` is not the real QGIS API (unit tests run against a stub)."""

    try:
        from qgis.gui import QgsMessageBar

        if isinstance(QgsMessageBar, type) and issubclass(QgsMessageBar, QWidget):
            return QgsMessageBar()
    except Exception:  # noqa: BLE001 - notifications then go to the QGIS main window
        pass
    return None


class SpectralManagerWindow(QMainWindow):
    """Standalone, resizable and minimisable Speclib Studio window.

    It is deliberately created without a parent: a parented top-level window
    on Windows is "owned" by QGIS, so it has no taskbar button and minimises
    to a stub above the desktop. ``plugin.py`` keeps the only reference and
    closes it on unload and when QGIS quits.
    """

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.setObjectName("SpectralManagerWindow")
        self.setWindowTitle(WINDOW_TITLE)
        self.setWindowIcon(QIcon(os.path.join(PLUGIN_DIR, "resources", "icon.svg")))
        self.setMinimumSize(MIN_WINDOW_SIZE)
        self._iface = iface
        self._store: SpectralLibraryStore | None = None
        self._current_library_id: int | None = None
        self._pixel_tool: PixelPickMapTool | None = None
        self._last_reading: PixelReading | None = None
        self._last_click = None  # (map point, map CRS)
        self._rank_task: RankLibraryTask | None = None
        self._online_dialog: OnlineLibrariesDialog | None = None
        self._sources: dict[str, RasterSpectralSource] = {}  # raster layer id -> how to read it
        self._pairs_cache: dict[int, list] = {}  # library id -> (sample, spectrum) pairs
        self._rank_cache: dict = {}  # sensor-convolved library spectra, see similarity.rank_library
        self._pins: list[PixelReading] = []
        self._markers: list = []
        self._layout_mode: str | None = None
        self._toolbar_text: bool | None = None

        self._build_ui()
        self._apply_stylesheet()
        self._wire_signals()
        self._refresh_recent_store_chip()
        self._restore_window_state()
        try:
            window = int(QgsSettings().value(SETTINGS_KEY_WINDOW, 1))
        except (TypeError, ValueError):
            window = 1
        self.plot_panel.set_window_size(window)
        try:
            QgsProject.instance().layersRemoved.connect(self._on_layers_removed)
        except Exception:  # noqa: BLE001 - not fatal: the cache is also validated on use
            pass

    # -- construction --------------------------------------------------
    def _build_ui(self) -> None:
        outer = QWidget()
        outer.setObjectName("SpectralManagerRoot")
        outer_layout = _ContentLayout(outer)
        outer_layout.setContentsMargins(8, 8, 8, 8)
        outer_layout.setSpacing(6)
        # Notifications appear inside this window (it often covers the QGIS
        # main window, whose own message bar would then be hidden).
        self.message_bar = _real_message_bar()
        if self.message_bar is not None:
            outer_layout.addWidget(self.message_bar)
        self.stacked = QStackedWidget()
        outer_layout.addWidget(self.stacked, stretch=1)
        self.stacked.addWidget(self._build_empty_state_page())
        self.stacked.addWidget(self._build_main_page())

        # On a screen smaller than the layout's minimum size, scroll instead
        # of squeezing or clipping widgets.
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("SpectralManagerScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidget(outer)
        self.setCentralWidget(self.scroll_area)

    def _build_empty_state_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addStretch(2)

        icon_label = QLabel()
        icon_path = os.path.join(PLUGIN_DIR, "resources", "icon.svg")
        icon_label.setPixmap(theme.icon_pixmap(icon_path, 84))
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon_label)
        layout.addSpacing(10)

        heading = QLabel("Speclib Studio")
        heading.setObjectName("EmptyStateHeading")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.setWordWrap(True)  # large type: wraps in a narrow window instead of widening it
        layout.addWidget(heading)
        body = QLabel(
            "Keep field and lab spectra in one GeoPackage store, compare them with any image you can open in "
            "QGIS, and build training libraries straight from image pixels."
        )
        body.setObjectName("EmptyStateBody")
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(body)
        layout.addSpacing(16)

        # Side by side, or stacked in a narrow window (see _apply_responsive_layout).
        buttons = self._welcome_buttons = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.new_store_button = QPushButton(theme.icon("new-database-white"), "Create new store…")
        self.new_store_button.setObjectName("PrimaryButton")
        self.new_store_button.setToolTip("Create a new, empty GeoPackage-backed spectral library store")
        self.open_store_button = QPushButton(theme.icon("folder-open"), "Open existing store…")
        self.open_store_button.setToolTip("Open a spectral library store (.gpkg/.sqlite/.db) you already have")
        buttons.addStretch(1)
        buttons.addWidget(self.new_store_button)
        buttons.addWidget(self.open_store_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.recent_store_chip = self._build_recent_store_chip()
        layout.addSpacing(12)
        layout.addWidget(self.recent_store_chip)
        layout.addSpacing(18)

        steps = QFrame()
        steps.setObjectName("StepsCard")
        steps_layout = QVBoxLayout(steps)
        steps_layout.setContentsMargins(14, 10, 14, 10)
        steps_layout.setSpacing(4)
        title = QLabel("How it works")
        title.setObjectName("PanelHeaderTitle")
        steps_layout.addWidget(title)
        for n, text in enumerate((
            "<b>Open or create a store</b>: one .gpkg file for all your libraries.",
            "<b>Import</b> CSV, ENVI and ASD files, ecosis.org, ECOSTRESS or USGS spectra, or try the examples.",
            "<b>Pick pixel</b> on any raster (GeoTIFF, ENVI, NetCDF, JPEG2000, drone and phone photos, per-band "
            "Landsat and Sentinel-2 files) to compare it with your library.",
            "<b>Save pixels</b> as samples, then <b>Export</b> an ML-ready table.",
        ), start=1):
            step = QLabel(f"<span style='color:{theme.TEAL};font-weight:700'>{n}</span>&nbsp;&nbsp;{text}")
            step.setWordWrap(True)
            step.setObjectName("StepLabel")
            steps_layout.addWidget(step)
        layout.addWidget(steps)
        layout.addStretch(3)
        return page

    def _build_recent_store_chip(self) -> QFrame:
        chip = QFrame()
        chip.setObjectName("RecentStoreChip")
        chip_layout = QHBoxLayout(chip)
        chip_layout.setContentsMargins(12, 8, 8, 8)
        self.recent_store_label = QLabel()
        self.recent_store_label.setWordWrap(True)
        chip_layout.addWidget(self.recent_store_label, stretch=1)
        self.reopen_store_button = QPushButton(theme.icon("history"), "Reopen")
        self.reopen_store_button.setToolTip("Reopen the last spectral library store you used")
        self.reopen_store_button.clicked.connect(self._reopen_last_store)
        chip_layout.addWidget(self.reopen_store_button)
        chip.setVisible(False)
        return chip

    def _refresh_recent_store_chip(self) -> None:
        path = QgsSettings().value(SETTINGS_KEY_LAST_STORE, "", type=str)
        available = bool(path) and os.path.isfile(path)
        self.recent_store_chip.setVisible(available)
        if available:
            self.recent_store_label.setText(f"<b>Last used:</b> {os.path.basename(path)}<br><small>{path}</small>")

    def _reopen_last_store(self) -> None:
        path = QgsSettings().value(SETTINGS_KEY_LAST_STORE, "", type=str)
        if path and os.path.isfile(path):
            self._open_store(path)

    def _toolbar_button(self, icon_name: str, text: str, tooltip: str, menu: QMenu | None = None) -> QToolButton:
        button = QToolButton()
        button.setObjectName("ToolbarButton")
        button.setIcon(theme.icon(icon_name))
        button.setIconSize(QSize(18, 18))
        button.setText(text)
        button.setToolTip(tooltip)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        if menu is not None:
            menu.setToolTipsVisible(True)
            button.setMenu(menu)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        return button

    def _build_main_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        # Header: which store is open, what's in it, and how to change it.
        header = QFrame()
        header.setObjectName("HeaderBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(10, 6, 6, 6)
        store_icon = QLabel()
        store_icon.setPixmap(theme.icon("library-stack").pixmap(22, 22))
        header_layout.addWidget(store_icon)
        name_col = QVBoxLayout()
        name_col.setSpacing(0)
        self.store_name_label = QLabel("")
        self.store_name_label.setObjectName("HeaderStoreName")
        # A long file name must not hold the window wide: it gives up width
        # (the full path stays in the tooltip) and the counts line wraps.
        self.store_name_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.store_name_label.setMinimumWidth(80)
        self.store_counts_label = QLabel("")
        self.store_counts_label.setObjectName("HeaderCounts")
        self.store_counts_label.setWordWrap(True)
        name_col.addWidget(self.store_name_label)
        name_col.addWidget(self.store_counts_label)
        header_layout.addLayout(name_col, stretch=1)
        self.switch_store_button = QPushButton(theme.icon("swap-database"), "Change store…")
        self.switch_store_button.setObjectName("FlatIconButton")
        self.switch_store_button.setToolTip("Close this store and open or create another one")
        header_layout.addWidget(self.switch_store_button)
        self.on_top_action = QAction(theme.icon("pin"), "Keep on top of QGIS", self)
        self.on_top_action.setCheckable(True)
        self.on_top_action.setToolTip(
            "Keep this window above the QGIS main window, so results stay visible while you click "
            "pixels on the map (click again to release)"
        )
        self.on_top_button = QToolButton()
        self.on_top_button.setObjectName("FlatIconButton")
        self.on_top_button.setDefaultAction(self.on_top_action)
        self.on_top_button.setIconSize(QSize(16, 16))
        self.on_top_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.on_top_button.setAutoRaise(True)
        header_layout.addWidget(self.on_top_button)
        layout.addWidget(header)

        # One toolbar, grouped by task.
        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)
        import_menu = QMenu(self)
        self.import_files_action = import_menu.addAction(theme.icon("folder-open"), "Spectra files (CSV, ENVI, ASD)…")
        self.import_external_action = import_menu.addAction(
            theme.icon("globe"), "External libraries (ecosis.org, ECOSTRESS, USGS)…"
        )
        import_menu.addSeparator()
        self.quick_start_action = import_menu.addAction(theme.icon("leaf"), "Example soil && vegetation spectra")
        self.import_button = self._toolbar_button("import", "Import", "Add spectra to the store", import_menu)

        self.pixel_button = self._toolbar_button(
            "crosshair", "Pick pixel",
            "Click any raster pixel on the map to read its spectrum and compare it with your library\n"
            "(multispectral, hyperspectral, drone or photo; GeoTIFF, ENVI, NetCDF, JPEG2000, …)",
        )
        self.pixel_button.setCheckable(True)

        map_menu = QMenu(self)
        self.link_action = map_menu.addAction(theme.icon("link"), "Link samples to layer features…")
        self.show_on_map_action = map_menu.addAction(theme.icon("map-pin"), "Show sample locations on the map")
        map_menu.addSeparator()
        self.raster_settings_action = map_menu.addAction(theme.icon("sliders"), "Raster settings for the active layer…")
        self.raster_settings_action.setToolTip("Band wavelengths, bands used and reflectance scaling of the selected raster layer")
        self.map_button = self._toolbar_button("map-pin", "Map", "Samples on the map, and raster settings", map_menu)

        self.export_button = self._toolbar_button(
            "export", "Export…", "Export the selected library as an ML-ready CSV/Parquet table"
        )

        tools_menu = QMenu(self)
        self.resample_library_action = tools_menu.addAction(
            theme.icon("resample"), "Resample a library onto another's wavelengths…"
        )
        self.sensors_action = tools_menu.addAction(theme.icon("sensor"), "Sensor profiles…")
        self.tools_button = self._toolbar_button("sensor", "Tools", "Cross-library resampling and sensor profiles", tools_menu)

        help_menu = QMenu(self)
        self.help_ask_action = help_menu.addAction(theme.icon("sparkle"), "Ask the help assistant…\tF1")
        self.help_ask_action.setToolTip("Ask any question in plain language; answers include theory and process flowcharts")
        self.help_guide_action = help_menu.addAction(theme.icon("info"), "User guide: getting started")
        self.help_topic_actions = []
        topics_menu = help_menu.addMenu(theme.icon("table"), "How do I…")
        for topic_id, label in (
            ("pick_pixel", "Read a pixel spectrum from an image"), ("raster_settings", "Set band wavelengths or scaling"),
            ("resample_sensor", "Resample spectra to a sensor"), ("continuum_removal", "Run continuum removal"),
            ("smoothing", "Smooth noisy spectra"), ("similarity_metrics", "Understand the match ranking"),
            ("save_pixel", "Build a library from image pixels"), ("ml_export", "Export an ML dataset"),
        ):
            action = topics_menu.addAction(label)
            action.setData(topic_id)
            self.help_topic_actions.append(action)
        help_menu.addSeparator()
        help_menu.addAction(self.on_top_action)
        self.reset_window_action = help_menu.addAction(theme.icon("layers"), "Reset window size and position")
        self.reset_window_action.setToolTip("Fit the window to the current screen and centre it")
        self.about_action = help_menu.addAction(theme.icon("leaf"), "About Speclib Studio")
        self.help_button = self._toolbar_button("info", "Help", "Help assistant, user guide and window options (F1)", help_menu)

        self._toolbar_buttons = (
            self.import_button, self.pixel_button, self.map_button, self.export_button, self.tools_button, self.help_button,
        )
        for button in self._toolbar_buttons[:-1]:
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        toolbar.addWidget(self.help_button)
        layout.addLayout(toolbar)

        self.hint_label = QLabel("")
        self.hint_label.setObjectName("HintBar")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.library_panel = LibraryPanel()
        self.spectra_table = SpectraTablePanel()
        self.plot_panel = PlotPanel()
        self.browser_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.browser_splitter.setChildrenCollapsible(False)
        self.browser_splitter.addWidget(self.library_panel)
        self.browser_splitter.addWidget(self.spectra_table)
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.addWidget(self.browser_splitter)
        self.main_splitter.addWidget(self.plot_panel)
        layout.addWidget(self.main_splitter, stretch=1)
        self._apply_responsive_layout(force=True)
        return page

    def _apply_stylesheet(self) -> None:
        theme.apply_stylesheet(self)

    # -- responsive layout ---------------------------------------------------
    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._apply_responsive_layout()

    def _apply_responsive_layout(self, force: bool = False) -> None:
        width = self.width()
        # Icon-only toolbar on narrow windows; decided from the window width
        # (not the content's), so it can never hold the window wider.
        toolbar_text = width >= TOOLBAR_TEXT_MIN_WIDTH
        if toolbar_text != self._toolbar_text or force:
            self._toolbar_text = toolbar_text
            style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon if toolbar_text else Qt.ToolButtonStyle.ToolButtonIconOnly
            for button in self._toolbar_buttons:
                button.setToolButtonStyle(style)
            self.on_top_button.setToolButtonStyle(style)
            self.switch_store_button.setText("Change store…" if toolbar_text else "")
            self._welcome_buttons.setDirection(
                QBoxLayout.Direction.LeftToRight if toolbar_text else QBoxLayout.Direction.TopToBottom
            )
        mode = layout_mode_for_width(width)
        if mode == self._layout_mode and not force:
            return
        self._layout_mode = mode
        horizontal, vertical = Qt.Orientation.Horizontal, Qt.Orientation.Vertical
        if mode == _WIDE:
            self.main_splitter.setOrientation(horizontal)
            self.browser_splitter.setOrientation(horizontal)
            self.browser_splitter.setSizes([200, 480])
            self.main_splitter.setSizes([680, 520])
        elif mode == _MEDIUM:
            self.main_splitter.setOrientation(horizontal)
            self.browser_splitter.setOrientation(vertical)
            self.browser_splitter.setSizes([150, 400])
            self.main_splitter.setSizes([360, 420])
        else:
            self.main_splitter.setOrientation(vertical)
            self.browser_splitter.setOrientation(vertical)
            self.browser_splitter.setSizes([90, 230])
            self.main_splitter.setSizes([320, 680])
        self.plot_panel.set_compact(mode == _NARROW)
        self.spectra_table.set_compact(mode == _NARROW)
        self.library_panel.set_compact(mode == _NARROW)

    def layout_mode(self) -> str:
        return self._layout_mode or _WIDE

    def _wire_signals(self) -> None:
        self.new_store_button.clicked.connect(lambda: self._choose_store(create=True))
        self.open_store_button.clicked.connect(lambda: self._choose_store(create=False))
        self.switch_store_button.clicked.connect(self._close_store)

        self.library_panel.librarySelected.connect(self._on_library_selected)
        self.library_panel.newLibraryRequested.connect(self._on_new_library_requested)
        self.library_panel.deleteLibraryRequested.connect(self._on_delete_library_requested)
        self.library_panel.quickStartRequested.connect(self._on_quick_start_requested)

        self.spectra_table.selectionChanged.connect(self._on_table_selection_changed)
        self.spectra_table.linkRequested.connect(self._on_link_selected_requested)
        self.spectra_table.deleteRequested.connect(self._on_delete_spectra_requested)
        self.spectra_table.resampleRequested.connect(self._on_resample_requested)
        self.spectra_table.continuumRemovalRequested.connect(self._on_continuum_removal_requested)
        self.spectra_table.normalizeRequested.connect(self._on_normalize_requested)
        self.spectra_table.smoothRequested.connect(self._on_smooth_requested)
        self.spectra_table.exportRequested.connect(self._on_export_selected_requested)

        self.plot_panel.matchSettingsChanged.connect(self._rerank_last_pixel)
        self.plot_panel.windowSizeChanged.connect(self._on_window_size_changed)
        self.plot_panel.savePixelRequested.connect(self._on_save_pixel_requested)
        self.plot_panel.pinPixelRequested.connect(self._on_pin_requested)
        self.plot_panel.clearPinsRequested.connect(self._clear_pins)
        self.plot_panel.rasterSettingsRequested.connect(self._on_pixel_raster_settings)
        self.plot_panel.closePixelRequested.connect(self._close_pixel_view)
        self.plot_panel.matchActivated.connect(self._on_match_activated)

        self.import_files_action.triggered.connect(self._on_import_clicked)
        self.import_external_action.triggered.connect(self._on_online_libraries_clicked)
        self.quick_start_action.triggered.connect(self._on_quick_start_requested)
        self.link_action.triggered.connect(self._on_link_library_requested)
        self.show_on_map_action.triggered.connect(self._on_add_to_map)
        self.raster_settings_action.triggered.connect(self._on_active_layer_raster_settings)
        self.export_button.clicked.connect(self._on_export_library_requested)
        self.resample_library_action.triggered.connect(self._on_resample_library_clicked)
        self.sensors_action.triggered.connect(self._on_sensors_clicked)
        self.pixel_button.toggled.connect(self._on_pixel_tool_toggled)

        self.help_ask_action.triggered.connect(lambda: self._open_help())
        self.help_guide_action.triggered.connect(lambda: self._open_help("getting_started"))
        for action in self.help_topic_actions:
            action.triggered.connect(lambda _c=False, a=action: self._open_help(a.data()))
        self.on_top_action.toggled.connect(self._set_keep_on_top)
        self.reset_window_action.triggered.connect(self.reset_window_geometry)
        self.about_action.triggered.connect(self._show_about)
        help_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.HelpContents), self)
        help_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        help_shortcut.activated.connect(lambda: self._open_help())

    # -- help and window -------------------------------------------------------
    def _open_help(self, topic_id: str | None = None) -> None:
        from .widgets.help_assistant import show_help

        show_help(self, topic_id=topic_id)

    # -- window management -----------------------------------------------------
    def _qgis_main_window(self):
        try:
            return self._iface.mainWindow() if self._iface is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _restore_window_state(self) -> None:
        """Last size/position if it still fits a connected screen, otherwise
        a default size fitted to the screen QGIS is on."""

        settings = QgsSettings()
        geometry = settings.value(SETTINGS_KEY_GEOMETRY, None)
        restored = False
        if isinstance(geometry, QByteArray) and not geometry.isEmpty():
            restored = bool(self.restoreGeometry(geometry))
        if restored:
            screen_fit.ensure_on_screen(self)
        else:
            self.reset_window_geometry()
        on_top = settings.value(SETTINGS_KEY_ON_TOP, False, type=bool)
        self.on_top_action.blockSignals(True)
        self.on_top_action.setChecked(bool(on_top))
        self.on_top_action.blockSignals(False)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(on_top))

    def reset_window_geometry(self) -> None:
        """Default size, fitted to (and centred on) the screen QGIS is on."""

        main = self._qgis_main_window()
        if isinstance(main, QWidget) and main.screen() is not None and self.screen() is not main.screen():
            try:
                self.setScreen(main.screen())
            except Exception:  # noqa: BLE001 - Qt5 has no setScreen; the primary screen is fine
                pass
        if self.isMaximized() or self.isFullScreen():
            self.showNormal()
        screen_fit.fit_to_screen(self, DEFAULT_WINDOW_SIZE, center=True)

    def save_window_state(self) -> None:
        try:
            QgsSettings().setValue(SETTINGS_KEY_GEOMETRY, self.saveGeometry())
        except RuntimeError:  # window already deleted during QGIS shutdown
            pass

    def _set_keep_on_top(self, on_top: bool) -> None:
        QgsSettings().setValue(SETTINGS_KEY_ON_TOP, bool(on_top))
        if bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) == on_top:
            return
        was_visible, was_minimized = self.isVisible(), self.isMinimized()
        geometry = self.saveGeometry()
        # Changing window flags re-creates the native window and hides it.
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on_top)
        if was_visible:
            self.restoreGeometry(geometry)
            if was_minimized:
                self.showMinimized()
            else:
                self.show()

    def bring_to_front(self) -> None:
        """Shows the window (restoring it if minimised) and focuses it."""

        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def _keep_results_visible(self) -> None:
        """After a pixel is picked on the map, lift this window above QGIS
        without taking keyboard focus from the map canvas, so the result is
        visible and the next click still goes to the map."""

        if self.isVisible() and not self.isMinimized():
            self.raise_()

    def _notify(self, level: str, text: str) -> None:
        """Shows a message in this window's message bar, or in the QGIS
        main window's when this window is hidden or minimised.
        ``level`` is ``info``, ``success``, ``warning`` or ``critical``."""

        own = self.message_bar is not None and self.isVisible() and not self.isMinimized()
        bar = self.message_bar if own else self._iface.messageBar()
        push = getattr(bar, f"push{level.capitalize()}")
        push("" if own else WINDOW_TITLE, text)

    def _update_window_title(self) -> None:
        name = os.path.basename(self._store.path) if self._store is not None else ""
        self.setWindowTitle(f"{name} - {WINDOW_TITLE}" if name else WINDOW_TITLE)

    def _show_about(self) -> None:
        version = "?"
        try:
            with open(os.path.join(PLUGIN_DIR, "metadata.txt"), encoding="utf-8") as fh:
                version = next((l.split("=", 1)[1].strip() for l in fh if l.startswith("version=")), "?")
        except OSError:
            pass
        QMessageBox.about(
            self, "About Speclib Studio",
            f"<b>Spectral Library &amp; Field Spectroscopy Manager</b> {version}<br><br>"
            "Field and lab spectral libraries in a GeoPackage store, pixel spectra from any image QGIS opens, "
            "similarity ranking, spectral indices and ML-ready export.<br><br>"
            "Press <b>F1</b> anywhere in the plugin for the help assistant.<br>License: GPL-3.0",
        )

    # -- store lifecycle --------------------------------------------------
    def _choose_store(self, create: bool) -> None:
        if create:
            path, _ = QFileDialog.getSaveFileName(self, "Create spectral library store", "", "GeoPackage (*.gpkg)")
            if not path:
                return
            if not path.lower().endswith(".gpkg"):
                path += ".gpkg"
            if os.path.exists(path):
                # The save dialog already asked "replace?"; release our own handle first.
                if self._store is not None and os.path.abspath(self._store.path) == os.path.abspath(path):
                    self._close_store()
                try:
                    os.remove(path)
                except OSError as exc:
                    QMessageBox.critical(
                        self, "Could not replace file",
                        f"{path} is in use (perhaps loaded as a layer) and can't be replaced:\n{exc}",
                    )
                    return
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "Open spectral library store", "", "GeoPackage/SQLite (*.gpkg *.sqlite *.db)"
            )
            if not path:
                return
        self._open_store(path)

    def _close_store(self) -> None:
        """Closes the open store and resets every piece of state tied to it."""

        self.pixel_button.setChecked(False)
        self._rank_task = None
        self._last_reading = None
        self._last_click = None
        self._clear_pins()
        self._sources.clear()
        self._pairs_cache.clear()
        self._rank_cache.clear()
        if self._online_dialog is not None:
            self._online_dialog.close()
            self._online_dialog = None
        if self._store is not None:
            self._store.close()
            self._store = None
        self._current_library_id = None
        self.spectra_table.set_pairs([])
        self.plot_panel.show_pairs([])
        self.plot_panel.show_match_controls(False)
        self._refresh_recent_store_chip()
        self.stacked.setCurrentIndex(0)
        self._update_window_title()

    def _open_store(self, path: str) -> None:
        try:
            store = SpectralLibraryStore(path)
            store.list_libraries()  # fails fast on a non-store SQLite file
        except Exception as exc:  # noqa: BLE001 - surfaced directly to the user
            QMessageBox.critical(self, "Could not open store", f"{path}\n\n{exc}")
            return
        if self._store is not None:
            self._close_store()
        self._store = store
        self._current_library_id = None
        QgsSettings().setValue(SETTINGS_KEY_LAST_STORE, path)
        self.store_name_label.setText(os.path.basename(path))
        self.store_name_label.setToolTip(path)
        self.stacked.setCurrentIndex(1)
        self._update_window_title()
        self._refresh_libraries()

    def _create_library(self, name: str, description: str = "") -> Library:
        """Used by dialogs' "New…" buttons; refreshes the list right away."""

        library = self._store.create_library(name, description)
        self._refresh_libraries()
        return library

    # -- library list -------------------------------------------------------
    def _library_pairs(self, library_id: int) -> list[tuple[Sample, Spectrum]]:
        pairs = self._pairs_cache.get(library_id)
        if pairs is None:
            pairs = self._store.library_pairs(library_id)
            self._pairs_cache[library_id] = pairs
        return pairs

    def _invalidate_data(self) -> None:
        self._pairs_cache.clear()
        self._rank_cache.clear()

    def _refresh_libraries(self, select_id: int | None = None) -> None:
        if self._store is None:
            return
        self._invalidate_data()
        libraries = self._store.list_libraries()
        counts = self._store.library_sample_counts()
        n_spectra = self._store.count_spectra()
        self.store_counts_label.setText(
            f"{_plural(len(libraries), 'library', 'libraries')} · {_plural(sum(counts.values()), 'sample')} · "
            f"{_plural(n_spectra, 'spectrum', 'spectra')}"
        )
        # refresh() emits librarySelected only when the selection changes;
        # reload the table ourselves when it doesn't.
        before = self._current_library_id
        self.library_panel.refresh(libraries, counts, select_id=select_id)
        if self.library_panel.selected_library_id() == before:
            self._reload_table()
        self._update_hint()

    def _on_library_selected(self, library_id) -> None:
        self._current_library_id = library_id
        self._reload_table()
        self._update_hint()
        if self._last_reading is not None and not self.plot_panel.search_all_libraries():
            self._rank_reading(self._last_reading)

    def _reload_table(self) -> None:
        if self._store is None or self._current_library_id is None:
            self.spectra_table.set_pairs([])
            if self._last_reading is None:
                self.plot_panel.show_pairs([])
            return
        self.spectra_table.set_pairs(self._library_pairs(self._current_library_id))
        if self._last_reading is None:
            self.plot_panel.show_pairs([])

    def _on_table_selection_changed(self, pairs) -> None:
        if not pairs and self._last_reading is not None:
            return  # keep the pixel view when a reload merely cleared the selection
        self._last_reading = None
        self.plot_panel.show_pairs(pairs)

    def _on_new_library_requested(self, name: str, description: str) -> None:
        try:
            library = self._store.create_library(name, description)
        except sqlite3.IntegrityError:
            QMessageBox.warning(self, "Name in use", f"A library named “{name}” already exists.")
            return
        self._refresh_libraries(select_id=library.id)

    def _on_delete_library_requested(self, library_id: int) -> None:
        self._store.delete_library(library_id)
        if self._current_library_id == library_id:
            self._current_library_id = None
        self._refresh_libraries()

    def _update_hint(self) -> None:
        if self._store is None:
            return
        if self.pixel_button.isChecked():
            if self.plot_panel.search_all_libraries():
                scope = "all libraries"
            elif self._current_library_id is not None:
                scope = f"“{self.library_panel.selected_library_name()}”"
            else:
                scope = None
            target = f"its spectrum is compared with {scope}" if scope else "select a library to compare it with"
            text = (
                f"<b>Pick pixel is on.</b> Click a raster pixel on the map: {target}. "
                "Pin pixels to compare them, or save them to a library. Click the button again to stop."
            )
        elif self.library_panel.list_widget.count() == 0:
            text = "Start with <b>Import</b>: bring in your own spectra files, an external library, or the example spectra."
        elif self._current_library_id is not None and self.spectra_table.pair_count() == 0:
            text = (
                f"“{self.library_panel.selected_library_name()}” is empty: use <b>Import</b>, or "
                "<b>Pick pixel</b> and save image pixels into it."
            )
        else:
            text = (
                "Click spectra to plot them (Ctrl/Shift for several) · right-click for processing and export · "
                "<b>Pick pixel</b> compares imagery with this library."
            )
        self.hint_label.setText(text)

    # -- persisting imported spectra -------------------------------------------------
    def _persist(self, pairs: list[tuple[Sample, Spectrum]], library_id: int) -> BulkAddReport:
        return self._store.add_pairs(pairs, library_id)

    def _report_import(self, title: str, report: BulkAddReport, warnings: list[str], errors: dict | None = None) -> None:
        lines = [f"Added {_plural(report.new_spectra, 'spectrum', 'spectra')}"]
        if report.repeat_measurements:
            lines[0] += f", {report.repeat_measurements} of them as repeat measurements of existing samples"
        lines[0] += "."
        if report.duplicates_skipped:
            lines.append(f"Skipped {_plural(len(report.duplicates_skipped), 'spectrum', 'spectra')} already in the library.")
        if errors:
            lines.append(f"{_plural(len(errors), 'file')} could not be read (see details).")
        details = []
        if errors:
            details += ["Files that could not be read:"] + [f"  • {os.path.basename(p)}: {e}" for p, e in errors.items()] + [""]
        if warnings:
            details += ["Notes:"] + [f"  • {w}" for w in warnings]
        if report.duplicates_skipped:
            details += ["", "Already present:"] + [f"  • {c}" for c in report.duplicates_skipped]

        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Warning if errors and not report.new_spectra else QMessageBox.Icon.Information)
        box.setText("\n".join(lines))
        if details:
            box.setInformativeText("Click “Show Details…” for per-file notes.")
            box.setDetailedText("\n".join(details))
        box.exec()

    # -- quick start ---------------------------------------------------------
    def _on_quick_start_requested(self) -> None:
        if self._store is None:
            return
        library = next((l for l in self._store.list_libraries() if l.name == QUICK_START_LIBRARY_NAME), None)
        if library is None:
            library = self._store.create_library(
                QUICK_START_LIBRARY_NAME,
                "Synthetic, physically-plausible soil & vegetation spectra for exploring the plugin "
                "(not measurements: see core/examples.py).",
            )
        report = self._persist(examples.build_example_pairs(), library.id)
        self._refresh_libraries(select_id=library.id)
        if report.duplicates_skipped and not report.new_spectra:
            self._notify("info", "The example spectra are already in this store.")

    # -- import --------------------------------------------------------
    def _on_import_clicked(self) -> None:
        if self._store is None:
            return
        dlg = ImportDialog(
            self._store.list_libraries(), self._current_library_id, parent=self, create_library=self._create_library
        )
        dlg.importCompleted.connect(self._on_import_completed)
        dlg.exec()

    def _on_import_completed(self, results: dict, errors: dict, library_id: int) -> None:
        pairs, warnings = [], []
        for path, result in results.items():
            pairs.extend(zip(result.samples, result.spectra))
            warnings.extend(f"{os.path.basename(path)}: {w}" for w in result.warnings)
        report = self._persist(pairs, library_id)
        self._refresh_libraries(select_id=library_id)
        self._report_import("Import finished", report, warnings, errors)

    # -- external libraries (ecosis.org / JHU-ASTER-ECOSTRESS / USGS SP07) --
    def _on_online_libraries_clicked(self) -> None:
        if self._store is None:
            return
        if self._online_dialog is None or not self._online_dialog.isVisible():
            # Rebuilt (rather than reused) whenever it isn't already open, so its
            # library picker reflects any libraries created since last time.
            self._online_dialog = OnlineLibrariesDialog(
                self._store.list_libraries(), self._current_library_id, parent=self, create_library=self._create_library
            )
            self._online_dialog.importReady.connect(self._on_online_import_ready)
        self._online_dialog.show()
        self._online_dialog.raise_()
        self._online_dialog.activateWindow()

    def _on_online_import_ready(self, result: ImportResult, library_id: int) -> None:
        report = self._persist(list(zip(result.samples, result.spectra)), library_id)
        self._refresh_libraries(select_id=library_id)
        self._report_import("Import finished", report, list(result.warnings))

    # -- linking ------------------------------------------------------------
    def _on_link_library_requested(self) -> None:
        if self._store is None or self._current_library_id is None:
            QMessageBox.information(self, "No library selected", "Select a library first.")
            return
        self._open_link_wizard(self._store.list_samples(library_id=self._current_library_id))

    def _on_link_selected_requested(self) -> None:
        pairs = self.spectra_table.selected_pairs()
        if not pairs:
            return
        unique = {sample.id: sample for sample, _spectrum in pairs}
        self._open_link_wizard(list(unique.values()))

    def _open_link_wizard(self, samples: list[Sample]) -> None:
        if not samples:
            QMessageBox.information(self, "No samples", "This library has no samples to link yet.")
            return
        wizard = LinkSpectraWizard(samples, parent=self)
        if wizard.exec() != QDialog.DialogCode.Accepted:
            return
        layer = wizard.result_layer()
        preview = wizard.result_preview()
        if layer is None or preview is None:
            return
        n_linked = apply_links(
            self._store, preview, layer, layer.id(), populate_location=wizard.result_populate_location()
        )
        self._notify(
            "success", f"Linked {_plural(n_linked, 'sample')} to features of “{layer.name()}”."
        )
        self._invalidate_data()
        self._reload_table()

    # -- sensors ----------------------------------------------------------
    def _on_sensors_clicked(self) -> None:
        SensorProfileEditorDialog(self._store, parent=self).exec()
        self._sources.clear()  # custom sensors may have changed

    def _pick_sensor(self, prompt: str, band_count: int | None = None) -> SensorProfile | None:
        dlg = SensorProfileEditorDialog(self._store, parent=self, pick_mode=True, band_count=band_count, prompt=prompt)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        return dlg.selected_sensor()

    def _custom_sensors(self) -> list[SensorProfile]:
        return self._store.list_sensors() if self._store is not None else []

    # -- cross-library resampling --------------------------------------------
    def _on_resample_library_clicked(self) -> None:
        if self._store is None:
            return
        libraries = self._store.list_libraries()
        if len(libraries) < 2:
            QMessageBox.information(
                self, "Need two libraries", "Create or import at least two libraries first: one to "
                "resample, and one whose wavelengths to resample onto."
            )
            return
        dlg = LibraryResampleDialog(libraries, self._store, self._current_library_id, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._refresh_libraries(select_id=dlg.created_library_id)

    # -- processing actions on selected spectra -----------------------------
    def _save_derived(self, derived: list[Spectrum], failed: list[str], what: str) -> None:
        if derived:
            self._store.add_spectra(derived)
        self._refresh_libraries()
        message = f"{what}: saved {_plural(len(derived), 'new spectrum', 'new spectra')}."
        if failed:
            box = QMessageBox(self)
            box.setWindowTitle("Processing finished")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(message + f"\n{_plural(len(failed), 'spectrum', 'spectra')} could not be processed.")
            box.setDetailedText("\n".join(failed))
            box.exec()
        else:
            self._notify("success", message)

    def _on_resample_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        sensor = self._pick_sensor(
            f"Simulate a sensor's bands for {_plural(len(pairs), 'spectrum', 'spectra')}: each spectrum is "
            "convolved with the sensor's band response functions."
        )
        if sensor is None:
            return
        derived, failed = [], []
        for sample, spectrum in pairs:
            try:
                new_spectrum = processing.resample_spectrum_to_sensor(spectrum, sensor)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum.sample_id = sample.id
            derived.append(new_spectrum)
        self._save_derived(derived, failed, f"Resampled to {sensor.label}")

    def _on_continuum_removal_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        derived, failed = [], []
        for sample, spectrum in pairs:
            w, v = spectrum.as_arrays()
            try:
                removed = processing.continuum_removed(w, v)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum = spectrum.replace_values(
                w, removed, instrument=f"{spectrum.instrument} [continuum removed]".strip()
            )
            new_spectrum.sample_id = sample.id
            derived.append(new_spectrum)
        self._save_derived(derived, failed, "Continuum removal")

    def _on_normalize_requested(self, pairs: list[tuple[Sample, Spectrum]], method: str) -> None:
        label = next((lbl for lbl, m, _tip in NORMALIZE_METHODS if m == method), method)
        derived, failed = [], []
        for sample, spectrum in pairs:
            w, v = spectrum.as_arrays()
            try:
                normalized = processing.normalize(v, wavelengths_nm=w, method=method)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum = spectrum.replace_values(
                w, normalized, instrument=f"{spectrum.instrument} [normalized: {method}]".strip()
            )
            new_spectrum.sample_id = sample.id
            derived.append(new_spectrum)
        self._save_derived(derived, failed, f"Normalize ({label.lower()})")

    def _on_smooth_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        w0 = np.asarray(pairs[0][1].wavelengths_nm)
        median_step = float(np.median(np.diff(w0))) if w0.size > 1 else None
        dlg = SmoothDialog(len(pairs), median_step, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        window, polyorder = dlg.window_length(), dlg.polyorder()
        derived, failed = [], []
        for sample, spectrum in pairs:
            try:
                new_spectrum = processing.smooth_spectrum(spectrum, window_length=window, polyorder=polyorder)
            except ValueError as exc:
                failed.append(f"{sample.sample_code}: {exc}")
                continue
            new_spectrum = new_spectrum.replace_values(
                new_spectrum.wavelengths_nm, new_spectrum.values,
                instrument=f"{spectrum.instrument} [Savitzky-Golay {window}/{polyorder}]".strip(),
            )
            new_spectrum.sample_id = sample.id
            derived.append(new_spectrum)
        self._save_derived(derived, failed, "Smoothing")

    def _on_delete_spectra_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        noun = _plural(len(pairs), "spectrum", "spectra")
        reply = QMessageBox.question(
            self,
            "Delete spectra",
            f"Delete {noun}? Samples left without any spectrum are removed too.\n\nThis cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._store.delete_spectra([spectrum.id for _sample, spectrum in pairs])
        self._refresh_libraries()

    # -- export -----------------------------------------------------------
    def _on_export_library_requested(self) -> None:
        if self._store is None or self._current_library_id is None:
            QMessageBox.information(self, "No library selected", "Select a library first.")
            return
        pairs = self._library_pairs(self._current_library_id)
        self._open_export_dialog(pairs, self.library_panel.selected_library_name())

    def _on_export_selected_requested(self, pairs: list[tuple[Sample, Spectrum]]) -> None:
        self._open_export_dialog(pairs, f"{self.library_panel.selected_library_name()}_selection")

    def _open_export_dialog(self, pairs: list[tuple[Sample, Spectrum]], name: str) -> None:
        if not pairs:
            QMessageBox.information(self, "Nothing to export", "This library has no spectra yet.")
            return
        MLExportDialog(pairs, self._store, parent=self, default_name=name).exec()

    # -- add samples to map -------------------------------------------------
    def _on_add_to_map(self) -> None:
        if self._store is None or self._current_library_id is None:
            QMessageBox.information(self, "No library selected", "Select a library first.")
            return
        library = self._store.get_library(self._current_library_id)
        samples = self._store.list_samples(library_id=self._current_library_id)
        try:
            layer = gis_layers.add_samples_layer_to_project(samples, name=f"Spectral samples - {library.name}")
        except ValueError:
            QMessageBox.information(
                self, "No sample locations",
                "None of this library's samples has coordinates yet.\n\nUse Map ▸ Link samples to layer "
                "features… (it can copy each sample's location from its feature), or save image pixels into "
                "the library with Pick pixel.",
            )
            return
        except RuntimeError as exc:
            QMessageBox.warning(self, "Could not add layer", str(exc))
            return
        self._notify(
            "success", f"Added {_plural(layer.featureCount(), 'sample location')} to the map."
        )

    # -- pixel picking -------------------------------------------------------
    def _on_pixel_tool_toggled(self, checked: bool) -> None:
        canvas = self._iface.mapCanvas()
        if checked:
            if self._store is None:
                self.pixel_button.blockSignals(True)
                self.pixel_button.setChecked(False)
                self.pixel_button.blockSignals(False)
                return
            self._pixel_tool = PixelPickMapTool(canvas, self._on_pixel_picked)
            self._pixel_tool.deactivated.connect(self._on_pixel_tool_deactivated)
            canvas.setMapTool(self._pixel_tool)
            self.pixel_button.setIcon(theme.icon("crosshair-white"))
        else:
            self.pixel_button.setIcon(theme.icon("crosshair"))
            if self._pixel_tool is not None:
                tool, self._pixel_tool = self._pixel_tool, None
                canvas.unsetMapTool(tool)
        self._update_hint()

    def _on_pixel_tool_deactivated(self) -> None:
        # Another map tool was chosen in QGIS: reflect that on our button.
        self._pixel_tool = None
        self.pixel_button.blockSignals(True)
        self.pixel_button.setChecked(False)
        self.pixel_button.blockSignals(False)
        self.pixel_button.setIcon(theme.icon("crosshair"))
        self._update_hint()

    def _project_rasters(self) -> list[QgsRasterLayer]:
        try:
            return [l for l in QgsProject.instance().mapLayers().values() if isinstance(l, QgsRasterLayer)]
        except Exception:  # noqa: BLE001
            return []

    def _raster_under_click(self, point) -> QgsRasterLayer | None:
        """The active layer if it is a raster that contains the click;
        otherwise the topmost visible raster whose footprint contains it:
        so users don't have to select the layer in the Layers panel first."""

        canvas = self._iface.mapCanvas()
        canvas_crs = canvas.mapSettings().destinationCrs()

        def contains(layer) -> bool:
            try:
                return layer.isValid() and layer.extent().contains(to_layer_crs(layer, point, canvas_crs))
            except Exception:  # noqa: BLE001 - a failed reprojection just rules the layer out
                return False

        active = self._iface.activeLayer()
        if isinstance(active, QgsRasterLayer) and contains(active):
            return active
        for layer in canvas.layers():
            if isinstance(layer, QgsRasterLayer) and contains(layer):
                return layer
        return None

    def _on_layers_removed(self, layer_ids) -> None:
        removed = set(layer_ids)
        for key, source in list(self._sources.items()):
            if key in removed or removed & set(source.layer_ids):
                del self._sources[key]

    def _source_for_layer(self, layer: QgsRasterLayer, *, ask: bool = True) -> RasterSpectralSource | None:
        """How to read spectra from ``layer``, asking the user (Raster
        settings) when the image documents no wavelengths. ``None`` if the
        layer cannot be read or the user cancelled."""

        cached = self._sources.get(layer.id())
        if cached is not None:
            return cached
        settings = load_settings(layer)
        custom = self._custom_sensors()
        try:
            source = analyse_layer(layer, settings=settings, custom_sensors=custom, project_layers=self._project_rasters())
        except NeedsBandWavelengths as need:
            if len(need.candidates) == 1:
                settings.sensor_key = need.candidates[0].key
                save_settings(layer, settings)
                self._notify(
                    "info", f"“{layer.name()}” has no wavelength metadata; its {need.n_bands} bands are read as "
                    f"{need.candidates[0].label}. Change this in Map ▸ Raster settings.",
                )
            elif not ask or not self._edit_raster_settings(layer, prompt=str(need) + "."):
                return None
            return self._source_for_layer(layer, ask=False)
        except ValueError as exc:
            self._notify("warning", str(exc))
            return None
        self._sources[layer.id()] = source
        return source

    def _edit_raster_settings(self, layer: QgsRasterLayer, prompt: str = "") -> bool:
        """Opens Raster settings for ``layer``; True if the user saved."""

        try:
            inspection = inspect_layer(layer, self._custom_sensors())
        except Exception as exc:  # noqa: BLE001
            self._notify("warning", f"Cannot inspect “{layer.name()}”: {exc}")
            return False
        if len(inspection.desc.bands) == 1 and inspection.auto_wavelengths is None:
            QMessageBox.information(
                self, "Single-band raster",
                f"“{layer.name()}” has one band, so on its own it has no spectrum.\n\nLoad the scene's other band "
                "files as layers too (Landsat …_SR_B1…B7.TIF and Sentinel-2 …_B02…B12.jp2 band files are "
                "assembled automatically), or use a multi-band image.",
            )
            return False
        sensors = list(BUILTIN_SENSORS.values()) + self._custom_sensors()
        dlg = RasterSettingsDialog(layer.name(), inspection, load_settings(layer), sensors, parent=self, prompt=prompt)
        if dlg.exec() != QDialog.DialogCode.Accepted or dlg.result_settings() is None:
            return False
        save_settings(layer, dlg.result_settings())
        self._sources.pop(layer.id(), None)
        try:
            QgsProject.instance().setDirty(True)
        except Exception:  # noqa: BLE001
            pass
        return True

    def _on_active_layer_raster_settings(self) -> None:
        layer = self._iface.activeLayer()
        if not isinstance(layer, QgsRasterLayer):
            QMessageBox.information(self, "No raster selected", "Select a raster layer in the Layers panel first.")
            return
        if self._edit_raster_settings(layer):
            self._reread_last_pixel(only_layer=layer.id())

    def _on_pixel_raster_settings(self) -> None:
        if self._last_reading is None:
            self._on_active_layer_raster_settings()
            return
        layer = self._last_reading.source.anchor
        if self._edit_raster_settings(layer):
            self._reread_last_pixel()

    def _on_pixel_picked(self, point) -> None:
        if self._store is None:
            return
        layer = self._raster_under_click(point)
        if layer is None:
            self._notify(
                "info", "There is no visible raster layer under that point: add or show an image there."
            )
            return
        source = self._source_for_layer(layer)
        if source is None:
            return
        canvas_crs = self._iface.mapCanvas().mapSettings().destinationCrs()
        self._read_and_show(source, point, canvas_crs)

    def _read_and_show(self, source: RasterSpectralSource, point, crs) -> None:
        try:
            reading = extract_pixel(source, point, crs, window=self.plot_panel.window_size())
        except ValueError as exc:
            self._notify("warning", str(exc))
            return
        self._last_reading = reading
        self._last_click = (point, crs)
        self._place_marker(point)
        ranking = self._can_rank()
        self.plot_panel.show_pixel(reading, ranking=ranking)
        self._keep_results_visible()
        if ranking:
            self._rank_reading(reading)

    def _reread_last_pixel(self, only_layer: str | None = None) -> None:
        if self._last_reading is None or self._last_click is None:
            return
        layer = self._last_reading.source.anchor
        if only_layer is not None and layer.id() != only_layer:
            return
        source = self._source_for_layer(layer)
        if source is not None:
            self._read_and_show(source, *self._last_click)

    def _on_window_size_changed(self, size: int) -> None:
        QgsSettings().setValue(SETTINGS_KEY_WINDOW, int(size))
        if self._last_reading is not None and self._last_click is not None:
            self._read_and_show(self._last_reading.source, *self._last_click)

    def _close_pixel_view(self) -> None:
        self._last_reading = None
        self._last_click = None
        self._remove_markers(keep_pins=True)
        self.plot_panel.show_pairs(self.spectra_table.selected_pairs())

    # -- ranking -----------------------------------------------------------------
    def _can_rank(self) -> bool:
        return self._store is not None and (self.plot_panel.search_all_libraries() or self._current_library_id is not None)

    def _rerank_last_pixel(self) -> None:
        self._update_hint()
        if self._last_reading is not None:
            self._rank_reading(self._last_reading)

    def _rank_reading(self, reading: PixelReading) -> None:
        if not self._can_rank():
            self.plot_panel.set_matches([], "")
            return
        if self.plot_panel.search_all_libraries():
            pairs = [p for lib in self._store.list_libraries() for p in self._library_pairs(lib.id)]
        else:
            pairs = self._library_pairs(self._current_library_id)
        metric = self.plot_panel.current_metric()
        query_w, query_v = reading.spectrum.as_arrays()
        sensor = reading.source.as_sensor()
        if sensor is not None and len(sensor.bands) != len(query_w):
            sensor = None  # bands dropped as no-data at this pixel: compare on the common grid instead
        task = RankLibraryTask(query_w, query_v, pairs, metric=metric, top_n=25, sensor=sensor, cache=self._rank_cache)
        task.taskCompleted.connect(lambda: self._on_ranking_finished(task))
        task.taskTerminated.connect(lambda: self._on_ranking_failed(task))
        self._rank_task = task
        QgsApplication.taskManager().addTask(task)

    def _rank_pixel(self, spectrum: Spectrum, sensor: SensorProfile | None) -> None:
        """Backwards-compatible: rank a bare spectrum (no reading)."""

        if not self._can_rank():
            return
        if self.plot_panel.search_all_libraries():
            pairs = [p for lib in self._store.list_libraries() for p in self._library_pairs(lib.id)]
        else:
            pairs = self._library_pairs(self._current_library_id)
        query_w, query_v = spectrum.as_arrays()
        task = RankLibraryTask(query_w, query_v, pairs, metric=self.plot_panel.current_metric(), top_n=25, sensor=sensor)
        task.taskCompleted.connect(lambda: self._on_ranking_finished(task, spectrum))
        task.taskTerminated.connect(lambda: self._on_ranking_failed(task))
        self._rank_task = task
        QgsApplication.taskManager().addTask(task)

    def _on_ranking_finished(self, task: RankLibraryTask, spectrum: Spectrum | None = None) -> None:
        if task is not self._rank_task:
            return  # superseded by a newer click
        self._rank_task = None
        if spectrum is not None and self._last_reading is None:
            w, v = spectrum.as_arrays()
            self.plot_panel.show_pixel_comparison(w, v, task.ranked, metric=task.metric)
            return
        self.plot_panel.set_matches(task.ranked, task.metric)

    def _on_ranking_failed(self, task: RankLibraryTask) -> None:
        if task is not self._rank_task:
            return
        self._rank_task = None
        self.plot_panel.set_matches([], task.metric)
        if task.error:
            self._notify("warning", f"Could not rank the library: {task.error}")

    def _on_match_activated(self, match) -> None:
        """Double-click on a match: show it in its library's table."""

        if match.sample.library_id != self._current_library_id:
            self.library_panel.select_library(match.sample.library_id)
        self.spectra_table.select_spectrum(match.spectrum.id)

    # -- pins & markers -------------------------------------------------------------
    def _on_pin_requested(self) -> None:
        if self._last_reading is None:
            return
        if any(self._same_pixel(p, self._last_reading) for p in self._pins):
            return  # already pinned
        if len(self._pins) >= MAX_PINS:
            self._pins.pop(0)
        self._pins.append(self._last_reading)
        self._sync_pins()

    @staticmethod
    def _same_pixel(a: PixelReading, b: PixelReading) -> bool:
        if a.source.anchor.id() != b.source.anchor.id() or a.window != b.window:
            return False
        if a.position is not None and b.position is not None:
            return a.position == b.position
        return a.spectrum.values == b.spectrum.values

    def _clear_pins(self) -> None:
        self._pins = []
        self._sync_pins()

    def _sync_pins(self) -> None:
        pinned = [PinnedSpectrum(p.title.split(" · ", 1)[-1] if p.position else p.title, p.spectrum) for p in self._pins]
        self.plot_panel.set_pins(pinned)
        self._remove_markers(keep_pins=False)
        for i, reading in enumerate(self._pins):
            if reading.map_point is not None:
                self._add_marker(reading.map_point, PIN_COLORS[i % len(PIN_COLORS)], pinned=True)
        if self._last_click is not None and self._last_reading is not None:
            self._add_marker(self._last_click[0], None, pinned=False)

    def _place_marker(self, point) -> None:
        self._remove_markers(keep_pins=True)
        self._add_marker(point, None, pinned=False)

    def _add_marker(self, point, color: str | None, pinned: bool) -> None:
        try:
            from qgis.gui import QgsVertexMarker

            icon_types = getattr(QgsVertexMarker, "IconType", QgsVertexMarker)  # scoped (QGIS 4) or flat (QGIS 3)
            marker = QgsVertexMarker(self._iface.mapCanvas())
            marker.setCenter(point)
            marker.setIconType(icon_types.ICON_CIRCLE if pinned else icon_types.ICON_CROSS)
            marker.setIconSize(11 if pinned else 16)
            marker.setPenWidth(3 if pinned else 2)
            marker.setColor(QColor(color or theme.TEAL))
            marker.setFillColor(QColor(255, 255, 255, 150) if pinned else QColor(0, 0, 0, 0))
            self._markers.append((marker, pinned))
        except Exception:  # noqa: BLE001 - markers are a nicety; never block picking
            pass

    def _remove_markers(self, keep_pins: bool) -> None:
        kept = []
        for marker, pinned in self._markers:
            if keep_pins and pinned:
                kept.append((marker, pinned))
                continue
            try:
                self._iface.mapCanvas().scene().removeItem(marker)
            except Exception:  # noqa: BLE001
                pass
        self._markers = kept

    # -- saving pixels ---------------------------------------------------------------
    def _unique_code(self, library_id: int, code: str, taken: set[str]) -> str:
        if code not in taken:
            return code
        n = 2
        while f"{code}_{n}" in taken:
            n += 1
        return f"{code}_{n}"

    def _on_save_pixel_requested(self) -> None:
        reading = self._last_reading
        if reading is None or self._store is None:
            return
        dlg = SavePixelDialog(
            reading, self._store.list_libraries(), self._current_library_id, n_pins=len(self._pins),
            create_library=self._create_library, parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        library_id = dlg.library_id()
        taken = {s.sample_code for s in self._store.list_samples(library_id=library_id)}
        readings = [(reading, dlg.sample_code())]
        if dlg.save_pins():
            for i, pin in enumerate(self._pins, start=1):
                if not self._same_pixel(pin, reading):
                    readings.append((pin, f"{dlg.sample_code()}_pin{i}"))
        pairs = []
        for rd, code in readings:
            code = self._unique_code(library_id, code, taken)
            taken.add(code)
            pairs.append(self._reading_to_pair(rd, code, dlg.sample_type(), dlg.notes() if rd is reading else rd.title))
        report = self._persist(pairs, library_id)
        self._refresh_libraries(select_id=library_id)
        self._notify(
            "success", f"Saved {_plural(report.new_spectra, 'pixel spectrum', 'pixel spectra')} to “{self._store.get_library(library_id).name}”.",
        )

    @staticmethod
    def _reading_to_pair(reading: PixelReading, code: str, sample_type: str, notes: str) -> tuple[Sample, Spectrum]:
        lon, lat = reading.lonlat if reading.lonlat else (None, None)
        metadata = {
            "source": "image pixel",
            "layer": reading.source.label,
            "raster": reading.source.anchor.source(),
            "window": reading.window,
            "n_pixels": reading.n_pixels,
            "wavelengths_from": reading.source.wavelength_source,
            "scaling": reading.source.scaling.note,
        }
        if reading.position is not None:
            metadata.update(row=reading.position.row + 1, col=reading.position.col + 1)
        if reading.std is not None:
            metadata["window_std"] = [round(float(s), 6) for s in reading.std]
        sample = Sample(
            id=None, library_id=None, sample_code=code, sample_type=sample_type,
            longitude=lon, latitude=lat, notes=notes, metadata=metadata,
        )
        spectrum = reading.spectrum.replace_values(reading.spectrum.wavelengths_nm, reading.spectrum.values)
        return sample, spectrum

    # -- lifecycle -----------------------------------------------------------
    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        # The title-bar "x" only hides the window: plugin.py reuses the same
        # instance on the next open, so the store connection must stay open
        # here (see shutdown() for the real teardown).
        self.save_window_state()
        self.pixel_button.setChecked(False)
        self._remove_markers(keep_pins=False)
        super().closeEvent(event)

    def shutdown(self) -> None:
        """Real teardown, called once from ``plugin.py`` (plugin unload or
        QGIS quitting)."""

        if self.isVisible():
            self.save_window_state()
        try:
            QgsProject.instance().layersRemoved.disconnect(self._on_layers_removed)
        except Exception:  # noqa: BLE001
            pass
        self._remove_markers(keep_pins=False)
        if self._pixel_tool is not None:
            self._iface.mapCanvas().unsetMapTool(self._pixel_tool)
            self._pixel_tool = None
        if self._online_dialog is not None:
            self._online_dialog.close()
            self._online_dialog = None
        if self._store is not None:
            self._store.close()
            self._store = None
