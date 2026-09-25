"""A map tool that turns a left-click on the canvas into a pixel-spectrum
extraction request. Kept intentionally dumb (it only knows how to turn a
click into a map-CRS point and hand it to a callback) — all extraction
logic lives in :mod:`pixel_extraction`, so this class needs no unit tests
beyond construction.
"""

from __future__ import annotations

from typing import Callable

from qgis.gui import QgsMapCanvas, QgsMapToolEmitPoint
from qgis.PyQt.QtCore import Qt


class PixelPickMapTool(QgsMapToolEmitPoint):
    """Emits ``point`` (in the canvas's map CRS) via ``on_pick`` on every
    left-click, and shows a crosshair cursor while active. QGIS's own
    ``deactivated`` signal tells the dock when another tool takes over."""

    def __init__(self, canvas: QgsMapCanvas, on_pick: Callable[["object"], None]):
        super().__init__(canvas)
        self._on_pick = on_pick
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.canvasClicked.connect(self._handle_click)

    def _handle_click(self, point, button) -> None:
        if button == Qt.MouseButton.LeftButton:
            self._on_pick(point)
