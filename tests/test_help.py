"""Help assistant: knowledge base integrity, offline NLP engine routing,
online (Claude) request shape with a faked SDK, and the help widgets."""

from __future__ import annotations

import importlib
import json
import os
import sys
import types
from types import SimpleNamespace

import pytest

from spectral_library_manager.core import help_llm
from spectral_library_manager.core.help_engine import HelpEngine, guide_as_text, stem, tokenize
from spectral_library_manager.core.help_kb import CATEGORIES, QUESTION_BANK, TOPICS, TOPICS_BY_ID

FLOW_KINDS = {"start", "input", "process", "decision", "output", "ui"}
EM_DASH = chr(0x2014)


# ------------------------------------------------------------------ knowledge base
def test_topics_are_complete_and_consistent():
    assert len(TOPICS_BY_ID) == len(TOPICS)  # unique ids
    for t in TOPICS:
        assert t.category in CATEGORIES, t.id
        assert t.summary and t.keywords, t.id
        assert all(r in TOPICS_BY_ID for r in t.related), t.id
        for node in t.flow:
            assert node[0] in FLOW_KINDS and node[1], (t.id, node)
        if t.is_processing:
            assert t.flow, f"processing topic {t.id} needs a flowchart"
            assert t.theory or t.steps, t.id


def test_every_category_has_topics():
    for cat in CATEGORIES:
        assert any(t.category == cat for t in TOPICS), cat


def test_no_em_dashes_in_the_guide():
    assert "\u2014" not in guide_as_text()
    for t in TOPICS:
        assert "\u2014" not in t.theory + t.title + "".join(t.steps)


def test_no_em_dashes_anywhere_in_the_plugin_or_docs():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    offenders = []
    for folder in ("spectral_library_manager", "docs"):
        for dirpath, _dirs, files in os.walk(os.path.join(root, folder)):
            for f in files:
                if f.endswith((".py", ".md", ".qss", ".txt")):
                    with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                        if EM_DASH in fh.read():
                            offenders.append(f)
    for f in ("README.md", "CHANGELOG.md"):
        with open(os.path.join(root, f), encoding="utf-8") as fh:
            if EM_DASH in fh.read():
                offenders.append(f)
    assert offenders == []


# ------------------------------------------------------------------ engine
@pytest.fixture(scope="module")
def eng():
    return HelpEngine()


@pytest.mark.parametrize("question,topic", [
    ("How do I run continuum removal?", "continuum_removal"),
    ("how do i calculate band depth of clay", "continuum_removal"),
    ("how do I smooth my noisy ASD spectra", "smoothing"),
    ("smoth spectra", "smoothing"),
    ("How to resample to sentinel 2", "resample_sensor"),
    ("convolve spectra with landsat srf", "resample_sensor"),
    ("what is spectral angel mapper", "similarity_metrics"),
    ("which metric should I use to classify a pixel", "similarity_metrics"),
    ("difference between SAM and SID", "similarity_metrics"),
    ("my landsat bands are seperate files", "per_band_scenes"),
    ("why is my reflectance negative", "reflectance_scaling"),
    ("export training data for random forest", "ml_export"),
    ("what is NDVI", "spectral_indices"),
    ("can I use drone photos", "supported_formats"),
    ("normalise spectra by area", "normalization"),
    ("how to save a pixel as endmember", "save_pixel"),
    ("import usgs library", "import_external"),
    ("the dock does not open", "dependencies"),
    ("the window does not open", "dependencies"),
    ("how do I make the window bigger", "interface"),
    ("keep the window on top of the map", "interface"),
    ("window too big for my laptop screen", "interface"),
    ("how do I undock it", "interface"),
    ("3x3 average", "window_averaging"),
])
def test_questions_route_to_the_right_topic(eng, question, topic):
    answer = eng.answer(question)
    assert answer.kind == "topic", question
    assert answer.topic.id == topic, (question, answer.topic.id)


def test_processing_how_to_answers_include_theory_steps_and_flowchart(eng):
    for q in ("How do I run continuum removal?", "how do I smooth spectra", "how to resample to sentinel-2", "how do I normalize spectra"):
        a = eng.answer(q)
        assert a.show_theory and a.show_steps and a.show_flow, q


