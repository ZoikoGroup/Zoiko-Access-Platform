"""The one way telemetry leaves the cell (GHE-18 A-03, GHE-13 T-50, GHE-16 TC52; DEV-754).

Metrics, trace spans and dashboard rows that go to a place outside this cell (a global monitoring
system, a vendor's trace tool) pass through `export()`. It is a data-loss filter that refuses the
WHOLE batch, so nothing partial leaks, when any label or attribute:

* has a name that is not on the short list (`ALLOWED_LABELS`): a new label is a decision, not an
  accident, so it is added here, in review;
* holds something that is not plain operational text: a person, login or other object identifier
  (the product's own public id shape), an email address, a telephone number, an NHS number, a
  secret (the log filter's own list), or free text (more than `MAX_VALUE` characters or more than
  four words), which is where a message body or a note would show up.

A refusal is counted by KIND only (never the value, the name or where it came from) and
`report_refused()` hands the counts to a reporter trust registered, which opens one platform
privacy incident while one stands. Like the log filter it never raises into a request.
"""
from __future__ import annotations

import re
import threading
from collections import Counter
from collections.abc import Callable
from typing import Any

from foundation import log_redaction
from foundation.identifiers import contains_nhs_number

ALLOWED_LABELS = frozenset({
    "route", "class", "le", "status", "method", "region", "cell", "service", "kind", "job",
    "queue", "outcome", "version", "name", "unit",
})
MAX_VALUE = 80
MAX_WORDS = 4
_PUBLIC_ID = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{22}(?![A-Za-z0-9_-])")
_EMAIL = re.compile(r"[^\s@/]+@[^\s@/]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w.])\+?\d[\d ()-]{8,}\d(?![\w.])")
# A route pattern names a place with a placeholder, never a real id: `<id>` or `{id}`.
_ROUTE_PLACEHOLDER = re.compile(r"[<{][a-z_]+[>}]")

UNLISTED_LABEL = "label not on the list"
IDENTIFIER = "person or object identifier"
EMAIL = "email address"
PHONE = "telephone number"
NHS = "NHS number"
SECRET = "secret"  # noqa: S105 - the name of a kind, not a password
FREE_TEXT = "free text"
KINDS = (UNLISTED_LABEL, IDENTIFIER, EMAIL, PHONE, NHS, SECRET, FREE_TEXT)


class TelemetryRefused(Exception):
    """The batch held something that must not leave the cell; `kinds` says what kind, no more."""

    def __init__(self, kinds: dict[str, int]):
        super().__init__("telemetry refused: " + ", ".join(sorted(kinds)))
        self.kinds = kinds


_lock = threading.Lock()
_refused: Counter[str] = Counter()
_total: Counter[str] = Counter()          # since this process started, for the platform page
_reporter: list[Callable[[dict[str, int]], object]] = []


def inspect_value(value: Any) -> list[str]:
    """The kinds of thing a label value holds that must not be exported (empty when it is fine)."""
    text = value if isinstance(value, str) else str(value)
    kinds: list[str] = []
    bare = _ROUTE_PLACEHOLDER.sub("", text)
    if _EMAIL.search(text):
        kinds.append(EMAIL)
    redacted = log_redaction.redact_counted(text)[1]
    if contains_nhs_number(text) or log_redaction.NHS_NUMBER in redacted:
        kinds.append(NHS)
    elif _PHONE.search(bare):
        kinds.append(PHONE)
    if any(k not in log_redaction.PRIVACY_KINDS for k in redacted):
        kinds.append(SECRET)
    if _PUBLIC_ID.search(bare):
        kinds.append(IDENTIFIER)
    if len(text) > MAX_VALUE or len(text.split()) > MAX_WORDS:
        kinds.append(FREE_TEXT)
    return kinds


def check(records: list[dict[str, Any]]) -> dict[str, int]:
    """What a batch holds that must not leave, by kind and count. Each record is
    `{"name": ..., "labels": {...}, "value": ...}`; a span's attributes go in `labels`."""
    found: Counter[str] = Counter()
    for record in records:
        labels = record.get("labels", {}) if isinstance(record, dict) else None
        if not isinstance(labels, dict):
            found[UNLISTED_LABEL] += 1
            continue
        for key, value in labels.items():
            if key not in ALLOWED_LABELS:
                found[UNLISTED_LABEL] += 1
                continue
            for kind in inspect_value(value):
                found[kind] += 1
    return dict(found)


def export(destination: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give the batch back when it is clean; otherwise count it and refuse the whole batch.
    `destination` is a short word for the caller's own use (never kept)."""
    del destination
    found = check(records)
    if found:
        with _lock:
            _refused.update(found)
            _total.update(found)
        raise TelemetryRefused(found)
    return records


def set_reporter(reporter: Callable[[dict[str, int]], object]) -> None:
    _reporter[:] = [reporter]


def reset() -> None:
    """For tests only."""
    with _lock:
        _refused.clear()
        _total.clear()


def pending() -> dict[str, int]:
    with _lock:
        return dict(_refused)


def refused_since_start() -> dict[str, int]:
    with _lock:
        return dict(_total)


def report_refused() -> int:
    """Hand the refusals since the last call to the reporter. Never raises; a failed report is
    kept for the next call. Returns how many items were refused."""
    with _lock:
        counts = dict(_refused)
        _refused.clear()
    if not counts:
        return 0
    if not _reporter:
        with _lock:
            _refused.update(counts)
        return 0
    try:
        _reporter[0](counts)
    except Exception:  # noqa: BLE001 - a failed report must not fail a request
        with _lock:
            _refused.update(counts)
        return 0
    return sum(counts.values())
