"""Draws a process chain (a list of ``(kind, text[, note])`` nodes, see
:mod:`core.help_kb`) as a flowchart with QPainter.

Shapes follow flowchart conventions: start = pill, input = parallelogram,
process = rounded box, decision = hexagon whose side branch (the note) is
drawn to the right, output = double-bordered box, ui (an action in the
plugin's interface) = dashed box. Each node carries its step number.

The chart is laid out once and painted as vectors, so it is sharp at any
screen scaling:

- :class:`FlowchartView` paints it directly on screen and re-flows it when
  the widget is resized (on narrow widths a decision's note moves inside
  its box instead of beside it);
- :func:`render_flowchart` paints the same layout into a high-resolution
  image for "Save flowchart" and the PDF export.
"""

from __future__ import annotations

from dataclasses import dataclass

from qgis.PyQt.QtCore import QPointF, QRectF, QSize, Qt
from qgis.PyQt.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPolygonF,
)
from qgis.PyQt.QtWidgets import QApplication, QSizePolicy, QWidget

# kind -> (light fill, dark fill, border)
STYLES = {
    "start": ("#0f766e", "#0f766e", "#0f766e"),
    "input": ("#e7f0fd", "#1d2b44", "#1c7ed6"),
    "process": ("#e6f6f4", "#16312f", "#0d9488"),
    "decision": ("#fff4db", "#3a2f14", "#e67700"),
    "output": ("#e9f7ec", "#17301d", "#2f9e44"),
    "ui": ("#f3f0ff", "#272043", "#7048e8"),
}
KIND_LABELS = {"start": "Start", "input": "Input", "process": "Process", "decision": "Decision", "output": "Output", "ui": "In the plugin"}

_PAD_X, _PAD_Y, _GAP, _MARGIN, _BADGE = 14.0, 10.0, 30.0, 12.0, 20.0
_MAX_CONTENT_W = 680.0
_COMPACT_BELOW = 440.0  # narrower than this: decision notes go inside the box
_WRAP = Qt.TextFlag.TextWordWrap


@dataclass
class _Node:
    kind: str
    text: str
    note: str
    top: float
    h: float
    text_h: float
    note_h: float  # side box height, or inline note height in compact mode


@dataclass
class _Layout:
    nodes: list
    height: float
    x0: float
    box_w: float
    note_w: float
    compact: bool


def _fonts(base: QFont | None = None) -> tuple[QFont, QFont, QFont]:
    base = QFont(base) if base is not None else QFont(QApplication.font())
    size = base.pointSizeF() if base.pointSizeF() > 0 else 9.0
    size = max(size, 9.0)
    text = QFont(base)
    text.setPointSizeF(size)
    note = QFont(base)
    note.setPointSizeF(size * 0.9)
    badge = QFont(base)
    badge.setPointSizeF(size * 0.82)
    badge.setBold(True)
    for f in (text, note, badge):
        f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)  # scales cleanly
    return text, note, badge


def _normalise(nodes) -> list[tuple[str, str, str]]:
    out = []
    for n in nodes or ():
        if n and len(n) >= 2 and n[1]:
            out.append((str(n[0]), str(n[1]), str(n[2]) if len(n) > 2 and n[2] else ""))
    return out


def _layout(nodes, width: float, fonts, device=None) -> _Layout:
    text_font, note_font, _badge = fonts
    fm = QFontMetricsF(text_font, device) if device is not None else QFontMetricsF(text_font)
    nfm = QFontMetricsF(note_font, device) if device is not None else QFontMetricsF(note_font)
    nodes = _normalise(nodes)
    content_w = min(float(width), _MAX_CONTENT_W)
    x0 = (float(width) - content_w) / 2.0
    compact = content_w < _COMPACT_BELOW
    has_notes = any(k == "decision" and note for k, _t, note in nodes)
    avail = content_w - 2 * _MARGIN - _BADGE - 8
    box_w = avail * (0.6 if has_notes and not compact else 1.0)
    note_w = avail - box_w - 30 if has_notes and not compact else 0.0
    out, y = [], _MARGIN
    for kind, text, note in nodes:
        slant = 26 if kind in ("decision", "input") else 0
        inner = max(box_w - 2 * _PAD_X - slant, 40.0)
        th = fm.boundingRect(QRectF(0, 0, inner, 10000), int(_WRAP), text).height()
        note_h = 0.0
        if kind == "decision" and note:
            if compact:
                note_h = nfm.boundingRect(QRectF(0, 0, inner, 10000), int(_WRAP), "↳ " + note).height() + 4
            else:
                note_h = nfm.boundingRect(QRectF(0, 0, note_w - 18, 10000), int(_WRAP), note).height() + 14
        h = max(th + (note_h if compact else 0.0) + 2 * _PAD_Y, 36.0)
        out.append(_Node(kind, text, note, y, h, th, note_h))
        y += max(h, 0.0 if compact else note_h) + _GAP
    height = (y - _GAP + _MARGIN) if out else 2 * _MARGIN
    return _Layout(out, height, x0, box_w, note_w, compact)


