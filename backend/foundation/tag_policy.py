"""Cost and resource tags never carry patient data (GHE-15 H-03, DEV-462).

Cloud tags and labels are copied into billing exports, cost reports and support tickets, outside
the cell's database and its access rules. So a tag must describe the system (app, cell, purpose),
never a person, their condition or anything that identifies them.

`problems(tags)` checks one map of tags; `scan_terraform(text)` finds every `tags`, `labels`,
`user_labels` or `default_tags` map (or list) in a Terraform file and checks it.
`scripts/check_cost_tags.py` runs the scan over `deploy/` in CI, so a commit that adds such a tag
fails before it reaches a cloud account.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

# Words that describe a person or their health. Matched as parts of a key or value, so
# "patient_id", "PatientName" and "dx-diabetes" are all caught.
WORDS = (
    "patient", "subject", "diagnos", "condition", "disease", "symptom", "medical", "clinical",
    "nhs", "dob", "birth", "mrn", "person", "caregiver", "prescription", "allergy",
)
_WORD = re.compile("|".join(WORDS), re.IGNORECASE)
_EMAIL = re.compile(r"[^\s@\"]+@[^\s@\"]+\.[A-Za-z]{2,}")
_TEN_DIGITS = re.compile(r"(?<!\d)\d{3}[\s-]?\d{3}[\s-]?\d{4}(?!\d)")      # NHS number shape
_DATE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})(?!\d)")
_ICD = re.compile(r"(?<![A-Za-z0-9])[A-TV-Z]\d{2}\.\d{1,2}(?![0-9])")          # e.g. E11.9

_BLOCK = re.compile(r"^\s*(tags|labels|user_labels|default_tags)\s*=\s*([{\[])", re.MULTILINE)
_PAIR = re.compile(r"""["']?([A-Za-z0-9_.:/-]+)["']?\s*[=:]\s*("(?:[^"\\]|\\.)*"|[^,\n}]+)""")
_ITEM = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _why(text: str) -> str | None:
    if _EMAIL.search(text):
        return "an email address"
    if _TEN_DIGITS.search(text):
        return "a ten-digit number (the shape of an NHS number)"
    if _DATE.search(text):
        return "a date"
    if _ICD.search(text):
        return "a diagnosis code"
    word = _WORD.search(text)
    if word:
        return f"the word {word.group(0)!r}"
    return None


def problems(tags: Mapping[str, object]) -> list[str]:
    """What is wrong with these tags: one line per key or value that may describe a person."""
    found: list[str] = []
    for key, value in tags.items():
        reason = _why(str(key))
        if reason:
            found.append(f"tag key {key!r} contains {reason}")
        reason = _why(str(value))
        if reason:
            found.append(f"tag {key!r} value contains {reason}")
    return found


def refuse(tags: Mapping[str, object]) -> None:
    """Raise ValueError naming every problem (for code that sets tags at run time)."""
    found = problems(tags)
    if found:
        raise ValueError("; ".join(found))


def _closing(text: str, start: int, opening: str) -> int:
    closing = "}" if opening == "{" else "]"
    depth = 0
    for at in range(start, len(text)):
        if text[at] == opening:
            depth += 1
        elif text[at] == closing:
            depth -= 1
            if depth == 0:
                return at
    return len(text)


def scan_terraform(text: str) -> list[tuple[int, str]]:
    """(line number, problem) for each tag or label in this Terraform source that may describe a
    person. A tag built from an expression (`local.tags`, `var.cell_id`) is checked as written:
    the expression's names must not suggest patient data either."""
    found: list[tuple[int, str]] = []
    for match in _BLOCK.finditer(text):
        opening = match.group(2)
        start = match.end() - 1
        body = text[start + 1:_closing(text, start, opening)]
        line = text.count("\n", 0, match.start()) + 1
        if opening == "{":
            pairs = {k: v.strip().strip('"') for k, v in _PAIR.findall(body)}
            found += [(line, problem) for problem in problems(pairs)]
        else:
            items = {f"[{n}]": item for n, item in enumerate(_ITEM.findall(body))}
            found += [(line, problem) for problem in problems(items)]
    return found
