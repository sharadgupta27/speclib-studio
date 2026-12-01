"""Keep the plugin's windows and dialogs inside the visible screen.

QGIS users run anything from 4K monitors to 1366×768 laptops, often with
125-175 % display scaling (a 1920×1080 panel at 150 % leaves about
1280×680 logical pixels). A window that opens taller than the screen hides
its own buttons below the taskbar, and a geometry restored from a larger
or disconnected monitor can open partly or fully off screen.

The geometry rules are pure functions on plain tuples (``fit_rect``), so
they are unit-tested without a display; ``fit_to_screen`` and
``ScreenFitFilter`` apply them to real widgets.
"""

from __future__ import annotations

from qgis.PyQt.QtCore import QEvent, QObject, QRect, QSize
from qgis.PyQt.QtGui import QGuiApplication

# Fraction of the screen's available area a window may use by default, so
# its title bar and edges stay visible and grabbable.
DEFAULT_SCREEN_FRACTION = 0.92


def fit_rect(
    x: int, y: int, w: int, h: int,
    area: tuple[int, int, int, int],
    min_size: tuple[int, int] = (0, 0),
    center: bool = False,
) -> tuple[int, int, int, int]:
    """Moves and shrinks the rectangle ``(x, y, w, h)`` so it lies inside
    ``area`` = ``(ax, ay, aw, ah)``.

    The size is capped at the area's size but never below ``min_size``
    (the window's own minimum, which Qt would enforce anyway). Along an
    axis where even the minimum exceeds the area, the window is pinned to
    the area's top (or left) edge, so its title bar stays reachable and
    the overflow is at the bottom (or right).
    ``center=True`` centres the result in the area instead of keeping the
    requested position.
    """

    ax, ay, aw, ah = area
    w = max(min(w, aw), min_size[0])
    h = max(min(h, ah), min_size[1])
    if center:
        x = ax + (aw - w) // 2
        y = ay + (ah - h) // 2
    x = min(max(x, ax), ax + max(aw - w, 0))
    y = min(max(y, ay), ay + max(ah - h, 0))
    return x, y, w, h


def available_area(widget=None) -> QRect | None:
    """Available geometry (screen minus taskbar/docks) of the screen that
    shows ``widget``: or of its parent window's screen, or the primary
    screen. ``None`` when no screen is known (e.g. some headless runs)."""

    screen = None
    for candidate in (widget, widget.parentWidget() if widget is not None else None):
        if candidate is None:
            continue
        try:
            screen = candidate.screen()
        except (AttributeError, RuntimeError):
            screen = None
        if screen is not None:
            break
    if screen is None:
        screen = QGuiApplication.primaryScreen()
    return screen.availableGeometry() if screen is not None else None


def fit_to_screen(widget, preferred: QSize | None = None, center: bool = False,
                  fraction: float = DEFAULT_SCREEN_FRACTION) -> None:
    """Resizes ``widget`` (a top-level window) to ``preferred`` (default:
    its current size), capped at ``fraction`` of the available screen
    area, and moves it fully on screen (centred if ``center``)."""

    area = available_area(widget)
    if area is None:
        if preferred is not None:
            widget.resize(preferred)
        return
    size = preferred if preferred is not None else widget.size()
    margin_w = int(area.width() * (1 - fraction)) // 2
    margin_h = int(area.height() * (1 - fraction)) // 2
    inner = (area.x() + margin_w, area.y() + margin_h, area.width() - 2 * margin_w, area.height() - 2 * margin_h)
    frame = widget.frameGeometry()
    pos = widget.pos()
    # The title bar and borders sit outside the client area: keep them on screen too.
    extra_w = max(frame.width() - widget.width(), 0)
    extra_h = max(frame.height() - widget.height(), 0)
    mn = widget.minimumSize()
    x, y, w, h = fit_rect(
        pos.x(), pos.y(), size.width() + extra_w, size.height() + extra_h, inner,
        min_size=(mn.width() + extra_w, mn.height() + extra_h), center=center,
    )
    widget.resize(w - extra_w, h - extra_h)
    widget.move(x, y)


def ensure_on_screen(widget) -> None:
    """Pulls a window whose geometry was restored from settings back onto
    the visible area, shrinking it if the screen is now smaller."""

    area = available_area(widget)
    if area is None:
        return
    frame = widget.frameGeometry()
    extra_w = max(frame.width() - widget.width(), 0)
    extra_h = max(frame.height() - widget.height(), 0)
    mn = widget.minimumSize()
    x, y, w, h = fit_rect(
        frame.x(), frame.y(), frame.width(), frame.height(),
        (area.x(), area.y(), area.width(), area.height()),
        min_size=(mn.width() + extra_w, mn.height() + extra_h),
    )
    if (w, h) != (frame.width(), frame.height()):
        widget.resize(w - extra_w, h - extra_h)
    if (x, y) != (frame.x(), frame.y()):
        widget.move(x, y)


class ScreenFitFilter(QObject):
    """Event filter that fits a dialog to its screen the first time it is
    shown (after its layout has computed the real size). Installed on every
    plugin dialog by :func:`theme.apply_stylesheet`."""

    def __init__(self, dialog):
        super().__init__(dialog)
        self._done = False

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API
        if not self._done and event.type() == QEvent.Type.Show:
            self._done = True
            try:
                ensure_on_screen(obj)
            except RuntimeError:  # widget already deleted
                pass
        return False


def install_screen_fit(dialog) -> None:
    if dialog.property("sm_screen_fit"):
        return
    dialog.setProperty("sm_screen_fit", True)
    dialog.installEventFilter(ScreenFitFilter(dialog))


__all__ = ["fit_rect", "available_area", "fit_to_screen", "ensure_on_screen", "install_screen_fit", "ScreenFitFilter"]
