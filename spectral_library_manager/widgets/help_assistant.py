"""The Spectral Manager help assistant: a free, resizable window where users
ask questions in plain language and browse the user guide.

Answers come from the offline NLP engine (:mod:`core.help_engine`) and
optionally from Claude online (:mod:`core.help_llm`), in one of three modes:

- **Built-in guide (offline)**: always available, no network;
- **Automatic**: the guide first, and Claude when the guide has no
  confident answer (if online answers are configured);
- **Claude online**: every question goes to Claude, grounded in the guide.

Every answer about a process shows the theory, the steps in the plugin and
a flowchart of the process chain (:mod:`widgets.flowchart`).
"""

from __future__ import annotations

import html
import os

from qgis.core import QgsApplication, QgsSettings, QgsTask
from qgis.PyQt.QtCore import QByteArray, QSize, Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QKeySequence, QTextCursor, QTextDocument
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
    QPushButton,
    QSplitter,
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
from ..core.help_engine import Answer, engine
from ..core.help_kb import CATEGORIES, TOPICS, TOPICS_BY_ID, Topic
from . import theme
from .flow_layout import FlowLayout, chip_policy
from .flowchart import legend_html, render_flowchart

_IMAGE_RESOURCE = getattr(QTextDocument.ResourceType.ImageResource, "value", QTextDocument.ResourceType.ImageResource)
SETTINGS_GEOMETRY = "spectral_manager/help_geometry"
SETTINGS_MODE = "spectral_manager/help_mode"
SETTINGS_KEY = "spectral_manager/anthropic_api_key"
MODE_OFFLINE, MODE_AUTO, MODE_ONLINE = "offline", "auto", "online"

EXAMPLE_QUESTIONS = (
    "How do I run continuum removal?",
    "How do I resample my spectra to Sentinel-2?",
    "What is the spectral angle mapper?",
    "How do I smooth noisy ASD spectra?",
    "My Landsat bands are separate files",
    "Why is my reflectance negative?",
    "How do I build a training library from an image?",
    "Which image formats work?",
)


def _is_dark() -> bool:
    try:
        from qgis.PyQt.QtGui import QPalette

        return QApplication.palette().color(QPalette.ColorRole.Base).lightness() < 128
    except Exception:  # noqa: BLE001
        return False


