"""Break-glass: a doctor opens a record they cannot normally see, in an emergency (DEV-415, LEAD
DECISION of 30 November 2026: "yes, with safeguards").

The safeguards, each enforced here or in the API:
  * doctors only (R03), with a current professional registration (DEV-417), and with two-step
    sign-in switched on and proved again just now (step-up);
  * the patient is identified exactly: name and birth date, one match only, never a search;
  * a reason from a fixed list (no free text about the patient);
  * READ ONLY: the access works only under the purpose EMERGENCY_ACCESS, which the policy rules
    make read-only (modules/policy/rules.py), and only while the session is open;
  * 60 minutes, then it ends by itself; the doctor can end it sooner;
  * the patient is told (a notification and, if they asked for emails, an email) and it is in
    their privacy log; the doctor's access is audited like any other;
  * a clinic administrator (not the doctor) must review every use; one not reviewed within 72 hours
    is overdue on the staff screens; one judged not justified opens a safety incident for Zoiko.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import emit
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .identity_match import birth_key, compare_names
from .models import Actor, ActorType, EmergencyAccess, Person, PersonProfile, Status
from .services import clinicians_at

SESSION = dt.timedelta(minutes=60)
REVIEW_WITHIN = dt.timedelta(hours=72)
REASONS = {
    "unconscious": "The patient is unconscious or cannot communicate",
    "urgent_treatment": "Urgent treatment needs information that is not available otherwise",
    "cannot_consent": "The patient cannot give consent and nobody can give it for them",
    "safeguarding": "An immediate safeguarding concern",
}
OUTCOMES = ("justified", "not_justified")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def find_exactly(name: Any, birth_date: Any) -> str:
    """The one patient with exactly this name (any word order) and birth date, or refused. Never
    a list: zero or several matches are both refused alike, so nothing is learnt from trying."""
    from .profile import get_person_profiles

    if not isinstance(name, str) or not isinstance(birth_date, str) or len(name.strip()) < 3:
        raise _bad("patient")
    try:
        dt.date.fromisoformat(birth_date)
    except ValueError:
        raise _bad("patient") from None
    ctx = require_context()
    key = birth_key(ctx.tenant_id, birth_date)
    candidates = list(PersonProfile.objects.filter(
        birth_key=key, person__status=Status.ACTIVE, **_scope()).values_list(
            "person__public_id", flat=True))
    profiles = get_person_profiles(candidates) if candidates else {}
    found = [ref for ref, p in profiles.items()
             if p.get("birth_date") == birth_date
             and compare_names(p.get("name", ""), name) == "same"]
    if len(found) != 1:
        raise ZoikoError(ErrorCode.NOT_FOUND, fields=["patient"])
    return found[0]


def access_dict(row: EmergencyAccess, now: dt.datetime | None = None) -> dict[str, Any]:
    now = now or utc_now()
    open_now = row.ended_at is None and row.expires_at > now
    overdue = row.reviewed_at is None and row.started_at + REVIEW_WITHIN < now
    return {
        "id": row.public_id, "doctor": row.actor.public_id, "patient": row.person.public_id,
        "organization": row.organization_ref, "reason": row.reason,
        "reason_text": REASONS.get(row.reason, ""), "started_at": row.started_at.isoformat(),
        "expires_at": row.expires_at.isoformat(),
        "ended_at": row.ended_at.isoformat() if row.ended_at else None, "open": open_now,
        "review": row.review_outcome or None, "reviewed_at": row.reviewed_at.isoformat()
        if row.reviewed_at else None, "review_note": row.review_note, "review_overdue": overdue,
    }


def start(*, actor_ref: str, organization_ref: str, person_ref: str, reason: Any,
          clock: Clock | None = None) -> dict[str, Any]:
    """Open a 60-minute, read-only emergency session. The caller checked the role, the step-up
    and the registration; this checks the rest and records it."""
    if reason not in REASONS:
        raise _bad("reason")
    now = utc_now(clock)
    with transaction.atomic():
        actor = Actor.objects.filter(public_id=actor_ref, status=Status.ACTIVE, **_scope()).first()
        if (actor is None or actor.actor_type != ActorType.CLINICIAN
                or actor_ref not in clinicians_at(organization_ref)):
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        person = Person.objects.filter(public_id=person_ref, status=Status.ACTIVE,
                                       **_scope()).first()
        if person is None or person.died_on is not None:
            raise ZoikoError(ErrorCode.NOT_FOUND, fields=["patient"])
        already = EmergencyAccess.objects.filter(
            actor=actor, person=person, ended_at__isnull=True, expires_at__gt=now,
            **_scope()).first()
        if already is not None:
            return access_dict(already, now)
        row = EmergencyAccess.objects.create(
            actor=actor, person=person, organization_ref=organization_ref, reason=reason,
            started_at=now, expires_at=now + SESSION, **_scope())
        record(actor_ref=actor_ref, action="emergency_access.started", object_type="person",
               object_ref=person.public_id, outcome=AuditOutcome.ALLOWED, reason_code=reason,
               purpose_code="EMERGENCY_ACCESS")
        emit(event_type="emergency.accessed.v1", aggregate_type="person",
             aggregate_ref=person.public_id,
             payload={"access_ref": row.public_id, "person_ref": person.public_id})
        return access_dict(row, now)


def end(*, access_ref: str, actor_ref: str, clock: Clock | None = None) -> dict[str, Any]:
    now = utc_now(clock)
    with transaction.atomic():
        row = EmergencyAccess.objects.select_for_update().select_related("actor", "person").filter(
            public_id=access_ref, actor__public_id=actor_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.ended_at is None and row.expires_at > now:
            row.ended_at = now
            row.entity_version += 1
            row.save(update_fields=["ended_at", "entity_version", "updated_at"])
            record(actor_ref=actor_ref, action="emergency_access.ended", object_type="person",
                   object_ref=row.person.public_id, outcome=AuditOutcome.ALLOWED)
        return access_dict(row, now)


def is_open(actor_ref: str, person_ref: str, at: dt.datetime | None = None) -> bool:
    """Is there an open emergency session for this doctor and this patient right now?"""
    now = at or utc_now()
    return EmergencyAccess.objects.filter(
        actor__public_id=actor_ref, actor__status=Status.ACTIVE, person__public_id=person_ref,
        ended_at__isnull=True, expires_at__gt=now, **_scope()).exists()


def mine(actor_ref: str, clock: Clock | None = None) -> list[dict[str, Any]]:
    now = utc_now(clock)
    rows = EmergencyAccess.objects.select_related("actor", "person").filter(
        actor__public_id=actor_ref, **_scope()).order_by("-started_at")[:50]
    return [access_dict(r, now) for r in rows]


def for_review(organization_ref: str, clock: Clock | None = None) -> list[dict[str, Any]]:
    now = utc_now(clock)
    rows = EmergencyAccess.objects.select_related("actor", "person").filter(
        organization_ref=organization_ref, **_scope()).order_by("reviewed_at", "-started_at")[:200]
    return [access_dict(r, now) for r in rows]


def overdue_count(organization_ref: str, clock: Clock | None = None) -> int:
    now = utc_now(clock)
    return EmergencyAccess.objects.filter(
        organization_ref=organization_ref, reviewed_at__isnull=True,
        started_at__lt=now - REVIEW_WITHIN, **_scope()).count()


def review(*, access_ref: str, organization_ref: str, reviewer_ref: str, outcome: Any,
           note: Any, clock: Clock | None = None) -> dict[str, Any]:
    """A clinic administrator judges one use. Never the doctor who used it. Once only."""
    if outcome not in OUTCOMES:
        raise _bad("outcome")
    text = " ".join(note.split()) if isinstance(note, str) else ""
    if (outcome == "not_justified" and len(text) < 5) or len(text) > 300 or any(
            ord(ch) < 32 for ch in text):
        raise _bad("note")
    now = utc_now(clock)
    with transaction.atomic():
        row = EmergencyAccess.objects.select_for_update().select_related("actor", "person").filter(
            public_id=access_ref, organization_ref=organization_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.actor.public_id == reviewer_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)          # never your own
        if row.reviewed_at is not None:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.review_outcome, row.review_note = outcome, text
        row.reviewed_by_ref, row.reviewed_at = reviewer_ref, now
        row.entity_version += 1
        row.save(update_fields=["review_outcome", "review_note", "reviewed_by_ref",
                                "reviewed_at", "entity_version", "updated_at"])
        record(actor_ref=reviewer_ref, action=f"emergency_access.{outcome}",
               object_type="person", object_ref=row.person.public_id,
               outcome=AuditOutcome.ALLOWED)
        return access_dict(row, now)
