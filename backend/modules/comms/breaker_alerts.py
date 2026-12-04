"""Alert the platform's incident log when the SMS provider circuit breaker opens (TC42)."""
from __future__ import annotations

from typing import Any

from foundation.texts import Provider, circuit_state, send_due_texts
from foundation.timeutil import Clock
from modules.trust import api as trust

BREAKER_INCIDENT_TITLE = "Text provider circuit breaker open"


def check_text_breaker_alert(*, clock: Clock | None = None) -> dict[str, Any] | None:
    """Open one unassessed platform incident while the SMS circuit breaker is open, with zero PII
    or phone numbers (counts only)."""
    state = circuit_state(clock=clock)
    if state["breaker"] != "open":
        return None
    return trust.open_platform_incident(
        title=BREAKER_INCIDENT_TITLE,
        details=(
            f"Text delivery paused after {state['failures_in_a_row']} consecutive failures "
            f"(opened {state['times_opened']} time(s); paused until {state['open_until']}). "
            "Queued and urgent texts wait until the provider answers again."
        ),
        safety_impact=False,
        clock=clock,
    )


def send_texts_and_alert(
    *, limit: int = 20, clock: Clock | None = None, send: Provider | None = None
) -> int:
    """Worker entrypoint: deliver due texts and raise a platform incident if the breaker is open."""
    sent = send_due_texts(limit=limit, clock=clock, send=send)
    check_text_breaker_alert(clock=clock)
    return sent
