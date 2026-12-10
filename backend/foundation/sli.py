"""A 200 that carries a wrong answer is a failed request (GHE-20 E-02, DEV-464).

GHE-18 counts "controlled 5xx, timeouts and bad degraded responses as failures", and GHE-20 E-02:
"HTTP 200 with invalid patient-scoped result -> SLI counts failed correctness/safety transaction".
A view that finds its own answer is not valid (for example a patient's result whose parts do not
agree) calls `mark_invalid(reason)`. MetricsMiddleware then counts the request as failed in the
30-day budget (`SloMinute.invalid_results`, added to the failures), whatever the status code, and
logs one line with the route and the reason. Never the person, the record or the values.
"""
from __future__ import annotations

import contextvars
import re

_invalid: contextvars.ContextVar[str | None] = contextvars.ContextVar("zoiko_sli_invalid",
                                                                    default=None)
_REASON = re.compile(r"^[a-z0-9_]{1,40}$")


def mark_invalid(reason: str) -> None:
    """Count this request as a failed transaction. `reason` is a short code such as
    `version_mismatch`, never free text."""
    if not _REASON.match(reason):
        raise ValueError("an SLI reason is a short lower-case code")
    _invalid.set(reason)


def begin() -> contextvars.Token[str | None]:
    return _invalid.set(None)


def end(token: contextvars.Token[str | None]) -> str | None:
    """The reason marked during this request (or None), and forget it."""
    reason = _invalid.get()
    _invalid.reset(token)
    return reason
