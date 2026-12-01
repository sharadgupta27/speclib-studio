"""The standalone main window: never a dock, minimisable, fits small
screens, scrolls instead of clipping, and keeps results visible.

Same harness as test_plugin_imports.py: stub ``qgis.core``/``qgis.gui``,
real Qt widgets under an offscreen QApplication. The real-QGIS behaviour
(QgsMessageBar inside the window, map-canvas picking) is covered by
docs/MANUAL_TEST_CHECKLIST.md and the headless QGIS 4 run.
"""

from __future__ import annotations

import importlib
import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests import qgis_stub

qgis_stub.install()

QtCore = importlib.import_module("qgis.PyQt.QtCore")
QtWidgets = importlib.import_module("qgis.PyQt.QtWidgets")
Qt = QtCore.Qt


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def window(qapp, tmp_path):
    from spectral_library_manager.main_window import SpectralManagerWindow

    win = SpectralManagerWindow(MagicMock())
    win._open_store(str(tmp_path / "store.gpkg"))
    yield win
    win.shutdown()
    win.close()
    win.deleteLater()


# -- pure geometry ------------------------------------------------------------
def test_fit_rect_shrinks_a_window_taller_than_the_screen():
    from spectral_library_manager.widgets.screen_fit import fit_rect

    # 1920x1080 at 150 % scaling: 1280x680 logical pixels above the taskbar
    x, y, w, h = fit_rect(100, 50, 1320, 860, (0, 0, 1280, 680))
    assert (w, h) == (1280, 680)
    assert (x, y) == (0, 0)


def test_fit_rect_pulls_an_off_screen_window_back():
    from spectral_library_manager.widgets.screen_fit import fit_rect

    # geometry saved on a second monitor that is now disconnected
    assert fit_rect(2500, 300, 800, 600, (0, 0, 1920, 1040)) == (1120, 300, 800, 600)
    assert fit_rect(-900, -200, 800, 600, (0, 0, 1920, 1040)) == (0, 0, 800, 600)


def test_fit_rect_respects_the_minimum_and_keeps_the_title_bar_visible():
    from spectral_library_manager.widgets.screen_fit import fit_rect

    # a dialog whose minimum is taller than the screen: pinned to the top
    # edge, so the title bar stays reachable and only the bottom overflows;
    # horizontally it fits, so it keeps its position
    assert fit_rect(200, 200, 500, 700, (0, 0, 1024, 560), min_size=(400, 600)) == (200, 0, 500, 600)


def test_fit_rect_centres_on_request():
    from spectral_library_manager.widgets.screen_fit import fit_rect

    assert fit_rect(0, 0, 800, 600, (100, 0, 1920, 1040), center=True) == (660, 220, 800, 600)


# -- the window ----------------------------------------------------------------
def test_window_is_a_standalone_minimisable_main_window(window):
    assert isinstance(window, QtWidgets.QMainWindow)
    assert not isinstance(window, QtWidgets.QDockWidget)
    assert window.parent() is None  # own taskbar button; minimises like any application window
    assert window.isWindow()
    window.show()
    assert window.windowHandle() is not None
    assert window.windowType() == Qt.WindowType.Window  # not a Tool, Dialog or dock
    flags = window.windowFlags()
    assert flags & Qt.WindowType.WindowMinimizeButtonHint
    assert flags & Qt.WindowType.WindowMaximizeButtonHint
    assert flags & Qt.WindowType.WindowCloseButtonHint


def test_window_title_names_the_open_store(window):
    assert window.windowTitle() == "store.gpkg - Speclib Studio"
    window._close_store()
    assert window.windowTitle() == "Speclib Studio"


def test_content_scrolls_instead_of_clipping(window):
    window.show()
    window.resize(560, 420)  # far smaller than the stacked layout's minimum
    window._apply_responsive_layout()
    QtWidgets.QApplication.processEvents()
    assert window.centralWidget() is window.scroll_area
    content = window.scroll_area.widget()
    # content keeps its minimum size; the scroll bar makes the rest reachable
    assert content.height() >= content.minimumSizeHint().height()
    assert window.scroll_area.verticalScrollBar().maximum() > 0


def _settle():
    # Qt propagates minimum-size changes one layout level per event-loop
    # pass (posted LayoutRequest events), as a live QGIS does within a frame.
    for _ in range(6):
        QtWidgets.QApplication.processEvents()