def test_typos_are_corrected_sensibly(eng):
    a = eng.answer("what is spectral angel mapper")
    assert ("angel", "angle") in a.corrected


def test_off_topic_questions_get_suggestions_not_a_guess(eng):
    for q in ("what is the weather today", "what is the capital of france"):
        assert eng.answer(q).kind == "suggestions", q


def test_greeting_and_empty(eng):
    assert eng.answer("hello").kind == "greeting"
    assert eng.answer("  ").kind == "empty"


def test_topic_answer_shows_everything(eng):
    a = eng.topic_answer("resample_sensor")
    assert a.show_theory and a.show_steps and a.show_flow and a.alternatives


# ------------------------------------------------------------------ question database
def test_question_bank_is_consistent():
    assert set(QUESTION_BANK) <= set(TOPICS_BY_ID)
    eng = HelpEngine()
    per_topic = {t.id: 0 for t in TOPICS}
    for e in eng.questions:
        per_topic[e.topic.id] += 1
        assert e.question[0].isupper() and e.terms, e.question
    assert all(n >= 2 for n in per_topic.values()), per_topic
    assert len(eng.questions) >= 200
    assert len({e.question.lower() for e in eng.questions}) == len(eng.questions)  # no duplicates


@pytest.mark.parametrize("query,topic", [
    ("How do I run continuum removal?", "continuum_removal"),
    ("band depth", "continuum_removal"),
    ("savitzky", "smoothing"),
    ("smoth spectra", "smoothing"),
    ("fwhm sigma", "resample_sensor"),
    ("sentinel offset", "reflectance_scaling"),
    ("ndwi ndmi", "spectral_indices"),
    ("parquet", "ml_export"),
    ("water vapour", "raster_settings"),
    ("my landsat bands are seperate files", "per_band_scenes"),
    ("which metric should I use to classify a pixel", "similarity_metrics"),
    ("api key", "help_assistant"),
])
def test_search_answers_with_the_best_question(eng, query, topic):
    result = eng.search(query)
    assert result.hits, query
    assert result.answer.kind == "topic" and result.answer.topic.id == topic, (query, result.answer.topic)
    assert result.hits[0].entry.topic.id == topic
    assert result.hits[0].relevance == pytest.approx(1.0)
    assert all(0.3 <= h.relevance <= 1.0 for h in result.hits)


def test_search_agrees_with_answer_on_the_routing_table(eng):
    for question in ("How do I smooth noisy ASD spectra?", "what is NDVI", "import usgs library", "3x3 average"):
        assert eng.search(question).answer.topic is eng.answer(question).topic, question


def test_live_search_completes_the_last_word(eng):
    for prefix, topic in (("smo", "smoothing"), ("contin", "continuum_removal"), ("ndv", "spectral_indices")):
        result = eng.search(prefix, live=True)
        assert result.answer.kind == "topic" and result.answer.topic.id == topic, prefix


def test_search_off_topic_lists_few_hits_and_no_answer(eng):
    result = eng.search("what is the capital of france")
    assert result.answer.kind == "suggestions" and result.hits == []  # sharing "what" is not a match
    vague = eng.search("spectra stuff")
    assert len(vague.hits) <= 12
    assert eng.search("   ").answer.kind == "empty"
    assert eng.search("hello").answer.kind == "greeting"


def test_search_keeps_topics_diverse(eng):
    result = eng.search("how do I resample spectra", limit=12, per_topic=3)
    counts = {}
    for h in result.hits:
        counts[h.entry.topic.id] = counts.get(h.entry.topic.id, 0) + 1
    assert max(counts.values()) <= 3


def test_tokenize_and_stem():
    assert "3x3" in tokenize("Use a 3×3 window")
    assert stem("smoothing") == "smooth"
    assert stem("spectra") == "spectra"


