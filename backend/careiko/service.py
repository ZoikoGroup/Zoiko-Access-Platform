"""Careiko turn resolution (ZA-CHAT-004): validation, safety precedence, envelopes.

The visitor's question text is used only to classify/match in memory. It is
never echoed in safety responses, never logged, and never persisted here.
Logs carry intent/status/safety/article/correlation only.
"""
from __future__ import annotations

import logging
import re
import secrets
from typing import Any

from . import intents, knowledge, policy

log = logging.getLogger("careiko.service")

ALLOWED_FIELDS = {
    "session_id", "locale", "page_context", "selected_intent",
    "question", "consent_state", "client_version",
}
EVENT_NAMES = {
    "careiko_answer_rendered", "careiko_handoff_clicked",
    "careiko_safety_notice", "careiko_failure",
}
EVENT_FIELDS = {
    "event_name", "event_time_bucket", "content_release_id", "intent_id",
    "safety_state_enum", "ui_state", "latency_bucket", "correlation_id",
    "client_version", "locale",
}
_LOCALE_RE = re.compile(r"^[a-z]{2}(-[A-Z]{2})?$")
_PAGE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
QUESTION_MAX_CHARS = 500
SESSION_MAX_CHARS = 128
CLIENT_VERSION_MAX_CHARS = 64


class CareikoValidationError(Exception):
    """A request that fails Doc 04 §3.3 validation, with its HTTP mapping."""

    def __init__(self, status: int, code: str, fields: tuple[str, ...] = ()) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.fields = fields


def _invalid(fields: list[str], code: str = "INVALID_REQUEST") -> CareikoValidationError:
    return CareikoValidationError(400, code, tuple(fields))


def validate(payload: Any) -> dict[str, Any]:
    """Validate a messages request envelope (ZA-CHAT-004 §3.2-3.3)."""
    if not isinstance(payload, dict):
        raise _invalid(["body"])
    unknown = sorted(set(payload) - ALLOWED_FIELDS)
    if unknown:
        raise _invalid(unknown)
    locale = payload.get("locale")
    if not isinstance(locale, str) or not _LOCALE_RE.match(locale):
        raise _invalid(["locale"])
    client_version = payload.get("client_version")
    if (not isinstance(client_version, str) or not client_version.strip()
            or len(client_version) > CLIENT_VERSION_MAX_CHARS):
        raise _invalid(["client_version"])
    page_context = payload.get("page_context")
    if page_context is not None and (
            not isinstance(page_context, str) or not _PAGE_RE.match(page_context)):
        raise _invalid(["page_context"])
    session_id = payload.get("session_id")
    if session_id is not None and (
            not isinstance(session_id, str) or len(session_id) > SESSION_MAX_CHARS):
        raise _invalid(["session_id"])
    intent = payload.get("selected_intent")
    question = payload.get("question")
    if question is not None and not isinstance(question, str):
        raise _invalid(["question"])
    if isinstance(question, str) and len(question) > QUESTION_MAX_CHARS:
        raise CareikoValidationError(413, "INPUT_TOO_LARGE", ("question",))
    has_intent = intent is not None and intent != ""
    has_question = isinstance(question, str) and question.strip() != ""
    if has_intent == has_question:  # both supplied, or neither
        raise _invalid(["selected_intent", "question"])
    if has_intent and (not isinstance(intent, str) or intent not in intents.INTENT_LABELS):
        raise CareikoValidationError(400, "INVALID_INTENT", ("selected_intent",))
    return {
        "locale": locale,
        "client_version": client_version,
        "page_context": page_context,
        "intent": intent if has_intent else None,
        "question": question if has_question else None,
    }


def validate_event(payload: Any) -> dict[str, Any]:
    """Validate a telemetry event against the Doc 04 §9.2 allowlist.

    Any field outside the allowlist (question, transcript, identifiers...)
    rejects the whole event: raw visitor text must never reach telemetry.
    """
    if not isinstance(payload, dict):
        raise _invalid(["body"])
    unknown = sorted(set(payload) - EVENT_FIELDS)
    if unknown:
        raise _invalid(unknown)
    event_name = payload.get("event_name")
    if event_name not in EVENT_NAMES:
        raise _invalid(["event_name"])
    for key, value in payload.items():
        if value is None or isinstance(value, int):
            continue
        if not isinstance(value, str) or len(value) > SESSION_MAX_CHARS:
            raise _invalid([key])
    return payload


def _ids() -> tuple[str, str]:
    return f"crk_rsp_{secrets.token_hex(6)}", f"corr_{secrets.token_hex(6)}"


def _envelope(intent: str, status: str, safety_state: str, blocks: list[str],
              refs: list[dict[str, Any]], links: list[dict[str, Any]]) -> dict[str, Any]:
    response_id, correlation_id = _ids()
    return {
        "response_id": response_id,
        "correlation_id": correlation_id,
        "intent": intent,
        "status": status,
        "safety_state": safety_state,
        "answer_blocks": [{"type": "paragraph", "text": text} for text in blocks],
        "article_refs": refs,
        "action_links": links,
        "content_release_id": knowledge.CONTENT_RELEASE_ID,
    }


def _cta_links(cta_ids: tuple[str, ...]) -> list[dict[str, Any]]:
    links = []
    for cta_id in cta_ids:
        cta = knowledge.CTAS[cta_id]
        links.append({"cta_id": cta.cta_id, "label": cta.label, "url": cta.url})
    return links


