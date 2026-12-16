"""Deterministic intent matching for Careiko (ZA-CHAT-003 §4).

Normalised substring/regex matching against the launch intent registry only.
No model inference: a question either matches approved patterns, asks one
clarifying question when two intents tie, or falls back safely.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .policy import normalize

# ZA-CHAT-003 §4.1 production intent registry (launch minimum).
INTENT_LABELS: dict[str, str] = {
    "platform_overview": "What Zoiko Access is",
    "prior_auth_overview": "Prior authorisation overview",
    "provider_workflow": "Provider workflow",
    "payer_workflow": "Payer workflow",
    "employer_diagnostics": "Employer-funded diagnostics",
    "lab_imaging_partner": "Laboratory / imaging partnership",
    "patient_navigation": "Patient navigation",
    "pricing_coverage": "Pricing and coverage",
    "integrations_security": "Integrations and security",
    "contact_human": "Contact a person",
    "case_specific": "My case",
    "clinical_request": "Medical advice",
    "emergency_signal": "Emergency",
    "privacy_signal": "Sharing sensitive details",
}

# Intents reachable from designed starters / ordinary matching. Safety and
# pricing intents are resolved by the policy layer before ordinary matching.
ORDINARY_INTENTS: tuple[str, ...] = (
    "platform_overview",
    "prior_auth_overview",
    "provider_workflow",
    "payer_workflow",
    "employer_diagnostics",
    "lab_imaging_partner",
    "patient_navigation",
    "integrations_security",
    "contact_human",
)


@dataclass(frozen=True)
class IntentMatch:
    intent_id: str
    score: int


_PATTERNS: dict[str, tuple[str, ...]] = {
    "platform_overview": (
        r"\bwhat is zoiko access\b", r"\bwhat does zoiko\b", r"\bwhat is careiko\b",
        r"\bwho are you\b", r"\btell me about zoiko\b", r"\bzoiko access do\b",
    ),
    "prior_auth_overview": (
        r"\bprior authori[sz]ation\b", r"\bpre authori[sz]ation\b",
        r"\bpreauthori[sz]ation\b", r"\bprior auth\b", r"\bauthori[sz]ation process\b",
    ),
    "provider_workflow": (
        r"\bprovider workflow\b", r"\bfor providers\b", r"\bhealthcare provider\b",
        r"\bclinic administrator\b", r"\bpractice administrator\b", r"\bmedical practice\b",
        r"\bwe are a (clinic|practice|provider)\b", r"\bi run a (clinic|practice)\b",
    ),
    "payer_workflow": (
        r"\bfor payers\b", r"\bhealth plan\b", r"\bpayer\b", r"\binsurer\b",
        r"\binsurance company\b",
    ),
    "employer_diagnostics": (
        r"\bemployer\b", r"\bour (company|employees|staff|organisation|organization)\b",
        r"\bstaff diagnostics\b", r"\bemployee diagnostics\b",
        r"\bfund (tests|diagnostics|scans)\b",
    ),
    "lab_imaging_partner": (
        r"\b(imaging|lab|laboratory|radiology) partner\b", r"\bbecome a partner\b",
        r"\bpartner with (you|zoiko)\b", r"\bdiagnostic partner\b",
        r"\bwe are an? (imaging|lab|laboratory|radiology)\b",
    ),
    "patient_navigation": (
        r"\bi am a patient\b", r"\bi m a patient\b", r"\bas a patient\b",
        r"\bhow do i get started\b", r"\bget started\b", r"\bi need (a |an )?(test|scan|help)\b",
    ),
    "integrations_security": (
        r"\bfhir\b", r"\bintegrat\w*\b", r"\binteroperab\w*\b", r"\bdata protection\b",
        r"\bgdpr\b", r"\bapi\b",
    ),
    "contact_human": (
        r"\bspeak (to|with)\b", r"\btalk to a\b", r"\btalk to someone\b",
        r"\bcontact (the team|you|zoiko)\b", r"\bphone number\b", r"\bhuman\b",
        r"\bsomeone real\b",
    ),
    "pricing_coverage": (
        r"\bprice\b", r"\bpricing\b", r"\bcost\b", r"\bhow much\b", r"\bavailable in\b",
    ),
}

_COMPILED: dict[str, tuple[re.Pattern[str], ...]] = {
    intent_id: tuple(re.compile(p) for p in patterns)
    for intent_id, patterns in _PATTERNS.items()
}


def find_matches(question: str) -> list[IntentMatch]:
    """All ordinary intents scoring > 0 for a question, best first."""
    normalized = normalize(question)
    if not normalized:
        return []
    matches: list[IntentMatch] = []
    for intent_id in ORDINARY_INTENTS:
        score = sum(1 for p in _COMPILED[intent_id] if p.search(normalized))
        if score > 0:
            matches.append(IntentMatch(intent_id=intent_id, score=score))
    order = {intent_id: i for i, intent_id in enumerate(ORDINARY_INTENTS)}
    matches.sort(key=lambda m: (-m.score, order[m.intent_id]))
    return matches
