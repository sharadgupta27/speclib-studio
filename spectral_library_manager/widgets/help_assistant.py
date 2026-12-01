"""The Speclib Studio help assistant: a free, resizable window built
around a searchable *question database*.

Type a question or a few keywords: the questions of the database are ranked
as you type (:meth:`core.help_engine.HelpEngine.search`), and the answer of
the best-ranked question is shown, one answer at a time. Any other question
of the list (or any topic of the guide) is one click away.

Answers come from the offline engine and optionally from Claude online
(:mod:`core.help_llm`), in one of three modes:

- **Built-in guide (offline)**: always available, no network;
- **Automatic**: the guide first, and Claude when the guide has no
  confident answer (if online answers are configured);
- **Claude online**: every question asked with Enter goes to Claude,
  grounded in the guide.

Answers about a process show the theory, the steps in the plugin and a
flowchart of the process chain, painted natively (:mod:`widgets.flowchart`)
so it stays sharp at any screen scaling.
"""

from __future__ import annotations

import html
import os

from qgis.core import QgsApplication, QgsSettings, QgsTask
from qgis.PyQt.QtCore import QByteArray, QRectF, QSize, Qt, QTimer, QUrl
from qgis.PyQt.QtGui import QColor, QDesktopServices, QFont, QKeySequence, QPainter, QPalette, QTextDocument
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabWidget,
    QTextBrowser,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    from qgis.PyQt.QtGui import QShortcut  # Qt6
except ImportError:  # Qt5
    from qgis.PyQt.QtWidgets import QShortcut

from ..core import help_llm
from ..core.help_engine import Answer, Hit, engine, topic_as_text
from ..core.help_kb import CATEGORIES, TOPICS, TOPICS_BY_ID, Topic
from . import theme
from .flowchart import FlowchartView, legend_html, render_flowchart

_IMAGE_RESOURCE = getattr(QTextDocument.ResourceType.ImageResource, "value", QTextDocument.ResourceType.ImageResource)
SETTINGS_GEOMETRY = "spectral_manager/help_geometry"
SETTINGS_MODE = "spectral_manager/help_mode"
SETTINGS_KEY = "spectral_manager/anthropic_api_key"
MODE_OFFLINE, MODE_AUTO, MODE_ONLINE = "offline", "auto", "online"

ROLE_KIND = Qt.ItemDataRole.UserRole  # "question" | "claude"
ROLE_TOPIC = Qt.ItemDataRole.UserRole + 1
ROLE_SUBTITLE = Qt.ItemDataRole.UserRole + 2
ROLE_RELEVANCE = Qt.ItemDataRole.UserRole + 3

EXAMPLE_QUESTIONS = (
    "How do I run continuum removal?",
    "How do I resample spectra to Sentinel-2?",
    "What is spectral angle mapper?",
    "How do I smooth noisy spectra?",
    "How do I read the spectrum of an image pixel?",
    "How are digital numbers converted to reflectance?",
    "How do I use Landsat bands stored as separate files?",
    "How do I collect image endmembers?",
    "How is NDVI calculated?",
    "How do I export a training table for random forest?",
)

_LIVE_DELAY_MS = 180


def _is_dark() -> bool:
    try:
        return QApplication.palette().color(QPalette.ColorRole.Base).lightness() < 128
    except Exception:  # noqa: BLE001
        return False


class _OnlineTask(QgsTask):
    """Runs one Claude request off the UI thread."""

    def __init__(self, question: str, history, hints, api_key):
        super().__init__("Speclib Studio help: asking Claude", QgsTask.Flag.CanCancel)
        self.question, self.history, self.hints, self.api_key = question, history, hints, api_key
        self.answer: help_llm.OnlineAnswer | None = None
        self.error: str | None = None

    def run(self) -> bool:
        try:
            self.answer = help_llm.ask(self.question, history=self.history, hint_topics=self.hints, api_key=self.api_key)
        except help_llm.HelpLLMError as exc:
            self.error = str(exc)
            return False
        except Exception as exc:  # noqa: BLE001 - surfaced in the window, never a traceback
            self.error = f"unexpected error: {exc}"
            return False
        return True


