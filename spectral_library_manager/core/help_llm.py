"""Optional online mode of the help assistant: answers *any* question with
Claude (Anthropic), grounded in the plugin's own guide.

- The whole guide (:func:`help_engine.guide_as_text`) is the system prompt,
  marked for prompt caching: it is identical on every request, so repeated
  questions only pay for the question itself.
- The answer is constrained to a JSON schema (structured outputs): an
  explanation, numbered steps and a **flowchart of the process chain** as
  typed nodes, which the help window draws exactly like offline answers.
- ``fallbacks: "default"`` (beta ``server-side-fallback-2026-07-01``) lets
  the API re-run a request on a fallback model if the primary model's
  safety classifiers decline it; a final ``refusal`` is reported clearly.

Privacy: only the user's question, the recent conversation and the guide
text are sent. Nothing about the user's data, files or project is
included. The API key is read from the ``ANTHROPIC_API_KEY`` environment
variable or an ``ant auth login`` profile, or given explicitly by the
help window (stored in QGIS settings only if the user opts in).

Needs the optional ``anthropic`` package (Settings > Install Dependencies).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .help_engine import guide_as_text
from .help_kb import TOPICS_BY_ID

MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
FLOW_KINDS = ("start", "input", "process", "decision", "output", "ui")

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "Short title of the answer"},
        "explanation_html": {
            "type": "string",
            "description": "The answer: theory and explanation, using only <p>, <b>, <i>, <ul>, <li> tags",
        },
        "steps": {"type": "array", "items": {"type": "string"}, "description": "How to do it in the plugin, in order; empty if not applicable"},
        "flowchart": {
            "type": "array",
            "description": "Process chain as nodes in order; empty if the question is not about a process",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(FLOW_KINDS)},
                    "text": {"type": "string"},
                    "note": {"type": "string", "description": "For a decision: the side branch, e.g. 'no: open Raster settings'; else empty"},
                },
                "required": ["kind", "text", "note"],
                "additionalProperties": False,
            },
        },
        "related_topic_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "explanation_html", "steps", "flowchart", "related_topic_ids"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "You are the built-in help assistant of the QGIS plugin 'Spectral Library & Field Spectroscopy Manager'. "
    "Users are remote-sensing scientists, agronomists and soil scientists. Answer any question they ask: "
    "about using the plugin, about spectroscopy and remote-sensing theory, or general questions. Ground answers "
    "about the plugin in the guide below and never invent buttons, menus or features that the guide does not "
    "describe; if the plugin cannot do something, say so and suggest the closest workflow.\n\n"
    "Answer format:\n"
    "- explanation_html: a clear, scientifically accurate explanation (formulas in plain text, cite key "
    "references by author and year when useful). Use only <p>, <b>, <i>, <ul>, <li>.\n"
    "- steps: concrete steps in the plugin when the question is about doing something.\n"
    "- flowchart: when the question involves a process or processing chain, give 4 to 9 nodes of the chain "
    "(input, processing steps, decisions with their side branch in 'note', output). Otherwise an empty list.\n"
    "- related_topic_ids: ids of relevant guide topics (from the [id: ...] markers).\n"
    "Do not use em dashes. Be concise.\n\n"
    "<guide>\n" + guide_as_text() + "\n</guide>"
)


class HelpLLMError(RuntimeError):
    """A user-facing reason the online answer could not be produced."""


@dataclass
class OnlineAnswer:
    title: str
    explanation_html: str
    steps: list[str] = field(default_factory=list)
    flowchart: list[tuple[str, str, str]] = field(default_factory=list)
    related_topic_ids: list[str] = field(default_factory=list)
    model: str = MODEL


def sdk_available() -> bool:
    try:
        import anthropic  # noqa: F401
    except Exception:  # noqa: BLE001 - any import failure means "not available"
        return False
    return True


def parse_answer(text: str, model: str = MODEL) -> OnlineAnswer:
    """Validates the model's JSON against what the help window can draw."""

    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise HelpLLMError(f"the online answer was not valid JSON ({exc})") from exc
    flow = []
    for node in data.get("flowchart") or []:
        kind = str(node.get("kind", "process"))
        flow.append((kind if kind in FLOW_KINDS else "process", str(node.get("text", "")).strip(), str(node.get("note", "")).strip()))
    return OnlineAnswer(
        title=str(data.get("title") or "Answer").strip(),
        explanation_html=str(data.get("explanation_html") or ""),
        steps=[str(s).strip() for s in data.get("steps") or [] if str(s).strip()],
        flowchart=[n for n in flow if n[1]],
        related_topic_ids=[t for t in data.get("related_topic_ids") or [] if t in TOPICS_BY_ID],
        model=model,
    )


def build_messages(question: str, history: list[tuple[str, str]] | None = None, hint_topics: list[str] | None = None) -> list[dict]:
    """``history`` holds earlier (question, answer text) pairs, oldest first."""

    messages: list[dict] = []
    for q, a in (history or [])[-4:]:
        messages.append({"role": "user", "content": q})
        messages.append({"role": "assistant", "content": a})
    content = question
    if hint_topics:
        content += "\n\n(Guide topics that look relevant: " + ", ".join(hint_topics) + ")"
    messages.append({"role": "user", "content": content})
    return messages


def ask(
    question: str,
    *,
    history: list[tuple[str, str]] | None = None,
    hint_topics: list[str] | None = None,
    api_key: str | None = None,
    client=None,
) -> OnlineAnswer:
    """One blocking request (run it in a background task). ``client`` can be
    injected for testing; otherwise an ``anthropic.Anthropic`` client is
    created from ``api_key`` or the environment."""

    try:
        import anthropic
    except Exception as exc:  # noqa: BLE001
        raise HelpLLMError(
            "online answers need the optional 'anthropic' package: open Plugins > Spectral Manager > "
            "Spectral Manager Settings and click Install Dependencies"
        ) from exc

    if client is None:
        client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
    try:
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": ANSWER_SCHEMA}},
            messages=build_messages(question, history, hint_topics),
        )
    except anthropic.AuthenticationError as exc:
        raise HelpLLMError("the API key was rejected: check it in Online settings") from exc
    except anthropic.PermissionDeniedError as exc:
        raise HelpLLMError("this API key may not use the model") from exc
    except anthropic.RateLimitError as exc:
        raise HelpLLMError("rate limited by the API: try again in a minute") from exc
    except anthropic.BadRequestError as exc:
        raise HelpLLMError(f"the request was rejected: {exc.message}") from exc
    except anthropic.APIStatusError as exc:
        raise HelpLLMError(f"the API returned an error ({exc.status_code}): try again later") from exc
    except anthropic.APIConnectionError as exc:
        raise HelpLLMError("could not reach the Anthropic API: check the internet connection or proxy") from exc
    except TypeError as exc:  # an SDK too old to know fallbacks/output_config
        raise HelpLLMError("the installed 'anthropic' package is too old: update it via Install Dependencies") from exc

    if response.stop_reason == "refusal":
        raise HelpLLMError("the question was declined by the model's safety system: please rephrase it")
    if response.stop_reason == "max_tokens":
        raise HelpLLMError("the answer was too long and was cut off: ask a narrower question")
    text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
    return parse_answer(text, getattr(response, "model", MODEL) or MODEL)


def answer_as_text(answer: OnlineAnswer) -> str:
    """Compact text form of an answer, kept as conversation history."""

    import re

    body = re.sub(r"<[^>]+>", " ", answer.explanation_html)
    return re.sub(r"\s+", " ", f"{answer.title}. {body} Steps: {' '.join(answer.steps)}").strip()