# ------------------------------------------------------------------ online mode (faked SDK)
class _FakeErr(Exception):
    def __init__(self, message="err", status_code=500):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _fake_anthropic(monkeypatch, response=None, raise_exc=None):
    calls = {}
    mod = types.ModuleType("anthropic")
    for name in ("AuthenticationError", "PermissionDeniedError", "RateLimitError", "BadRequestError", "APIStatusError", "APIConnectionError"):
        setattr(mod, name, type(name, (_FakeErr,), {}))

    class _Messages:
        def create(self, **kwargs):
            calls.update(kwargs)
            if raise_exc is not None:
                raise getattr(mod, raise_exc)("nope", 401)
            return response

    class Anthropic:
        def __init__(self, api_key=None):
            calls["api_key"] = api_key
            self.beta = SimpleNamespace(messages=_Messages())

    mod.Anthropic = Anthropic
    monkeypatch.setitem(sys.modules, "anthropic", mod)
    return calls


def _response(payload, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, model="claude-opus-5-5",
                           content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=json.dumps(payload))])


def test_online_request_shape_and_parsing(monkeypatch):
    payload = {
        "title": "Continuum removal", "explanation_html": "<p>Divide by the hull.</p>", "steps": ["Select spectra", "Run it"],
        "flowchart": [{"kind": "input", "text": "Spectrum", "note": ""}, {"kind": "bogus", "text": "Hull", "note": ""},
                      {"kind": "decision", "text": "Gaps?", "note": "yes: bridge"}],
        "related_topic_ids": ["continuum_removal", "not_a_topic"],
    }
    calls = _fake_anthropic(monkeypatch, _response(payload))
    answer = help_llm.ask("how do I run continuum removal?", history=[("q0", "a0")], hint_topics=["continuum_removal"], api_key="sk-test")
    assert calls["model"] == "claude-opus-5-5"
    assert calls["fallbacks"] == "default" and calls["betas"] == ["server-side-fallback-2026-07-01"]
    assert calls["output_config"]["format"]["type"] == "json_schema"
    assert calls["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "<guide>" in calls["system"][0]["text"]
    assert [m["role"] for m in calls["messages"]] == ["user", "assistant", "user"]
    assert "thinking" not in calls and "temperature" not in calls
    assert answer.steps == ["Select spectra", "Run it"]
    assert answer.flowchart[1][0] == "process"  # unknown kind coerced
    assert answer.flowchart[2] == ("decision", "Gaps?", "yes: bridge")
    assert answer.related_topic_ids == ["continuum_removal"]


def test_online_refusal_and_errors_are_user_facing(monkeypatch):
    _fake_anthropic(monkeypatch, _response({}, stop="refusal"))
    with pytest.raises(help_llm.HelpLLMError, match="declined"):
        help_llm.ask("x")
    _fake_anthropic(monkeypatch, raise_exc="AuthenticationError")
    with pytest.raises(help_llm.HelpLLMError, match="API key"):
        help_llm.ask("x")


def test_online_without_sdk_explains_how_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)  # import fails
    assert not help_llm.sdk_available()
    with pytest.raises(help_llm.HelpLLMError, match="Install Dependencies"):
        help_llm.ask("x")


def test_schema_is_strict():
    s = help_llm.ANSWER_SCHEMA
    assert s["additionalProperties"] is False and set(s["required"]) == set(s["properties"])
    node = s["properties"]["flowchart"]["items"]
    assert node["additionalProperties"] is False and set(node["required"]) == set(node["properties"])


# ------------------------------------------------------------------ widgets (stub qgis, real Qt)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from tests import qgis_stub  # noqa: E402

qgis_stub.install()
QApplication = importlib.import_module("qgis.PyQt.QtWidgets").QApplication


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_flowchart_renders_every_topic(qapp):
    from spectral_library_manager.widgets.flowchart import render_flowchart

    for t in TOPICS:
        if t.flow:
            for dark in (False, True):
                img = render_flowchart(t.flow, width=480, dark=dark, scale=1.0)
                assert not img.isNull() and img.height() > 60, t.id