def test_no_scroll_bars_when_the_window_is_large_enough(window):
    # wrapped labels must not make the scroll area demand their full
    # preferred height (regression: the plot was pushed below the fold)
    window._on_quick_start_requested()
    window.spectra_table.table.selectRow(0)
    window.show()
    window.resize(1300, 900)
    _settle()
    assert window.scroll_area.verticalScrollBar().maximum() == 0
    assert window.scroll_area.horizontalScrollBar().maximum() == 0


def test_narrow_window_uses_icon_toolbar_and_stays_narrow(window):
    window.show()
    window.resize(600, 700)
    window._apply_responsive_layout()
    _settle()
    assert window.layout_mode() == "narrow"
    assert window.import_button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    assert window.on_top_button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
    # The narrow layout fits inside its own breakpoint, so it never scrolls
    # sideways. (Font-independent: the stub's fallback fonts are much larger
    # than QGIS's; the headless QGIS 4 run checks 470 px with Segoe UI 9 pt.)
    assert window.scroll_area.widget().minimumSizeHint().width() <= 600
    window.resize(1300, 800)
    window._apply_responsive_layout()
    assert window.layout_mode() == "wide"
    assert window.import_button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon


def test_keep_on_top_toggles_the_window_flag(window):
    window.show()
    window.on_top_action.setChecked(True)
    assert window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert window.isVisible()  # re-shown after the flag change
    window.on_top_action.setChecked(False)
    assert not (window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    assert window.isVisible()


def test_bring_to_front_restores_a_minimised_window(window):
    window.show()
    window.showMinimized()
    window.bring_to_front()
    assert window.isVisible()
    assert not window.isMinimized()


def test_reset_geometry_fits_the_screen(window):
    window.show()
    window.resize(5000, 4000)
    window.reset_window_geometry()
    area = window.screen().availableGeometry()
    assert window.width() <= area.width()
    assert window.height() <= area.height()


def test_notifications_fall_back_to_qgis_when_hidden(window):
    iface = window._iface
    window.hide()
    window._notify("warning", "outside the raster")
    iface.messageBar().pushWarning.assert_called_with("Speclib Studio", "outside the raster")


def test_short_plot_leaves_ranked_matches_to_the_match_list(qapp):
    from spectral_library_manager.widgets.plots import SpectralCanvas

    canvas = SpectralCanvas()

    def legend_labels(height_in):
        canvas.figure.clear()
        canvas.figure.set_size_inches(5, height_in)
        ax = canvas.figure.add_subplot(111)
        for label in ("#1 soil-a (SAM 3.1°)", "#2 soil-b (SAM 4.0°)", "#3 veg-c (SAM 9.2°)", "#4 veg-d (SAM 9.9°)"):
            ax.plot([400, 900], [0.1, 0.3], label=label)
        ax.plot([400, 900], [0.2, 0.25], label="Picked pixel")
        canvas._legend(ax, canvas._colors())
        return [t.get_text() for t in canvas._legend_artist.get_texts()]

    assert legend_labels(2.5) == ["Picked pixel"]  # short plot: the match list is the legend
    assert "#1 soil-a (SAM 3.1°)" in legend_labels(5.0)  # tall plot: full legend


def test_help_window_follows_its_owner(qapp):
    from spectral_library_manager.widgets import help_assistant

    owner_a, owner_b = QtWidgets.QWidget(), QtWidgets.QWidget()
    try:
        win = help_assistant.help_window(owner_a)
        assert win.parentWidget() is owner_a
        assert help_assistant.help_window(owner_b) is win  # still one help window
        assert win.parentWidget() is owner_b
        assert win.isWindow()
    finally:
        help_assistant.close_help()


def test_plugin_opens_one_window_and_closes_it_on_unload(qapp, monkeypatch):
    from spectral_library_manager import plugin as plugin_module

    monkeypatch.setattr(plugin_module.venv_manager, "missing_required_packages", lambda: [])
    monkeypatch.setattr(plugin_module.venv_manager, "ensure_venv_packages_available", lambda: None)
    plug = plugin_module.SpectralManagerPlugin(MagicMock())
    plug._open_window()
    first = plug.window
    assert first is not None and first.isVisible()
    first.showMinimized()
    plug._open_window()  # toolbar icon again: same window, brought back
    assert plug.window is first
    assert not first.isMinimized()
    plug.unload()
    assert plug.window is None
