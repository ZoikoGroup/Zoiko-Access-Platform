"""Handing a patient's care to a named person, who accepts or declines (DEV-380).

A doctor (or clinic staff) offers a patient to a named colleague, optionally with a fallback. The
recipient accepts, which gives them a care link for the patient, or declines with a reason; a
decline, or no answer by the deadline, offers it to the fallback once, and after that it goes back
to the sender. The sender always sees who holds it now. A discharge handoff (DEV-383) also needs
the day care starts and a named safeguarding contact. The patient sees who is looking after them.

A "result" handoff (GHE-13 T-57, DEV-615) hands on the follow-up of a partner result a doctor has
reviewed. It names the request (`result_ref`); only one may be offered or accepted per result. It
has ANSWER_HOURS in all to be accepted, the fallback included: a decline still passes it to the
fallback, but the deadline does not restart. Unaccepted by then, it times out back to its sender
AND goes to the clinic administrator as a work item, which closes when a handoff for that result
is accepted. The patient sees "handoff accepted" only once someone has accepted it.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.safety import api as safety
from modules.trust import api as trust

from .models import Handoff, HandoffState, Kind
from .services import assign_open_item, close_item, open_item

RESULT = "result"
KINDS = ("care", "discharge", RESULT)
ADMIN_ROLE = "R13"
ANSWER_HOURS = 24
RECEIVING_ROLES = ("R03", "R09")          # a doctor, or a community or home-care coordinator


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _words(value: Any, field: str, low: int, high: int) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not low <= len(text) <= high:
        raise _bad(field)
    return text


def _audit(actor: str, action: str, h: Handoff) -> None:
    record(actor_ref=actor, action=f"handoff.{action}", object_type="handoff",
           object_ref=h.public_id, outcome=AuditOutcome.ALLOWED, reason_code=h.state)


def recipients(organization_ref: str) -> list[str]:
    """Who may receive a handoff at this clinic: not a doctor whose registration has lapsed where
    the clinic enforces credentials (DEV-605)."""
    return sorted({ref for role in RECEIVING_ROLES
                   for ref in trust.actors_with_role(organization_ref, role)
                   if not trust.registration_lapsed(ref, organization_ref)})


def handoff_dict(h: Handoff) -> dict[str, Any]:
    return {"id": h.public_id, "person": h.person_ref, "kind": h.kind, "from": h.from_ref,
            "to": h.to_ref, "fallback": h.fallback_ref, "holder": h.holder_ref,
            "state": h.state, "note": h.note, "decline_reason": h.decline_reason,
            "offered_at": h.offered_at.isoformat(), "due_at": h.due_at.isoformat(),
            "decided_at": h.decided_at.isoformat() if h.decided_at else None,
            "start_date": h.start_date.isoformat() if h.start_date else None,
            "safeguarding_contact": h.safeguarding_contact, "tried_fallback": h.tried_fallback,
            "result": h.result_ref,
            "escalated_at": h.escalated_at.isoformat() if h.escalated_at else None}


def offer(*, person_ref: str, organization_ref: str, kind: Any, to_ref: Any, fallback_ref: Any,
          note: Any, by: str, start_date: Any = None, safeguarding_contact: Any = "",
          result_ref: str = "", clock: Clock | None = None) -> dict[str, Any]:
    """Offer this patient to a named colleague. The caller has checked `by` may act for the
    patient at this clinic, and for a "result" handoff that `result_ref` is a reviewed result."""
    if kind not in KINDS:
        raise _bad("kind")
    if (kind == RESULT) != bool(result_ref):     # a result handoff, and only one, names its result
        raise _bad("kind")
    allowed = recipients(organization_ref)
    if to_ref not in allowed or to_ref == by:
        raise _bad("to")
    if fallback_ref and (fallback_ref not in allowed or fallback_ref in (to_ref, by)):
        raise _bad("fallback")
    words = _words(note, "note", 3, 300)
    start = None
    contact = ""
    if kind == "discharge":                 # DEV-383: when care starts and who to call
        try:
            start = dt.date.fromisoformat(str(start_date))
        except ValueError:
            raise _bad("start_date") from None
        contact = _words(safeguarding_contact, "safeguarding_contact", 3, 120)
    now = utc_now(clock)
    with transaction.atomic():
        if result_ref and Handoff.objects.select_for_update().filter(
                result_ref=result_ref, state__in=(HandoffState.OFFERED, HandoffState.ACCEPTED),
                **_scope()).exists():
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["handoff"])
        h = Handoff.objects.create(
            person_ref=person_ref, organization_ref=organization_ref, kind=kind, from_ref=by,
            to_ref=to_ref, fallback_ref=fallback_ref or "", holder_ref=to_ref, note=words,
            offered_at=now, due_at=now + dt.timedelta(hours=ANSWER_HOURS), start_date=start,
            safeguarding_contact=contact, result_ref=result_ref, **_scope())
        _audit(by, "offered", h)
        return handoff_dict(h)


def _own(handoff_ref: str) -> Handoff:
    h = Handoff.objects.select_for_update().filter(public_id=handoff_ref, **_scope()).first()
    if h is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return h


def _to_fallback_or_back(h: Handoff, now: dt.datetime) -> None:
    # A fallback who has since left the team (suspended, TC11) is skipped: it goes back instead.
    if (h.fallback_ref and not h.tried_fallback
            and h.fallback_ref not in trust.inactive_actors()):
        h.holder_ref, h.tried_fallback = h.fallback_ref, True
        h.state = HandoffState.OFFERED
        if h.kind != RESULT:          # a result's follow-up keeps its first deadline (DEV-615)
            h.due_at = now + dt.timedelta(hours=ANSWER_HOURS)
    else:
        h.holder_ref = h.from_ref                    # nobody took it: back with the sender


def accept(*, handoff_ref: str, by: str, clock: Clock | None = None) -> dict[str, Any]:
    """The person it is offered to takes it on: they get a care link for the patient. Where the
    clinic enforces credentials, a doctor needs a registration in force (DEV-378)."""
    now = utc_now(clock)
    with transaction.atomic():
        h = _own(handoff_ref)
        if h.state != HandoffState.OFFERED or h.holder_ref != by:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if not trust.credentials_allow(by, h.organization_ref, clock):
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["credentials"])
        trust.ensure_care_relationship(actor_public_id=by, person_public_id=h.person_ref,
                                       basis=trust.CareBasis.CARE_TEAM,
                                       organization_ref=h.organization_ref, by=by, clock=clock)
        h.state, h.decided_at = HandoffState.ACCEPTED, now
        h.entity_version += 1
        h.save()
        _audit(by, "accepted", h)
        close_item(kind=Kind.ESCALATED_HANDOFF, subject_ref=h.public_id, actor_ref=by,
                   clock=clock)
        if h.kind == RESULT:            # the administrator's search for someone is over
            close_item(kind=Kind.FOLLOW_UP_RESULT, subject_ref=h.result_ref, actor_ref=by,
                       clock=clock)
        return handoff_dict(h)


def decline(*, handoff_ref: str, by: str, reason: Any, clock: Clock | None = None
            ) -> dict[str, Any]:
    """The person it is offered to says no, with a reason. It goes to the fallback once, then
    back to the sender."""
    words = _words(reason, "reason", 3, 200)
    now = utc_now(clock)
    with transaction.atomic():
        h = _own(handoff_ref)
        if h.state != HandoffState.OFFERED or h.holder_ref != by:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        h.decline_reason = words
        h.state = HandoffState.DECLINED
        _to_fallback_or_back(h, now)
        if h.state == HandoffState.DECLINED:
            h.decided_at = now
        h.entity_version += 1
        h.save()
        _audit(by, "declined", h)
        return handoff_dict(h)


def cancel(*, handoff_ref: str, by: str) -> dict[str, Any]:
    with transaction.atomic():
        h = _own(handoff_ref)
        if h.from_ref != by or h.state != HandoffState.OFFERED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        h.state, h.holder_ref = HandoffState.CANCELLED, by
        h.entity_version += 1
        h.save()
        _audit(by, "cancelled", h)
        close_item(kind=Kind.ESCALATED_HANDOFF, subject_ref=h.public_id, actor_ref=by)
        return handoff_dict(h)


def sweep(clock: Clock | None = None, protocol: tuple[int, int] | None = None) -> int:
    """Offers nobody answered in time: to the fallback once, then back to the sender as timed
    out. Run by the worker for each customer. Returns how many moved.

    `protocol` is (hours, revision) of the approved escalation protocol, when there is one
    (GHE-18 E-10, DEV-741): an offer still unaccepted after that long is escalated, once, to the
    clinic administrator."""
    now = utc_now(clock)
    moved = 0
    if protocol:
        moved += _escalate(now, *protocol)
    with transaction.atomic():
        for h in Handoff.objects.select_for_update(skip_locked=True).filter(
                state=HandoffState.OFFERED, due_at__lte=now, **_scope())[:200]:
            if h.kind == RESULT:
                h.holder_ref = h.from_ref           # its time is up, fallback or not (DEV-615)
            else:
                _to_fallback_or_back(h, now)
            if h.holder_ref == h.from_ref:
                h.state, h.decided_at = HandoffState.TIMED_OUT, now
            if h.kind == RESULT:
                _to_administrator(h, now)
            h.entity_version += 1
            h.save()
            _audit("system", "timed_out", h)
            moved += 1
    return moved


def _escalate(now: dt.datetime, hours: int, revision: int) -> int:
    """Hand-offs that have waited as long as the approved protocol allows go to the clinic
    administrator as work, once each. It runs from the worker, so it does not depend on the API
    being up. The work closes when the handoff is accepted or withdrawn."""
    count = 0
    with transaction.atomic():
        for h in Handoff.objects.select_for_update(skip_locked=True).filter(
                state=HandoffState.OFFERED, escalated_at__isnull=True,
                offered_at__lte=now - dt.timedelta(hours=hours), **_scope())[:200]:
            h.escalated_at = now
            h.entity_version += 1
            h.save(update_fields=["escalated_at", "entity_version", "updated_at"])
            open_item(organization_ref=h.organization_ref, kind=Kind.ESCALATED_HANDOFF,
                      subject_ref=h.public_id, due_at=now)
            admins = trust.actors_with_role(h.organization_ref, ADMIN_ROLE)
            if admins:
                assign_open_item(kind=Kind.ESCALATED_HANDOFF, subject_ref=h.public_id,
                                 to_ref=admins[0])
            record(actor_ref="system", action="handoff.escalated", object_type="handoff",
                   object_ref=h.public_id, outcome=AuditOutcome.ALLOWED,
                   reason_code=f"protocol_{revision}")
            count += 1
    return count


def _to_administrator(h: Handoff, now: dt.datetime) -> None:
    """Nobody accepted a result's follow-up in time: the clinic administrator finds someone
    (DEV-615). A work item in the clinic's queue, given to its first administrator if it has one
    (otherwise any staff member can take it). Opened once per result."""
    h.escalated_at = now
    open_item(organization_ref=h.organization_ref, kind=Kind.FOLLOW_UP_RESULT,
              subject_ref=h.result_ref, due_at=now)
    admins = trust.actors_with_role(h.organization_ref, ADMIN_ROLE)
    if admins:
        assign_open_item(kind=Kind.FOLLOW_UP_RESULT, subject_ref=h.result_ref, to_ref=admins[0])


def sweep_all_tenants(clock: Clock | None = None) -> int:
    from foundation.cell_context import tenant_transaction

    total = 0
    tenants = trust.list_tenants()
    protocol = None
    platform = next((t for t in tenants if t["type"] == "platform" and t["status"] == "active"),
                    None)
    if platform is not None:        # the approved protocol lives in the platform's own space
        with tenant_transaction(trust.context_for(platform["public_id"])):
            protocol = safety.escalation_wait_hours()
    for t in tenants:
        if t["status"] == "active" and t["type"] == "provider_org":
            with tenant_transaction(trust.context_for(t["public_id"])):
                total += sweep(clock, protocol=protocol)
    return total


def mine(actor_ref: str) -> dict[str, list[dict[str, Any]]]:
    rows = Handoff.objects.filter(**_scope())
    return {
        "incoming": [handoff_dict(h) for h in rows.filter(
            holder_ref=actor_ref, state=HandoffState.OFFERED).order_by("due_at")[:100]],
        "sent": [handoff_dict(h) for h in rows.filter(from_ref=actor_ref).order_by(
            "-offered_at")[:100]],
    }


def for_results(result_refs: list[str]) -> dict[str, dict[str, Any]]:
    """The newest handoff of each of these reviewed results, by result (DEV-615)."""
    out: dict[str, dict[str, Any]] = {}
    if not result_refs:
        return out
    for h in Handoff.objects.filter(result_ref__in=result_refs, kind=RESULT,
                                    **_scope()).order_by("offered_at"):
        out[h.result_ref] = handoff_dict(h)              # later ones replace earlier ones
    return out


def of_result(result_ref: str) -> list[dict[str, Any]]:
    """Every handoff of one reviewed result, newest first."""
    return [handoff_dict(h) for h in Handoff.objects.filter(
        result_ref=result_ref, kind=RESULT, **_scope()).order_by("-offered_at")[:20]]


def for_people(person_refs: list[str]) -> list[dict[str, Any]]:
    """Accepted handoffs about these patients, newest first: who is looking after them now."""
    rows = Handoff.objects.filter(person_ref__in=person_refs, state=HandoffState.ACCEPTED,
                                  **_scope()).order_by("-decided_at")[:50]
    return [handoff_dict(h) for h in rows]


def stuck_count(organization_ref: str) -> int:
    """Handoffs that came back to their sender unanswered (for the Dashboard)."""
    return Handoff.objects.filter(organization_ref=organization_ref,
                                  state=HandoffState.TIMED_OUT, **_scope()).count()


RECIPIENT_LEFT = "recipient_left"      # a code, put into words by the screen (DEV-588)


def reroute_from(member_ref: str, organization_ref: str, *, by: str,
                 clock: Clock | None = None) -> int:
    """A team member left (GHE-16 TC11): a handoff waiting for THEIR answer goes to its fallback
    (if that is someone else), otherwise back to the sender, exactly as if they had declined;
    the sender sees who holds it now. Returns how many moved."""
    now = utc_now(clock)
    moved = 0
    with transaction.atomic():
        for h in Handoff.objects.select_for_update().filter(
                organization_ref=organization_ref, holder_ref=member_ref,
                state=HandoffState.OFFERED, **_scope()):
            h.decline_reason = RECIPIENT_LEFT
            h.state = HandoffState.DECLINED
            _to_fallback_or_back(h, now)
            if h.state == HandoffState.DECLINED:
                h.decided_at = now
            h.entity_version += 1
            h.save()
            _audit(by, "rerouted", h)
            moved += 1
    return moved