def flowchart_height(nodes, width: float, base_font: QFont | None = None, device=None) -> int:
    return int(_layout(nodes, width, _fonts(base_font), device).height + 0.999)


def paint_flowchart(p: QPainter, nodes, width: float, dark: bool = False, base_font: QFont | None = None, device=None) -> float:
    """Paints the chart with ``p`` in logical coordinates; returns its height."""

    fonts = _fonts(base_font)
    text_font, note_font, badge_font = fonts
    lay = _layout(nodes, width, fonts, device)
    fg = QColor("#e6e9ee" if dark else "#1f2933")
    muted = QColor("#8a94a6" if dark else "#6b7280")
    shadow = QColor(0, 0, 0, 70 if dark else 22)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    left = lay.x0 + _MARGIN + _BADGE + 8
    cx = left + lay.box_w / 2
    for i, n in enumerate(lay.nodes):
        light, darkfill, border = STYLES.get(n.kind, STYLES["process"])
        rect = QRectF(left, n.top, lay.box_w, n.h)
        path = _shape(n.kind, rect)
        # soft shadow, then the shape
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(shadow)
        p.drawPath(path.translated(0, 1.6))
        pen = QPen(QColor(border), 1.5)
        if n.kind == "ui":
            pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(QBrush(QColor(darkfill if dark else light)))
        p.drawPath(path)
        if n.kind == "output":
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(3.5, 3.5, -3.5, -3.5), 6, 6)

        slant = 13 if n.kind in ("decision", "input") else 0
        inner = rect.adjusted(_PAD_X + slant, _PAD_Y, -_PAD_X - slant, -_PAD_Y)
        p.setFont(text_font)
        p.setPen(QColor("#ffffff") if n.kind == "start" else fg)
        if lay.compact and n.kind == "decision" and n.note:
            text_rect = QRectF(inner.left(), inner.top(), inner.width(), n.text_h)
            p.drawText(text_rect, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | _WRAP), n.text)
            p.setFont(note_font)
            p.setPen(QColor(border))
            note_rect = QRectF(inner.left(), inner.top() + n.text_h + 4, inner.width(), n.note_h)
            p.drawText(note_rect, int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | _WRAP), "↳ " + n.note)
        else:
            p.drawText(inner, int(Qt.AlignmentFlag.AlignCenter | _WRAP), n.text)

        # step badge
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(border))
        badge = QRectF(lay.x0 + _MARGIN, n.top + n.h / 2 - _BADGE / 2, _BADGE, _BADGE)
        p.drawEllipse(badge)
        p.setFont(badge_font)
        p.setPen(QColor("#ffffff"))
        p.drawText(badge, int(Qt.AlignmentFlag.AlignCenter), str(i + 1))

        # side branch of a decision
        if n.kind == "decision" and n.note and not lay.compact:
            nx = left + lay.box_w + 30
            nrect = QRectF(nx, n.top + n.h / 2 - n.note_h / 2, lay.note_w, n.note_h)
            p.setPen(QPen(QColor(border), 1.3, Qt.PenStyle.DashLine))
            _arrow(p, QPointF(left + lay.box_w, n.top + n.h / 2), QPointF(nx, n.top + n.h / 2), QColor(border))
            p.setPen(QPen(QColor(border), 1.0, Qt.PenStyle.DashLine))
            p.setBrush(QColor(darkfill if dark else "#fffaf0"))
            p.drawRoundedRect(nrect, 7, 7)
            p.setFont(note_font)
            p.setPen(fg)
            p.drawText(nrect.adjusted(9, 7, -9, -7), int(Qt.AlignmentFlag.AlignVCenter | _WRAP), n.note)

        # arrow to the next node
        if i + 1 < len(lay.nodes):
            nxt = lay.nodes[i + 1].top
            p.setPen(QPen(muted, 1.5))
            _arrow(p, QPointF(cx, n.top + n.h), QPointF(cx, nxt), muted)
            if n.kind == "decision" and n.note:
                p.setFont(note_font)
                p.setPen(muted)
                p.drawText(QRectF(cx + 7, n.top + n.h, 120, _GAP), int(Qt.AlignmentFlag.AlignVCenter), "otherwise")
    return lay.height


