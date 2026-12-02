"""Pretend clinic for partner developers: end-to-end sandbox orders (DEV-404).

A partner developer (R10) needs to test receiving real orders, managing state transitions
(requested -> accepted -> in_progress -> result_available), delivering lab/pharmacy/imaging results,
and seeing clinician review, without polluting live clinic queues or needing human intervention.

Pretend Clinic UK acts as a virtual clinic simulator sending synthetic orders with granted consent,
enabling automated integration testing and end-to-end sandbox workflows.
"""
from __future__ import annotations

import json
import secrets
from datetime import timedelta
from typing import Any

from django.db import transaction

from foundation import fhir, synthetic
from foundation.cell_context import require_context
from foundation.crypto import encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now

from .models import CONSENT_DAYS, Consent, ExchangeRequest, Kind, State, Urgency
from .services import _audit, _bad, _event, _scope, announce_reviewed, partner_dict

PRETEND_CLINIC_REF = "pretend-clinic-uk"
PRETEND_CLINIC_NAME = "Pretend Clinic UK"
PRETEND_DOCTOR_REF = "pretend-dr-001"
PRETEND_DOCTOR_NAME = "Dr. Pretend (Pretend Clinic UK)"


def _find_synthetic_patient(patient_id: str) -> dict[str, str]:
    for p in synthetic.PATIENTS:
        if p["id"] == patient_id:
            return p
    raise _bad("patient")


def create_sandbox_order(
    *,
    to_tenant_ref: str,
    to_name: str,
    patient_id: str = "synthetic-001",
    kind: str = Kind.LAB_ORDER,
    test_code: str | None = None,
    urgency: str = Urgency.ROUTINE,
    actor_ref: str,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Create a simulated test order from Pretend Clinic UK to the partner (DEV-404)."""
    p = _find_synthetic_patient(patient_id)
    if kind not in Kind.values:
        raise _bad("kind")
    if urgency not in Urgency.values:
        raise _bad("urgency")

    code = (test_code or "26604007").strip()
    if not fhir.sctid_ok(code) and code not in synthetic.TESTS:
        raise _bad("test_code")
    label = synthetic.TESTS.get(code, "Diagnostic Test")

    now = utc_now(clock)
    subject_token = f"SYN-{p['id'][-3:]}-{secrets.token_hex(2).upper()}"
    ref_no = f"XCH-{secrets.token_hex(4).upper()}"

    with transaction.atomic():
        ctx = require_context()
        row = ExchangeRequest.objects.create(
            ref_no=ref_no,
            kind=kind,
            from_tenant_ref=PRETEND_CLINIC_REF,
            from_name=PRETEND_CLINIC_NAME,
            to_tenant_ref=to_tenant_ref,
            to_name=to_name,
            subject_token=subject_token,
            person_ref=p["id"],
            label=label,
            order_code=code,
            urgency=urgency,
            created_by_ref=PRETEND_DOCTOR_REF,
            state=State.REQUESTED,
            consent_state=Consent.GRANTED,
            consent_by_ref=p["id"],
            consent_at=now,
            consent_expires_at=now + timedelta(days=CONSENT_DAYS),
            **_scope(),
        )
        row.shared_identity_enc = encrypt(
            json.dumps({"name": p["name"], "birth_date": p["birth_date"]}),
            tenant_id=ctx.tenant_id,
            context=f"exchange:{row.public_id}:identity",
        )
        row.save(update_fields=["shared_identity_enc"])

        _event(row, "sent", "clinic", PRETEND_DOCTOR_REF)
        _event(row, "consent_granted", "patient", p["id"])
        _audit(actor_ref, "exchange.create_sandbox_order", row)

        fhir_order = fhir.service_request(
            request_ref=row.public_id,
            order_no=row.subject_token,
            kind=row.kind,
            urgency=row.urgency,
            snomed_code=row.order_code,
            label=row.label,
            authored_on=row.created_at.isoformat(),
        )

        return {"order": partner_dict(row), "fhir_order": fhir_order}


def list_sandbox_orders(
    *,
    to_tenant_ref: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List sandbox orders sent by Pretend Clinic UK to this partner (DEV-404)."""
    rows = (
        ExchangeRequest.objects.filter(
            from_tenant_ref=PRETEND_CLINIC_REF,
            to_tenant_ref=to_tenant_ref,
            **_scope(),
        )
        .order_by("-created_at")[:limit]
    )
    return [partner_dict(r) for r in rows]


def get_sandbox_order(
    *,
    request_ref: str,
    to_tenant_ref: str,
) -> dict[str, Any]:
    """Retrieve a single sandbox order."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref,
        from_tenant_ref=PRETEND_CLINIC_REF,
        to_tenant_ref=to_tenant_ref,
        **_scope(),
    ).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return partner_dict(row)


def simulate_sandbox_review(
    *,
    request_ref: str,
    to_tenant_ref: str,
    actor_ref: str,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Simulate Pretend Clinic UK's doctor reviewing a delivered result (DEV-404)."""
    with transaction.atomic():
        row = (
            ExchangeRequest.objects.select_for_update()
            .filter(
                public_id=request_ref,
                from_tenant_ref=PRETEND_CLINIC_REF,
                to_tenant_ref=to_tenant_ref,
                **_scope(),
            )
            .first()
        )
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state == State.REVIEWED:
            return partner_dict(row)
        if row.state != State.RESULT_AVAILABLE:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["not_ready_for_review"])

        now = utc_now(clock)
        row.state = State.REVIEWED
        row.reviewed_by_ref = PRETEND_DOCTOR_REF
        row.reviewed_at = now
        row.reviewed_version = row.result_version
        row.entity_version += 1
        row.save()

        _event(row, "review", "clinic", PRETEND_DOCTOR_REF)
        _audit(actor_ref, "exchange.simulate_sandbox_review", row)
        announce_reviewed(request_ref=row.public_id, person_ref=row.person_ref, kind=row.kind)
        return partner_dict(row)


def simulate_sandbox_cancel(
    *,
    request_ref: str,
    to_tenant_ref: str,
    actor_ref: str,
) -> dict[str, Any]:
    """Simulate Pretend Clinic UK cancelling an open sandbox order (DEV-404)."""
    with transaction.atomic():
        row = (
            ExchangeRequest.objects.select_for_update()
            .filter(
                public_id=request_ref,
                from_tenant_ref=PRETEND_CLINIC_REF,
                to_tenant_ref=to_tenant_ref,
                **_scope(),
            )
            .first()
        )
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state == State.CANCELLED:
            return partner_dict(row)
        if row.state not in (State.REQUESTED, State.ACCEPTED, State.IN_PROGRESS):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["cannot_cancel"])

        row.state = State.CANCELLED
        row.decision_note = "Simulated clinic cancellation"
        row.entity_version += 1
        row.save()

        _event(row, "cancel", "clinic", PRETEND_DOCTOR_REF)
        _audit(actor_ref, "exchange.simulate_sandbox_cancel", row)
        return partner_dict(row)
