"""Prescriptions to a pharmacy the patient chose (DEV-405, LEAD DECISIONS of 30 Nov 2026).

What travels is a COPY: the legal prescription stays where it was issued (NHS EPS, a signed paper
form or a private prescription) and is named here by kind and reference, so the pharmacy can
prepare the medicines and match them to it. Zoiko is never the legal prescription.

  - The patient NOMINATES a pharmacy (one per clinic), and may choose another for one prescription
    while agreeing to share their name and birth date with it (the same per-order agreement as a
    lab order, DEV-175). A prescription sent before any choice waits for the patient's choice.
  - A treating doctor sends up to MAX_ITEMS coded items (SNOMED CT / dm+d concept, name, dose,
    directions, quantity and unit, optional days). Schedule 2 and 3 controlled drugs are refused
    (controlled_drugs.py).
  - The pharmacy accepts, starts, and reports what it supplied for EACH item (supplied, part
    supplied or not supplied, with a reason code, and the product supplied if it differs). That
    report is the "result": the request becomes result available, and the doctor reviews it.

Items and the pharmacy's report are ENCRYPTED in Zoiko's platform space, as result values are.
Every function runs with the PLATFORM tenant bound; the caller was authorised in its own space.
"""
from __future__ import annotations

import json
import re
import secrets
from typing import Any

from django.db import transaction

from foundation import fhir
from foundation.crypto import CryptoError, decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.identifiers import contains_nhs_number
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .controlled_drugs import is_controlled
from .models import (
    Consent,
    DispenseOutcome,
    ExchangeRequest,
    Kind,
    LegalKind,
    PharmacyNomination,
    ResultFlag,
    State,
)
from .services import (
    _RESULT,
    OPEN_STATES,
    _audit,
    _bad,
    _event,
    _number,
    _plain,
    _scope,
    clinic_dict,
    consent_of,
    partner_dict,
    send,
)

MAX_ITEMS = 4
MAX_QUANTITY = 10000
_LEGAL_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/-]{3,39}$")
_ITEM_KEYS = {"code", "name", "dose", "directions", "quantity", "unit", "days"}
_DISPENSE_KEYS = {"item", "status", "quantity", "reason", "supplied_code", "supplied_name"}
SUPPLY_STATUSES = ("supplied", "part_supplied", "not_supplied")
# Why an item was not (fully) supplied: codes only, so no free text about the patient travels.
SUPPLY_REASONS = (
    "out_of_stock", "not_suitable", "not_collected", "no_legal_prescription",
    "patient_declined", "other",
)


# ------------------------------------------------------------------ checking what is sent
def _no_number(value: str, field: str) -> str:
    if contains_nhs_number(value):  # DEV-222: never a national number in a free field
        raise _bad(field)
    return value


