"""Asking an insurer whether a policy covers something (GHE-17), through a plug-in point.

An insurer is reached through an adapter that knows how to ask THAT insurer. None is built into the
product for a real insurer: a clinic's insurer with no adapter gets the honest answer "unknown: we
cannot check with this insurer, ask them", never a guess. A real adapter registers itself under the
insurer's name with `register_adapter`.

A pretend insurer is included for development and for the tests, switched on only by the
COVER_SIMULATOR setting (the release check refuses it on a real server). It answers from the LAST
LETTERS of the member number so every outcome can be tried:

    ...OK  eligible        ...EX  expired       ...NC  not covered for this category
    ...NF  member unknown  ...DOWN  unavailable  anything else: unclear, so "unknown"

The answer is indicative: it says what the insurer said at that moment, never that a claim will be
paid. The member number goes to the adapter only for the call; it is never stored with the answer.
"""
from __future__ import annotations

import datetime as dt
import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from django.conf import settings

ELIGIBLE, NOT_ELIGIBLE, UNKNOWN = "eligible", "not_eligible", "unknown"
RESULTS = (ELIGIBLE, NOT_ELIGIBLE, UNKNOWN)

# Why, in words a patient can read. A fixed list, so no insurer text (and no clinical detail) is
# ever shown or stored.
REASONS: dict[str, str] = {
    "in_force": "The insurer says the policy is in force.",
    "not_covered": "The insurer says this is not covered by the policy.",
    "expired": "The policy has run out.",
    "member_not_found": "The insurer does not know this member number.",
    "no_connection": "We cannot check with this insurer automatically. Please ask them.",
    "unavailable": "The insurer could not be reached. Please try again later.",
    "unclear": "The insurer's answer was not clear. Please ask them.",
}


class InsurerUnavailable(RuntimeError):
    """The insurer could not be reached or did not answer in time."""


@dataclass(frozen=True)
class Answer:
    result: str
    reason: str
    source_ref: str = ""             # the insurer's own reference for this answer, if it gave one


class InsurerAdapter:
    name = ""

    def check(self, *, member_id: str, category: str, on: dt.date) -> Answer:  # pragma: no cover
        raise NotImplementedError


class SimulatedInsurer(InsurerAdapter):
    """Development only. See the module note for how it answers."""

    name = "simulator"

    def check(self, *, member_id: str, category: str, on: dt.date) -> Answer:
        ref = "SIM-" + hashlib.sha256(f"{member_id}|{category}|{on}".encode()).hexdigest()[:8]
        end = member_id.upper()
        if end.endswith("DOWN"):
            raise InsurerUnavailable
        if end.endswith("OK"):
            return Answer(ELIGIBLE, "in_force", ref)
        if end.endswith("EX"):
            return Answer(NOT_ELIGIBLE, "expired", ref)
        if end.endswith("NC"):
            return Answer(NOT_ELIGIBLE, "not_covered", ref)
        if end.endswith("NF"):
            return Answer(NOT_ELIGIBLE, "member_not_found", ref)
        return Answer(UNKNOWN, "unclear", ref)


_ADAPTERS: dict[str, Callable[[], InsurerAdapter]] = {}


def _key(insurer_name: str) -> str:
    return " ".join((insurer_name or "").lower().split())


def register_adapter(insurer_name: str, factory: Callable[[], InsurerAdapter]) -> None:
    """Use this adapter whenever a policy's insurer has this name (case and spacing ignored)."""
    _ADAPTERS[_key(insurer_name)] = factory


def reset_adapters() -> None:
    _ADAPTERS.clear()


# A payer on Zoiko Access keeps its plans and members here (modules/sponsor). Its answer, in the
# reasons a patient can read (DEV-371).
_PLAN_REASONS = {
    "covered": (ELIGIBLE, "in_force"), "no_member": (NOT_ELIGIBLE, "member_not_found"),
    "member_ended": (NOT_ELIGIBLE, "expired"), "outside_dates": (NOT_ELIGIBLE, "expired"),
    "plan_inactive": (NOT_ELIGIBLE, "expired"), "not_covered": (NOT_ELIGIBLE, "not_covered"),
}
ZOIKO_PAYER = "zoiko_payer"


class PayerOnZoiko(InsurerAdapter):
    """The insurer is a payer that uses Zoiko Access: ask its own plans, in its own space."""

    name = ZOIKO_PAYER

    def __init__(self, tenant_public_id: str) -> None:
        self.tenant_public_id = tenant_public_id

    def check(self, *, member_id: str, category: str, on: dt.date) -> Answer:
        from foundation.cell_context import tenant_transaction
        from modules.sponsor import api as sponsor
        from modules.trust import api as trust

        # The clinic's binding is put back when this block ends (or rolled back with it).
        with tenant_transaction(trust.context_for(self.tenant_public_id)):
            found = sponsor.answer_for_clinic(member_id=member_id, category=category, on=on)
        result, reason = _PLAN_REASONS.get(found["reason"], (UNKNOWN, "unclear"))
        return Answer(result, reason, f"plan:{found['plan']}" if found["plan"] else "")


def _payer_named(key: str) -> InsurerAdapter | None:
    from modules.trust import api as trust

    found = [t for t in trust.list_tenants()
             if t["type"] == "payer" and t["status"] == "active" and _key(t["name"]) == key]
    return PayerOnZoiko(found[0]["public_id"]) if len(found) == 1 else None   # never a guess


def adapter_for(insurer_name: str) -> InsurerAdapter | None:
    """The adapter that can ask this insurer, or None (then the answer is "unknown"). A registered
    adapter wins; then, in development, the simulator; then a payer on Zoiko with exactly this
    name (DEV-371)."""
    key = _key(insurer_name)
    if key in _ADAPTERS:
        return _ADAPTERS[key]()
    if getattr(settings, "COVER_SIMULATOR", False) and key.startswith("pretend insurer"):
        return SimulatedInsurer()
    return _payer_named(key) if key else None
