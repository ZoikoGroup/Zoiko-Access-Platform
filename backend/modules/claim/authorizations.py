"""Prior authorization: a clinic asks a payer to approve a service before it happens (DEV-384).

Kept apart from claims: an authorization is not a claim and approving one pays nothing. States:
requested -> approved (with the payer's reference and an end date) | declined (a reason from a
fixed list) | info_needed (what is missing, from a fixed list) -> requested again when the clinic
answers. An approved authorization past its end date reads as expired. Like claims, everything here
runs with the PLATFORM tenant bound; the payer never sees the clinic's patient reference.
"""
from __future__ import annotations

import datetime as dt
import re
import secrets
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.crypto import encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .models import Authorization, AuthState

_MEMBER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,39}$")
_CATEGORY = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ,.()/&+_-]{2,79}$")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,39}$")
DECLINE_REASONS = ("not_covered", "member_not_found", "not_medically_necessary_per_policy",
                   "duplicate", "other")
INFO_NEEDED = ("referral_letter", "test_results", "treatment_plan", "member_details", "other")
MAX_VALID_DAYS = 366


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _state(a: Authorization, today: dt.date) -> str:
    if a.state == AuthState.APPROVED and a.valid_until and a.valid_until < today:
        return "expired"
    return a.state


def _common(a: Authorization, today: dt.date) -> dict[str, Any]:
    return {"id": a.public_id, "auth_no": a.auth_no, "label": a.label, "category": a.category,
            "member": "…" + a.member_tail, "state": _state(a, today),
            "payer_ref": a.payer_ref, "valid_until": a.valid_until.isoformat()
            if a.valid_until else None, "reason": a.reason, "info_needed": a.info_needed,
            "created_at": a.created_at.isoformat(),
            "decided_at": a.decided_at.isoformat() if a.decided_at else None}


def clinic_dict(a: Authorization, today: dt.date | None = None) -> dict[str, Any]:
    return {**_common(a, today or utc_now().date()), "payer": a.to_name, "patient": a.person_ref}


def payer_dict(a: Authorization, today: dt.date | None = None) -> dict[str, Any]:
    return {**_common(a, today or utc_now().date()), "from": a.from_name}


