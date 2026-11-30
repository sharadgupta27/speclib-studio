"""Offline natural-language help engine.

Turns a free-text question ("how do I smooth my ASD spectra?", "what is
spectral angel mapper", "my landsat bands are seperate files") into an
:class:`Answer` built from the knowledge base in :mod:`help_kb`.

Pipeline:

1. **Normalise**: lower-case, tokenise (keeping tokens such as ``3x3``,
   ``b8a``, ``sr_b4``), drop stop words, light suffix stemming.
2. **Expand**: map domain synonyms to the guide's vocabulary ("denoise" to
   smoothing, "classify" to matching, ...). Unknown words are corrected to
   the closest vocabulary word (``difflib``, ratio ≥ 0.8), so typos still
   match.
3. **Rank**: Okapi BM25 (k1 = 1.5, b = 0.75) over each topic's weighted
   fields (title and keywords × 3, example questions and summary × 2, body
   × 1), plus a bonus for multi-word keyword phrases found verbatim.
4. **Compose**: detect the intent (how-to, explanation, or both) and decide
   which parts to show. Processing topics always include the theory and the
   flowchart of the process chain. Low-confidence matches return
   suggestions instead of a guess.

Pure Python, no Qt/QGIS: unit tested directly.
"""

from __future__ import annotations

import difflib
import math
import re
from collections import Counter
from dataclasses import dataclass, field

from .help_kb import TOPICS, TOPICS_BY_ID, Topic

_TOKEN_RE = re.compile(r"[a-z0-9µ]+(?:[_.][a-z0-9]+)*")
_TAG_RE = re.compile(r"<[^>]+>")

STOPWORDS = frozenset(
    """a an the and or of to in on for with by from at as is are was were be been being it its this that these
    those i me my we our you your he she they them their do does did doing done can could should would will shall
    may might must have has had having not no yes so if then than there here into about over under up down out
    off again further once all any both each few more most other some such only own same too very just also
    please thanks thank help tell show give get got want wanted need know let lets like using use used way ways
    something anything thing things one ones""".split()
)

# Interrogatives carry intent, not topic: ignored when judging whether a
# question is about the plugin at all.
QUESTION_WORDS = frozenset({"what", "why", "how", "which", "when", "where", "who", "whom", "whose", "mean", "means", "explain", "today"})

# Domain synonyms -> the guide's own vocabulary (after stemming).
SYNONYMS: dict[str, tuple[str, ...]] = {
    "denoise": ("smooth",), "noise": ("smooth",), "noisy": ("smooth",), "filter": ("smooth",), "savgol": ("savitzky", "golay"),
    "convolve": ("resample", "convolution"), "simulate": ("resample",), "bandpass": ("resample",), "srf": ("resample",),
    "classify": ("match", "similarity"), "classification": ("match", "similarity"), "identify": ("match", "similarity"),
    "similar": ("similarity", "match"), "compare": ("match", "similarity"), "comparison": ("match", "similarity"),
    "nearest": ("match", "closest"), "sam": ("angle", "sam"), "mapper": ("angle",),
    "picture": ("image", "photo"), "photo": ("image", "photo", "rgb"), "tif": ("geotiff",), "tiff": ("geotiff",),
    "normalise": ("normalize",), "normalisation": ("normalize",), "standardize": ("normalize",),
    "greenness": ("ndvi",), "chlorophyll": ("ndvi", "red", "edge"), "moisture": ("ndmi",), "burn": ("nbr",),
    "hull": ("continuum",), "absorption": ("continuum", "absorption"), "depth": ("continuum",),
    "endmember": ("save", "pixel"), "training": ("export", "training", "save"), "ml": ("export", "machine"),
    "uav": ("drone",), "drone": ("drone", "rgb"), "s2": ("sentinel",), "sentinel2": ("sentinel",), "l8": ("landsat",),
    "l9": ("landsat",), "dn": ("dn", "scale"), "radiometric": ("scale", "reflectance"), "calibrate": ("scale", "reflectance"),
    "calibration": ("scale", "reflectance"), "boa": ("offset", "sentinel"), "nc": ("netcdf",), "hdf5": ("netcdf", "hdf"),
    "bigger": ("resize", "window"), "enlarge": ("resize",), "undock": ("float", "window"), "popout": ("float", "window"),
    "mistake": ("error",), "broken": ("error",), "crash": ("error",), "doesnt": ("not", "working"), "wrong": ("wrong", "error"),
    "spreadsheet": ("csv",), "excel": ("csv",), "shapefile": ("vector", "link"), "polygon": ("vector", "link"),
    "gps": ("location", "link"), "coordinates": ("location",), "derivative": ("derivative",), "slope": ("derivative",),
}

_HOW_RE = re.compile(r"\b(how|steps?|run|do i|perform|apply|make|create|compute|calculate|procedure|workflow|process chain|where)\b")
_WHAT_RE = re.compile(r"\b(what|why|explain|theory|meaning|mean|means|definition|define|difference|which|principle|formula|equation|science|works?)\b")
_GREETING_RE = re.compile(r"^\s*(hi|hello|hey|good (morning|afternoon|evening)|thanks?|thank you|cheers)\b[\s!.]*$")