def clean_items(items: Any) -> list[dict[str, Any]]:
    """1 to MAX_ITEMS items; every item coded and complete. A controlled drug refuses the lot."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise _bad("items")
    out = []
    for item in items:
        if not isinstance(item, dict) or not set(item) <= _ITEM_KEYS:
            raise _bad("items")
        code = _plain(item.get("code"), "items", 18, required=True)
        if not fhir.sctid_ok(code):
            raise _bad("items")
        name = _no_number(_plain(item.get("name"), "items", 120, required=True), "items")
        if is_controlled(name=name, code=code):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["controlled_drug"])
        quantity = _number(item.get("quantity"), "items")
        if quantity is None or not 0 < quantity <= MAX_QUANTITY:
            raise _bad("items")
        days = item.get("days")
        if days is not None and (isinstance(days, bool) or not isinstance(days, int)
                                 or not 1 <= days <= 365):
            raise _bad("items")
        out.append({
            "code": code,
            "name": name,
            "dose": _no_number(_plain(item.get("dose"), "items", 80, required=True), "items"),
            "directions": _no_number(
                _plain(item.get("directions"), "items", 200, required=True), "items"),
            "quantity": quantity,
            "unit": _plain(item.get("unit"), "items", 20, required=True),
            "days": days,
        })
    return out


def _clean_legal(kind: Any, ref: Any) -> tuple[str, str]:
    if kind not in LegalKind.values:
        raise _bad("legal_kind")
    if not isinstance(ref, str) or not _LEGAL_REF.match(ref.strip()) or contains_nhs_number(ref):
        raise _bad("legal_ref")
    return str(kind), ref.strip()


def _clean_dispense(entries: Any, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per item, in any order, each item exactly once."""
    if not isinstance(entries, list) or len(entries) != len(items):
        raise _bad("dispense")
    seen: set[int] = set()
    out = []
    for e in entries:
        if not isinstance(e, dict) or not set(e) <= _DISPENSE_KEYS:
            raise _bad("dispense")
        index = e.get("item")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(items):
            raise _bad("dispense")
        if index in seen:
            raise _bad("dispense")
        seen.add(index)
        status = e.get("status")
        if status not in SUPPLY_STATUSES:
            raise _bad("dispense")
        ordered = items[index]["quantity"]
        quantity = _number(e.get("quantity"), "dispense")
        reason = e.get("reason") or ""
        if status == "supplied":
            quantity = ordered if quantity is None else quantity
            if quantity != ordered or reason:
                raise _bad("dispense")
        elif status == "part_supplied":
            if quantity is None or not 0 < quantity < ordered or reason not in SUPPLY_REASONS:
                raise _bad("dispense")
        else:
            if quantity not in (None, 0) or reason not in SUPPLY_REASONS:
                raise _bad("dispense")
            quantity = 0
        supplied_code = _plain(e.get("supplied_code"), "dispense", 18)
        if supplied_code and not fhir.sctid_ok(supplied_code):
            raise _bad("dispense")
        supplied_name = _no_number(_plain(e.get("supplied_name"), "dispense", 120), "dispense")
        # A different product is named by code AND name, and only when something was supplied.
        if bool(supplied_code) != bool(supplied_name) or (
                supplied_code and status == "not_supplied"):
            raise _bad("dispense")
        if supplied_name and is_controlled(name=supplied_name, code=supplied_code):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["controlled_drug"])
        out.append({"item": index, "status": status, "quantity": quantity, "reason": reason,
                    "supplied_code": supplied_code, "supplied_name": supplied_name})
    return sorted(out, key=lambda x: x["item"])


def _overall(entries: list[dict[str, Any]]) -> str:
    statuses = {e["status"] for e in entries}
    if statuses == {"supplied"}:
        return DispenseOutcome.DISPENSED
    if statuses == {"not_supplied"}:
        return DispenseOutcome.NOT_DISPENSED
    return DispenseOutcome.PARTIAL


# ------------------------------------------------------------------ sealing
def _seal(row: ExchangeRequest, what: str, data: Any) -> str:
    return encrypt(json.dumps(data), tenant_id=row.tenant_id,
                   context=f"exchange:{row.public_id}:{what}")


def _open(row: ExchangeRequest, what: str, sealed: str) -> Any:
    if not sealed:
        return []
    try:
        return json.loads(decrypt(sealed, tenant_id=row.tenant_id,
                                  context=f"exchange:{row.public_id}:{what}"))
    except (CryptoError, ValueError):
        raise ZoikoError(ErrorCode.INTERNAL_ERROR) from None


# ------------------------------------------------------------------ nomination
def nomination_of(*, clinic_ref: str, person_ref: str) -> dict[str, str] | None:
    row = PharmacyNomination.objects.filter(clinic_ref=clinic_ref, person_ref=person_ref,
                                            **_scope()).first()
    if row is None:
        return None
    return {"pharmacy": row.pharmacy_ref, "name": row.pharmacy_name,
            "chosen_at": row.updated_at.isoformat()}


