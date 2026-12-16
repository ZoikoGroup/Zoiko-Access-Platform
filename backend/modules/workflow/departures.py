"""Work waiting on somebody who can no longer do it (GHE-16 TC11, DEV-588; GHE-08 AT27, DEV-605).

A suspended login, or one with no role left at the clinic, must not keep anything quietly in its
name. `release` runs as soon as somebody is switched off and again from the worker, so a role
removed any other way is caught too. What a rule can move, it moves; the rest is listed by
`waiting` for a
person to deal with. Bringing somebody back does not take anything back.

The same goes for a doctor whose registration has run out or been withdrawn, where the clinic
enforces credentials: they keep their login, not the clinical work waiting on them.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.careplan import api as careplan
from modules.evidence.api import AuditOutcome, record
from modules.referral import api as referral
from modules.scheduling import api as scheduling
from modules.trust import api as trust

from . import handoffs
from .history import log_event
from .models import Handoff, HandoffState, ItemEventType, Status, WorkItem

EVERY_SECONDS = 300.0
RECIPIENT_LEFT = handoffs.RECIPIENT_LEFT      # a code, put into words by the screen
RECIPIENT_LAPSED = "recipient_lapsed"        # likewise (DEV-605)


def works_at(actor_ref: str, organization_ref: str) -> bool:
    """Does this login still hold any role at this clinic? (A suspended login holds none.)"""
    try:
        return any(org == organization_ref for _, org in trust.active_roles(actor_ref))
    except ZoikoError:
        return False


def can_act(actor_ref: str, organization_ref: str) -> bool:
    """Works here and, for a doctor where credentials are enforced, is still registered."""
    return works_at(actor_ref, organization_ref) and not trust.registration_lapsed(
        actor_ref, organization_ref)


def _only_a_doctor(actor_ref: str, organization_ref: str) -> bool:
    return {r for r, o in trust.active_roles(actor_ref) if o == organization_ref} == {"R03"}


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _work_items() -> int:
    moved = 0
    for item in WorkItem.objects.select_for_update().filter(
            status=Status.OPEN, **_scope()).exclude(assigned_to_ref=""):
        # A lapsed doctor who is also an administrator keeps the administrative work.
        gone = not works_at(item.assigned_to_ref, item.organization_ref)
        if not gone and not (
                trust.registration_lapsed(item.assigned_to_ref, item.organization_ref)
                and _only_a_doctor(item.assigned_to_ref, item.organization_ref)):
            continue
        item.assigned_to_ref = ""
        item.entity_version += 1
        item.save(update_fields=["assigned_to_ref", "entity_version", "updated_at"])
        record(actor_ref="system", action="workitem.release", object_type="workitem",
               object_ref=item.public_id, outcome=AuditOutcome.ALLOWED,
               reason_code="departed" if gone else "registration_lapsed")
        log_event(item, ItemEventType.RELEASED, actor_ref="system")
        moved += 1
    return moved


def _handoffs(now: dt.datetime) -> int:
    moved = 0
    for h in Handoff.objects.select_for_update().filter(state=HandoffState.OFFERED, **_scope()):
        allowed = handoffs.recipients(h.organization_ref)
        changed = False
        if h.fallback_ref and h.fallback_ref not in allowed and h.holder_ref != h.fallback_ref:
            h.fallback_ref, changed = "", True        # never offer it on to somebody who left
        if h.holder_ref not in allowed:
            h.decline_reason, changed = (
                RECIPIENT_LAPSED if works_at(h.holder_ref, h.organization_ref)
                else RECIPIENT_LEFT), True
            if h.fallback_ref and h.fallback_ref in allowed and not h.tried_fallback:
                h.holder_ref, h.tried_fallback = h.fallback_ref, True
                h.due_at = now + dt.timedelta(hours=handoffs.ANSWER_HOURS)
            else:
                h.holder_ref = h.from_ref
                h.state, h.decided_at = HandoffState.DECLINED, now    # as if declined (TC11)
            moved += 1
        if changed:
            h.entity_version += 1
            h.save()
            record(actor_ref="system", action="handoff.departed", object_type="handoff",
                   object_ref=h.public_id, outcome=AuditOutcome.ALLOWED, reason_code=h.state)
    return moved


def _referral_inboxes() -> int:
    moved = 0
    for org in trust.organization_names():
        box = referral.inbox_dict(org)
        if box is None:
            continue
        changed = [referral.inbox_member_left(org, ref)
                   for ref in (box["owner_ref"], box["fallback_ref"]) if ref]
        moved += any(changed)
    return moved


def release(clock: Clock | None = None) -> dict[str, int]:
    """Move what can be moved, for the bound customer. Safe to run again and again."""
    with transaction.atomic():
        return {"work_items": _work_items(), "handoffs": _handoffs(utc_now(clock)),
                "referral_inboxes": _referral_inboxes(),
                "care_tasks": careplan.release_tasks(works_at)}


def release_all_tenants() -> int:
    total = 0
    for t in trust.list_tenants():
        if t["status"] == "active" and t["type"] == "provider_org":
            with tenant_transaction(trust.context_for(t["public_id"])):
                total += sum(release().values())
    return total


def _lapsed_answerers(organization_ref: str) -> list[dict[str, str]]:
    """A referral owner or fallback whose registration has lapsed: they cannot decide, and only the
    clinic can name somebody else. (One who left is already moved by `release`.)"""
    box = referral.inbox_dict(organization_ref) or {}
    named = [box.get("owner_ref", ""), box.get("fallback_ref", "")]
    return [{"who": ref} for ref in named
            if ref and trust.registration_lapsed(ref, organization_ref)]


def waiting(organization_ref: str, results: list[tuple[str, str]],
            clock: Clock | None = None) -> dict[str, list[dict[str, str]]]:
    """What still needs a person at this clinic. `results` are (request, who ordered it) for results
    nobody has reviewed. No patient is named: only who left, what and when."""
    appointments = [
        {"who": b["provider_ref"], "when": b["local_start"], "zone": b["local_zone"]}
        for b in scheduling.upcoming_with_doctor(organization_ref, clock=clock)
        if not can_act(b["provider_ref"], organization_ref)]
    handbacks = [
        {"who": h.holder_ref, "when": h.offered_at.isoformat()}
        for h in Handoff.objects.filter(
            organization_ref=organization_ref, **_scope(),
            state__in=(HandoffState.TIMED_OUT, HandoffState.DECLINED)).order_by("offered_at")
        if not can_act(h.holder_ref, organization_ref)]
    return {
        "appointments": appointments,
        "results": [{"who": who, "request": ref} for ref, who in results
                    if not can_act(who, organization_ref)],
        "referrals": _lapsed_answerers(organization_ref),
        "care_tasks": careplan.unowned_tasks(organization_ref),
        "handoffs": handbacks,
    }
