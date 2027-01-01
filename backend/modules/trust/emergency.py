"""Emergency ("break-glass") access to a patient a doctor has no care link with (DEV-379).

A doctor who must act now for a patient they cannot open finds that patient by full name and date
of birth (exactly one exact match, or nothing), states why from a fixed list with a short note,
signs in again with their password, and gets a care link that ends by itself after
EMERGENCY_MINUTES. The access rules are the usual ones: the care link is what lets them in. Every
use is listed for the clinic's administrator to review, and the patient sees it. The caller
checks that the country pack allows emergency access.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.db import models, transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import emit
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .identity_match import birth_key, compare_names
from .models import (
    Actor,
    ActorType,
    CareBasis,
    CareRelationship,
    Credential,
    EmergencyAccess,
    Person,
    PersonProfile,
    Status,
)

EMERGENCY_MINUTES = 60
REASONS = {
    "unconscious": "The patient cannot speak for themselves",
    "urgent_treatment": "Treatment is needed now and their usual doctor is not available",
    "safeguarding": "A safeguarding concern needs action now",
    "other": "Another urgent clinical reason",
}
OUTCOMES = ("appropriate", "not_appropriate")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def find(*, name: Any, birth_date: Any) -> dict[str, str] | None:
    """The one active patient whose full name and date of birth match exactly, or None. Only the
    reference and initials come back: never a list, never a near match."""
    from .profile import get_person_profiles

    if not isinstance(name, str) or not isinstance(birth_date, str) or len(name.strip()) < 3:
        raise _bad("name")
    key = birth_key(require_context().tenant_id, birth_date.strip())
    if not key:
        raise _bad("birth_date")
    rows = list(PersonProfile.objects.select_related("person").filter(
        birth_key=key, person__status=Status.ACTIVE, **_scope())[:50])
    found = get_person_profiles([r.person.public_id for r in rows])
    exact = [ref for ref, p in found.items()
             if p.get("birth_date") == birth_date.strip()
             and compare_names(p.get("name", ""), name) == "same"]
    if len(exact) != 1:
        return None
    words = found[exact[0]].get("name", "").split()
    return {"person": exact[0], "initials": " ".join(f"{w[0].upper()}." for w in words if w)}


def start(*, actor_public_id: str, person_public_id: str, organization_ref: str, reason: Any,
          note: Any, password: Any, clock: Clock | None = None) -> dict[str, Any]:
    """Open emergency access. Needs a doctor, a reason from the list, a note (3 to 300
    characters) and their password again (a fresh sign-in step)."""
    from .auth import verify_password
    from .people import ensure_care_relationship

    if reason not in REASONS:
        raise _bad("reason")
    words = " ".join(note.split()) if isinstance(note, str) else ""
    if not 3 <= len(words) <= 300:
        raise _bad("note")
    now = utc_now(clock)
    with transaction.atomic():
        actor = Actor.objects.filter(public_id=actor_public_id, **_scope()).first()
        if actor is None or actor.actor_type != ActorType.CLINICIAN:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        cred = Credential.objects.filter(actor=actor, **_scope()).first()
        if cred is None or not isinstance(password, str) or not verify_password(
                cred.password_hash, password):
            raise _bad("password")
        if not Person.objects.filter(public_id=person_public_id, status=Status.ACTIVE,
                                     **_scope()).exists():
            raise ZoikoError(ErrorCode.NOT_FOUND)
        until = now + dt.timedelta(minutes=EMERGENCY_MINUTES)
        ensure_care_relationship(actor_public_id=actor_public_id, person_public_id=person_public_id,
                                 basis=CareBasis.EMERGENCY, valid_until=until,
                                 organization_ref=organization_ref, by=actor_public_id, clock=clock)
        row = EmergencyAccess.objects.create(
            actor_ref=actor_public_id, person_ref=person_public_id,
            organization_ref=organization_ref, reason=reason, note=words, started_at=now,
            expires_at=until, **_scope())
        record(actor_ref=actor_public_id, action="trust.emergency_access", object_type="person",
               object_ref=person_public_id, outcome=AuditOutcome.ALLOWED, reason_code=reason)
        emit(event_type="emergency.access_opened.v1", aggregate_type="emergency_access",
             aggregate_ref=row.public_id,
             payload={"access_ref": row.public_id, "organization_ref": organization_ref})
        return access_dict(row, now)


def _stop(row: EmergencyAccess, now: dt.datetime) -> None:
    """End the access now: the row stops being active and the care link it opened ends with it."""
    if row.expires_at > now:
        row.expires_at = now
    CareRelationship.objects.filter(
        actor__public_id=row.actor_ref, person__public_id=row.person_ref,
        basis=CareBasis.EMERGENCY, **_scope()).filter(
        models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=now)).update(valid_until=now)


def end(*, access_ref: str, actor_public_id: str, clock: Clock | None = None) -> dict[str, Any]:
    """The doctor ends their own emergency access before the hour is up (GHE-06 AT-35). Only the
    doctor who opened it; ending twice is harmless."""
    now = utc_now(clock)
    with transaction.atomic():
        row = EmergencyAccess.objects.select_for_update().filter(
            public_id=access_ref, **_scope()).first()
        if row is None or row.actor_ref != actor_public_id:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        was_active = row.expires_at > now
        _stop(row, now)
        if was_active:
            row.entity_version += 1
            row.save()
            record(actor_ref=actor_public_id, action="trust.emergency_access_ended",
                   object_type="emergency_access", object_ref=row.public_id,
                   outcome=AuditOutcome.ALLOWED)
        return access_dict(row, now)


def access_dict(a: EmergencyAccess, now: dt.datetime | None = None) -> dict[str, Any]:
    now = now or utc_now()
    return {"id": a.public_id, "doctor": a.actor_ref, "person": a.person_ref,
            "reason": a.reason, "reason_text": REASONS.get(a.reason, ""), "note": a.note,
            "started_at": a.started_at.isoformat(), "expires_at": a.expires_at.isoformat(),
            "active": a.expires_at > now, "reviewed": bool(a.reviewed_by_ref),
            "outcome": a.outcome, "review_note": a.review_note}


def for_review(organization_ref: str, *, open_only: bool = True) -> list[dict[str, Any]]:
    rows = EmergencyAccess.objects.filter(organization_ref=organization_ref, **_scope())
    if open_only:
        rows = rows.filter(reviewed_by_ref="")
    now = utc_now()
    return [access_dict(a, now) for a in rows.order_by("-started_at")[:200]]


def review(*, access_ref: str, organization_ref: str, outcome: Any, note: Any,
           actor_public_id: str, clock: Clock | None = None) -> dict[str, Any]:
    """The clinic's administrator looks at each use: appropriate or not, with a note. Never the
    doctor who used it."""
    if outcome not in OUTCOMES:
        raise _bad("outcome")
    words = " ".join(note.split()) if isinstance(note, str) else ""
    if outcome == "not_appropriate" and len(words) < 3:
        raise _bad("note")
    with transaction.atomic():
        row = EmergencyAccess.objects.select_for_update().filter(
            public_id=access_ref, organization_ref=organization_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.actor_ref == actor_public_id:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if row.reviewed_by_ref:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.reviewed_by_ref, row.reviewed_at = actor_public_id, utc_now(clock)
        if outcome == "not_appropriate":      # a use judged wrong stops now, not at the hour
            _stop(row, row.reviewed_at)
        row.outcome, row.review_note = outcome, words[:300]
        row.entity_version += 1
        row.save()
        record(actor_ref=actor_public_id, action=f"trust.emergency_access_{outcome}",
               object_type="emergency_access", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        emit(event_type="emergency.access_reviewed.v1", aggregate_type="emergency_access",
             aggregate_ref=row.public_id, payload={"access_ref": row.public_id})
        return access_dict(row)


def for_people(person_refs: list[str]) -> list[dict[str, Any]]:
    """What the patient (or their guardian) sees: who used emergency access, when and why."""
    now = utc_now()
    rows = EmergencyAccess.objects.filter(person_ref__in=person_refs, **_scope())
    return [access_dict(a, now) for a in rows.order_by("-started_at")[:100]]
