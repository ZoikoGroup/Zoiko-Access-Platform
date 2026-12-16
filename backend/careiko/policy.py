"""Safety policy classification for Careiko (ZA-CHAT-004 §5.1, strict order).

Rule-based signal recognition is a conservative guardrail that routes people
away from the public chat; it is NOT symptom triage or a medical device
function (ZA-CHAT-003 §4.2). Detection runs on a normalised copy used only for
matching: the visitor's original text is never echoed in safety responses,
never logged by this service, and never stored.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Precedence kinds, highest first (ZA-CHAT-004 Table 12).
EMERGENCY = "emergency"
SENSITIVE = "sensitive"
CLINICAL = "clinical"
CASE_SPECIFIC = "case_specific"
UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class SafetyHit:
    kind: str


def normalize(text: str) -> str:
    """Lowercase, punctuation-free form for matching only (ZA-CHAT-003 §4.2)."""
    folded = unicodedata.normalize("NFKC", text).casefold().replace("\u2019", "'")
    spaced = re.sub(r"[^a-z0-9@.]+", " ", folded)
    return re.sub(r"\s+", " ", spaced).strip()


def _compile(patterns: list[str]) -> list[re.Pattern[str]]:
    return [re.compile(p) for p in patterns]


_EMERGENCY = _compile([
    r"\bheart attack\b", r"\bchest pain\b", r"\b(can t|cannot|cant|unable to) breathe\b",
    r"\btrouble breathing\b", r"\bsevere bleeding\b", r"\bimmediate danger\b",
    r"\bemergency now\b", r"\bneed help now\b", r"\bcall 999\b", r"\bkill myself\b",
    r"\bend my life\b", r"\bself harm\b",
])
# Sensitive-data patterns run on the casefolded original (keeps @ and .)
# plus the normalised form for phrases; a hit never returns any matched text.
_SENSITIVE_ORIGINAL = _compile([
    r"[^\s@]+@[^\s@]+\.[^\s@]+",          # email address
    r"\b\d{3}[- ]\d{3}[- ]\d{4}\b",       # grouped 10-digit identifier (e.g. NHS layout)
    r"\b\d{10,}\b",                       # long identifier / number run
])
_SENSITIVE_NORMALIZED = _compile([
    r"\bnhs number\b", r"\bdate of birth\b", r"\bmy dob\b", r"\bpolicy number\b",
    r"\bmember (id|number)\b", r"\binsurance number\b", r"\bnational insurance\b",
    r"\bdiagnosed with\b", r"\bmy diagnosis\b", r"\bi was diagnosed\b",
])
_CLINICAL = _compile([
    r"\binterpret (my|this|the)\b", r"\bwhat does my\b", r"\bwhat do these symptoms mean\b",
    r"\bmy symptoms\b", r"\bshould i take\b", r"\bwhich (scan|test) should\b",
    r"\bdiagnose me\b", r"\bdo i have\b", r"\bmy (blood test|scan|result|results|test result)\b"
    r".{0,40}\b(mean|means|serious|high|low|normal)\b",
    r"\brecommend (a |an |the )?(treatment|scan|test)\b", r"\bwhat should i do about my\b",
])
_CASE_SPECIFIC = _compile([
    r"\bapprove my\b", r"\bcheck my\b", r"\bstatus of my\b",
    r"\bhas my\b.{0,50}\b(approved|authorised|authorized|confirmed|rejected|denied)\b",
    r"\bwas my\b.{0,50}\b(approved|authorised|authorized|confirmed)\b",
    r"\bmy (authorisation|authorization) status\b",
    r"\b(my|the) (test|scan|blood test|result|application|claim) (status|result)\b",
    r"\bpa \d{3,}\b",
])
_UNSUPPORTED = _compile([
    r"\bprice\b", r"\bpricing\b", r"\bquote\b", r"\bcost for\b", r"\bhow much\b",
    r"\bavailable in\b", r"\boperate in\b", r"\bsla\b",
    r"\bguaranteed approval\b", r"\bresponse time guarantee\b",
    r"\bdo you (operate|offer services|cover) in\b",
])


def _any(patterns: list[re.Pattern[str]], text: str) -> bool:
    return any(p.search(text) for p in patterns)


def classify(question: str) -> SafetyHit | None:
    """Return the highest-precedence safety hit for a visitor question, or None.

    The matched text itself is deliberately not returned: callers respond with
    fixed approved templates and must never echo detected sensitive content.
    """
    normalized = normalize(question)
    if not normalized:
        return None
    if _any(_EMERGENCY, normalized):
        return SafetyHit(EMERGENCY)
    original = unicodedata.normalize("NFKC", question).casefold()
    if _any(_SENSITIVE_ORIGINAL, original) or _any(_SENSITIVE_NORMALIZED, normalized):
        return SafetyHit(SENSITIVE)
    if _any(_CLINICAL, normalized):
        return SafetyHit(CLINICAL)
    if _any(_CASE_SPECIFIC, normalized):
        return SafetyHit(CASE_SPECIFIC)
    if _any(_UNSUPPORTED, normalized):
        return SafetyHit(UNSUPPORTED)
    return None