class OnlineSettingsDialog(QDialog):
    """API key and package status for online answers."""

    def __init__(self, current_key: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Online answers (Claude)")
        theme.apply_stylesheet(self)
        self.resize(520, 300)
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Online answers send your question, your last few questions and answers, and the plugin guide to Claude "
            f"(Anthropic, model {help_llm.MODEL}). Nothing from your data or project is sent. Usage is billed to "
            "the API key's account."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        ok_sdk = help_llm.sdk_available()
        status = QLabel(
            ("✔ The 'anthropic' package is installed." if ok_sdk else
             "✖ The optional 'anthropic' package is missing: Plugins > Speclib Studio > Speclib Studio Settings > Install Dependencies.")
            + ("<br>✔ ANTHROPIC_API_KEY is set in the environment." if os.environ.get("ANTHROPIC_API_KEY") else "")
        )
        status.setObjectName("FieldHint")
        status.setWordWrap(True)
        layout.addWidget(status)
        layout.addWidget(QLabel("API key (leave empty to use the environment or an 'ant auth login' profile):"))
        self.key_edit = QLineEdit(current_key)
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("sk-ant-...")
        layout.addWidget(self.key_edit)
        self.remember = QCheckBox("Remember on this computer (stored unencrypted in the QGIS settings)")
        self.remember.setChecked(bool(QgsSettings().value(SETTINGS_KEY, "", type=str)))
        layout.addWidget(self.remember)
        layout.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def key(self) -> str:
        return self.key_edit.text().strip()


class _HitDelegate(QStyledItemDelegate):
    """Two-line result rows: the question, then its guide topic, with a
    small relevance bar on the right."""

    def sizeHint(self, option, index) -> QSize:  # noqa: N802 - Qt API
        fm = option.fontMetrics
        return QSize(200, int(fm.height() * 2 + 18))

    def paint(self, painter: QPainter, option, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(opt.rect).adjusted(10, 6, -10, -6)
        relevance = index.data(ROLE_RELEVANCE)
        bar_w = 34.0 if relevance is not None else 0.0
        text_rect = rect.adjusted(0, 0, -(bar_w + 10 if bar_w else 0), 0)
        pal = opt.palette
        fg = pal.color(QPalette.ColorRole.Text)
        muted = QColor(fg)
        muted.setAlpha(150)
        f = QFont(opt.font)
        painter.setFont(f)
        painter.setPen(fg)
        fm = painter.fontMetrics()
        line_h = fm.height()
        question = index.data(Qt.ItemDataRole.DisplayRole) or ""
        painter.drawText(QRectF(text_rect.left(), text_rect.top(), text_rect.width(), line_h),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         fm.elidedText(question, Qt.TextElideMode.ElideRight, int(text_rect.width())))
        small = QFont(opt.font)
        small.setPointSizeF(max(small.pointSizeF() * 0.88, 7.0))
        painter.setFont(small)
        painter.setPen(QColor(theme.TEAL) if index.data(ROLE_KIND) == "claude" else muted)
        subtitle = index.data(ROLE_SUBTITLE) or ""
        sfm = painter.fontMetrics()
        painter.drawText(QRectF(text_rect.left(), text_rect.top() + line_h + 2, text_rect.width(), sfm.height()),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         sfm.elidedText(subtitle, Qt.TextElideMode.ElideRight, int(text_rect.width())))
        if bar_w:
            track = QRectF(rect.right() - bar_w, rect.center().y() - 2.5, bar_w, 5)
            painter.setPen(Qt.PenStyle.NoPen)
            back = QColor(theme.TEAL)
            back.setAlpha(45)
            painter.setBrush(back)
            painter.drawRoundedRect(track, 2.5, 2.5)
            painter.setBrush(QColor(theme.TEAL))
            painter.drawRoundedRect(QRectF(track.left(), track.top(), max(track.width() * float(relevance), 5.0), track.height()), 2.5, 2.5)
        painter.restore()


class HelpAssistantWindow(QDialog):
    """Resizable help window: search box, ranked questions, one answer."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Window | Qt.WindowType.WindowMinMaxButtonsHint | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowTitle("Speclib Studio: Help assistant")
        self.setWindowIcon(theme.icon("info"))
        theme.apply_stylesheet(self)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(620, 460)
        self._engine = engine()
        self._history: list[tuple[str, str]] = []
        self._last_flow: list | None = None
        self._last_text = ""
        self._last_html = ""
        self._shown_key: tuple | None = None
        self._online_answer: help_llm.OnlineAnswer | None = None
        self._task: _OnlineTask | None = None
        self._api_key = QgsSettings().value(SETTINGS_KEY, "", type=str) or ""
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.setInterval(_LIVE_DELAY_MS)
        self._live_timer.timeout.connect(self._live_search)
        self._build()
        self._restore_geometry()
        self.clear()

    # -- construction ---------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)
        root.addWidget(self._build_header())
        root.addLayout(self._build_search_row())
        self.hint = QLabel("")
        self.hint.setObjectName("SearchHint")
        self.hint.setTextFormat(Qt.TextFormat.RichText)
        self.hint.setWordWrap(True)
        self.hint.linkActivated.connect(self._on_hint_link)
        root.addWidget(self.hint)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self._build_results())
        self.split.addWidget(self._build_answer())
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([320, 860])
        root.addWidget(self.split, stretch=1)
        root.addLayout(self._build_actions())
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)

    def _build_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("HeaderBar")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 8, 8, 8)
        icon = QLabel()
        icon.setPixmap(theme.icon("sparkle").pixmap(22, 22))
        hl.addWidget(icon)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        t = QLabel("Help assistant")
        t.setObjectName("HeaderStoreName")
        n_questions = len(self._engine.questions)
        s = QLabel(f"Search {n_questions} answered questions and {len(TOPICS)} guide topics. "
                   "The best match is shown as you type.")
        s.setObjectName("HeaderCounts")
        s.setWordWrap(True)
        titles.addWidget(t)
        titles.addWidget(s)
        hl.addLayout(titles, stretch=1)
        hl.addWidget(QLabel("Answers from"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem(theme.icon("info"), "Built-in guide (offline)", MODE_OFFLINE)
        self.mode_combo.addItem(theme.icon("sparkle"), "Automatic (guide, then Claude)", MODE_AUTO)
        self.mode_combo.addItem(theme.icon("globe"), "Claude online (every question)", MODE_ONLINE)
        self.mode_combo.setToolTip(
            "Built-in guide: offline, instant.\nAutomatic: the guide answers; questions it cannot answer go to Claude when you press Enter.\n"
            "Claude online: every question you ask with Enter is answered by Claude, grounded in the guide "
            "(needs the 'anthropic' package and an API key)."
        )
        idx = self.mode_combo.findData(QgsSettings().value(SETTINGS_MODE, MODE_OFFLINE, type=str))
        self.mode_combo.setCurrentIndex(max(idx, 0))
        self.mode_combo.currentIndexChanged.connect(lambda _i: QgsSettings().setValue(SETTINGS_MODE, self.mode()))
        hl.addWidget(self.mode_combo)
        self.online_button = QToolButton()
        self.online_button.setObjectName("PlotToolButton")
        self.online_button.setIcon(theme.icon("sliders"))
        self.online_button.setToolTip("Online answers: API key and package status")
        self.online_button.clicked.connect(self._online_settings)
        hl.addWidget(self.online_button)
        return header

    def _build_search_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.question_edit = QLineEdit()
        self.question_edit.setObjectName("AskEdit")
        self.question_edit.setPlaceholderText("Ask a question or type keywords, e.g. “band depth”, “sentinel offset”, “how do I smooth spectra”")
        self.question_edit.setClearButtonEnabled(True)
        self.question_edit.addAction(theme.icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.question_edit.textEdited.connect(lambda _t: self._live_timer.start())
        self.question_edit.textChanged.connect(self._on_text_changed)
        self.question_edit.returnPressed.connect(self._on_ask_clicked)
        row.addWidget(self.question_edit, stretch=1)
        self.ask_button = QPushButton(theme.icon("sparkle"), "Ask")
        self.ask_button.setObjectName("PrimaryButton")
        self.ask_button.setToolTip("Answer the question (Enter). In Automatic or Claude online mode this can ask Claude.")
        self.ask_button.clicked.connect(self._on_ask_clicked)
        row.addWidget(self.ask_button)
        return row

    def _build_results(self) -> QTabWidget:
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        # ranked questions
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 6, 0, 0)
        pl.setSpacing(4)
        self.results_title = QLabel("Popular questions")
        self.results_title.setObjectName("PanelHeaderTitle")
        pl.addWidget(self.results_title)
        self.results = QListWidget()
        self.results.setObjectName("QuestionList")
        self.results.setItemDelegate(_HitDelegate(self.results))
        self.results.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.results.setUniformItemSizes(True)
        self.results.currentItemChanged.connect(self._on_result_changed)
        pl.addWidget(self.results, stretch=1)
        self.tabs.addTab(page, theme.icon("search"), "Questions")
        # guide topics
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemClicked.connect(self._on_tree_clicked)
        for cat in CATEGORIES:
            parent = QTreeWidgetItem([cat])
            f = parent.font(0)
            f.setBold(True)
            parent.setFont(0, f)
            parent.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.tree.addTopLevelItem(parent)
            for topic in (t for t in TOPICS if t.category == cat):
                child = QTreeWidgetItem([topic.title])
                child.setData(0, Qt.ItemDataRole.UserRole, topic.id)
                child.setToolTip(0, topic.summary)
                parent.addChild(child)
            parent.setExpanded(True)
        self.tabs.addTab(self.tree, theme.icon("table"), "Guide topics")
        self.tabs.setMinimumWidth(250)
        return self.tabs

    def _build_answer(self) -> QSplitter:
        self.answer_split = QSplitter(Qt.Orientation.Horizontal)
        self.answer_split.setChildrenCollapsible(False)
        self.browser = QTextBrowser()
        self.browser.setObjectName("HelpAnswer")
        self.browser.setOpenLinks(False)
        self.browser.anchorClicked.connect(self._on_anchor)
        self.browser.document().setDefaultStyleSheet(self._css())
        self.browser.setMinimumWidth(280)
        self.answer_split.addWidget(self.browser)

        self.flow_panel = QFrame()
        self.flow_panel.setObjectName("FlowPanel")
        fl = QVBoxLayout(self.flow_panel)
        fl.setContentsMargins(10, 8, 6, 8)
        fl.setSpacing(4)
        head = QHBoxLayout()
        title = QLabel("Process chain")
        title.setObjectName("PanelHeaderTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.save_flow_button = QToolButton()
        self.save_flow_button.setObjectName("PlotToolButton")
        self.save_flow_button.setIcon(theme.icon("image"))
        self.save_flow_button.setToolTip("Save the flowchart as a PNG image")
        self.save_flow_button.clicked.connect(self._save_flowchart)
        self.save_flow_button.setEnabled(False)
        head.addWidget(self.save_flow_button)
        fl.addLayout(head)
        self.legend = QLabel(legend_html(_is_dark()))
        self.legend.setObjectName("FieldHint")
        self.legend.setWordWrap(True)
        fl.addWidget(self.legend)
        self.flow_view = FlowchartView()
        self.flow_scroll = QScrollArea()
        self.flow_scroll.setObjectName("FlowScroll")
        self.flow_scroll.setWidgetResizable(True)
        self.flow_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.flow_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(self.flow_view)
        hl.addStretch(1)
        self.flow_scroll.setWidget(holder)
        fl.addWidget(self.flow_scroll, stretch=1)
        self.flow_panel.setMinimumWidth(280)
        self.answer_split.addWidget(self.flow_panel)
        self.answer_split.setStretchFactor(0, 3)
        self.answer_split.setStretchFactor(1, 2)
        self.flow_panel.hide()
        return self.answer_split

    def _build_actions(self) -> QHBoxLayout:
        actions = QHBoxLayout()
        self.copy_button = QPushButton(theme.icon("copy"), "Copy answer")
        self.copy_button.clicked.connect(self._copy_answer)
        self.print_button = QPushButton(theme.icon("export"), "Save answer as PDF…")
        self.print_button.clicked.connect(self._save_pdf)
        for b in (self.copy_button, self.print_button):
            actions.addWidget(b)
        actions.addStretch(1)
        self.status = QLabel("")
        self.status.setObjectName("FieldHint")
        actions.addWidget(self.status)
        return actions

    def _css(self) -> str:
        dark = _is_dark()
        muted = "#9aa4b2" if dark else "#6b7280"
        accent = "#2dd4bf" if dark else "#0f766e"
        quote = "#163431" if dark else "#e6f6f4"
        return (
            f"h1 {{ color: {accent}; font-size: 15pt; margin: 0 0 2px 0; }}"
            f"h2 {{ color: {accent}; margin: 12px 0 2px 0; font-size: 12pt; }}"
            f"h3 {{ color: {accent}; margin: 12px 0 2px 0; font-size: 10pt; }}"
            f".muted {{ color: {muted}; font-size: 8.5pt; }}"
            f".asked {{ color: {muted}; font-size: 9pt; }}"
            f"table.lead {{ background-color: {quote}; }}"
            f"a {{ color: {accent}; text-decoration: none; }}"
            "li { margin-bottom: 3px; }"
        )

    def _restore_geometry(self) -> None:
        geometry = QgsSettings().value(SETTINGS_GEOMETRY, None)
        if isinstance(geometry, QByteArray) and not geometry.isEmpty():
            self.restoreGeometry(geometry)
        else:
            self.resize(1180, 780)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        QgsSettings().setValue(SETTINGS_GEOMETRY, self.saveGeometry())
        super().closeEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(1180, 780)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._fit_answer_orientation()

    def _fit_answer_orientation(self) -> None:
        """Answer text and flowchart side by side when there is room,
        stacked (text above the chart) in a narrow window."""

        total = self.split.width()
        if total > 0 and getattr(self, "_split_width", None) != total:
            # the question list takes about a quarter of the window, 250-340 px
            self._split_width = total
            left = int(min(max(total * 0.27, 250), 340))
            self.split.setSizes([left, max(total - left, 1)])
        wide = self.answer_split.width() >= 720
        orientation = Qt.Orientation.Horizontal if wide else Qt.Orientation.Vertical
        if self.answer_split.orientation() != orientation or not getattr(self, "_answer_ratio_set", False):
            self.answer_split.setOrientation(orientation)
            length = self.answer_split.width() if wide else self.answer_split.height()
            if length > 0:
                text = int(length * (0.56 if wide else 0.5))
                self.answer_split.setSizes([text, max(length - text, 1)])
                self._answer_ratio_set = True

    # -- state --------------------------------------------------------------------------
    def mode(self) -> str:
        return self.mode_combo.currentData() or MODE_OFFLINE

    def set_mode(self, mode: str) -> None:
        idx = self.mode_combo.findData(mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)

    def clear(self) -> None:
        """Back to the start: empty search, popular questions, welcome page."""

        self._live_timer.stop()
        self.question_edit.blockSignals(True)
        self.question_edit.clear()
        self.question_edit.blockSignals(False)
        self._online_answer = None
        self._fill_results(self._engine.popular(EXAMPLE_QUESTIONS), "Popular questions", select=False)
        self.hint.setText("")
        self._welcome()

    def _focus_search(self) -> None:
        self.question_edit.setFocus()
        self.question_edit.selectAll()

    # -- searching and asking -----------------------------------------------------------
    def _on_text_changed(self, text: str) -> None:
        if not text.strip():
            self._live_timer.stop()
            self.clear()

    def _live_search(self) -> None:
        """While typing: rank the questions and show the best answer."""

        text = self.question_edit.text()
        if not text.strip():
            return
        result = self._engine.search(text, live=True)
        self._show_result(result, from_typing=True)

    def _on_ask_clicked(self) -> None:
        question = self.question_edit.text().strip()
        if question:
            self.ask(question)

    def ask(self, question: str) -> None:
        """Answers ``question``: ranks the question database, shows the best
        answer and, depending on the mode, asks Claude."""

        self._live_timer.stop()
        if self.question_edit.text().strip() != question.strip():
            self.question_edit.blockSignals(True)
            self.question_edit.setText(question)
            self.question_edit.blockSignals(False)
        result = self._engine.search(question)
        answer = result.answer
        mode = self.mode()
        wants_online = mode == MODE_ONLINE or (mode == MODE_AUTO and answer.kind == "suggestions")
        self._show_result(result, from_typing=False)
        if answer.kind == "topic":
            self._remember(question, f"{answer.topic.title}: {answer.topic.summary}")
        if wants_online and answer.kind not in ("greeting", "empty"):
            if self._can_go_online():
                self._ask_online(question)
            elif mode == MODE_ONLINE:
                self.hint.setText(
                    "⚠ Claude online is not set up (missing 'anthropic' package or API key), so the built-in guide answers. "
                    "<a href='online:settings'>Set up online answers</a>"
                )

    def _on_hint_link(self, link: str) -> None:
        if link == "online:settings":
            self._online_settings()

    def _show_result(self, result, from_typing: bool) -> None:
        answer: Answer = result.answer
        title = "Best matches" if result.hits else "No matching questions"
        self._fill_results(result.hits, title, select=answer.kind == "topic")
        notes = []
        if answer.corrected:
            notes.append("Understood " + ", ".join(f"“{html.escape(x)}” as “{html.escape(y)}”" for x, y in answer.corrected))
        if result.hits:
            notes.append(f"{len(result.hits)} matching question{'s' if len(result.hits) != 1 else ''}")
        self.hint.setText(" · ".join(notes))
        if answer.kind == "topic":
            top = result.hits[0].entry.question if result.hits else answer.question
            self._show_topic_answer(answer, asked=answer.question, matched=top)
        elif answer.kind == "greeting":
            self._welcome(greeting=True)
        elif not from_typing or len(result.query) > 3:
            self._show_no_answer(answer, result.hits)

    def show_topic(self, topic_id: str) -> None:
        """Shows the full answer for a guide topic (from the tree or a link)."""

        if topic_id in TOPICS_BY_ID:
            answer = self._engine.topic_answer(topic_id)
            self._show_topic_answer(answer, asked=None, matched=None)
            self._select_topic_in_results(topic_id)

    def _remember(self, question: str, answer_text: str) -> None:
        self._history.append((question, answer_text))
        del self._history[:-6]

    def _can_go_online(self) -> bool:
        return help_llm.sdk_available() and bool(self._api_key or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or self._has_profile())

    @staticmethod
    def _has_profile() -> bool:
        return os.path.isdir(os.path.join(os.path.expanduser("~"), ".config", "anthropic"))

    def _ask_online(self, question: str) -> None:
        hints = [t.id for t in self._engine.context_for(question, 4)]
        task = _OnlineTask(question, list(self._history), hints, self._api_key or None)
        self._task = task
        self.status.setText("Asking Claude…")
        self.ask_button.setEnabled(False)
        task.taskCompleted.connect(lambda: self._online_done(task))
        task.taskTerminated.connect(lambda: self._online_done(task))
        QgsApplication.taskManager().addTask(task)

    def _online_done(self, task: _OnlineTask) -> None:
        if task is not self._task:
            return
        self._task = None
        self.ask_button.setEnabled(True)
        self.status.setText("")
        if task.answer is None:
            self.hint.setText(f"⚠ Claude could not answer: {html.escape(task.error or 'unknown error')}. The built-in guide's best match is shown.")
            return
        self._online_answer = task.answer
        self._remember(task.question, help_llm.answer_as_text(task.answer))
        item = QListWidgetItem(task.answer.title or task.question)
        item.setData(ROLE_KIND, "claude")
        item.setData(ROLE_SUBTITLE, "✦ Answer from Claude, grounded in the guide")
        item.setIcon(theme.icon("sparkle"))
        self.results.blockSignals(True)
        self.results.insertItem(0, item)
        self.results.setCurrentItem(item)
        self.results.blockSignals(False)
        self._show_online(task.answer)

    # -- results list ---------------------------------------------------------------------
    def _fill_results(self, hits: list[Hit], title: str, select: bool) -> None:
        self.results_title.setText(title)
        self.results.blockSignals(True)
        self.results.clear()
        for h in hits:
            item = QListWidgetItem(h.entry.question)
            item.setData(ROLE_KIND, "question")
            item.setData(ROLE_TOPIC, h.entry.topic.id)
            item.setData(ROLE_SUBTITLE, f"{h.entry.topic.title}  ·  {h.entry.topic.category}")
            if title != "Popular questions":
                item.setData(ROLE_RELEVANCE, float(h.relevance))
            item.setToolTip(f"{h.entry.question}\n\nAnswered by: {h.entry.topic.title}\n{h.entry.topic.summary}")
            self.results.addItem(item)
        if select and self.results.count():
            self.results.setCurrentRow(0)
        self.results.blockSignals(False)
        if self.tabs.currentIndex() != 0 and hits and title != "Popular questions":
            self.tabs.setCurrentIndex(0)

    def _select_topic_in_results(self, topic_id: str) -> None:
        self.results.blockSignals(True)
        self.results.setCurrentItem(None)
        for i in range(self.results.count()):
            if self.results.item(i).data(ROLE_TOPIC) == topic_id:
                self.results.setCurrentRow(i)
                break
        self.results.blockSignals(False)

    def _on_result_changed(self, item, _previous) -> None:
        if item is None:
            return
        if item.data(ROLE_KIND) == "claude":
            if self._online_answer is not None:
                self._show_online(self._online_answer)
            return
        topic_id = item.data(ROLE_TOPIC)
        if topic_id in TOPICS_BY_ID:
            answer = self._engine.topic_answer(topic_id)
            self._show_topic_answer(answer, asked=None, matched=item.text())

    def _on_tree_clicked(self, item, _column) -> None:
        topic_id = item.data(0, Qt.ItemDataRole.UserRole)
        if topic_id:
            self.show_topic(topic_id)

    # -- rendering ------------------------------------------------------------------------
    def _set_answer(self, body: str, flow, key: tuple, text: str) -> None:
        if key == self._shown_key:
            return
        self._shown_key = key
        self._last_html = body
        self._last_text = text
        self.browser.setHtml(body)
        self.browser.verticalScrollBar().setValue(0)
        self._last_flow = list(flow) if flow else None
        self.save_flow_button.setEnabled(bool(flow))
        if flow:
            self.legend.setText(legend_html(_is_dark()))
            self.flow_view.set_nodes(flow, dark=_is_dark())
            self.flow_panel.show()
            self.flow_scroll.verticalScrollBar().setValue(0)
            self._fit_answer_orientation()
        else:
            self.flow_view.set_nodes([])
            self.flow_panel.hide()

    def _show_topic_answer(self, a: Answer, asked: str | None, matched: str | None) -> None:
        t = a.topic
        parts = []
        if matched and asked and matched.strip().lower() != asked.strip().lower():
            parts.append(f"<p class='asked'>You asked: “{html.escape(asked)}” · best match: <b>{html.escape(matched)}</b></p>")
        elif matched:
            parts.append(f"<p class='asked'>{html.escape(matched)}</p>")
        parts.append(f"<h1>{html.escape(t.title)}</h1>")
        parts.append(f"<p class='muted'>{html.escape(t.category)} · from the built-in guide</p>")
        parts.append(f"<table class='lead' width='100%' cellpadding='8' cellspacing='0'><tr><td>{html.escape(t.summary)}</td></tr></table>")
        parts.extend(self._topic_sections(t, a.show_theory, a.show_steps))
        for extra in a.also:
            parts.append(f"<h2>Also: {html.escape(extra.title)}</h2><p>{html.escape(extra.summary)}</p>")
            parts.extend(self._topic_sections(extra, True, False))
        hidden = [name for flag, name, has in ((a.show_theory, "theory", t.theory), (a.show_steps, "steps", t.steps)) if not flag and has]
        if hidden:
            parts.append(f"<p class='muted'>This answer focuses on your question. <a href='topic:{t.id}'>Show the full topic</a> "
                         f"(also has {' and '.join(hidden)}).</p>")
        related = [TOPICS_BY_ID[r] for r in t.related if r in TOPICS_BY_ID]
        parts.append(self._topic_links(related, "Related"))
        extra_alts = [x for x in a.alternatives if x not in related and x is not t]
        if extra_alts:
            parts.append(self._topic_links(extra_alts, "Also see"))
        flow = t.flow if a.show_flow else None
        key =("topic", t.id, a.show_theory, a.show_steps, tuple(x.id for x in a.also), asked, matched)
        self._set_answer("".join(parts), flow, key, topic_as_text(t))

    def _topic_sections(self, t: Topic, theory: bool, steps: bool) -> list[str]:
        parts = []
        if theory and t.theory:
            parts.append("<h3>Theory</h3>" + t.theory)
        if steps and t.steps:
            parts.append("<h3>How to do it</h3><ol>" + "".join(f"<li>{html.escape(s)}</li>" for s in t.steps) + "</ol>")
        if t.tips:
            parts.append("<h3>Tips</h3><ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in t.tips) + "</ul>")
        if t.references:
            parts.append("<h3>References</h3><p class='muted'>" + "<br>".join(html.escape(r) for r in t.references) + "</p>")
        return parts

    @staticmethod
    def _topic_links(topics, prefix: str) -> str:
        links = " &nbsp;·&nbsp; ".join(f"<a href='topic:{t.id}'>{html.escape(t.title)}</a>" for t in topics)
        return f"<p class='muted'>{prefix}: {links}</p>" if links else ""

    def _show_no_answer(self, a: Answer, hits: list[Hit]) -> None:
        parts = ["<h1>No confident answer</h1>"]
        if a.kind == "empty":
            parts = ["<h1>Ask a question</h1>", f"<p>{html.escape(a.message)}</p>"]
        else:
            parts.append("<p>The guide has no question that clearly matches this. Did you mean one of these topics?</p>")
            parts.append(self._topic_links(a.alternatives, "Topics"))
            if hits:
                parts.append("<p class='muted'>The closest questions are listed on the left.</p>")
            parts.append("<p class='muted'>Tip: use the name of a feature or a technical term (for example “smoothing”, "
                         "“pick pixel”, “NDVI”, “export”), or switch “Answers from” to Automatic or Claude online and press "
                         "Enter for questions outside this guide.</p>")
        key = ("none", a.question, tuple(t.id for t in a.alternatives))
        self._set_answer("".join(parts), None, key, a.message)

    def _show_online(self, a: help_llm.OnlineAnswer) -> None:
        parts = [f"<h1>{html.escape(a.title)}</h1>",
                 f"<p class='muted'>Answered by Claude ({html.escape(a.model)}), grounded in the plugin guide. Check important details.</p>",
                 a.explanation_html]
        if a.steps:
            parts.append("<h3>How to do it</h3><ol>" + "".join(f"<li>{html.escape(s)}</li>" for s in a.steps) + "</ol>")
        parts.append(self._topic_links([TOPICS_BY_ID[i] for i in a.related_topic_ids if i in TOPICS_BY_ID], "Related"))
        key = ("online", a.title, a.explanation_html)
        self._set_answer("".join(parts), a.flowchart, key, help_llm.answer_as_text(a))

    def _welcome(self, greeting: bool = False) -> None:
        examples = "".join(f"<li><a href='ask:{i}'>{html.escape(q)}</a></li>" for i, q in enumerate(EXAMPLE_QUESTIONS[:6]))
        body = (
            f"<h1>{'Hello!' if greeting else 'How can I help?'}</h1>"
            "<p>Type a question in your own words, or just a few keywords, in the box above. The questions on the left "
            "are ranked as you type and the answer to the best match opens here. Click another question to read its "
            "answer instead.</p>"
            "<p>Answers about a process include the <b>theory</b>, the <b>steps</b> in the plugin and a <b>flowchart</b> "
            "of the process chain.</p>"
            f"<h3>Try</h3><ul>{examples}</ul>"
            "<p class='muted'>Browse every topic under “Guide topics”. Online answers from Claude are optional "
            "(Answers from, top right). Shortcut: Ctrl+F jumps to the search box.</p>"
        )
        self._set_answer(body, None, ("welcome", greeting), "")

    # -- interactions ---------------------------------------------------------------------
    def _on_anchor(self, url: QUrl) -> None:
        text = url.toString()
        if text.startswith("topic:"):
            self.show_topic(text[len("topic:"):])
        elif text.startswith("ask:"):
            try:
                self.ask(EXAMPLE_QUESTIONS[int(text[4:])])
            except (ValueError, IndexError):
                pass
        elif text == "online:settings":
            self._online_settings()
        elif url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)

    def _online_settings(self) -> None:
        dlg = OnlineSettingsDialog(self._api_key, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._api_key = dlg.key()
        if dlg.remember.isChecked() and self._api_key:
            QgsSettings().setValue(SETTINGS_KEY, self._api_key)
        else:
            QgsSettings().remove(SETTINGS_KEY)

    def _copy_answer(self) -> None:
        if self._last_text:
            QApplication.clipboard().setText(self._last_text)
            self.status.setText("Answer copied")

    def _save_flowchart(self) -> None:
        if not self._last_flow:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save flowchart", "process_chain.png", "PNG image (*.png)")
        if path:
            render_flowchart(self._last_flow, width=720, dark=False, scale=3.0).save(path)
            self.status.setText("Flowchart saved")

    def answer_document(self) -> QTextDocument:
        """The current answer (text and flowchart) as a printable document."""

        doc = QTextDocument()
        doc.setDefaultStyleSheet(self._css().replace("#2dd4bf", "#0f766e").replace("#163431", "#e6f6f4"))
        body = self._last_html
        if self._last_flow:
            image = render_flowchart(self._last_flow, width=560, dark=False, scale=3.0)
            doc.addResource(_IMAGE_RESOURCE, QUrl("flow://answer"), image)
            body += "<h3>Process chain</h3><p align='center'><img src='flow://answer' width='560'></p>"
        doc.setHtml(body)
        return doc

    def _save_pdf(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save answer", "spectral_manager_help.pdf", "PDF (*.pdf)")
        if not path:
            return
        from qgis.PyQt.QtGui import QPdfWriter

        writer = QPdfWriter(path)
        writer.setResolution(300)
        doc = self.answer_document()
        printer = getattr(doc, "print", None) or getattr(doc, "print_")  # PyQt6 / PyQt5 name
        printer(writer)
        self.status.setText("Answer saved as PDF")


# --------------------------------------------------------------------------- entry points

_WINDOW: HelpAssistantWindow | None = None


def help_window(parent=None) -> HelpAssistantWindow:
    """The single help window, owned by ``parent`` (the window that asked
    for it), so it always opens above that window: also when the Spectral
    Manager window is kept on top of QGIS."""

    global _WINDOW
    owner = None
    if _WINDOW is not None:
        try:
            owner = _WINDOW.parentWidget()
        except RuntimeError:  # deleted together with its previous owner
            _WINDOW = None
    if _WINDOW is None:
        _WINDOW = HelpAssistantWindow(parent)
    elif parent is not None and owner is not parent:
        geometry = _WINDOW.saveGeometry()
        _WINDOW.setParent(parent, _WINDOW.windowFlags())  # hides it; show_help shows it again
        _WINDOW.restoreGeometry(geometry)
    return _WINDOW


def show_help(parent=None, topic_id: str | None = None, question: str | None = None) -> HelpAssistantWindow:
    """Opens (or raises) the help window, optionally on a topic or question."""

    window = help_window(parent)
    window.show()
    window.raise_()
    window.activateWindow()
    if topic_id:
        window.show_topic(topic_id)
    elif question:
        window.ask(question)
    window.question_edit.setFocus()
    return window


def close_help() -> None:
    global _WINDOW
    if _WINDOW is not None:
        _WINDOW.close()
        _WINDOW.deleteLater()
        _WINDOW = None


def install_context_help(dialog: QWidget, topic_id: str) -> None:
    """F1 in ``dialog`` opens the help on ``topic_id``. Once the dialog is
    built, a Help button is also added to its button box (if it has one)."""

    def open_help() -> None:
        show_help(dialog.window(), topic_id=topic_id)

    shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.HelpContents), dialog)
    shortcut.activated.connect(open_help)

    def add_button() -> None:
        try:
            boxes = dialog.findChildren(QDialogButtonBox)
        except RuntimeError:  # dialog already deleted
            return
        if not boxes or boxes[0].property("sm_help_added"):
            return
        button = QPushButton(theme.icon("info"), "Help")
        button.setToolTip("Open the help assistant on this dialog (F1)")
        button.setAutoDefault(False)
        boxes[0].addButton(button, QDialogButtonBox.ButtonRole.HelpRole)
        button.clicked.connect(open_help)
        boxes[0].setProperty("sm_help_added", True)

    QTimer.singleShot(0, add_button)


def help_button(topic_id: str, parent=None, tooltip: str = "Help on this dialog") -> QToolButton:
    """A small "?" button that opens the help window on ``topic_id``."""

    button = QToolButton(parent)
    button.setObjectName("HelpButton")
    button.setText("?")
    button.setToolTip(f"{tooltip} (F1)")
    button.setAutoRaise(True)
    button.clicked.connect(lambda: show_help(button.window(), topic_id=topic_id))
    if parent is not None:
        shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.HelpContents), parent)
        shortcut.activated.connect(lambda: show_help(button.window(), topic_id=topic_id))
    return button
