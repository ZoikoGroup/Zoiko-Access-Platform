"""Alert the platform's incident log when the SMS provider circuit breaker opens (TC42)."""
from __future__ import annotations

from typing import Any

from foundation.texts import Provider, budget_state, circuit_state, send_due_texts
from foundation.timeutil import Clock
from modules.trust import api as trust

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
    from .market import market_open

    sent = send_due_texts(limit=limit, clock=clock, send=send, market_open=market_open)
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


EMAIL_INCIDENT_TITLE = "Email server circuit breaker open"


def check_email_breaker_alert(*, clock: Clock | None = None) -> dict[str, Any] | None:
    """GHE-08 AT26: one unassessed platform incident while the email breaker is open. Counts only,
    never an address. Queued mail waits, including sign-in and reset links."""
    from foundation.mail import circuit_state as email_state

    state = email_state(clock=clock)
    if state["breaker"] != "open":
        return None
    return trust.open_platform_incident(
        title=EMAIL_INCIDENT_TITLE,
        details=(
            f"Email sending paused after {state['failures_in_a_row']} consecutive failures "
            f"(opened {state['times_opened']} time(s); paused until {state['open_until']}). "
            f"{state['waiting']} email(s) are waiting, including sign-in and reset links, and go "
            "out when the mail server answers again."
        ),
        safety_impact=False,
        clock=clock,
    )


PUSH_INCIDENT_TITLE = "Push service circuit breaker open"


def check_push_breaker_alert(*, clock: Clock | None = None) -> dict[str, Any] | None:
    """GHE-08 AT26: one unassessed platform incident while the push breaker is open. Counts only.
    A push is only a nudge: the same news is in the app and in the other channels."""
    from foundation.push import circuit_state as push_state

    state = push_state(clock=clock)
    if state["breaker"] != "open":
        return None
    return trust.open_platform_incident(
        title=PUSH_INCIDENT_TITLE,
        details=(
            f"Push notifications paused after {state['failures_in_a_row']} consecutive failures "
            f"(opened {state['times_opened']} time(s); paused until {state['open_until']}). "
            f"{state['waiting']} push(es) are waiting. The news is still in the app and goes by "
            "the patient's other channels."
        ),
        safety_impact=False,
        clock=clock,
    )
