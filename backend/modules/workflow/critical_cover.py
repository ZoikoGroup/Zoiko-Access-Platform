"""Who is on duty for critical results, and the procedure agreed with each partner (GHE-08 AT20 and
AT22; DEV-593).

Recording an agreed procedure with a laboratory needs somebody on duty at that moment, and only with
a procedure in force does a critical result from that partner also reach the duty doctor. The person
who placed the order is alerted whatever is set up here: this only ever adds a recipient.
All of it is the clinic's own data: bind the clinic's tenant.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.trust import api as trust

from .models import CriticalProtocol, DutyShift

DOCTOR_ROLE = "R03"
LONGEST_SHIFT = dt.timedelta(days=31)


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _moment(value: object, field: str) -> dt.datetime:
    try:
        moment = dt.datetime.fromisoformat(str(value))
    except ValueError:
        raise _bad(field) from None
    if moment.tzinfo is None:
        raise _bad(field)
    return moment


def doctors(organization_ref: str, clock: Clock | None = None) -> list[str]:
    return list(trust.actors_with_role(organization_ref, DOCTOR_ROLE, clock))


def on_duty(organization_ref: str, clock: Clock | None = None) -> list[str]:
    """The doctors on duty now who still hold the role: somebody who has left covers nothing."""
    now = utc_now(clock)
    named = DutyShift.objects.filter(
        organization_ref=organization_ref, ended_at__isnull=True, starts_at__lte=now,
        ends_at__gt=now, **_scope()).values_list("actor_ref", flat=True)
    able = set(doctors(organization_ref, clock))
    return sorted({ref for ref in named if ref in able})


def _shift_dict(row: DutyShift) -> dict[str, Any]:
    return {"id": row.public_id, "actor_ref": row.actor_ref,
            "starts_at": row.starts_at.isoformat(), "ends_at": row.ends_at.isoformat()}


def _protocol_dict(row: CriticalProtocol, today: dt.date) -> dict[str, Any]:
    return {"id": row.public_id, "partner_ref": row.partner_ref, "partner_name": row.partner_name,
            "agreement": row.agreement, "review_on": row.review_on.isoformat(),
            "in_force": row.review_on >= today}


def overview(organization_ref: str, clock: Clock | None = None) -> dict[str, Any]:
    now = utc_now(clock)
    shifts = DutyShift.objects.filter(
        organization_ref=organization_ref, ended_at__isnull=True, ends_at__gt=now,
        **_scope()).order_by("starts_at")[:100]
    protocols = CriticalProtocol.objects.filter(
        organization_ref=organization_ref, ended_at__isnull=True,
        **_scope()).order_by("partner_name")
    return {"covered_now": bool(on_duty(organization_ref, clock)),
            "shifts": [_shift_dict(s) for s in shifts],
            "protocols": [_protocol_dict(p, now.date()) for p in protocols],
            "doctors": doctors(organization_ref, clock)}


def add_shift(*, organization_ref: str, doctor_ref: str, starts_at: object, ends_at: object,
              actor_ref: str, clock: Clock | None = None) -> dict[str, Any]:
    now = utc_now(clock)
    if doctor_ref not in doctors(organization_ref, clock):
        raise _bad("doctor")
    start = _moment(starts_at, "starts_at") if starts_at else now
    end = _moment(ends_at, "ends_at")
    if end <= max(start, now) or end - start > LONGEST_SHIFT:
        raise _bad("ends_at")
    with transaction.atomic():
        row = DutyShift.objects.create(
            organization_ref=organization_ref, actor_ref=doctor_ref, starts_at=start, ends_at=end,
            set_by_ref=actor_ref, **_scope())
        record(actor_ref=actor_ref, action="critical_cover.shift_added", object_type="duty_shift",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
    return _shift_dict(row)


def end_shift(*, organization_ref: str, shift_ref: str, actor_ref: str,
              clock: Clock | None = None) -> None:
    with transaction.atomic():
        row = DutyShift.objects.select_for_update().filter(
            public_id=shift_ref, organization_ref=organization_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.ended_at is not None:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.ended_at = utc_now(clock)
        row.entity_version += 1
        row.save(update_fields=["ended_at", "entity_version", "updated_at"])
        record(actor_ref=actor_ref, action="critical_cover.shift_ended", object_type="duty_shift",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)


def add_protocol(*, organization_ref: str, partner_ref: str, partner_name: str, agreement: object,
                 review_on: object, actor_ref: str, clock: Clock | None = None) -> dict[str, Any]:
    """The caller has checked that `partner_ref` is a real partner."""
    today = utc_now(clock).date()
    words = " ".join(agreement.split()) if isinstance(agreement, str) else ""
    if not 10 <= len(words) <= 300:
        raise _bad("agreement")
    try:
        review = dt.date.fromisoformat(str(review_on))
    except ValueError:
        raise _bad("review_on") from None
    if not today <= review <= today + dt.timedelta(days=731):
        raise _bad("review_on")
    with transaction.atomic():
        if not on_duty(organization_ref, clock):
            raise _bad("duty_rota")          # AT22: nobody to route to, so nothing is switched on
        if CriticalProtocol.objects.filter(
                organization_ref=organization_ref, partner_ref=partner_ref,
                ended_at__isnull=True, **_scope()).exists():
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row = CriticalProtocol.objects.create(
            organization_ref=organization_ref, partner_ref=partner_ref,
            partner_name=partner_name[:120], agreement=words, review_on=review,
            set_by_ref=actor_ref, **_scope())
        record(actor_ref=actor_ref, action="critical_cover.protocol_added",
               object_type="critical_protocol", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
    return _protocol_dict(row, today)


def end_protocol(*, organization_ref: str, protocol_ref: str, actor_ref: str,
                 clock: Clock | None = None) -> None:
    with transaction.atomic():
        row = CriticalProtocol.objects.select_for_update().filter(
            public_id=protocol_ref, organization_ref=organization_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.ended_at is not None:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.ended_at = utc_now(clock)
        row.entity_version += 1
        row.save(update_fields=["ended_at", "entity_version", "updated_at"])
        record(actor_ref=actor_ref, action="critical_cover.protocol_ended",
               object_type="critical_protocol", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)


def duty_for_partner(partner_ref: str, clock: Clock | None = None) -> list[str]:
    """Who else is told when this partner's result is critical: the doctors on duty at each of the
    clinic's organizations that has a procedure in force with it (AT20: without one, nobody is added
    to the routing)."""
    today = utc_now(clock).date()
    organizations = set(CriticalProtocol.objects.filter(
        partner_ref=partner_ref, ended_at__isnull=True, review_on__gte=today,
        **_scope()).values_list("organization_ref", flat=True))
    return sorted({ref for org in organizations for ref in on_duty(org, clock)})
