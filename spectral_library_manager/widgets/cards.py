"""A small "stat tile" summary widget, used in the dock's header bar to show
library/sample/spectrum counts at a glance."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout

from . import theme


class StatTile(QFrame):
    def __init__(self, title: str, accent: str = theme.TEAL, icon_name: str | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("StatTile")
        self.setStyleSheet(f"#StatTile {{ border-left: 3px solid {accent}; }}")

        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(8)

        if icon_name:
            icon_label = QLabel()
            icon_label.setPixmap(theme.icon(icon_name).pixmap(20, 20))
            outer.addWidget(icon_label)

        text_col = QVBoxLayout()
        text_col.setSpacing(0)

        self._value_label = QLabel("0")
        self._value_label.setObjectName("StatTileValue")
        font = self._value_label.font()
        font.setPointSize(font.pointSize() + 5)
        font.setBold(True)
        self._value_label.setFont(font)

        self._title_label = QLabel(title)
        self._title_label.setObjectName("StatTileTitle")

        text_col.addWidget(self._value_label)
        text_col.addWidget(self._title_label)
        outer.addLayout(text_col, stretch=1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def set_value(self, value) -> None:
        self._value_label.setText(str(value))