_FIELD_WEIGHTS = {"title": 3, "keywords": 3, "questions": 2, "summary": 2, "body": 1}


def stem(word: str) -> str:
    """A light, predictable suffix stripper (enough for matching this guide)."""

    for suffix, repl in (("ations", "ate"), ("ation", "ate"), ("ings", ""), ("ing", ""), ("ies", "y"), ("ied", "y"),
                         ("ness", ""), ("ments", ""), ("ment", ""), ("edly", ""), ("ed", ""), ("ly", ""), ("es", ""), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)] + repl
    return word


def tokenize(text: str) -> list[str]:
    text = _TAG_RE.sub(" ", text or "").lower().replace("×", "x").replace("’", "'").replace("'", "")
    return [t for t in _TOKEN_RE.findall(text) if t not in STOPWORDS]


def _terms(text: str) -> list[str]:
    return [stem(t) for t in tokenize(text)]


def _plain(text: str) -> str:
    return _TAG_RE.sub(" ", text or "")


@dataclass
class _Doc:
    topic: Topic
    tf: Counter
    length: int
    phrases: tuple[str, ...]


@dataclass
class Answer:
    """What the assistant should show for one question."""

    question: str
    topic: Topic | None
    score: float = 0.0
    confidence: float = 0.0
    show_theory: bool = True
    show_steps: bool = True
    show_flow: bool = True
    also: list[Topic] = field(default_factory=list)  # second topic worth showing in full
    alternatives: list[Topic] = field(default_factory=list)  # "did you mean"
    kind: str = "topic"  # topic | suggestions | greeting | empty
    corrected: list[tuple[str, str]] = field(default_factory=list)  # (typed, understood)
    message: str = ""

    @property
    def is_confident(self) -> bool:
        return self.kind == "topic"


