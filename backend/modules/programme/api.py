"""Public interface of the programme module (DEV-312): employer programme links. Every function
runs with the platform tenant bound.

This is the ONLY module other domain modules may import from `modules.programme`.
"""

from .services import (
    benefits_for,
    decide_handoff,
    handoffs_for_provider,
    issue,
    leave,
    linked_by_clinic,
    list_for_employer,
    list_for_patients,
    page_for_employer,
    person_of,
    redeem,
    request_handoff,
    revoke,
    set_benefits,
    withdraw_handoff,
)

__all__ = [
    "benefits_for",
    "decide_handoff",
    "handoffs_for_provider",
    "issue",
    "leave",
    "linked_by_clinic",
    "list_for_employer",
    "list_for_patients",
    "page_for_employer",
    "person_of",
    "redeem",
    "request_handoff",
    "revoke",
    "set_benefits",
    "withdraw_handoff",
]