def request(*, from_tenant_ref: str, from_name: str, to_tenant_ref: str, to_name: str,
            person_ref: str, member_id: Any, category: Any, label: Any, actor_ref: str
            ) -> dict[str, Any]:
    if not isinstance(member_id, str) or not _MEMBER.match(member_id):
        raise _bad("member_id")
    if not isinstance(category, str) or not _CATEGORY.match(category):
        raise _bad("category")
    if not isinstance(label, str) or not _LABEL.match(label):
        raise _bad("label")
    with transaction.atomic():
        row = Authorization(
            auth_no="AUT-" + secrets.token_hex(4).upper(), from_tenant_ref=from_tenant_ref,
            from_name=from_name, to_tenant_ref=to_tenant_ref, to_name=to_name,
            person_ref=person_ref, member_enc="", member_tail=member_id[-4:],
            category=category, label=label, created_by_ref=actor_ref, **_scope())
        row.member_enc = encrypt(member_id, tenant_id=require_context().tenant_id,
                                 context=f"authorization:{row.public_id}:member")
        row.save()
        record(actor_ref=actor_ref, action="claim.authorization_requested",
               object_type="authorization", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        return clinic_dict(row)


def payer_decide(*, auth_ref: str, tenant_ref: str, step: str, actor_ref: str,
                 reason: Any = "", payer_ref: Any = "", valid_until: Any = None,
                 info_needed: Any = "", clock: Clock | None = None) -> dict[str, Any]:
    """approve {payer_ref, valid_until} | decline {reason} | ask {info_needed}."""
    today = utc_now(clock).date()
    with transaction.atomic():
        a = Authorization.objects.select_for_update().filter(
            public_id=auth_ref, to_tenant_ref=tenant_ref, **_scope()).first()
        if a is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if a.state != AuthState.REQUESTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if step == "approve":
            if not isinstance(payer_ref, str) or not _REF.match(payer_ref):
                raise _bad("payer_ref")
            try:
                until = dt.date.fromisoformat(str(valid_until))
            except ValueError:
                raise _bad("valid_until") from None
            if not today <= until <= today + dt.timedelta(days=MAX_VALID_DAYS):
                raise _bad("valid_until")
            a.state, a.payer_ref, a.valid_until = AuthState.APPROVED, payer_ref, until
        elif step == "decline":
            if reason not in DECLINE_REASONS:
                raise _bad("reason")
            a.state, a.reason = AuthState.DECLINED, reason
        elif step == "ask":
            if info_needed not in INFO_NEEDED:
                raise _bad("info_needed")
            a.state, a.info_needed = AuthState.INFO_NEEDED, info_needed
        else:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        a.decided_by_ref, a.decided_at = actor_ref, utc_now(clock)
        a.entity_version += 1
        a.save()
        record(actor_ref=actor_ref, action=f"claim.authorization_{step}",
               object_type="authorization", object_ref=a.public_id,
               outcome=AuditOutcome.ALLOWED)
        return payer_dict(a, today)


def clinic_answer(*, auth_ref: str, tenant_ref: str, actor_ref: str) -> dict[str, Any]:
    """The clinic has sent what was asked for (outside this system): back to the payer."""
    with transaction.atomic():
        a = Authorization.objects.select_for_update().filter(
            public_id=auth_ref, from_tenant_ref=tenant_ref, **_scope()).first()
        if a is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if a.state != AuthState.INFO_NEEDED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        a.state = AuthState.REQUESTED
        a.entity_version += 1
        a.save()
        record(actor_ref=actor_ref, action="claim.authorization_answered",
               object_type="authorization", object_ref=a.public_id,
               outcome=AuditOutcome.ALLOWED)
        return clinic_dict(a)


def patient_dict(a: Authorization, today: dt.date | None = None) -> dict[str, Any]:
    """What the patient sees about an approval asked for them (URL architecture
    /portal/patient/authorizations; DEV-442): what for, which payer, where it stands, the payer's
    approval reference and end date, and why it was declined or what is still needed. Never the
    full member number (its last four only) or the clinic's patient reference."""
    return {"id": a.public_id, "auth_no": a.auth_no, "label": a.label, "category": a.category,
            "payer": a.to_name, "clinic": a.from_name, "member": "…" + a.member_tail,
            "state": _state(a, today or utc_now().date()), "payer_ref": a.payer_ref,
            "valid_until": a.valid_until.isoformat() if a.valid_until else None,
            "reason": a.reason, "info_needed": a.info_needed,
            "created_at": a.created_at.isoformat(),
            "decided_at": a.decided_at.isoformat() if a.decided_at else None,
            "person": a.person_ref}


def for_patients(*, tenant_ref: str, person_refs: list[str]) -> list[dict[str, Any]]:
    """The approvals the clinic asked for these patients (the caller checked each one), newest
    first. Platform tenant bound."""
    if not person_refs:
        return []
    today = utc_now().date()
    rows = Authorization.objects.filter(from_tenant_ref=tenant_ref, person_ref__in=person_refs,
                                        **_scope()).order_by("-created_at")[:200]
    return [patient_dict(a, today) for a in rows]


def for_patient_detail(*, auth_ref: str, tenant_ref: str, person_refs: list[str]
                       ) -> dict[str, Any]:
    """One approval for its patient, with the claims that used it (what was claimed, when and
    where each stands). Not found for anyone else."""
    a = Authorization.objects.filter(public_id=auth_ref, from_tenant_ref=tenant_ref,
                                     person_ref__in=person_refs, **_scope()).first()
    if a is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    from .models import Claim

    used = Claim.objects.filter(authorization_ref=a.public_id, from_tenant_ref=tenant_ref,
                                person_ref=a.person_ref, **_scope()).order_by("-service_date")
    return {**patient_dict(a), "claims": [
        {"id": c.public_id, "label": c.label, "service_date": c.service_date.isoformat(),
         "state": c.state, "amount_minor": c.amount_minor, "currency": c.currency}
        for c in used]}


def for_clinic(tenant_ref: str) -> list[dict[str, Any]]:
    today = utc_now().date()
    rows = Authorization.objects.filter(from_tenant_ref=tenant_ref, **_scope())
    return [clinic_dict(a, today) for a in rows.order_by("-created_at")[:200]]


def for_payer(tenant_ref: str) -> list[dict[str, Any]]:
    today = utc_now().date()
    rows = Authorization.objects.filter(to_tenant_ref=tenant_ref, **_scope())
    return [payer_dict(a, today) for a in rows.order_by("-created_at")[:200]]


def usable(*, auth_ref: str, tenant_ref: str, to_tenant_ref: str, category: str,
           on: dt.date) -> str:
    """Can this authorization back a claim? "" when yes, else why not (DEV-384)."""
    a = Authorization.objects.filter(public_id=auth_ref, from_tenant_ref=tenant_ref,
                                     **_scope()).first()
    if a is None or a.to_tenant_ref != to_tenant_ref or a.category != category:
        return "not_found"
    if a.state != AuthState.APPROVED:
        return "not_approved"
    if a.valid_until and a.valid_until < on:
        return "expired"
    return ""