class HelpEngine:
    """BM25 retrieval over the knowledge base. Build once, query often."""

    k1 = 1.5
    b = 0.75
    min_score = 3.0  # below this, answer with suggestions instead of a guess

    def __init__(self, topics: tuple[Topic, ...] = TOPICS):
        self.topics = topics
        self.docs: list[_Doc] = []
        for t in topics:
            tf: Counter = Counter()
            fields = {
                "title": t.title,
                "keywords": " ".join(t.keywords),
                "questions": " ".join(t.questions),
                "summary": t.summary,
                "body": " ".join((_plain(t.theory), " ".join(t.steps), " ".join(t.tips), " ".join(n[1] for n in t.flow))),
            }
            for name, text in fields.items():
                for term in _terms(text):
                    tf[term] += _FIELD_WEIGHTS[name]
            phrases = tuple(k.lower() for k in t.keywords if " " in k or "-" in k)
            self.docs.append(_Doc(t, tf, sum(tf.values()), phrases))
        self.avg_len = sum(d.length for d in self.docs) / max(len(self.docs), 1)
        df: Counter = Counter()
        for d in self.docs:
            df.update(set(d.tf))
        n = len(self.docs)
        self.idf = {term: math.log(1 + (n - c + 0.5) / (c + 0.5)) for term, c in df.items()}
        self.vocabulary = sorted(self.idf)

    # -- query processing -----------------------------------------------------------
    def expand(self, question: str) -> tuple[list[str], list[tuple[str, str]]]:
        """Query terms after stemming, synonyms and spelling correction."""

        terms: list[str] = []
        corrected: list[tuple[str, str]] = []
        for raw in tokenize(question):
            for word in (raw,) + SYNONYMS.get(raw, ()):
                term = stem(word)
                if term not in self.idf and len(term) >= 4 and not term.isdigit():
                    fixed = self._correct(term)
                    if fixed:
                        if word == raw:
                            corrected.append((raw, fixed))
                        term = fixed
                terms.append(term)
            for syn in SYNONYMS.get(stem(raw), ()):
                terms.append(stem(syn))
        return terms, corrected

    def _correct(self, term: str) -> str | None:
        """Closest vocabulary word for a misspelling. Ties on difflib's ratio
        are broken in favour of transpositions (same letters: "angel" to
        "angle", not "range") and of the same first letter."""

        candidates = difflib.get_close_matches(term, self.vocabulary, n=6, cutoff=0.78)
        if not candidates:
            return None

        def rank(c: str) -> tuple:
            ratio = difflib.SequenceMatcher(None, term, c).ratio()
            return (sorted(c) == sorted(term), c[0] == term[0], round(ratio, 2), self.idf.get(c, 0.0))

        return max(candidates, key=rank)

    def coverage(self, question: str) -> float:
        """Share of the question's content words the guide knows as typed
        (or through a synonym): 0 means the question is off-topic."""

        raw = [t for t in tokenize(question) if t not in QUESTION_WORDS]
        if not raw:
            return 0.0
        known = sum(1 for t in raw if stem(t) in self.idf or t in SYNONYMS or stem(t) in SYNONYMS)
        return known / len(raw)

    def score(self, question: str) -> list[tuple[float, Topic]]:
        terms, _corrected = self.expand(question)
        q = Counter(terms)
        text = " " + re.sub(r"\s+", " ", question.lower()) + " "
        scored = []
        for d in self.docs:
            s = 0.0
            for term, qf in q.items():
                f = d.tf.get(term, 0)
                if not f:
                    continue
                idf = self.idf.get(term, 0.0)
                s += idf * (f * (self.k1 + 1)) / (f + self.k1 * (1 - self.b + self.b * d.length / self.avg_len)) * (1 + 0.2 * (qf - 1))
            s += sum(2.5 for p in d.phrases if f" {p} " in text or p in text)
            scored.append((s, d.topic))
        scored.sort(key=lambda st: st[0], reverse=True)
        return scored

    # -- answering ------------------------------------------------------------------
    def answer(self, question: str) -> Answer:
        question = (question or "").strip()
        if not question:
            return Answer(question, None, kind="empty", message="Type a question, for example “How do I smooth spectra?”.")
        if _GREETING_RE.match(question.lower()):
            return Answer(
                question, None, kind="greeting",
                message="Hello! Ask me anything about Spectral Manager: how to run a processing step, what a "
                        "metric means, which image formats work, or how to fix a problem.",
                alternatives=[TOPICS_BY_ID["getting_started"], TOPICS_BY_ID["pick_pixel"], TOPICS_BY_ID["similarity_metrics"]],
            )
        _terms_, corrected = self.expand(question)
        ranked = self.score(question)
        top_score, top = ranked[0]
        second_score = ranked[1][0] if len(ranked) > 1 else 0.0
        confidence = top_score / (top_score + second_score) if top_score > 0 else 0.0
        alternatives = [t for s, t in ranked[1:5] if s > 0.35 * top_score][:3]
        if top_score < self.min_score or self.coverage(question) == 0.0:
            return Answer(
                question, None, score=top_score, confidence=confidence, kind="suggestions",
                alternatives=[t for s, t in ranked[:4] if s > 0] or [TOPICS_BY_ID["getting_started"]],
                corrected=corrected,
                message="I could not find a confident answer in the guide. Did you mean one of these topics?",
            )
        lower = question.lower()
        how = bool(_HOW_RE.search(lower))
        what = bool(_WHAT_RE.search(lower))
        if not how and not what:
            how = what = True
        also = []
        if len(ranked) > 1 and second_score >= 0.75 * top_score and (" and " in lower or " vs" in lower or "difference" in lower or "compare" in lower):
            also = [ranked[1][1]]
            alternatives = [t for t in alternatives if t is not ranked[1][1]]
        show_theory = bool(top.theory) and (what or top.is_processing)
        show_steps = bool(top.steps) and (how or top.is_processing or not top.theory)
        show_flow = bool(top.flow) and (top.is_processing or how)
        return Answer(
            question, top, score=top_score, confidence=confidence, show_theory=show_theory, show_steps=show_steps,
            show_flow=show_flow, also=also, alternatives=alternatives, corrected=corrected,
        )

    def topic_answer(self, topic_id: str) -> Answer:
        """A full answer for a topic chosen from the browser or a link."""

        topic = TOPICS_BY_ID[topic_id]
        return Answer(topic.title, topic, score=99.0, confidence=1.0, show_theory=bool(topic.theory),
                      show_steps=bool(topic.steps), show_flow=bool(topic.flow),
                      alternatives=[TOPICS_BY_ID[r] for r in topic.related if r in TOPICS_BY_ID][:4])

    def context_for(self, question: str, n: int = 4) -> list[Topic]:
        """The ``n`` most relevant topics (for grounding an online answer)."""

        return [t for s, t in self.score(question)[:n] if s > 0]


def topic_as_text(topic: Topic) -> str:
    """Plain-text rendering of a topic (for the online model's guide and for copying)."""

    lines = [f"## {topic.title} [id: {topic.id}]", topic.summary]
    if topic.theory:
        lines.append(re.sub(r"\s+", " ", _TAG_RE.sub(" ", topic.theory.replace("<li>", "\n- "))).strip())
    if topic.steps:
        lines.append("Steps: " + " | ".join(f"{i}. {s}" for i, s in enumerate(topic.steps, 1)))
    if topic.flow:
        lines.append("Process chain: " + " -> ".join(n[1] for n in topic.flow))
    if topic.tips:
        lines.append("Tips: " + " ".join(topic.tips))
    return "\n".join(lines)


def guide_as_text(topics: tuple[Topic, ...] = TOPICS) -> str:
    return "\n\n".join(topic_as_text(t) for t in topics)


_ENGINE: HelpEngine | None = None


def engine() -> HelpEngine:
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = HelpEngine()
    return _ENGINE