class _OnlineTask(QgsTask):
    """Runs one Claude request off the UI thread."""

    def __init__(self, question: str, history, hints, api_key):
        super().__init__("Spectral Manager help: asking Claude", QgsTask.Flag.CanCancel)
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
            "Online answers send your question, the recent conversation and the plugin guide to Claude "
            f"(Anthropic, model {help_llm.MODEL}). Nothing from your data or project is sent. Usage is billed to "
            "the API key's account."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        ok_sdk = help_llm.sdk_available()
        status = QLabel(
            ("✔ The 'anthropic' package is installed." if ok_sdk else
             "✖ The optional 'anthropic' package is missing: Plugins > Spectral Manager > Spectral Manager Settings > Install Dependencies.")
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


class HelpAssistantWindow(QDialog):
    """Resizable help window: topic browser + question-and-answer conversation."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Window | Qt.WindowType.WindowMinMaxButtonsHint | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowTitle("Spectral Manager: Help assistant")
        self.setWindowIcon(theme.icon("info"))
        theme.apply_stylesheet(self)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(560, 420)
        self._engine = engine()
        self._images: dict[str, object] = {}
        self._history: list[tuple[str, str]] = []
        self._last_flow: list | None = None
        self._last_text = ""
        self._task: _OnlineTask | None = None
        self._api_key = QgsSettings().value(SETTINGS_KEY, "", type=str) or ""
        self._build()
        self._restore_geometry()
        self._welcome()

    # -- construction ---------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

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
        s = QLabel("Ask anything in your own words, or browse the guide. Process answers include theory and a flowchart.")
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
            "Built-in guide: offline, instant.\nAutomatic: the guide answers; questions it cannot answer go to Claude.\n"
            "Claude online: every question is answered by Claude, grounded in the guide (needs the 'anthropic' package and an API key)."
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
        root.addWidget(header)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)

        # topic browser
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        lt = QLabel("User guide")
        lt.setObjectName("PanelHeaderTitle")
        ll.addWidget(lt)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter topics…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.addAction(theme.icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.filter_edit.textChanged.connect(self._filter_topics)
        ll.addWidget(self.filter_edit)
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
        ll.addWidget(self.tree, stretch=1)
        split.addWidget(left)

        # conversation
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        self.browser = QTextBrowser()
        self.browser.setObjectName("HelpTranscript")
        self.browser.setOpenLinks(False)
        self.browser.anchorClicked.connect(self._on_anchor)
        self.browser.document().setDefaultStyleSheet(self._css())
        rl.addWidget(self.browser, stretch=1)

        self.chips_host = QWidget()
        self.chips = FlowLayout(self.chips_host, spacing=6)
        for q in EXAMPLE_QUESTIONS[:5]:
            b = QPushButton(q)
            b.setObjectName("SuggestionChip")
            b.setSizePolicy(chip_policy())
            b.clicked.connect(lambda _c=False, q=q: self.ask(q))
            self.chips.addWidget(b)
        rl.addWidget(self.chips_host)

        ask_row = QHBoxLayout()
        self.question_edit = QLineEdit()
        self.question_edit.setObjectName("AskEdit")
        self.question_edit.setPlaceholderText("Ask anything, e.g. “How do I run continuum removal?”, then press Enter")
        self.question_edit.returnPressed.connect(self._on_ask_clicked)
        ask_row.addWidget(self.question_edit, stretch=1)
        self.ask_button = QPushButton(theme.icon("sparkle"), "Ask")
        self.ask_button.setObjectName("PrimaryButton")
        self.ask_button.clicked.connect(self._on_ask_clicked)
        ask_row.addWidget(self.ask_button)
        rl.addLayout(ask_row)

        actions = QHBoxLayout()
        self.copy_button = QPushButton(theme.icon("copy"), "Copy answer")
        self.copy_button.clicked.connect(self._copy_answer)
        self.save_flow_button = QPushButton(theme.icon("image"), "Save flowchart…")
        self.save_flow_button.clicked.connect(self._save_flowchart)
        self.save_flow_button.setEnabled(False)
        self.print_button = QPushButton(theme.icon("export"), "Save conversation as PDF…")
        self.print_button.clicked.connect(self._save_pdf)
        self.clear_button = QPushButton(theme.icon("eraser"), "Clear")
        self.clear_button.clicked.connect(self.clear)
        for b in (self.copy_button, self.save_flow_button, self.print_button, self.clear_button):
            actions.addWidget(b)
        actions.addStretch(1)
        self.status = QLabel("")
        self.status.setObjectName("FieldHint")
        actions.addWidget(self.status)
        rl.addLayout(actions)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 740])
        root.addWidget(split, stretch=1)

        QShortcut(QKeySequence("Ctrl+L"), self, activated=self.question_edit.setFocus)

    def _css(self) -> str:
        dark = _is_dark()
        card = "#1f2329" if dark else "#ffffff"
        bubble = "#163431" if dark else "#e6f6f4"
        border = "#3b4450" if dark else "#d9dee5"
        muted = "#9aa4b2" if dark else "#6b7280"
        accent = "#2dd4bf" if dark else "#0f766e"
        return (
            f"h2 {{ color: {accent}; margin: 2px 0 4px 0; }}"
            f"h3 {{ color: {accent}; margin: 10px 0 2px 0; font-size: 10pt; }}"
            f".muted {{ color: {muted}; font-size: 8pt; }}"
            f"table.q {{ background-color: {bubble}; border: 1px solid {border}; }}"
            f"table.card {{ background-color: {card}; border: 1px solid {border}; }}"
            f"a {{ color: {accent}; text-decoration: none; }}"
            "li { margin-bottom: 3px; }"
        )

    def _restore_geometry(self) -> None:
        geometry = QgsSettings().value(SETTINGS_GEOMETRY, None)
        if isinstance(geometry, QByteArray) and not geometry.isEmpty():
            self.restoreGeometry(geometry)
        else:
            self.resize(1040, 760)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        QgsSettings().setValue(SETTINGS_GEOMETRY, self.saveGeometry())
        super().closeEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(1040, 760)

    # -- state --------------------------------------------------------------------------
    def mode(self) -> str:
        return self.mode_combo.currentData() or MODE_OFFLINE

    def set_mode(self, mode: str) -> None:
        idx = self.mode_combo.findData(mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)

    def clear(self) -> None:
        self.browser.clear()
        self._images.clear()
        self._history.clear()
        self._last_flow = None
        self.save_flow_button.setEnabled(False)
        self._welcome()

    # -- asking -------------------------------------------------------------------------
    def _on_ask_clicked(self) -> None:
        question = self.question_edit.text().strip()
        if question:
            self.question_edit.clear()
            self.ask(question)

    def ask(self, question: str) -> None:
        """Answers ``question`` (shown in the conversation)."""

        self._append(self._question_html(question))
        answer = self._engine.answer(question)
        mode = self.mode()
        wants_online = mode == MODE_ONLINE or (mode == MODE_AUTO and answer.kind == "suggestions")
        if wants_online and answer.kind != "greeting":
            if self._can_go_online():
                self._ask_online(question, answer)
                return
            if mode == MODE_ONLINE:
                self._append(self._notice_html(
                    "Claude online is not set up (missing 'anthropic' package or API key), so the built-in guide answers. "
                    "<a href='online:settings'>Set up online answers</a>"
                ))
        self._show_answer(answer)

    def show_topic(self, topic_id: str) -> None:
        if topic_id in TOPICS_BY_ID:
            self._append(self._question_html(TOPICS_BY_ID[topic_id].title, label="Topic"))
            self._show_answer(self._engine.topic_answer(topic_id))

    def _show_answer(self, answer: Answer) -> None:
        self._append(self._answer_html(answer))
        if answer.topic is not None:
            self._history.append((answer.question, f"{answer.topic.title}: {answer.topic.summary}"))
            self._last_text = self._plain_answer(answer)

    def _can_go_online(self) -> bool:
        return help_llm.sdk_available() and bool(self._api_key or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or self._has_profile())

    @staticmethod
    def _has_profile() -> bool:
        return os.path.isdir(os.path.join(os.path.expanduser("~"), ".config", "anthropic"))

    def _ask_online(self, question: str, offline: Answer) -> None:
        hints = [t.id for t in self._engine.context_for(question, 4)]
        task = _OnlineTask(question, list(self._history), hints, self._api_key or None)
        self._task = task
        self.status.setText("Asking Claude…")
        self.ask_button.setEnabled(False)
        task.taskCompleted.connect(lambda: self._online_done(task, offline))
        task.taskTerminated.connect(lambda: self._online_done(task, offline))
        QgsApplication.taskManager().addTask(task)

    def _online_done(self, task: _OnlineTask, offline: Answer) -> None:
        if task is not self._task:
            return
        self._task = None
        self.ask_button.setEnabled(True)
        self.status.setText("")
        if task.answer is not None:
            self._append(self._online_html(task.answer))
            self._history.append((task.question, help_llm.answer_as_text(task.answer)))
            return
        self._append(self._notice_html(f"Claude could not answer: {html.escape(task.error or 'unknown error')}. The built-in guide answers instead."))
        self._show_answer(offline)

    # -- rendering ------------------------------------------------------------------------
    def _append(self, fragment: str) -> None:
        doc = self.browser.document()
        for name, image in self._images.items():
            doc.addResource(_IMAGE_RESOURCE, QUrl(name), image)
        cursor = self.browser.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertHtml(fragment + "<br>")
        self.browser.setTextCursor(cursor)
        self.browser.ensureCursorVisible()

    def _flow_image(self, nodes) -> str:
        name = f"flow://chart{len(self._images) + 1}"
        width = max(360, min(640, self.browser.viewport().width() - 70))
        image = render_flowchart(nodes, width=width, dark=_is_dark())
        self._images[name] = image
        self.browser.document().addResource(_IMAGE_RESOURCE, QUrl(name), image)
        self._last_flow = list(nodes)
        self.save_flow_button.setEnabled(True)
        return f"<p align='center'><img src='{name}' width='{width}'></p>"

    @staticmethod
    def _question_html(text: str, label: str = "You") -> str:
        return (
            "<table class='q' width='100%' cellpadding='9' cellspacing='0'><tr><td>"
            f"<span class='muted'>{label}</span><br><b>{html.escape(text)}</b></td></tr></table>"
        )

    @staticmethod
    def _notice_html(text: str) -> str:
        return f"<p class='muted'>⚠ {text}</p>"

    def _card(self, inner: str) -> str:
        return f"<table class='card' width='100%' cellpadding='12' cellspacing='0'><tr><td>{inner}</td></tr></table>"

    def _topic_links(self, topics, prefix: str = "Related") -> str:
        links = " &nbsp;·&nbsp; ".join(f"<a href='topic:{t.id}'>{html.escape(t.title)}</a>" for t in topics)
        return f"<p class='muted'>{prefix}: {links}</p>" if links else ""

    def _answer_html(self, a: Answer) -> str:
        if a.kind in ("greeting", "empty", "suggestions"):
            inner = f"<p>{html.escape(a.message)}</p>"
            if a.corrected:
                inner += "<p class='muted'>Understood " + ", ".join(f"“{x}” as “{y}”" for x, y in a.corrected) + ".</p>"
            inner += self._topic_links(a.alternatives, "Topics")
            if a.kind == "suggestions":
                inner += ("<p class='muted'>Tip: rephrase with the name of a feature (for example “smoothing”, "
                          "“pick pixel”, “export”), or switch “Answers from” to Automatic or Claude online for questions "
                          "outside this guide.</p>")
            return self._card(inner)
        t = a.topic
        parts = [f"<h2>{html.escape(t.title)}</h2>",
                 f"<p class='muted'>From the built-in guide · {html.escape(t.category)}"
                 + (f" · match {a.confidence:.0%}" if a.confidence < 0.99 else "") + "</p>"]
        if a.corrected:
            parts.append("<p class='muted'>Understood " + ", ".join(f"“{html.escape(x)}” as “{html.escape(y)}”" for x, y in a.corrected) + ".</p>")
        parts.append(f"<p>{html.escape(t.summary)}</p>")
        parts.extend(self._topic_sections(t, a.show_theory, a.show_steps, a.show_flow))
        for extra in a.also:
            parts.append(f"<h2>{html.escape(extra.title)}</h2><p>{html.escape(extra.summary)}</p>")
            parts.extend(self._topic_sections(extra, True, False, bool(extra.flow)))
        related = [TOPICS_BY_ID[r] for r in t.related if r in TOPICS_BY_ID]
        parts.append(self._topic_links(related))
        if a.alternatives:
            parts.append(self._topic_links([x for x in a.alternatives if x not in related], "Also see"))
        return self._card("".join(parts))

    def _topic_sections(self, t: Topic, theory: bool, steps: bool, flow: bool) -> list[str]:
        parts = []
        if theory and t.theory:
            parts.append("<h3>Theory</h3>" + t.theory)
        if steps and t.steps:
            parts.append("<h3>How to do it</h3><ol>" + "".join(f"<li>{html.escape(s)}</li>" for s in t.steps) + "</ol>")
        if flow and t.flow:
            parts.append("<h3>Process chain</h3>" + self._flow_image(t.flow) + f"<p class='muted'>{legend_html(_is_dark())}</p>")
        if t.tips:
            parts.append("<h3>Tips</h3><ul>" + "".join(f"<li>{html.escape(x)}</li>" for x in t.tips) + "</ul>")
        if t.references:
            parts.append("<h3>References</h3><p class='muted'>" + "<br>".join(html.escape(r) for r in t.references) + "</p>")
        return parts

    def _online_html(self, a: help_llm.OnlineAnswer) -> str:
        parts = [f"<h2>{html.escape(a.title)}</h2>",
                 f"<p class='muted'>Answered by Claude ({html.escape(a.model)}), grounded in the plugin guide. Check important details.</p>",
                 a.explanation_html]
        if a.steps:
            parts.append("<h3>How to do it</h3><ol>" + "".join(f"<li>{html.escape(s)}</li>" for s in a.steps) + "</ol>")
        if a.flowchart:
            parts.append("<h3>Process chain</h3>" + self._flow_image(a.flowchart) + f"<p class='muted'>{legend_html(_is_dark())}</p>")
        parts.append(self._topic_links([TOPICS_BY_ID[i] for i in a.related_topic_ids]))
        self._last_text = help_llm.answer_as_text(a)
        return self._card("".join(parts))

    @staticmethod
    def _plain_answer(a: Answer) -> str:
        from ..core.help_engine import topic_as_text

        return topic_as_text(a.topic) if a.topic else a.message

    def _welcome(self) -> None:
        examples = " ".join(f"<a href='ask:{i}'>{html.escape(q)}</a><br>" for i, q in enumerate(EXAMPLE_QUESTIONS))
        self._append(self._card(
            "<h2>Hello! How can I help?</h2>"
            "<p>Ask a question in your own words: how to run a processing step, what a metric or index means, which "
            "image formats work, or why something looks wrong. For processes, the answer includes the <b>theory</b>, "
            "the <b>steps</b> in the plugin and a <b>flowchart</b> of the process chain.</p>"
            f"<h3>Try</h3><p>{examples}</p>"
            "<p class='muted'>Browse every topic in the user guide on the left. Online answers from Claude are optional "
            "(Answers from, top right).</p>"
        ))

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

    def _on_tree_clicked(self, item, _column) -> None:
        topic_id = item.data(0, Qt.ItemDataRole.UserRole)
        if topic_id:
            self.show_topic(topic_id)

    def _filter_topics(self, text: str) -> None:
        needle = text.strip().lower()
        ranked = {t.id for s, t in self._engine.score(needle)[:8] if s > 0} if needle else set()
        for i in range(self.tree.topLevelItemCount()):
            cat = self.tree.topLevelItem(i)
            visible = 0
            for j in range(cat.childCount()):
                child = cat.child(j)
                topic = TOPICS_BY_ID[child.data(0, Qt.ItemDataRole.UserRole)]
                hay = f"{topic.title} {' '.join(topic.keywords)} {topic.summary}".lower()
                show = not needle or needle in hay or topic.id in ranked
                child.setHidden(not show)
                visible += show
            cat.setHidden(visible == 0)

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

    def _save_pdf(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save conversation", "spectral_manager_help.pdf", "PDF (*.pdf)")
        if not path:
            return
        from qgis.PyQt.QtGui import QPdfWriter

        writer = QPdfWriter(path)
        doc = self.browser.document()
        printer = getattr(doc, "print", None) or getattr(doc, "print_")  # PyQt6 / PyQt5 name
        printer(writer)
        self.status.setText("Conversation saved as PDF")


# --------------------------------------------------------------------------- entry points

_WINDOW: HelpAssistantWindow | None = None


def help_window(parent=None) -> HelpAssistantWindow:
    global _WINDOW
    if _WINDOW is None:
        _WINDOW = HelpAssistantWindow(parent)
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

    from qgis.PyQt.QtCore import QTimer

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
