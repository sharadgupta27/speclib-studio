"""Shared visual identity: the icon set and the single ``style.qss``
stylesheet, applied consistently to the main window *and* every dialog.

Before this module existed, only the main panel loaded ``style.qss``:
every dialog (Import, Export, Sensor Editor, External Libraries, Resample,
Settings) was plain, unstyled Qt, which made the plugin feel unfinished
even where the main panel itself looked fine. ``apply_stylesheet`` is now called
from each dialog's ``__init__`` too, so the whole plugin reads as one
designed surface rather than a patchwork.
"""

from __future__ import annotations

import os

from qgis.PyQt.QtGui import QIcon, QPixmap
from qgis.PyQt.QtWidgets import QWidget

_PLUGIN_DIR = os.path.dirname(os.path.dirname(__file__))
_ICONS_DIR = os.path.join(_PLUGIN_DIR, "resources", "icons")
_QSS_PATH = os.path.join(_PLUGIN_DIR, "resources", "style.qss")

# Palette used consistently across widgets built in Python (QSS covers
# structural/button styling; these are for plot colors, chip accents, etc.
# that Python code sets directly).
TEAL = "#0f766e"
TEAL_LIGHT = "#0d9488"
BLUE = "#1565c0"
PURPLE = "#6a1b9a"
SLATE = "#455a64"
INK = "#263238"
MUTED = "#78909c"
GOOD = "#2e7d32"
WARN = "#ef6c00"
BAD = "#d32f2f"

_icon_cache: dict[str, QIcon] = {}
_qss_cache: str | None = None


def icon(name: str) -> QIcon:
    """Loads (and caches) one of ``resources/icons/<name>.svg`` as a QIcon.
    Returns a null QIcon if the file is missing, rather than raising:
    a missing icon should never be fatal to opening a dialog."""

    cached = _icon_cache.get(name)
    if cached is not None:
        return cached
    path = os.path.join(_ICONS_DIR, f"{name}.svg")
    result = QIcon(path) if os.path.isfile(path) else QIcon()
    _icon_cache[name] = result
    return result


def icon_pixmap(svg_path: str, size: int) -> QPixmap:
    """Renders an arbitrary SVG file (not necessarily one of the
    ``resources/icons/`` set: e.g. the plugin's own ``icon.svg``) at
    ``size`` for use in a QLabel (the empty-state illustration)."""

    return QIcon(svg_path).pixmap(size, size, mode=QIcon.Mode.Normal) if os.path.isfile(svg_path) else QPixmap()


def _load_qss() -> str:
    global _qss_cache
    if _qss_cache is None:
        try:
            with open(_QSS_PATH, "r", encoding="utf-8") as fh:
                _qss_cache = fh.read()
        except OSError:
            _qss_cache = ""
    return _qss_cache


def apply_stylesheet(widget: QWidget) -> None:
    """Applies the plugin's shared stylesheet to ``widget`` (a dialog or
    the main window). Qt stylesheets don't cascade across top-level window
    boundaries, so every dialog needs this call individually: see the
    module docstring."""

    qss = _load_qss()
    if qss:
        widget.setStyleSheet(qss + _muted_text_rules())
    # Every plugin dialog is freely resizable, with a visible size grip, and
    # opens inside the visible screen even on small or high-scaling displays.
    from qgis.PyQt.QtWidgets import QDialog

    if isinstance(widget, QDialog):
        widget.setSizeGripEnabled(True)
        from .screen_fit import install_screen_fit

        install_screen_fit(widget)


def muted_text_color() -> str:
    """Secondary-text colour: 60 % text over 40 % base of the active
    palette. No single palette role reads well in both QGIS's light and
    dark themes (``mid`` is too faint on light, ``dark`` invisible on dark)."""

    try:
        from qgis.PyQt.QtGui import QPalette
        from qgis.PyQt.QtWidgets import QApplication

        palette = QApplication.palette()
        text = palette.color(QPalette.ColorRole.WindowText)
        base = palette.color(QPalette.ColorRole.Window)
        mix = [round(0.6 * t + 0.4 * b) for t, b in zip(text.getRgb()[:3], base.getRgb()[:3])]
        return "#{:02x}{:02x}{:02x}".format(*mix)
    except Exception:  # noqa: BLE001 - never block styling
        return "#6b7280"


def _muted_text_rules() -> str:
    color = muted_text_color()
    return (
        "\nQLabel#FieldHint, QLabel#HeaderCounts, QLabel#EmptyStateBody, QLabel#PanelHeaderSubtitle "
        f"{{ color: {color}; }}\n"
    )