def nominate(*, clinic_ref: str, person_ref: str, pharmacy_ref: str, pharmacy_name: str,
             actor_ref: str) -> dict[str, str]:
    """The patient's chosen pharmacy for this clinic. The caller checked it is a pharmacy."""
    with transaction.atomic():
        row = PharmacyNomination.objects.select_for_update().filter(
            clinic_ref=clinic_ref, person_ref=person_ref, **_scope()).first()
        if row is None:
            row = PharmacyNomination.objects.create(
                clinic_ref=clinic_ref, person_ref=person_ref, pharmacy_ref=pharmacy_ref,
                pharmacy_name=pharmacy_name, chosen_by_ref=actor_ref, **_scope())
        else:
            row.pharmacy_ref, row.pharmacy_name = pharmacy_ref, pharmacy_name
            row.chosen_by_ref = actor_ref
            row.entity_version += 1
            row.save()
        record(actor_ref=actor_ref, action="exchange.pharmacy_nominated",
               object_type="pharmacy_nomination", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
    return nomination_of(clinic_ref=clinic_ref, person_ref=person_ref) or {}


# ------------------------------------------------------------------ the doctor sends
def send_prescription(
    *, from_tenant_ref: str, from_name: str, person_ref: str, items: Any, legal_kind: Any,
    legal_ref: Any, urgency: Any, token: Any, actor_ref: str,
) -> dict[str, Any]:
    """Send a prescription copy to the patient's nominated pharmacy, or, with none, hold it for
    the patient to choose one. Nothing about the patient goes anywhere until they agree."""
    clean = clean_items(items)
    kind, ref = _clean_legal(legal_kind, legal_ref)
    if token in (None, ""):
        token = "RX-" + secrets.token_hex(4).upper()
    chosen = nomination_of(clinic_ref=from_tenant_ref, person_ref=person_ref)
    label = f"Prescription, {len(clean)} item" + ("s" if len(clean) > 1 else "")
    with transaction.atomic():
        made = send(
            from_tenant_ref=from_tenant_ref, from_name=from_name,
            to_tenant_ref=chosen["pharmacy"] if chosen else "",
            to_name=chosen["name"] if chosen else "",
            kind=Kind.PHARMACY_REQUEST, subject_token=token, person_ref=person_ref,
            label=label, urgency=urgency, actor_ref=actor_ref,
        )
        row = ExchangeRequest.objects.select_for_update().get(public_id=made["id"], **_scope())
        row.rx_items_enc = _seal(row, "rx", clean)
        row.rx_legal_kind, row.rx_legal_ref = kind, ref
        row.save(update_fields=["rx_items_enc", "rx_legal_kind", "rx_legal_ref", "updated_at"])
        _audit(actor_ref, "exchange.prescription_sent", row)
        return clinic_dict(row)


def _clinic_row(request_ref: str, clinic_ref: str, *, lock: bool = False) -> ExchangeRequest:
    rows = ExchangeRequest.objects.select_for_update() if lock else ExchangeRequest.objects
    row = rows.filter(public_id=request_ref, from_tenant_ref=clinic_ref,
                      kind=Kind.PHARMACY_REQUEST, **_scope()).exclude(rx_items_enc="").first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def is_prescription(*, request_ref: str, clinic_ref: str) -> bool:
    return ExchangeRequest.objects.filter(
        public_id=request_ref, from_tenant_ref=clinic_ref, kind=Kind.PHARMACY_REQUEST,
        **_scope()).exclude(rx_items_enc="").exists()


def pharmacy_of(*, request_ref: str, clinic_ref: str) -> str:
    """The pharmacy a prescription is with ("" while the patient has not chosen one)."""
    return _clinic_row(request_ref, clinic_ref).to_tenant_ref


def choose_pharmacy(*, request_ref: str, clinic_ref: str, pharmacy_ref: str, pharmacy_name: str,
                    actor_ref: str) -> None:
    """The patient sends this one prescription to another pharmacy. Only before they agreed to
    share who they are (so no pharmacy has seen anything) and before any pharmacy answered."""
    with transaction.atomic():
        row = _clinic_row(request_ref, clinic_ref, lock=True)
        if row.to_tenant_ref == pharmacy_ref:
            return
        if (row.state != State.REQUESTED or row.on_hold_at is not None
                or consent_of(row) == Consent.GRANTED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["pharmacy"])
        row.to_tenant_ref, row.to_name = pharmacy_ref, pharmacy_name
        row.entity_version += 1
        row.save(update_fields=["to_tenant_ref", "to_name", "entity_version", "updated_at"])
        _event(row, "pharmacy_chosen", "patient", actor_ref)
        _audit(actor_ref, "exchange.pharmacy_chosen", row)


# ------------------------------------------------------------------ reading
def _items_view(row: ExchangeRequest) -> dict[str, Any]:
    return {
        "id": row.public_id,
        "items": _open(row, "rx", row.rx_items_enc),
        "legal_kind": row.rx_legal_kind,
        "legal_ref": row.rx_legal_ref,
        "outcome": row.rx_outcome or None,
        "dispense": _open(row, "rx-dispense", row.rx_dispense_enc),
        "dispensed_at": row.result_at.isoformat() if row.result_at else None,
    }


def prescription_for_clinic(*, request_ref: str, clinic_ref: str, actor_ref: str) -> dict[str, Any]:
    row = _clinic_row(request_ref, clinic_ref)
    _audit(actor_ref, "exchange.prescription_read", row)
    return {**_items_view(row), "request": clinic_dict(row)}


def prescription_for_patient(*, request_ref: str, clinic_ref: str, person_refs: list[str],
                             actor_ref: str) -> dict[str, Any]:
    """The patient's own prescription and what the pharmacy supplied. The legal reference is the
    clinic's and the pharmacy's business, so it is left out."""
    row = _clinic_row(request_ref, clinic_ref)
    if row.person_ref not in person_refs:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    _audit(actor_ref, "exchange.prescription_read_by_patient", row)
    view = _items_view(row)
    view.pop("legal_ref")
    return {**view, "pharmacy": row.to_name or None, "state": row.state}


def _partner_row(request_ref: str, pharmacy_ref: str, *, lock: bool = False) -> ExchangeRequest:
    rows = ExchangeRequest.objects.select_for_update() if lock else ExchangeRequest.objects
    row = rows.filter(public_id=request_ref, to_tenant_ref=pharmacy_ref,
                      kind=Kind.PHARMACY_REQUEST, **_scope()).exclude(rx_items_enc="").first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def prescription_for_pharmacy(*, request_ref: str, pharmacy_ref: str,
                              actor_ref: str) -> dict[str, Any]:
    """The items, for the pharmacy, only while the patient's agreement stands (DEV-175)."""
    row = _partner_row(request_ref, pharmacy_ref)
    if consent_of(row) != Consent.GRANTED:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["consent"])
    _audit(actor_ref, "exchange.prescription_read_by_pharmacy", row)
    return {**_items_view(row), "request": partner_dict(row)}


