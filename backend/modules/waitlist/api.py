"""Public interface of the waitlist module (D04).

This is the ONLY module other domain modules may import from `modules.waitlist`.
Everything else (models, services, domain rules) is private. Enforced by import-linter.
"""
from .models import PriorityReason, WaitPriority
from .services import (
    add_for_referral,
    close_for_death,
    get_entry,
    join,
    leave,
    list_entries,
    offer_hours_for,
    report,
    service_rules,
    set_offer_hours,
    set_priority,
    waiting_counts,
    weekly_flow,
)

__all__ = [
    "PriorityReason",
    "WaitPriority",
    "offer_hours_for",
    "set_offer_hours",
    "set_priority",
    "add_for_referral",
    "close_for_death",
    "get_entry",
    "join",
    "leave",
    "list_entries",
    "report",
    "waiting_counts",
    "service_rules",
    "weekly_flow",
]
