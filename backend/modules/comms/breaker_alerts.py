"""Alert the platform's incident log when the SMS provider circuit breaker opens (TC42)."""
from __future__ import annotations

from typing import Any

from foundation.texts import Provider, budget_state, circuit_state, send_due_texts
from foundation.timeutil import Clock
from modules.trust import api as trust

from .market import withdraw_unlicensed_texts

BREAKER_INCIDENT_TITLE = "Text provider circuit breaker open"
BUDGET_INCIDENT_TITLE = "Monthly text budget reached"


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
    withdraw_unlicensed_texts(clock)          # TC07: a market switched off sends nothing queued
    sent = send_due_texts(limit=limit, clock=clock, send=send)
    check_text_breaker_alert(clock=clock)
    check_text_budget_alert(clock=clock)
    return sent


def check_text_budget_alert(*, clock: Clock | None = None) -> dict[str, Any] | None:
    """H-02 (DEV-480): once the budget has held back routine texts this month, one platform
    incident says so, with counts only. It also says essential texts are still going out."""
    state = budget_state(clock=clock)
    if not state["routine_not_sent"]:
        return None
    return trust.open_platform_incident(
        title=BUDGET_INCIDENT_TITLE,
        details=(
            f"{state['customers']} customer(s) reached the monthly budget of {state['cap']} texts; "
            f"{state['routine_not_sent']} routine texts (reminders, clinic news) were not sent "
            "this month. Urgent results, sign-in codes and every other essential text are still "
            "sent over the budget. Raise ZOIKO_TEXT_MONTHLY_CAP if routine texts should go too."
        ),
        safety_impact=False,
        clock=clock,
    )