# ------------------------------------------------------------------ the pharmacy reports
def dispense(*, request_ref: str, pharmacy_ref: str, actor_ref: str, entries: Any,
             dispense_ref: Any, clock: Clock | None = None) -> dict[str, Any]:
    """What the pharmacy supplied, item by item. Leads to "result available" for the doctor's
    review. Anything not fully supplied is flagged abnormal so it stands out to the clinic."""
    if not isinstance(dispense_ref, str) or not _RESULT.match(dispense_ref):
        raise _bad("dispense_ref")
    now = utc_now(clock)
    with transaction.atomic():
        row = _partner_row(request_ref, pharmacy_ref, lock=True)
        if row.state == State.RESULT_AVAILABLE and row.rx_outcome:
            return {**partner_dict(row), "changed": False}
        if consent_of(row) != Consent.GRANTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["consent"])
        if row.on_hold_at is not None or row.state != State.IN_PROGRESS:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        clean = _clean_dispense(entries, _open(row, "rx", row.rx_items_enc))
        row.rx_dispense_enc = _seal(row, "rx-dispense", clean)
        row.rx_outcome = _overall(clean)
        row.state = State.RESULT_AVAILABLE
        row.responded_by_ref = actor_ref
        row.result_ref, row.result_at, row.result_version = dispense_ref, now, 1
        row.result_flag = (ResultFlag.NORMAL if row.rx_outcome == DispenseOutcome.DISPENSED
                           else ResultFlag.ABNORMAL)
        row.entity_version += 1
        row.save()
        _event(row, "dispensed", "partner", actor_ref)
        _audit(actor_ref, "exchange.dispensed", row)
        return {**partner_dict(row), "changed": True}


def open_prescriptions_without_pharmacy(*, clinic_ref: str) -> int:
    """Prescriptions still waiting for the patient to choose a pharmacy (the clinic's counts)."""
    return ExchangeRequest.objects.filter(
        from_tenant_ref=clinic_ref, kind=Kind.PHARMACY_REQUEST, to_tenant_ref="",
        state__in=OPEN_STATES, **_scope()).exclude(rx_items_enc="").count()