def render_flowchart(nodes, width: int = 560, dark: bool = False, scale: float = 2.0) -> QImage:
    """The chart as an image ``width`` logical pixels wide, at ``scale`` ×
    resolution (devicePixelRatio is set, so it displays at logical size)."""

    probe = QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)
    probe.setDevicePixelRatio(scale)
    height = flowchart_height(nodes, width, device=probe)
    image = QImage(max(int(width * scale), 1), max(int(height * scale), 1), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(scale)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    paint_flowchart(p, nodes, width, dark, device=image)
    p.end()
    return image


def _shape(kind: str, r: QRectF) -> QPainterPath:
    path = QPainterPath()
    if kind == "start":
        path.addRoundedRect(r, r.height() / 2, r.height() / 2)
    elif kind == "input":
        k = 13.0
        path.addPolygon(QPolygonF([QPointF(r.left() + k, r.top()), QPointF(r.right(), r.top()),
                                   QPointF(r.right() - k, r.bottom()), QPointF(r.left(), r.bottom())]))
        path.closeSubpath()
    elif kind == "decision":
        k = min(16.0, r.height() / 2)
        path.addPolygon(QPolygonF([QPointF(r.left() + k, r.top()), QPointF(r.right() - k, r.top()),
                                   QPointF(r.right(), r.center().y()), QPointF(r.right() - k, r.bottom()),
                                   QPointF(r.left() + k, r.bottom()), QPointF(r.left(), r.center().y())]))
        path.closeSubpath()
    else:
        path.addRoundedRect(r, 9, 9)
    return path


def _arrow(p: QPainter, a: QPointF, b: QPointF, color: QColor) -> None:
    vertical = abs(b.y() - a.y()) >= abs(b.x() - a.x())
    end = QPointF(b.x(), b.y() - 6) if vertical else QPointF(b.x() - 6, b.y())
    p.drawLine(a, end)
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    if vertical:
        head = [QPointF(b.x(), b.y()), QPointF(b.x() - 5, b.y() - 8), QPointF(b.x() + 5, b.y() - 8)]
    else:
        head = [QPointF(b.x(), b.y()), QPointF(b.x() - 8, b.y() - 5), QPointF(b.x() - 8, b.y() + 5)]
    p.drawPolygon(QPolygonF(head))
    p.restore()


def legend_html(dark: bool = False) -> str:
    """A one-line HTML legend of the node kinds used."""

    parts = []
    for kind in ("input", "process", "decision", "output", "ui"):
        light, darkfill, border = STYLES[kind]
        parts.append(
            f"<span style='background:{darkfill if dark else light}; border:1px solid {border}; color:{'#e6e9ee' if dark else '#1f2933'};'>"
            f"&nbsp;{KIND_LABELS[kind]}&nbsp;</span>"
        )
    return "&nbsp; ".join(parts)


class FlowchartView(QWidget):
    """Paints a flowchart natively (vector, any DPI) and grows to its height.
    Put it in a QScrollArea with ``setWidgetResizable(True)``."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._nodes: list = []
        self._dark = False
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setMinimumWidth(240)

    def nodes(self) -> list:
        return list(self._nodes)

    def set_nodes(self, nodes, dark: bool | None = None) -> None:
        self._nodes = _normalise(nodes)
        if dark is not None:
            self._dark = dark
        else:
            self._dark = self.palette().color(QPalette.ColorRole.Base).lightness() < 128
        self._update_height()
        self.update()

    def hasHeightForWidth(self) -> bool:  # noqa: N802 - Qt API
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - Qt API
        return flowchart_height(self._nodes, width, self.font(), self) if self._nodes else 0

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        w = max(self.width(), 360)
        return QSize(w, self.heightForWidth(w))

    def _update_height(self) -> None:
        self.setMinimumHeight(self.heightForWidth(max(self.width(), 240)))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._update_height()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt API
        if not self._nodes:
            return
        p = QPainter(self)
        paint_flowchart(p, self._nodes, self.width(), self._dark, self.font(), self)
        p.end()
