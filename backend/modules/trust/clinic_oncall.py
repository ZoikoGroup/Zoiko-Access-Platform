"""A clinic's own on-call rota (GHE-16 TC45, DEV-629): who answers urgent matters from when to
when, and saying so when nobody does.

It uses the same shift rows as Zoiko's incident rota (`oncall.py`); they are kept apart by tenant.
A rota goes stale in two ways: it runs out, or the person on it can no longer act. Both show as "no
one is on call" on the staff dashboard. A clinic that never made a rota is not nagged: its urgent
contact (DEV-381) is its cover.
"""
from __future__ import annotations

from typing import Any

from django.db import transaction

from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .directory import actor_labels
from .models import OnCallShift, RoleAssignment, Status
from .oncall import LONGEST_SHIFT, _moment, _scope, shift_dict
from .services import _in_force

CLINIC_ON_CALL_ROLES = ("R03", "R04", "R13")


def clinic_people(clock: Clock | None = None) -> dict[str, str]:
    """The clinic's doctors and staff who can be put on call now: id -> name."""
    rows = _in_force(RoleAssignment.objects.filter(
        role__role_code__in=CLINIC_ON_CALL_ROLES, actor__status=Status.ACTIVE, **_scope()),
        utc_now(clock)).values_list("actor__public_id", flat=True)
    names = actor_labels()
    return {ref: names.get(ref, ref) for ref in sorted(set(rows), key=lambda r: names.get(r, r))}


def clinic_rota(clock: Clock | None = None) -> dict[str, Any]:
    """The running and coming shifts, whether somebody is on call now, until when the rota is
    covered without a break, and whether it has gone stale."""
    now = utc_now(clock)
    people = clinic_people(clock)
    rows = list(OnCallShift.objects.filter(
        ended_at__isnull=True, ends_at__gt=now, **_scope()).order_by("starts_at"))
    reach = now
    for row in rows:
        if row.starts_at > reach or row.owner_ref not in people:
            break
        reach = max(reach, row.ends_at)
    covered = reach > now
    ever = OnCallShift.objects.filter(**_scope()).exists()
    return {
        "shifts": [{**shift_dict(r), "owner": people.get(r.owner_ref, ""),
                    "can_act": r.owner_ref in people} for r in rows],
        "covered_now": covered,
        "covered_until": reach.isoformat() if covered else None,
        "stale": ever and not covered,
    }


def add_clinic_shift(*, owner_ref: str, starts_at: object, ends_at: object, actor_ref: str,
                     clock: Clock | None = None) -> dict[str, Any]:
    """Put one person on call for a time (at most 31 days). Shifts never overlap."""
    if owner_ref not in clinic_people(clock):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["owner"])
    now = utc_now(clock)
    start = max(_moment(starts_at, "starts_at"), now) if starts_at else now
    end = _moment(ends_at, "ends_at")
    if end <= start or end - start > LONGEST_SHIFT:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["ends_at"])
    with transaction.atomic():
        if OnCallShift.objects.filter(
                ended_at__isnull=True, starts_at__lt=end, ends_at__gt=start, **_scope()).exists():
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        shift = OnCallShift.objects.create(
            owner_ref=owner_ref, deputy_ref="", starts_at=start, ends_at=end,
            set_by_ref=actor_ref, **_scope())
        record(actor_ref=actor_ref, action="on_call.shift_add", object_type="on_call_shift",
               object_ref=shift.public_id, outcome=AuditOutcome.ALLOWED)
        return shift_dict(shift)

