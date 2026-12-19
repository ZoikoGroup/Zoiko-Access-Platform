"""Keep secrets out of the logs (GHE-20 B-05, DEV-186).

A log line is read by many people and kept for a long time, so a secret that reaches one is a leak.
Nobody should log one on purpose; this filter is the safety net for the accident. It rewrites the
message and any exception text before any handler sees it, replacing what looks like a secret with
`[redacted]`. It knows the secret shapes this product issues (partner and webhook secrets, bearer
tokens, signatures, sealed field values) and the common `password=...` pattern. It cannot recognise
a secret of a shape it has never seen, so it is a net and not a licence to log them.

A catch is also a leak to look into (B-05, DEV-625): the filter counts what it replaced, by KIND
only (never the secret, the line or where it came from). `report_caught()` hands the counts to the
reporter a module registered (trust opens one security incident) and is called after every web
request and by a worker job each minute. A reporter that fails gets the counts back next time.
"""
from __future__ import annotations

import logging
import re
import threading
from collections import Counter
from collections.abc import Callable

REDACTED = "[redacted]"

# Whole tokens that are secret by their shape.
_TOKENS = re.compile(
    r"(?:pcsec_|whsec_)[A-Za-z0-9_\-]{8,}"           # partner and webhook signing secrets
    r"|zf\d+:[A-Za-z0-9_\-+/=:.]{10,}"                # a sealed field value (ciphertext)
    r"|v1=[0-9a-fA-F]{32,}"                           # the signature inside Zoiko-Signature
    r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"   # a signed web token (JWT)
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"                 # an AWS access key id
)
# A private key pasted whole (to the end of the line if the end marker was cut off).
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----(?:.*?-----END [A-Z ]*PRIVATE KEY-----|[^\n]*)", re.S)
# A patient's NHS number: ten digits that pass the NHS check digit (GHE-20 E-05, DEV-636). A full
# stop around it is punctuation ("... number 943 476 5919."), not part of a longer number: only a
# dot with a digit on its far side, as in a version or a price, keeps it from counting.
_NHS = re.compile(r"(?<!\d)(?<!\d\.)(\d{3})[ -]?(\d{3})[ -]?(\d{4})(?!\d|\.\d)")
# A bearer credential in a header: "Authorization: Bearer <token>" (dev tokens contain colons).
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=:\-]{6,}")
# key=value, key: value and "key": "value" for words that name a secret.
_PAIR = re.compile(
    r"(?i)(\b[\w-]*(?:password|passwd|pwd|secret|token|api[_-]?key|authorization)[\w-]*"
    r"[\"']?\s*[:=]\s*[\"']?)"
    r"(?!\[redacted\])[^\s\"',;&})]{3,}"
)


_lock = threading.Lock()
_caught: Counter[str] = Counter()
_reporter: list[Callable[[dict[str, int]], object]] = []


def _nhs(match: re.Match[str]) -> str:
    from foundation.synthetic_data import nhs_check_digit_ok

    return REDACTED if nhs_check_digit_ok("".join(match.groups())) else match.group(0)


def redact_counted(text: str) -> tuple[str, Counter[str]]:
    """The redacted text, and how many secrets of each kind were replaced. A patient's NHS number
    counts as one (GHE-20 E-05, DEV-636)."""
    kinds: Counter[str] = Counter()
    text, n = _PRIVATE_KEY.subn(REDACTED, text)
    kinds["private key"] += n
    found = 0

    def nhs(match: re.Match[str]) -> str:
        nonlocal found
        out = _nhs(match)
        found += out == REDACTED
        return out

    text = _NHS.sub(nhs, text)
    kinds["NHS number"] += found
    text, n = _BEARER.subn(lambda m: f"{m.group(1)} {REDACTED}", text)
    kinds["bearer token"] += n
    text, n = _PAIR.subn(lambda m: f"{m.group(1)}{REDACTED}", text)
    kinds["named secret"] += n
    text, n = _TOKENS.subn(REDACTED, text)
    kinds["issued secret or sealed value"] += n
    return text, +kinds


def redact(text: str) -> str:
    """The text with every recognised secret, and any patient NHS number, made `[redacted]`."""
    return redact_counted(text)[0]


def _note(kinds: Counter[str]) -> None:
    if kinds:
        with _lock:
            _caught.update(kinds)


def set_reporter(reporter: Callable[[dict[str, int]], object]) -> None:
    """The one function that turns catches into a security incident (registered by trust)."""
    _reporter[:] = [reporter]


def reset() -> None:
    """For tests only: forget what was caught (one test's catches must not reach another)."""
    with _lock:
        _caught.clear()


def pending() -> dict[str, int]:
    with _lock:
        return dict(_caught)


def report_caught() -> int:
    """Hand what was caught since the last call to the reporter. Returns how many secrets. Never
    raises: when the reporter fails, the counts are kept for the next call."""
    with _lock:
        counts = dict(_caught)
        _caught.clear()
    if not counts:
        return 0
    if not _reporter:
        _note(Counter(counts))
        return 0
    try:
        _reporter[0](counts)
    except Exception:  # noqa: BLE001 - a failed report must not fail a request; try again later
        _note(Counter(counts))
        return 0
    return sum(counts.values())


class SecretRedactionFilter(logging.Filter):
    """Rewrites the message and any exception text on every record. It never drops a record and
    never raises: a logging failure must not become an application failure."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            cleaned, kinds = redact_counted(message)
            if cleaned != message or record.args:
                record.msg, record.args = cleaned, ()
            if record.exc_info and not record.exc_text:
                record.exc_text = logging.Formatter().formatException(record.exc_info)
            if record.exc_text:
                record.exc_text, more = redact_counted(record.exc_text)
                kinds += more
            if record.stack_info:
                record.stack_info, more = redact_counted(record.stack_info)
                kinds += more
            _note(kinds)
        except Exception:  # noqa: BLE001 - see the docstring
            record.msg, record.args = "[a log line could not be checked and was withheld]", ()
            record.exc_info = record.exc_text = None
        return True