def test_flowchart_view_paints_natively_and_reflows(qapp):
    from spectral_library_manager.widgets.flowchart import FlowchartView

    view = FlowchartView()
    view.set_nodes(TOPICS_BY_ID["sample_suggestion"].flow, dark=False)  # several decisions with notes
    view.show()
    heights = {}
    for width in (300, 700):  # compact (notes inside boxes) and wide (notes beside)
        view.resize(width, 10)
        qapp.processEvents()
        heights[width] = view.heightForWidth(width)
        assert view.minimumHeight() == heights[width] > 100
        pixmap = view.grab()
        assert not pixmap.isNull() and pixmap.width() >= width
    assert heights[300] > heights[700] * 0.8  # wrapping in a narrow view makes it taller, not clipped
    view.set_nodes([])
    assert view.heightForWidth(500) == 0


def test_help_window_answers_one_question_at_a_time(qapp):
    from spectral_library_manager.widgets.help_assistant import ROLE_TOPIC, HelpAssistantWindow

    w = HelpAssistantWindow()
    w.resize(1180, 780)
    assert w.isSizeGripEnabled() and w.minimumWidth() >= 500
    assert w.results.count() >= 5 and w.results_title.text() == "Popular questions"
    w.ask("How do I run continuum removal?")
    text = w.browser.toPlainText()
    assert "Continuum removal" in text and "Theory" in text and "How to do it" in text
    assert w.save_flow_button.isEnabled() and w._last_flow and not w.flow_panel.isHidden()
    assert w.flow_view.nodes() == [tuple(n) + ("",) * (3 - len(n)) for n in TOPICS_BY_ID["continuum_removal"].flow]
    assert w.results.currentRow() == 0 and w.results.item(0).data(ROLE_TOPIC) == "continuum_removal"
    # one answer at a time: a new question replaces the previous answer
    w.ask("how do I smooth noisy spectra")
    assert "Savitzky" in w.browser.toPlainText() and "Clark & Roush" not in w.browser.toPlainText()
    # clicking another question of the list shows that question's answer
    other = next(i for i in range(w.results.count()) if w.results.item(i).data(ROLE_TOPIC) != "smoothing")
    other_topic = TOPICS_BY_ID[w.results.item(other).data(ROLE_TOPIC)]
    w.results.setCurrentRow(other)
    assert other_topic.title in w.browser.toPlainText() and "Savitzky" not in w.browser.toPlainText()
    # live search while typing
    w.question_edit.setText("band dep")
    w._live_search()
    assert "Continuum removal" in w.browser.toPlainText() and w.results_title.text() == "Best matches"
    # guide topics
    w.show_topic("spectral_indices")
    assert "NDVI" in w.browser.toPlainText()
    # off-topic
    w.ask("what is the capital of france")
    assert "Did you mean" in w.browser.toPlainText() and w.flow_panel.isHidden()
    w.clear()
    assert "How can I help" in w.browser.toPlainText() and w.question_edit.text() == ""


def test_help_answer_document_contains_the_flowchart(qapp):
    from spectral_library_manager.widgets.help_assistant import HelpAssistantWindow

    w = HelpAssistantWindow()
    w.ask("How do I resample spectra to Sentinel-2?")
    doc = w.answer_document()
    assert "Process chain" in doc.toPlainText() and "Gaussian" in doc.toPlainText()


def test_narrow_help_window_stacks_answer_and_flowchart(qapp):
    from qgis.PyQt.QtCore import Qt

    from spectral_library_manager.widgets.help_assistant import HelpAssistantWindow

    w = HelpAssistantWindow()
    w.resize(700, 700)
    w.show()
    qapp.processEvents()
    w.ask("How do I run continuum removal?")
    w._fit_answer_orientation()
    assert w.answer_split.orientation() == Qt.Orientation.Vertical
    w.resize(1400, 800)
    qapp.processEvents()
    w._fit_answer_orientation()
    assert w.answer_split.orientation() == Qt.Orientation.Horizontal
    w.close()


def test_context_help_adds_help_button(qapp):
    from qgis.PyQt.QtWidgets import QDialogButtonBox, QPushButton

    from spectral_library_manager.widgets.smooth_dialog import SmoothDialog

    d = SmoothDialog(2, 1.0)
    qapp.processEvents()
    texts = [b.text() for b in d.findChildren(QDialogButtonBox)[0].findChildren(QPushButton)]
    assert "Help" in texts
    assert d.isSizeGripEnabled()