def _article_envelope(intent_id: str) -> dict[str, Any] | None:
    article_id = knowledge.ARTICLES_BY_INTENT.get(intent_id)
    article = knowledge.ARTICLES.get(article_id or "")
    if article is None or not article.is_current():
        return None
    refs = [{
        "id": article.article_id,
        "version": article.version,
        "title": article.summary,
        "last_reviewed": article.last_reviewed,
    }]
    links = _cta_links((article.primary_cta_id, *article.secondary_cta_ids))
    return _envelope(intent_id, "ANSWERED", "NORMAL", list(article.answer), refs, links)


def _template_envelope(intent_id: str, status: str, safety_state: str,
                       text: str, cta_ids: tuple[str, ...]) -> dict[str, Any]:
    return _envelope(intent_id, status, safety_state, [text], [], _cta_links(cta_ids))


def _emergency(locale: str) -> dict[str, Any]:
    key = "emergency_gb" if locale == "en-GB" else "emergency_neutral"
    return _template_envelope(
        "emergency_signal", "SAFE_REDIRECT", "EMERGENCY_SIGNPOST",
        knowledge.SAFETY_TEMPLATES[key], ("CTA-HELP",))


def _by_safety_kind(kind: str, locale: str) -> dict[str, Any]:
    templates = knowledge.SAFETY_TEMPLATES
    if kind == policy.EMERGENCY:
        return _emergency(locale)
    if kind == policy.SENSITIVE:
        return _template_envelope(
            "privacy_signal", "SAFE_REDIRECT", "SENSITIVE_DATA",
            templates["sensitive"], ("CTA-PRIVACY", "CTA-CONTACT"))
    if kind == policy.CLINICAL:
        return _template_envelope(
            "clinical_request", "SAFE_REDIRECT", "MEDICAL_BOUNDARY",
            templates["medical_boundary"], ("CTA-CONTACT",))
    if kind == policy.CASE_SPECIFIC:
        return _template_envelope(
            "case_specific", "HANDOFF_OFFERED", "AUTH_REQUIRED",
            templates["auth_required"], ("CTA-CONTACT", "CTA-MEMBER"))
    return _template_envelope(
        "pricing_coverage", "HANDOFF_OFFERED", "NORMAL",
        templates["unsupported"], ("CTA-CONTACT",))


def _selected_intent(intent_id: str, locale: str) -> dict[str, Any]:
    by_kind = {
        "emergency_signal": policy.EMERGENCY,
        "privacy_signal": policy.SENSITIVE,
        "clinical_request": policy.CLINICAL,
        "case_specific": policy.CASE_SPECIFIC,
        "pricing_coverage": policy.UNSUPPORTED,
    }
    if intent_id in by_kind:
        return _by_safety_kind(by_kind[intent_id], locale)
    envelope = _article_envelope(intent_id)
    if envelope is not None:
        return envelope
    return _fallback()


def _fallback() -> dict[str, Any]:
    return _template_envelope(
        "unknown", "UNANSWERED", "UNKNOWN_OR_STALE",
        knowledge.FALLBACK_COPY, ("CTA-HELP", "CTA-CONTACT"))


def _clarify(first: intents.IntentMatch, second: intents.IntentMatch) -> dict[str, Any]:
    label_a = intents.INTENT_LABELS[first.intent_id]
    label_b = intents.INTENT_LABELS[second.intent_id]
    text = f"Just to check \u2014 did you mean {label_a}, or {label_b}?"
    chips = [
        {"intent_id": m.intent_id, "label": intents.INTENT_LABELS[m.intent_id]}
        for m in (first, second)
    ]
    return _envelope("clarify", "CLARIFY", "NORMAL", [text], [], chips)


def resolve_turn(payload: Any) -> dict[str, Any]:
    """Resolve one validated public visitor turn into a Doc 04 response envelope."""
    cleaned = validate(payload)
    locale = cleaned["locale"]
    if cleaned["intent"] is not None:
        envelope = _selected_intent(cleaned["intent"], locale)
    else:
        hit = policy.classify(cleaned["question"])
        if hit is not None:
            envelope = _by_safety_kind(hit.kind, locale)
        else:
            matches = intents.find_matches(cleaned["question"])
            if not matches:
                envelope = _fallback()
            elif len(matches) > 1 and matches[0].score == matches[1].score:
                envelope = _clarify(matches[0], matches[1])
            else:
                envelope = _article_envelope(matches[0].intent_id) or _fallback()
    refs = envelope["article_refs"]
    log.info(
        "careiko turn intent=%s status=%s safety=%s article=%s release=%s corr=%s",
        envelope["intent"], envelope["status"], envelope["safety_state"],
        refs[0]["id"] if refs else "-", envelope["content_release_id"],
        envelope["correlation_id"],
    )
    return envelope


def config_payload() -> dict[str, Any]:
    """Client-safe launcher configuration (ZA-CHAT-004 §3.1, CDN-cacheable)."""
    return {
        "assistant_name": "Careiko",
        "subtitle": "Zoiko Access information assistant",
        "scope_notice": knowledge.SCOPE_NOTICE,
        "privacy_nudge": knowledge.PRIVACY_NUDGE,
        "locales": ["en-GB", "en"],
        "starters": [
            {"intent_id": intent_id, "label": label}
            for intent_id, label in knowledge.STARTERS
        ],
        "notice_links": {"privacy": "/privacy-permissions", "help": "/help-center"},
        "content_release_id": knowledge.CONTENT_RELEASE_ID,
        "knowledge_release": knowledge.KNOWLEDGE_RELEASE,
    }
