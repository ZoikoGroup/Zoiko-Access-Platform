"""Prescriptions a doctor issued in their own clinical system, sent to a pharmacy (DEV-385).

Zoiko never prescribes, substitutes or dispenses. A doctor records that a prescription exists (the
medicine, the dose wording, the quantity and the reference in their own system) and sends it to a
pharmacy partner as a pharmacy request; the pharmacy says itself whether it dispensed it, partly
or not at all. The dose wording is clinical, so it is kept encrypted for this customer. The
patient sees the medicine and where it went, never the dose text.
"""
from __future__ import annotations

import re
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.crypto import CryptoError, decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.api import AuditOutcome, record
from modules.trust import api as trust

from .models import Prescription, PrescriptionState

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ,.()/%+-]{1,119}$")
_CODE = re.compile(r"^[A-Za-z0-9._:-]{1,40}$")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,39}$")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _context(p: Prescription) -> str:
    return f"prescription:{p.public_id}:dose"


def prescription_dict(p: Prescription, *, with_dose: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": p.public_id, "person": p.person_ref, "prescriber": p.prescriber_ref,
        "medicine": p.medicine_name, "code": p.medicine_code, "quantity": p.quantity,
        "source_ref": p.source_ref, "state": p.state, "request_ref": p.request_ref,
        "created_at": p.created_at.isoformat()}
    if with_dose:
        try:
            out["dose"] = decrypt(p.dose_enc, tenant_id=p.tenant_id, context=_context(p))
        except CryptoError:
            out["dose"] = ""
    return out


def check_prescriber(by: str, organization_ref: str) -> None:
    """GHE-06 AT-04 (DEV-672): where the clinic enforces credentials, only a doctor whose checked
    registration is in force (and not limited to another UK nation) records or sends a
    prescription, however they signed in (password or their organization's sign-in). As for
    signing notes (DEV-487). Cancelling an unsent one stays allowed."""
    if not trust.credentials_allow(by, organization_ref):
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["credentials"])


def issue(*, person_ref: str, organization_ref: str, prescriber_ref: str, medicine: Any,
          code: Any, dose: Any, quantity: Any, source_ref: Any) -> dict[str, Any]:
    """Record a prescription the doctor issued in their own system. The caller has checked the
    doctor treats this patient."""
    check_prescriber(prescriber_ref, organization_ref)
    if not isinstance(medicine, str) or not _NAME.match(medicine.strip()):
        raise _bad("medicine")
    if code not in (None, "") and (not isinstance(code, str) or not _CODE.match(code)):
        raise _bad("code")
    words = " ".join(dose.split()) if isinstance(dose, str) else ""
    if not 2 <= len(words) <= 300:
        raise _bad("dose")
    if not isinstance(quantity, str) or not 1 <= len(quantity.strip()) <= 40:
        raise _bad("quantity")
    if not isinstance(source_ref, str) or not _REF.match(source_ref):
        raise _bad("source_ref")
    with transaction.atomic():
        p = Prescription(person_ref=person_ref, organization_ref=organization_ref,
                         prescriber_ref=prescriber_ref, medicine_name=medicine.strip(),
                         medicine_code=code or "", dose_enc="", quantity=quantity.strip(),
                         source_ref=source_ref, **_scope())
        p.dose_enc = encrypt(words, tenant_id=require_context().tenant_id, context=_context(p))
        p.save()
        record(actor_ref=prescriber_ref, action="medication.prescription_recorded",
               object_type="prescription", object_ref=p.public_id, outcome=AuditOutcome.ALLOWED)
        return prescription_dict(p, with_dose=True)


def get(prescription_ref: str) -> dict[str, Any]:
    p = Prescription.objects.filter(public_id=prescription_ref, **_scope()).first()
    if p is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return prescription_dict(p, with_dose=False)


def mark_sent(prescription_ref: str, request_ref: str, *, by: str) -> dict[str, Any]:
    with transaction.atomic():
        p = Prescription.objects.select_for_update().filter(
            public_id=prescription_ref, **_scope()).first()
        if p is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if p.state != PrescriptionState.RECORDED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        check_prescriber(by, p.organization_ref)
        p.state, p.request_ref = PrescriptionState.SENT, request_ref
        p.entity_version += 1
        p.save()
        record(actor_ref=by, action="medication.prescription_sent", object_type="prescription",
               object_ref=p.public_id, outcome=AuditOutcome.ALLOWED)
        return prescription_dict(p, with_dose=True)


def cancel(prescription_ref: str, *, by: str) -> dict[str, Any]:
    with transaction.atomic():
        p = Prescription.objects.select_for_update().filter(
            public_id=prescription_ref, **_scope()).first()
        if p is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if p.state != PrescriptionState.RECORDED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)   # once sent, the pharmacy decides
        p.state = PrescriptionState.CANCELLED
        p.entity_version += 1
        p.save()
        record(actor_ref=by, action="medication.prescription_cancelled",
               object_type="prescription", object_ref=p.public_id, outcome=AuditOutcome.ALLOWED)
        return prescription_dict(p, with_dose=True)


def for_person(person_ref: str, *, with_dose: bool) -> list[dict[str, Any]]:
    rows = Prescription.objects.filter(person_ref=person_ref, **_scope()).order_by("-created_at")
    return [prescription_dict(p, with_dose=with_dose) for p in rows[:200]]


def for_people(person_refs: list[str]) -> list[dict[str, Any]]:
    rows = Prescription.objects.filter(person_ref__in=person_refs, **_scope()).exclude(
        state=PrescriptionState.CANCELLED).order_by("-created_at")
    return [prescription_dict(p, with_dose=False) for p in rows[:200]]
