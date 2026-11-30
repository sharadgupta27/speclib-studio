"""Draws a process chain (a list of ``(kind, text[, note])`` nodes, see
:mod:`core.help_kb`) as a flowchart image with QPainter.

Shapes follow flowchart conventions: start = pill, input = parallelogram,
process = rounded box, decision = hexagon with its side branch drawn to
the right, output = double-bordered box, ui (an action in the plugin's
interface) = dashed box. Each node carries its step number. The image is
rendered at ``scale`` × the logical size for crisp display on high-DPI
screens, and is used both inside the help window and for "Save flowchart".
"""

from __future__ import annotations

from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPolygonF

# kind -> (light fill, dark fill, border)
STYLES = {
    "start": ("#0f766e", "#0f766e", "#0f766e"),
    "input": ("#e7f0fd", "#1d2b44", "#1c7ed6"),
    "process": ("#e6f6f4", "#16312f", "#0d9488"),
    "decision": ("#fff4db", "#3a2f14", "#f59f00"),
    "output": ("#e9f7ec", "#17301d", "#2f9e44"),
    "ui": ("#f3f0ff", "#272043", "#7048e8"),
}
KIND_LABELS = {"start": "Start", "input": "Input", "process": "Process", "decision": "Decision", "output": "Output", "ui": "In the plugin"}

_PAD_X, _PAD_Y, _GAP, _MARGIN = 14.0, 9.0, 26.0, 12.0


def _font(size: float, bold: bool = False) -> QFont:
    f = QFont()
    f.setPointSizeF(size)
    f.setBold(bold)
    return f


def render_flowchart(nodes, width: int = 560, dark: bool = False, scale: float = 2.0) -> QImage:
    """Renders ``nodes`` into a QImage ``width`` logical pixels wide."""

    nodes = [tuple(n) + ("",) * (3 - len(n)) for n in nodes if n and len(n) >= 2]
    text_font, note_font, badge_font = _font(9.0), _font(8.0), _font(7.5, bold=True)
    fm, nfm = QFontMetricsF(text_font), QFontMetricsF(note_font)
    fg = QColor("#e6e9ee" if dark else "#1f2933")
    muted = QColor("#8a94a6" if dark else "#6b7280")

    has_notes = any(k == "decision" and note for k, _t, note in nodes)
    box_w = (width - 2 * _MARGIN - 24) * (0.6 if has_notes else 0.86)
    note_w = width - 2 * _MARGIN - 24 - box_w - 28
    left = _MARGIN + 24  # room for the step badges
    flag = Qt.TextFlag.TextWordWrap

    # layout pass
    layout = []
    y = _MARGIN
    for kind, text, note in nodes:
        inner = box_w - 2 * _PAD_X - (24 if kind in ("decision", "input") else 0)
        th = fm.boundingRect(QRectF(0, 0, inner, 10000), int(flag), text).height()
        h = max(th + 2 * _PAD_Y, 34.0)
        note_h = 0.0
        if kind == "decision" and note:
            note_h = nfm.boundingRect(QRectF(0, 0, note_w - 16, 10000), int(flag), note).height() + 12
        layout.append((kind, text, note, y, h, note_h))
        y += max(h, note_h) + _GAP
    height = int(y - _GAP + _MARGIN)

    image = QImage(int(width * scale), int(height * scale), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.scale(scale, scale)

    cx = left + box_w / 2
    for i, (kind, text, note, top, h, note_h) in enumerate(layout):
        light, darkfill, border = STYLES.get(kind, STYLES["process"])
        fill = QColor(darkfill if dark else light)
        rect = QRectF(left, top, box_w, h)
        pen = QPen(QColor(border), 1.6)
        if kind == "ui":
            pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(QBrush(fill))
        path = _shape(kind, rect)
        p.drawPath(path)
        if kind == "output":
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(3, 3, -3, -3), 6, 6)

        # text
        p.setFont(text_font)
        p.setPen(QColor("#ffffff") if kind == "start" else fg)
        inset = 12 if kind in ("decision", "input") else 0
        p.drawText(rect.adjusted(_PAD_X + inset, _PAD_Y, -_PAD_X - inset, -_PAD_Y), int(Qt.AlignmentFlag.AlignCenter | flag), text)

        # step badge
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(border))
        badge = QRectF(_MARGIN, top + h / 2 - 9, 18, 18)
        p.drawEllipse(badge)
        p.setFont(badge_font)
        p.setPen(QColor("#ffffff"))
        p.drawText(badge, int(Qt.AlignmentFlag.AlignCenter), str(i + 1))

        # side branch of a decision
        if kind == "decision" and note:
            nx = left + box_w + 28
            nrect = QRectF(nx, top + h / 2 - note_h / 2, note_w, note_h)
            arrow_pen = QPen(QColor(border), 1.4, Qt.PenStyle.DashLine)
            p.setPen(arrow_pen)
            _arrow(p, QPointF(left + box_w, top + h / 2), QPointF(nx, top + h / 2), QColor(border))
            p.setPen(QPen(QColor(border), 1.0, Qt.PenStyle.DashLine))
            p.setBrush(QColor(darkfill if dark else "#fffaf0"))
            p.drawRoundedRect(nrect, 6, 6)
            p.setFont(note_font)
            p.setPen(fg)
            p.drawText(nrect.adjusted(8, 6, -8, -6), int(Qt.AlignmentFlag.AlignVCenter | flag), note)

        # arrow to the next node
        if i + 1 < len(layout):
            next_top = layout[i + 1][3]
            p.setPen(QPen(muted, 1.6))
            _arrow(p, QPointF(cx, top + h), QPointF(cx, next_top), muted)
            if kind == "decision" and note:
                p.setFont(note_font)
                p.setPen(muted)
                p.drawText(QPointF(cx + 6, top + h + _GAP / 2 + 4), "otherwise")
    p.end()
    image.setDevicePixelRatio(scale)
    return image


def _shape(kind: str, r: QRectF) -> QPainterPath:
    path = QPainterPath()
    if kind == "start":
        path.addRoundedRect(r, r.height() / 2, r.height() / 2)
    elif kind == "input":
        k = 12.0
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
        path.addRoundedRect(r, 8, 8)
    return path


def _arrow(p: QPainter, a: QPointF, b: QPointF, color: QColor) -> None:
    p.drawLine(a, QPointF(b.x() - (4 if b.x() > a.x() else 0), b.y() - (4 if b.y() > a.y() else 0)))
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    if abs(b.y() - a.y()) >= abs(b.x() - a.x()):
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
