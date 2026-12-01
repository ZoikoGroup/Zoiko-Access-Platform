"""Clinicians' professional registrations: recorded, and expiring (DEV-417, LEAD DECISION of
30 November 2026: "record and expire").

An organization administrator records a doctor's register and number, what they checked, and the
date by which it must be checked again (at most five years ahead). From that date, or if the record
is withdrawn, the doctor's registration is not current, and the clinical acts that need one are
refused: signing a consultation note, reviewing a result, sending a prescription. No register is
looked up live; that needs an agreement with the regulator.

TEMPORARY RULE (as for name checks, DEV-095): one administrator is enough, never for themselves.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from typing import Any

from django.conf import settings
from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .models import Actor, ActorType, ProfessionalRegistration, RegistrationStatus
from .services import clinicians_at

log = logging.getLogger("zoiko.registration")

# register -> (name, the shape of its numbers)
REGISTERS: dict[str, tuple[str, re.Pattern[str]]] = {
    "gmc": ("General Medical Council", re.compile(r"^\d{7}$")),
    "nmc": ("Nursing and Midwifery Council", re.compile(r"^\d{2}[A-Z]\d{4}[A-Z]$")),
    "gphc": ("General Pharmaceutical Council", re.compile(r"^\d{7}$")),
    "hcpc": ("Health and Care Professions Council", re.compile(r"^[A-Z]{2,3}\d{4,6}$")),
}
MAX_AHEAD = dt.timedelta(days=5 * 366)
EXPIRING_DAYS = 30
ENFORCE, REPORT, OFF = "enforce", "report", "off"


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _clinician_at(actor_ref: str, organization_ref: str) -> Actor:
    actor = Actor.objects.filter(public_id=actor_ref, **_scope()).first()
    if (actor is None or actor.actor_type != ActorType.CLINICIAN
            or actor_ref not in clinicians_at(organization_ref)):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return actor


def record_registration(
    actor_ref: str, *, by_ref: str, organization_ref: str, register: Any, number: Any,
    check_again_by: Any, note: Any = "", clock: Clock | None = None,
) -> dict[str, Any]:
    if register not in REGISTERS:
        raise _bad("register")
    clean = number.strip().upper().replace(" ", "") if isinstance(number, str) else ""
    if not REGISTERS[register][1].match(clean):
        raise _bad("number")
    try:
        until = dt.date.fromisoformat(check_again_by) if isinstance(check_again_by, str) else None
    except ValueError:
        until = None
    today = utc_now(clock).date()
    if until is None or not today < until <= today + MAX_AHEAD:
        raise _bad("check_again_by")
    text = " ".join(note.split()) if isinstance(note, str) else ""
    if len(text) > 200 or any(ord(ch) < 32 for ch in text):
        raise _bad("note")
    if not by_ref or by_ref == actor_ref:
        raise ZoikoError(ErrorCode.POLICY_DENIED)          # nobody records their own
    with transaction.atomic():
        actor = _clinician_at(actor_ref, organization_ref)
        ProfessionalRegistration.objects.update_or_create(
            actor=actor, cell_id=_scope()["cell_id"], tenant_id=_scope()["tenant_id"],
            defaults={"register": register, "number": clean, "check_again_by": until,
                      "note": text, "status": RegistrationStatus.ACTIVE,
                      "checked_by_ref": by_ref, "checked_at": utc_now(clock),
                      "withdrawn_by_ref": "", "withdrawn_reason": ""})
        record(actor_ref=by_ref, action="actor.registration_recorded", object_type="actor",
               object_ref=actor_ref, outcome=AuditOutcome.ALLOWED,
               details={"register": register, "check_again_by": until.isoformat()})
    return registration_states(only=actor_ref, clock=clock).get(actor_ref, {"state": "none"})


def withdraw_registration(actor_ref: str, *, by_ref: str, organization_ref: str,
                          reason: Any) -> dict[str, Any]:
    text = " ".join(reason.split()) if isinstance(reason, str) else ""
    if not 3 <= len(text) <= 200 or any(ord(ch) < 32 for ch in text):
        raise _bad("reason")
    with transaction.atomic():
        actor = _clinician_at(actor_ref, organization_ref)
        row = ProfessionalRegistration.objects.select_for_update().filter(
            actor=actor, **_scope()).first()
        if row is None or row.status != RegistrationStatus.ACTIVE:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.status = RegistrationStatus.WITHDRAWN
        row.withdrawn_by_ref, row.withdrawn_reason = by_ref, text
        row.entity_version += 1
        row.save(update_fields=["status", "withdrawn_by_ref", "withdrawn_reason",
                                "entity_version", "updated_at"])
        record(actor_ref=by_ref, action="actor.registration_withdrawn", object_type="actor",
               object_ref=actor_ref, outcome=AuditOutcome.ALLOWED)
    return registration_states(only=actor_ref).get(actor_ref, {"state": "none"})


def registration_states(only: str | None = None,
                        clock: Clock | None = None) -> dict[str, dict[str, Any]]:
    """actor ref -> current, expiring (within 30 days), expired or withdrawn. No row: absent."""
    today = utc_now(clock).date()
    rows = ProfessionalRegistration.objects.filter(**_scope()).select_related("actor")
    if only:
        rows = rows.filter(actor__public_id=only)
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.status == RegistrationStatus.WITHDRAWN:
            state = "withdrawn"
        elif row.check_again_by < today:
            state = "expired"
        elif row.check_again_by <= today + dt.timedelta(days=EXPIRING_DAYS):
            state = "expiring"
        else:
            state = "current"
        out[row.actor.public_id] = {
            "state": state, "register": row.register,
            "register_name": REGISTERS[row.register][0] if row.register in REGISTERS else "",
            "number": row.number, "check_again_by": row.check_again_by.isoformat(),
            "checked_on": row.checked_at.date().isoformat(), "note": row.note,
            "reason": row.withdrawn_reason,
        }
    return out


def mode() -> str:
    value = str(getattr(settings, "ZOIKO_REGISTRATION_CHECK", ENFORCE)).strip().lower()
    return value if value in (ENFORCE, REPORT, OFF) else ENFORCE


def require_current_registration(actor_ref: str, act: str, clock: Clock | None = None) -> None:
    """Refuse a clinical act by a clinician whose registration is not current (enforce mode).
    Report mode (development, tests) logs one line naming only the act; off does nothing.
    Call with the clinician's own customer bound."""
    current = mode()
    if current == OFF:
        return
    state = registration_states(only=actor_ref, clock=clock).get(actor_ref, {}).get("state")
    if state in ("current", "expiring"):
        return
    if current == REPORT:
        log.warning("registration_check would_refuse act=%s", act)
        return
    raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["registration"])
