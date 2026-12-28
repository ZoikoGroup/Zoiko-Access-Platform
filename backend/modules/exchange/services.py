"""Sending, answering and reviewing requests between a clinic and a partner (DEV-163).

Every function here runs with the PLATFORM tenant bound (the exchange lives in Zoiko's space) and
is told who is asking: the caller has already been authorised in their own customer's space. Each
function filters on the caller's own customer, so a clinic never reads another clinic's rows and a
partner never reads a request sent to someone else; a row that does not name the caller is simply
"not found". What a partner is shown never includes the clinic's patient reference.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import secrets
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.db.models import Q

from foundation import fhir, pagination
from foundation.cell_context import require_context
from foundation.crypto import CryptoError, decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.identifiers import contains_nhs_number
from foundation.outbox import emit
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, flag_integrity, integrity_flagged, record

from .models import (
    CONSENT_DAYS,
    CRITICAL_ESCALATE_MINUTES,
    CRITICAL_REMIND_MINUTES,
    HOLD_ESCALATE_DAYS,
    KIND_ROLE,
    MAX_SUMMARY,
    Consent,
    Correction,
    ExchangeDisconnection,
    ExchangeEvent,
    ExchangeRequest,
    ExchangeResultVersion,
    HeldResult,
    HeldStatus,
    Kind,
    ResultAttachment,
    ResultFlag,
    ScanState,
    State,
    Urgency,
)

MAX_OPEN_TO_ONE_PARTNER = 200
_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,39}$")
_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ,.()/&+_-]{2,79}$")
_RESULT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,39}$")
_PERSON = re.compile(r"^[A-Za-z0-9_-]{8,22}$")

# step -> (who may take it, states it may be taken from, state it leads to)
CLINIC_STEPS = {
    "cancel": ((State.REQUESTED, State.ACCEPTED, State.IN_PROGRESS), State.CANCELLED),
    "review": ((State.RESULT_AVAILABLE,), State.REVIEWED),
}
PARTNER_STEPS = {
    "accept": ((State.REQUESTED,), State.ACCEPTED),
    "decline": ((State.REQUESTED,), State.DECLINED),
    "start": ((State.ACCEPTED,), State.IN_PROGRESS),
    "deliver": ((State.IN_PROGRESS,), State.RESULT_AVAILABLE),
}
FULFILMENT = ("dispensed", "partly_dispensed", "not_dispensed")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _event(req: ExchangeRequest, what: str, side: str, actor: str) -> None:
    last = ExchangeEvent.objects.filter(request=req, **_scope()).order_by("-seq").first()
    ExchangeEvent.objects.create(
        request=req,
        seq=(last.seq + 1) if last else 1,
        what=what,
        side=side,
        actor_ref=actor,
        **_scope(),
    )


def _audit(actor: str, action: str, req: ExchangeRequest) -> None:
    record(
        actor_ref=actor,
        action=action,
        object_type="exchange_request",
        object_ref=req.public_id,
        outcome=AuditOutcome.ALLOWED,
    )


def _clean_summary(value: Any) -> str:
    if not isinstance(value, str):
        raise _bad("summary")
    text = value.replace("\r\n", "\n").strip()
    if not 1 <= len(text) <= MAX_SUMMARY or "\x00" in text:
        raise _bad("summary")
    return text


MAX_VALUES = 50
# "unreadable": the lab flagged it in a way this system cannot read (GHE-08 AT23, DEV-868).
VALUE_FLAGS = ("", "normal", "abnormal", "high", "low", "critical", "unreadable")
# sent_value and sent_unit: what the lab sent, kept beside a value converted by an approved unit
# rule (GHE-08 AT44, DEV-868).
_VALUE_KEYS = {"name", "code", "value", "unit", "low", "high", "flag", "sent_value", "sent_unit"}


def _plain(value: Any, field: str, most: int, *, required: bool = False) -> str:
    if value in (None, "") and not required:
        return ""
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= most or any(
        ord(ch) < 32 for ch in value
    ):
        raise _bad(field)
    return value.strip()


def _number(value: Any, field: str) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise _bad(field)
    return value


def _clean_values(values: Any) -> list[dict[str, Any]]:
    """The measured values of a result (DEV-330): at most 50, each with a name (up to 80
    characters), an optional SNOMED CT code, a value (a number, or a short text), an optional unit,
    normal range and flag. Nothing else is accepted, so no free text can hide in them."""
    if values in (None, []):
        return []
    if not isinstance(values, list) or len(values) > MAX_VALUES:
        raise _bad("values")
    out = []
    for v in values:
        if not isinstance(v, dict) or not set(v) <= _VALUE_KEYS:
            raise _bad("values")
        code = _plain(v.get("code"), "values", 18)
        if code and not fhir.sctid_ok(code):
            raise _bad("values")
        value = v.get("value")
        if isinstance(value, str):
            value = _plain(value, "values", 40, required=True)
        else:
            value = _number(value, "values")
            if value is None:
                raise _bad("values")
        flag = v.get("flag") or ""
        if flag not in VALUE_FLAGS:
            raise _bad("values")
        clean = {
            "name": _plain(v.get("name"), "values", 80, required=True),
            "code": code,
            "value": value,
            "unit": _plain(v.get("unit"), "values", 20),
            "low": _number(v.get("low"), "values"),
            "high": _number(v.get("high"), "values"),
            "flag": flag,
        }
        if "sent_value" in v or "sent_unit" in v:       # converted: both, and a number
            sent = _number(v.get("sent_value"), "values")
            if sent is None or isinstance(value, str):
                raise _bad("values")
            clean["sent_value"] = sent
            clean["sent_unit"] = _plain(v.get("sent_unit"), "values", 20, required=True)
        out.append(clean)
    return out


def _seal_values(row: ExchangeRequest, values: list[dict[str, Any]]) -> str:
    if not values:
        return ""
    return encrypt(json.dumps(values), tenant_id=require_context().tenant_id,
                   context=f"exchange:{row.public_id}:values")


MAX_PATIENT_MESSAGE = 500


def clean_patient_message(value: Any) -> str:
    """The doctor's message for the patient: optional plain text, up to 500 characters, line
    breaks allowed, no other control characters (DEV-811)."""
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or len(value.strip()) > MAX_PATIENT_MESSAGE or any(
            ord(ch) < 32 and ch != "\n" for ch in value):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["message"])
    return value.strip()


def _open_patient_message(row: ExchangeRequest) -> str:
    if not row.patient_message_enc:
        return ""
    try:
        return decrypt(row.patient_message_enc, tenant_id=row.tenant_id,
                       context=f"exchange:{row.public_id}:patient_message")
    except CryptoError:
        return ""


def _open_values(row: ExchangeRequest, sealed: str) -> list[dict[str, Any]]:
    if not sealed:
        return []
    try:
        found = json.loads(decrypt(sealed, tenant_id=row.tenant_id,
                                   context=f"exchange:{row.public_id}:values"))
    except (CryptoError, ValueError):
        return []
    return found if isinstance(found, list) else []


def consent_of(r: ExchangeRequest) -> str:
    """pending, granted, declined, withdrawn, or expired (a granted one past its end)."""
    if (
        r.consent_state == Consent.GRANTED
        and r.consent_expires_at is not None
        and r.consent_expires_at <= utc_now()
    ):
        return "expired"
    return str(r.consent_state)


def shared_identity(r: ExchangeRequest) -> dict[str, str] | None:
    """The name and birth date the patient agreed to share, only while that agreement stands."""
    if consent_of(r) != Consent.GRANTED or not r.shared_identity_enc:
        return None
    try:
        data = json.loads(
            decrypt(
                r.shared_identity_enc,
                tenant_id=r.tenant_id,
                context=f"exchange:{r.public_id}:identity",
            )
        )
    except (CryptoError, ValueError):
        return None
    return {"name": str(data.get("name", "")), "birth_date": str(data.get("birth_date", ""))}


def clinic_dict(r: ExchangeRequest) -> dict[str, Any]:
    """What the sending clinic sees."""
    followup = _followup_by(r)
    return {
        "followup_accepted": bool(followup),
        "followup_by": followup,
        "id": r.public_id,
        "ref_no": r.ref_no,
        "kind": r.kind,
        "partner": r.to_name,
        "partner_ref": r.to_tenant_ref,
        "token": r.subject_token,
        "patient": r.person_ref,
        "label": r.label,
        "order_code": r.order_code or None,
        "urgency": r.urgency,
        "state": r.state,
        # DEV-900: delivery is not acceptance; the partner has it in their list.
        "received_at": r.partner_seen_at.isoformat() if r.partner_seen_at else None,
        "decision_note": r.decision_note,
        "result_ref": r.result_ref,
        "result_flag": r.result_flag,
        "has_summary": bool(r.result_summary_enc),
        "has_values": bool(r.result_values_enc),
        "has_attachments": ResultAttachment.objects.filter(request=r).exists(),
        "result_version": r.result_version,
        "result_correction": r.result_correction or None,
        "result_preliminary": r.result_preliminary,
        "fulfilment": r.fulfilment or None,           # maruthi: the pharmacy's own outcome
        "withdrawn_reason": r.withdrawn_reason,
        "withdrawn": r.withdrawn_at is not None,
        "needs_rereview": r.needs_rereview,
        "held_mismatch": r.held.filter(
            status__in=(HeldStatus.HELD, HeldStatus.RELEASE_PROPOSED)).exists(),
        "on_hold": r.on_hold_at is not None,
        "hold_owner": r.on_hold_owner_ref,
        "hold_escalated": r.on_hold_escalated_at is not None,
        "critical_overdue": critical_overdue(r),                 # T-59 (DEV-853)
        "consent": consent_of(r),
        "consent_expires_at": r.consent_expires_at.isoformat() if r.consent_expires_at else None,
        "created_at": r.created_at.isoformat(),
        "result_at": r.result_at.isoformat() if r.result_at else None,
        "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
        "reviewed_version": r.reviewed_version,
        "reviewed_final": reviewed_final(r),                     # AT14 (DEV-493)
        "critical_reminded_at": (
            r.critical_reminded_at.isoformat() if r.critical_reminded_at else None),
        # The patient's dispute (DEV-385): "", open, confirmed or not_theirs, and why.
        "dispute": r.dispute_state or None,
        "dispute_reason": r.dispute_reason or None,
        "disputed_at": r.disputed_at.isoformat() if r.disputed_at else None,
        "dispute_decided_by": r.dispute_decided_by_ref,
        "dispute_decision_note": r.dispute_decision_note,
    }


def partner_dict(r: ExchangeRequest) -> dict[str, Any]:
    """What the receiving partner sees: never the clinic's patient reference."""
    return {
        "id": r.public_id,
        "ref_no": r.ref_no,
        "kind": r.kind,
        "from": r.from_name,
        "token": r.subject_token,
        "label": r.label,
        "urgency": r.urgency,
        "state": r.state,
        "decision_note": r.decision_note,
        "result_ref": r.result_ref,
        "result_flag": r.result_flag,
        "result_version": r.result_version,
        "result_correction": r.result_correction or None,
        "result_preliminary": r.result_preliminary,
        "fulfilment": r.fulfilment or None,
        "withdrawn": r.withdrawn_at is not None,
        "reviewed_final": reviewed_final(r),                     # AT14 (DEV-493)
        "last_held": _last_held(r),
        "on_hold": r.on_hold_at is not None,
        "consent": consent_of(r),
        "identity": shared_identity(r),
        "created_at": r.created_at.isoformat(),
        "accepted_at": r.accepted_at.isoformat() if r.accepted_at else None,
        "result_at": r.result_at.isoformat() if r.result_at else None,
    }


def patient_dict(r: ExchangeRequest) -> dict[str, Any]:
    """What the patient sees about a request made for them: what was asked, of whom and how far it
    has got. No order number, no partner reference and no reason text."""
    return {
        "id": r.public_id,
        "kind": r.kind,
        "partner": r.to_name,
        "label": r.label,
        "urgency": r.urgency,
        # AT14 (DEV-493): a withdrawn report is never shown to the patient as reviewed.
        "state": "withdrawn" if isinstance(r.withdrawn_at, dt.datetime) else r.state,
        "reviewed_final": reviewed_final(r),
        "followup_accepted": bool(_followup_by(r)),      # T-57: never who
        "consent": consent_of(r),
        "consent_expires_at": r.consent_expires_at.isoformat() if r.consent_expires_at else None,
        "created_at": r.created_at.isoformat(),
        "result_at": r.result_at.isoformat() if r.result_at else None,
        "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
        "values_ready": _patient_may_see_values(r, utc_now()),
        # Whether the result has measured values at all (DEV-806): a scan or X-ray report has none,
        # so the patient is not told to wait for values that will never come. Never the values.
        "has_values": bool(r.result_values_enc),
        # Held from the patient (DEV-385): "dispute" while their dispute is open, "not_theirs"
        # once the clinic agreed it is not theirs. (The API adds "identity_check" too.)
        "held": {"open": "dispute", "not_theirs": "not_theirs"}.get(r.dispute_state),
        "dispute": r.dispute_state or None,
        "fulfilment": r.fulfilment or None,
        "person": r.person_ref,
        "on_hold": r.on_hold_at is not None,
    }


PATIENT_VALUES_DELAY_HOURS = 24  # after the doctor's review, as for notes (DEV-332)


def reviewed_final(r: ExchangeRequest) -> bool:
    """GHE-08 AT14 (DEV-493): the "reviewed final" milestone. Only a FINAL report (not
    preliminary), not withdrawn, whose CURRENT version a doctor reviewed, with no re-review asked
    for after a correction. A withdrawn report keeps its state but no longer counts."""
    return (
        r.state == State.REVIEWED
        and not isinstance(r.withdrawn_at, dt.datetime)
        and not bool(getattr(r, "result_preliminary", False))
        and not bool(getattr(r, "needs_rereview", False))
        and r.reviewed_version is not None
        and r.reviewed_version == r.result_version
    )


def _patient_may_see_message(r: ExchangeRequest, now: dt.datetime) -> bool:
    """The doctor's message (DEV-811): under the same rules as values, but also for a report with
    no values (an X-ray), and only while it is about the version on file."""
    return (
        bool(r.patient_message_enc)
        and r.patient_message_version is not None
        and r.patient_message_version == r.result_version
        and r.state == State.REVIEWED
        and r.dispute_state not in ("open", "not_theirs")
        and not getattr(r, "result_preliminary", False)
        and not isinstance(r.withdrawn_at, dt.datetime)
        and r.reviewed_at is not None
        and r.reviewed_at + dt.timedelta(hours=PATIENT_VALUES_DELAY_HOURS) <= now
    )


def _patient_may_see_values(r: ExchangeRequest, now: dt.datetime) -> bool:
    """A patient sees a result's values only once a doctor has reviewed THIS version, and a day
    after that, so the doctor can speak to them first (DEV-332, LEAD DECISION). A correction sends
    the result back to review, so its values wait again."""
    return (
        r.state == State.REVIEWED
        and r.dispute_state not in ("open", "not_theirs")      # held while disputed (DEV-385)
        and not getattr(r, "result_preliminary", False)
        and not isinstance(r.withdrawn_at, dt.datetime)        # maruthi: a withdrawn report
        and r.reviewed_at is not None
        and bool(r.result_values_enc)
        and r.reviewed_at + dt.timedelta(hours=PATIENT_VALUES_DELAY_HOURS) <= now
    )


def patient_values(
    *, request_ref: str, tenant_ref: str, person_refs: list[str], actor_ref: str,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """The measured values of a reviewed result, for the patient it is about (DEV-332). Not found
    before the review and the delay, or for anyone else. The doctor's summary text is not shown:
    it is written for clinicians. Every read is audited. Call with the platform tenant bound."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref, from_tenant_ref=tenant_ref, person_ref__in=person_refs, **_scope()
    ).first()
    if row is None or not _patient_may_see_values(row, utc_now(clock)):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    _audit(actor_ref, "exchange.values_read_by_patient", row)
    return {
        "id": row.public_id,
        "label": row.label,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "version": row.result_version,
        "values": _open_values(row, row.result_values_enc),
    }


def patient_result_detail(
    *, request_ref: str, tenant_ref: str, person_refs: list[str], actor_ref: str,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """One result, for the patient it is about, with where it came from (URL architecture
    /portal/patient/results/{id}, "authorized source-linked result detail"; DEV-441): which clinic
    asked, which lab or service sent it, every version received and how each came (a correction or
    an amendment), and when a doctor reviewed it. The measured values come with it only when the
    patient may see them (DEV-332), and reading them is audited as for `patient_values`. Never the
    partner's own reference, the order number or the doctor's summary. Platform tenant bound."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref, from_tenant_ref=tenant_ref, person_ref__in=person_refs, **_scope()
    ).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    shown = _patient_may_see_values(row, utc_now(clock))
    told = _patient_may_see_message(row, utc_now(clock))
    earlier = ExchangeResultVersion.objects.filter(request=row, **_scope()).order_by("version")
    versions = [{"version": v.version, "received_at": v.delivered_at.isoformat()
                 if v.delivered_at else None, "correction": v.correction or None,
                 "preliminary": v.preliminary, "current": False} for v in earlier]
    if row.result_version:
        versions.append({"version": row.result_version,
                         "received_at": row.result_at.isoformat() if row.result_at else None,
                         "correction": row.result_correction or None,
                         "preliminary": bool(row.result_preliminary), "current": True})
    if shown:
        _audit(actor_ref, "exchange.values_read_by_patient", row)
    if told:
        _audit(actor_ref, "exchange.message_read_by_patient", row)
    return {
        **patient_dict(row),
        "ordered_by": row.from_name,
        "source": row.to_name,
        "version": row.result_version,
        "preliminary": bool(row.result_preliminary),
        "withdrawn": isinstance(row.withdrawn_at, dt.datetime),
        "reviewed_version": row.reviewed_version,
        "reviewed_by_ref": row.reviewed_by_ref,
        "versions": versions,
        "values": _open_values(row, row.result_values_enc) if shown else None,
        "doctor_message": _open_patient_message(row) if told else None,       # DEV-811
    }


def send(
    *,
    from_tenant_ref: str,
    from_name: str,
    to_tenant_ref: str,
    to_name: str,
    kind: Any,
    subject_token: Any,
    person_ref: Any,
    label: Any,
    urgency: Any,
    actor_ref: str,
    order_code: Any = "",
) -> dict[str, Any]:
    if kind not in Kind.values:
        raise _bad("kind")
    if is_disconnected(from_tenant_ref, to_tenant_ref):     # T-39 (DEV-857)
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if (
        not isinstance(subject_token, str)
        or not _TOKEN.match(subject_token)
        or contains_nhs_number(subject_token)
    ):  # DEV-222: never a national number
        raise _bad("token")
    if not isinstance(label, str) or not _LABEL.match(label.strip()) or contains_nhs_number(label):
        raise _bad("label")
    if urgency not in Urgency.values:
        raise _bad("urgency")
    if not isinstance(person_ref, str) or not _PERSON.match(person_ref):
        raise _bad("patient")
    code = order_code.strip() if isinstance(order_code, str) else None
    if code is None or (code and not fhir.sctid_ok(code)):
        raise _bad("order_code")
    if from_tenant_ref == to_tenant_ref:
        raise _bad("partner")
    with transaction.atomic():
        open_now = ExchangeRequest.objects.filter(
            from_tenant_ref=from_tenant_ref,
            to_tenant_ref=to_tenant_ref,
            state__in=(State.REQUESTED, State.ACCEPTED, State.IN_PROGRESS),
            **_scope(),
        ).count()
        if open_now >= MAX_OPEN_TO_ONE_PARTNER:
            raise ZoikoError(ErrorCode.RATE_LIMITED)
        row = ExchangeRequest.objects.create(
            ref_no="XCH-" + secrets.token_hex(4).upper(),
            kind=kind,
            from_tenant_ref=from_tenant_ref,
            from_name=from_name,
            to_tenant_ref=to_tenant_ref,
            to_name=to_name,
            subject_token=subject_token,
            person_ref=person_ref,
            label=label.strip(),
            urgency=urgency,
            order_code=code,
            created_by_ref=actor_ref,
            **_scope(),
        )
        _event(row, "sent", "clinic", actor_ref)
        _audit(actor_ref, "exchange.send", row)
        return clinic_dict(row)


def sent_one(request_ref: str, tenant_ref: str) -> dict[str, Any]:
    """One request this clinic sent, as the clinic sees it."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref, from_tenant_ref=tenant_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return clinic_dict(row)


def _sent_rows(tenant_ref: str, person_refs: list[str] | None, state: str | None) -> Any:
    rows = ExchangeRequest.objects.filter(from_tenant_ref=tenant_ref, **_scope())
    if person_refs is not None:
        rows = rows.filter(person_ref__in=person_refs)
    if state:
        if state not in State.values:
            raise _bad("state")
        rows = rows.filter(state=state)
    return rows


def list_sent(
    *, tenant_ref: str, person_refs: list[str] | None = None, state: str | None = None
) -> list[dict[str, Any]]:
    rows = _sent_rows(tenant_ref, person_refs, state)
    return [clinic_dict(r) for r in rows.order_by("-created_at")[:200]]


def page_sent(
    *,
    tenant_ref: str,
    person_refs: list[str] | None,
    state: str | None,
    limit: int,
    cursor: str | None,
    actor_ref: str,
) -> tuple[list[dict[str, Any]], str | None]:
    """One page, newest first, and the cursor for the next (DEV-171)."""
    found, nxt = pagination.page(
        _sent_rows(tenant_ref, person_refs, state),
        limit=limit,
        cursor=cursor,
        actor=actor_ref,
        lst="exchange.sent",
    )
    return [clinic_dict(r) for r in found], nxt


def list_for_patients(
    *, tenant_ref: str, person_refs: list[str], page: pagination.PageRequest | None = None
) -> list[dict[str, Any]]:
    """Requests the clinic made for these patients (the caller has checked each one)."""
    if not person_refs:
        return []
    rows = ExchangeRequest.objects.filter(
        from_tenant_ref=tenant_ref, person_ref__in=person_refs, **_scope()
    )
    return [patient_dict(r) for r in pagination.apply(rows, page)]


def _incoming_rows(tenant_ref: str, state: str | None) -> Any:
    rows = ExchangeRequest.objects.filter(to_tenant_ref=tenant_ref, **_scope())
    if state:
        if state not in State.values:
            raise _bad("state")
        rows = rows.filter(state=state)
    return rows


def _mark_received(rows: list[ExchangeRequest]) -> None:
    """DEV-900: the first time a partner's own list shows a request, it counts as received (the
    clinic then sees "Received by the partner", which is still not accepted). Once only."""
    fresh = [r.pk for r in rows if r.partner_seen_at is None]
    if not fresh:
        return
    now = utc_now()
    ExchangeRequest.objects.filter(pk__in=fresh, partner_seen_at__isnull=True, **_scope()).update(
        partner_seen_at=now)
    for r in rows:
        if r.pk in fresh:
            r.partner_seen_at = now


def list_incoming(*, tenant_ref: str, state: str | None = None) -> list[dict[str, Any]]:
    rows = list(_incoming_rows(tenant_ref, state).order_by("-created_at")[:200])
    _mark_received(rows)
    return [partner_dict(r) for r in rows]


def page_incoming(
    *, tenant_ref: str, state: str | None, limit: int, cursor: str | None, actor_ref: str
) -> tuple[list[dict[str, Any]], str | None]:
    """One page of what was sent to this partner, newest first (DEV-172)."""
    found, nxt = pagination.page(
        _incoming_rows(tenant_ref, state),
        limit=limit,
        cursor=cursor,
        actor=actor_ref,
        lst="exchange.incoming",
    )
    found = list(found)
    _mark_received(found)
    return [partner_dict(r) for r in found], nxt


def person_of(request_ref: str, tenant_ref: str) -> str:
    """The sending clinic's patient reference, so the clinic can check its own policy."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref, from_tenant_ref=tenant_ref, **_scope()
    ).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row.person_ref


def reviewed_for_handoff(request_ref: str, tenant_ref: str) -> bool:
    """May this clinic hand on the follow-up of this request (DEV-862)? Only once a doctor has
    reviewed its current, final result (not preliminary, withdrawn or waiting for a re-review)."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref, from_tenant_ref=tenant_ref, **_scope()
    ).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return reviewed_final(row)


def kind_of(request_ref: str, tenant_ref: str) -> str:
    """The kind of a request addressed to this partner, so the partner's role can be checked."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref, to_tenant_ref=tenant_ref, **_scope()
    ).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row.kind


def sent_kind_of(request_ref: str, tenant_ref: str) -> str:
    """The kind of a request this clinic sent."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref, from_tenant_ref=tenant_ref, **_scope()
    ).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row.kind


def clinic_step(
    *,
    request_ref: str,
    tenant_ref: str,
    step: str,
    actor_ref: str,
    clock: Clock | None = None,
    version: int | None = None,
    message: str = "",
) -> dict[str, Any]:
    """`version`, for a review: the version of the result the doctor read (DEV-373). A review of
    any other version is refused, so nobody can review a correction they have not seen.
    `message`, for a review: the doctor's plain words for the patient (DEV-811), already cleaned
    by `clean_patient_message`; an empty one leaves none."""
    if step not in CLINIC_STEPS:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    allowed_from, target = CLINIC_STEPS[step]
    with transaction.atomic():
        row = (
            ExchangeRequest.objects.select_for_update()
            .filter(public_id=request_ref, from_tenant_ref=tenant_ref, **_scope())
            .first()
        )
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if step == "review" and version != max(row.result_version, 1):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["version"])  # not what they read
        if row.state == target:
            return {**clinic_dict(row), "changed": False}  # repeating a step is harmless
        if row.state not in allowed_from:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if step == "review" and row.dispute_state == "open":
            # The patient says it is not theirs or is wrong: decide that first (DEV-385).
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["dispute_open"])
        if step == "review" and row.dispute_state == "not_theirs":
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["not_this_patient"])
        if step == "review" and row.result_preliminary:
            # A preliminary result can never be "reviewed": the final one must come first
            # (DEV-370, GHE-08 AT14). Doctors still see it, labelled, and its critical alert.
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["preliminary"])
        if step == "review" and row.withdrawn_at is not None:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["withdrawn"])   # maruthi
        row.state = target
        if step == "review":
            row.reviewed_by_ref, row.reviewed_at = actor_ref, utc_now(clock)
            row.reviewed_version = row.result_version
            row.needs_rereview = False
            row.patient_message_enc = encrypt(
                message, tenant_id=require_context().tenant_id,
                context=f"exchange:{row.public_id}:patient_message") if message else ""
            row.patient_message_version = row.result_version if message else None
        row.entity_version += 1
        row.save()
        if target == State.CANCELLED:
            _close_held(row, "cancelled", actor_ref)
        _event(row, step, "clinic", actor_ref)
        _audit(actor_ref, f"exchange.{step}", row)
        return {**clinic_dict(row), "changed": True}


# ------------------------------------------------ who takes the next step (GHE-13 T-57, DEV-610)
FOLLOWUP = "followup_accepted"


def _followup_by(r: ExchangeRequest) -> str:
    """The clinician who took on the next step after the CURRENT review, or "". A correction or a
    withdrawal makes an earlier acceptance count for nothing: it was about another result."""
    if (r.state != State.REVIEWED or r.needs_rereview or r.withdrawn_at is not None
            or r.reviewed_at is None):
        return ""
    found = ExchangeEvent.objects.filter(
        request=r, what=FOLLOWUP, created_at__gte=r.reviewed_at, **_scope()
    ).order_by("-seq").values_list("actor_ref", flat=True).first()
    return found or ""


def accept_followup(*, request_ref: str, tenant_ref: str, actor_ref: str) -> dict[str, Any]:
    """A clinician of the sending clinic takes on what happens next with a reviewed result. Kept
    as a step in the request's own history; reviewing is not the same as taking it on."""
    with transaction.atomic():
        row = (
            ExchangeRequest.objects.select_for_update()
            .filter(public_id=request_ref, from_tenant_ref=tenant_ref, **_scope())
            .first()
        )
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if (row.state != State.REVIEWED or row.needs_rereview or row.withdrawn_at is not None
                or row.dispute_state in ("open", "not_theirs")):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if _followup_by(row):
            return {**clinic_dict(row), "changed": False}
        _event(row, FOLLOWUP, "clinic", actor_ref)
        _audit(actor_ref, "exchange.followup_accepted", row)
        return {**clinic_dict(row), "changed": True}


def announce_reviewed(*, request_ref: str, person_ref: str, kind: str) -> None:
    """Tell the clinic's own space that a doctor reviewed a result, so the patient can be told
    (DEV-166). Runs with the CLINIC's tenant bound and inside its transaction: references only."""
    emit(
        event_type="exchange.reviewed.v1",
        aggregate_type="exchange_request",
        aggregate_ref=request_ref,
        payload={"request_ref": request_ref, "person_ref": person_ref, "kind": kind},
    )


def announce_consent_needed(*, request_ref: str, person_ref: str, kind: str) -> None:
    """Tell the clinic's own space that a request is waiting for the patient's agreement, so the
    patient can be told (DEV-302). Runs with the CLINIC's tenant bound, inside its transaction:
    references only."""
    emit(
        event_type="exchange.consent_needed.v1",
        aggregate_type="exchange_request",
        aggregate_ref=request_ref,
        payload={"request_ref": request_ref, "person_ref": person_ref, "kind": kind},
    )


def partner_step(
    *,
    request_ref: str,
    tenant_ref: str,
    step: str,
    actor_ref: str,
    note: Any = "",
    result_ref: Any = "",
    summary: Any = None,
    flag: Any = None,
    clock: Clock | None = None,
    values: Any = None,
    preliminary: bool = False,
    order_ref: Any = None,
    patient_birth_date: Any = None,
    checked: bool = False,
    fulfilment: Any = None,
    received_at: Any = None,
    issued_at: dt.datetime | None = None,
    source: Any = None,
) -> dict[str, Any]:
    if step == "withdraw":
        return _withdraw(request_ref=request_ref, tenant_ref=tenant_ref, actor_ref=actor_ref,
                         note=note)
    if step not in PARTNER_STEPS:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    allowed_from, target = PARTNER_STEPS[step]
    note = (note or "").strip() if isinstance(note, str) else ""
    if step == "decline" and not 3 <= len(note) <= 200:
        raise _bad("note")
    if step == "deliver" and (not isinstance(result_ref, str) or not _RESULT.match(result_ref)):
        raise _bad("result_ref")
    clean_summary = ""
    if step == "deliver" and summary not in (None, ""):
        clean_summary = _clean_summary(summary)
        if flag not in ResultFlag.values:
            raise _bad("flag")  # a summary always comes with the lab's rating
    elif step == "deliver" and flag not in (None, ""):
        if flag not in ResultFlag.values:
            raise _bad("flag")
    clean_values = _clean_values(values) if step == "deliver" else []
    if clean_values and flag not in ResultFlag.values:
        raise _bad("flag")  # values always come with the lab's overall rating
    now = utc_now(clock)
    with transaction.atomic():
        row = (
            ExchangeRequest.objects.select_for_update()
            .filter(public_id=request_ref, to_tenant_ref=tenant_ref, **_scope())
            .first()
        )
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state == target:
            return {**partner_dict(row), "changed": False}
        if step != "decline" and consent_of(row) != Consent.GRANTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)  # no agreement from the patient (DEV-175)
        if row.on_hold_at is not None or row.state not in allowed_from:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if step == "deliver" and row.kind == Kind.PHARMACY_REQUEST and fulfilment not in FULFILMENT:
            raise _bad("fulfilment")       # DEV-385: the pharmacy says what it did, always
        if step == "deliver" and not checked:
            mismatch = _mismatch(row, order_ref, patient_birth_date)
            if mismatch:                 # DEV-377: held, reaches nobody, nobody is told
                _hold(row, mismatch, actor_ref, {
                    "result_ref": result_ref, "summary": clean_summary, "flag": flag or "",
                    "values": clean_values, "preliminary": bool(preliminary),
                    "source": _clean_source(source, actor_ref)})
                return {**partner_dict(row), "changed": False, "held": True}
        row.state = target
        row.responded_by_ref = actor_ref
        if step == "accept":
            row.accepted_at = now
        if step == "decline":
            row.decision_note = note
        if step == "deliver":
            row.result_ref, row.result_at = result_ref, now
            row.result_received_at = received_at or now
            row.result_issued_at = issued_at                     # T-37 (DEV-839)
            row.result_source = _clean_source(source, actor_ref)  # T-30 (DEV-852)
            row.result_flag = str(flag or "")
            row.result_version = 1
            row.result_preliminary = bool(preliminary)
            row.result_values_enc = _seal_values(row, clean_values)
            if row.kind == Kind.PHARMACY_REQUEST:
                row.fulfilment = str(fulfilment)
            if clean_summary:
                row.result_summary_enc = encrypt(
                    clean_summary,
                    tenant_id=require_context().tenant_id,
                    context=f"exchange:{row.public_id}:result",
                )
        row.entity_version += 1
        row.save()
        if step == "deliver":
            _close_held(row, "delivered", actor_ref)
        _event(row, step, "partner", actor_ref)
        _audit(actor_ref, f"exchange.{step}", row)
        return {**partner_dict(row), "changed": True}


def history(*, request_ref: str, tenant_ref: str) -> list[dict[str, Any]]:
    """The steps of a request, for either party to it. Who did it is shown as a side, not a name."""
    row = ExchangeRequest.objects.filter(public_id=request_ref, **_scope()).first()
    if row is None or tenant_ref not in (row.from_tenant_ref, row.to_tenant_ref):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    events = ExchangeEvent.objects.filter(request=row, **_scope()).order_by("seq")
    return [{"what": e.what, "side": e.side, "at": e.created_at.isoformat()} for e in events]


def partner_counts(tenant_ref: str) -> dict[str, int]:
    base = ExchangeRequest.objects.filter(to_tenant_ref=tenant_ref, **_scope())
    return {
        "new": base.filter(state=State.REQUESTED).count(),
        "in_progress": base.filter(state__in=(State.ACCEPTED, State.IN_PROGRESS)).count(),
        "delivered": base.filter(state__in=(State.RESULT_AVAILABLE, State.REVIEWED)).count(),
    }


def clinic_counts(tenant_ref: str, actor_ref: str = "") -> dict[str, int]:
    base = ExchangeRequest.objects.filter(from_tenant_ref=tenant_ref, **_scope())
    return {
        "waiting": base.filter(
            state__in=(State.REQUESTED, State.ACCEPTED, State.IN_PROGRESS)
        ).count(),
        "to_review": base.filter(state=State.RESULT_AVAILABLE).count(),
        "on_hold": base.filter(on_hold_at__isnull=False, state__in=OPEN_STATES).count(),
        "escalated": base.filter(on_hold_escalated_at__isnull=False, state__in=OPEN_STATES).count(),
        "critical_overdue": base.filter(
            critical_reminded_at__isnull=False, state=State.RESULT_AVAILABLE,
            result_flag=ResultFlag.CRITICAL,
        ).count(),
        "on_hold_mine": base.filter(
            on_hold_at__isnull=False, state__in=OPEN_STATES, on_hold_owner_ref=actor_ref
        ).count()
        if actor_ref
        else 0,
    }


def unreviewed(tenant_ref: str) -> list[tuple[str, str]]:
    """(request, who ordered it) for each of this clinic's results nobody has reviewed. Call with
    the platform tenant bound (DEV-588)."""
    rows = ExchangeRequest.objects.filter(
        from_tenant_ref=tenant_ref, state=State.RESULT_AVAILABLE, **_scope())
    return list(rows.order_by("created_at").values_list("public_id", "created_by_ref")[:200])


def role_for(kind: str) -> str:
    return KIND_ROLE[Kind(kind)]


OPEN_STATES = (State.REQUESTED, State.ACCEPTED, State.IN_PROGRESS)


def open_count_for(customer_ref: str) -> int:
    """How many requests are still open between this customer and anyone else (H-05, DEV-193).
    Call with the platform tenant bound, where the requests live."""
    return ExchangeRequest.objects.filter(
        Q(from_tenant_ref=customer_ref) | Q(to_tenant_ref=customer_ref),
        state__in=OPEN_STATES,
        **_scope(),
    ).count()


def hold_open_for(customer_ref: str, *, actor_ref: str, clock: Clock | None = None) -> int:
    """A customer was suspended: every request still open between it and someone else is put on
    hold, so the other side sees it and a person there decides (cancel, or wait). Runs inside the
    suspension's own transaction. Returns how many were held."""
    held = 0
    rows = ExchangeRequest.objects.select_for_update().filter(
        Q(from_tenant_ref=customer_ref) | Q(to_tenant_ref=customer_ref),
        state__in=OPEN_STATES,
        on_hold_at__isnull=True,
        **_scope(),
    )
    for row in rows:
        row.on_hold_at = utc_now(clock)
        # the partner went away: the person who sent it must decide (cancel, or wait)
        row.on_hold_owner_ref = row.created_by_ref if row.to_tenant_ref == customer_ref else ""
        row.entity_version += 1
        row.save(update_fields=["on_hold_at", "on_hold_owner_ref", "entity_version", "updated_at"])
        _event(row, "on_hold", "platform", actor_ref)
        _audit(actor_ref, "exchange.on_hold", row)
        held += 1
    return held


def release_open_for(customer_ref: str, *, actor_ref: str) -> int:
    """The customer was reinstated: requests held because of it carry on, except between a clinic
    and a partner it has disconnected (DEV-857): those wait for the clinic to reconnect."""
    rows = ExchangeRequest.objects.select_for_update().filter(
        Q(from_tenant_ref=customer_ref) | Q(to_tenant_ref=customer_ref),
        on_hold_at__isnull=False,
        **_scope(),
    )
    return _release(
        [r for r in rows if not is_disconnected(r.from_tenant_ref, r.to_tenant_ref)], actor_ref)


def _release(rows: list[ExchangeRequest], actor_ref: str) -> int:
    freed = 0
    for row in rows:
        row.on_hold_at, row.on_hold_owner_ref = None, ""
        row.on_hold_escalated_at = None
        row.entity_version += 1
        row.save(
            update_fields=[
                "on_hold_at",
                "on_hold_owner_ref",
                "on_hold_escalated_at",
                "entity_version",
                "updated_at",
            ]
        )
        _event(row, "released", "platform", actor_ref)
        _audit(actor_ref, "exchange.released", row)
        freed += 1
    return freed


# ------------------------------------------------ one clinic ends one connection (T-39, DEV-857)
def is_disconnected(clinic_ref: str, partner_ref: str) -> bool:
    return ExchangeDisconnection.objects.filter(
        clinic_tenant_ref=clinic_ref, partner_tenant_ref=partner_ref, reconnected_at__isnull=True,
        **_scope()
    ).exists()


def disconnected_partners(clinic_ref: str) -> set[str]:
    return set(
        ExchangeDisconnection.objects.filter(
            clinic_tenant_ref=clinic_ref, reconnected_at__isnull=True, **_scope()
        ).values_list("partner_tenant_ref", flat=True)
    )


def disconnect(
    *, clinic_ref: str, partner_ref: str, reason: Any, actor_ref: str, clock: Clock | None = None
) -> dict[str, Any]:
    """A clinic stops working with one partner (T-39, DEV-857). New requests to it are refused;
    each request still open between them is put on hold and assigned to the person who sent it,
    who decides (cancel, or wait for a reconnection), and it is escalated to the administrator
    after HOLD_ESCALATE_DAYS. Nothing is cancelled for them and nothing is deleted. Doing it again
    changes nothing. Call with the platform tenant bound. Returns {partner, held}."""
    text = " ".join(str(reason or "").split())
    if not 5 <= len(text) <= 200 or contains_nhs_number(text):
        raise _bad("reason")
    with transaction.atomic():
        if is_disconnected(clinic_ref, partner_ref):
            return {"partner": partner_ref, "disconnected": True, "held": 0}
        ExchangeDisconnection.objects.create(
            clinic_tenant_ref=clinic_ref, partner_tenant_ref=partner_ref, reason=text,
            disconnected_by_ref=actor_ref)
        held = 0
        rows = ExchangeRequest.objects.select_for_update().filter(
            from_tenant_ref=clinic_ref, to_tenant_ref=partner_ref, state__in=OPEN_STATES,
            **_scope())
        for row in rows:
            if row.on_hold_at is None:
                row.on_hold_at = utc_now(clock)
            row.on_hold_owner_ref = row.created_by_ref         # the sender decides
            row.entity_version += 1
            row.save(update_fields=["on_hold_at", "on_hold_owner_ref", "entity_version",
                                    "updated_at"])
            _event(row, "on_hold", "clinic", actor_ref)
            _audit(actor_ref, "exchange.on_hold", row)
            held += 1
    return {"partner": partner_ref, "disconnected": True, "held": held}


def reconnect(
    *, clinic_ref: str, partner_ref: str, actor_ref: str, partner_active: bool,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """The clinic works with the partner again: held requests between them carry on, unless the
    partner is itself suspended (then they wait for its reinstatement). Call with the platform
    tenant bound."""
    with transaction.atomic():
        row = ExchangeDisconnection.objects.select_for_update().filter(
            clinic_tenant_ref=clinic_ref, partner_tenant_ref=partner_ref,
            reconnected_at__isnull=True, **_scope()).first()
        if row is None:
            return {"partner": partner_ref, "disconnected": False, "released": 0}
        row.reconnected_at, row.reconnected_by_ref = utc_now(clock), actor_ref
        row.entity_version += 1
        row.save(update_fields=["reconnected_at", "reconnected_by_ref", "entity_version",
                                "updated_at"])
        released = 0
        if partner_active:
            rows = ExchangeRequest.objects.select_for_update().filter(
                from_tenant_ref=clinic_ref, to_tenant_ref=partner_ref,
                on_hold_at__isnull=False, **_scope())
            released = _release(list(rows), actor_ref)
    return {"partner": partner_ref, "disconnected": False, "released": released}


# ------------------------------------------------ the patient's agreement (DEV-175)
def consent_request(request_ref: str, tenant_ref: str) -> ExchangeRequest:
    row = (
        ExchangeRequest.objects.select_for_update()
        .filter(public_id=request_ref, from_tenant_ref=tenant_ref, **_scope())
        .first()
    )
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return row


def grant_consent(
    *,
    request_ref: str,
    tenant_ref: str,
    actor_ref: str,
    name: str,
    birth_date: str,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """The patient agrees to tell the partner their name and birth date for THIS order, for a
    limited time. Needs an open request; a lapsed agreement can be given again."""
    if not name:
        raise _bad("profile")
    now = utc_now(clock)
    with transaction.atomic():
        row = consent_request(request_ref, tenant_ref)
        if row.state not in OPEN_STATES:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if consent_of(row) == Consent.GRANTED:
            return patient_dict(row)
        if consent_of(row) not in (Consent.PENDING, "expired"):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.on_hold_at is not None:        # AT34 (DEV-608): nothing is shared while on hold
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["on_hold"])
        ctx = require_context()
        row.shared_identity_enc = encrypt(
            json.dumps({"name": name, "birth_date": birth_date}),
            tenant_id=ctx.tenant_id,
            context=f"exchange:{row.public_id}:identity",
        )
        row.consent_state, row.consent_by_ref = Consent.GRANTED, actor_ref
        row.consent_at, row.consent_expires_at = now, now + timedelta(days=CONSENT_DAYS)
        row.entity_version += 1
        row.save()
        _event(row, "consent_granted", "patient", actor_ref)
        _audit(actor_ref, "exchange.consent_granted", row)
        return patient_dict(row)


def decline_consent(*, request_ref: str, tenant_ref: str, actor_ref: str) -> dict[str, Any]:
    """The patient says no: nothing is shared and the request is cancelled."""
    with transaction.atomic():
        row = consent_request(request_ref, tenant_ref)
        if row.consent_state == Consent.DECLINED:
            return patient_dict(row)
        if row.consent_state != Consent.PENDING or row.state not in OPEN_STATES:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.consent_state, row.consent_by_ref = Consent.DECLINED, actor_ref
        row.state = State.CANCELLED
        row.entity_version += 1
        row.save()
        _event(row, "consent_declined", "patient", actor_ref)
        _audit(actor_ref, "exchange.consent_declined", row)
        return patient_dict(row)


def withdraw_consent(*, request_ref: str, tenant_ref: str, actor_ref: str) -> dict[str, Any]:
    """The patient takes the agreement back: what was shared is erased at once, and an order the
    partner has not finished is cancelled."""
    with transaction.atomic():
        row = consent_request(request_ref, tenant_ref)
        if row.consent_state == Consent.WITHDRAWN:
            return patient_dict(row)
        if row.consent_state != Consent.GRANTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.consent_state = Consent.WITHDRAWN
        row.shared_identity_enc = ""
        if row.state in OPEN_STATES:
            row.state = State.CANCELLED
        row.entity_version += 1
        row.save()
        if row.state == State.CANCELLED:
            _close_held(row, "cancelled", actor_ref)
        _event(row, "consent_withdrawn", "patient", actor_ref)
        _audit(actor_ref, "exchange.consent_withdrawn", row)
        return patient_dict(row)


def erase_expired_identities(clock: Clock | None = None) -> int:
    """Erase the name and birth date of every agreement that has run out (DEV-301). Hiding it was
    already immediate; this removes the stored copy. Call with the platform tenant bound."""
    now = utc_now(clock)
    ids = list(
        ExchangeRequest.objects.filter(
            consent_state=Consent.GRANTED, consent_expires_at__lte=now, **_scope()
        )
        .exclude(shared_identity_enc="")
        .values_list("id", flat=True)
    )
    for row_id in ids:
        with transaction.atomic():
            row = ExchangeRequest.objects.select_for_update().get(id=row_id)
            row.shared_identity_enc = ""
            row.entity_version += 1
            row.save(update_fields=["shared_identity_enc", "entity_version", "updated_at"])
            _event(row, "identity_erased", "platform", "system")
            _audit("system", "exchange.identity_erased", row)
    return len(ids)


def escalate_old_holds(clock: Clock | None = None) -> int:
    """A request held for HOLD_ESCALATE_DAYS without being cancelled or released is escalated to
    the clinic's administrator (DEV-303): it shows on the administrator's home screen whoever
    sent it. Call with the platform tenant bound. Each request is escalated once."""
    cutoff = utc_now(clock) - timedelta(days=HOLD_ESCALATE_DAYS)
    ids = list(
        ExchangeRequest.objects.filter(
            on_hold_at__lte=cutoff,
            on_hold_escalated_at__isnull=True,
            state__in=OPEN_STATES,
            **_scope(),
        ).values_list("id", flat=True)
    )
    for row_id in ids:
        with transaction.atomic():
            row = ExchangeRequest.objects.select_for_update().get(id=row_id)
            row.on_hold_escalated_at = utc_now(clock)
            row.entity_version += 1
            row.save(update_fields=["on_hold_escalated_at", "entity_version", "updated_at"])
            _event(row, "hold_escalated", "platform", "system")
            _audit("system", "exchange.hold_escalated", row)
    return len(ids)


def critical_overdue(row: ExchangeRequest) -> bool:
    """Has this CRITICAL result been chased and still not been reviewed (T-59, DEV-853)?"""
    return (
        row.critical_reminded_at is not None
        and row.state == State.RESULT_AVAILABLE
        and row.result_flag == ResultFlag.CRITICAL
    )


def chase_unreviewed_critical(clock: Clock | None = None) -> list[dict[str, str]]:
    """CRITICAL results that nobody has reviewed CRITICAL_REMIND_MINUTES after they arrived (T-59,
    DEV-853). Each is marked once per version, recorded and audited, and returned as {request,
    clinic, orderer} so the caller can alert the person who ordered it again through our own
    channels. A partner's message never stands in for that alert. Call with the platform tenant
    bound."""
    cutoff = utc_now(clock) - timedelta(minutes=CRITICAL_REMIND_MINUTES)
    ids = list(
        ExchangeRequest.objects.filter(
            result_flag=ResultFlag.CRITICAL,
            state=State.RESULT_AVAILABLE,
            result_at__lte=cutoff,
            critical_reminded_at__isnull=True,
            on_hold_at__isnull=True,
            withdrawn_at__isnull=True,       # withdrawn, held or disputed: cannot be reviewed
            **_scope(),
        ).exclude(dispute_state="open").values_list("id", flat=True)
    )
    chased: list[dict[str, str]] = []
    for row_id in ids:
        with transaction.atomic():
            row = ExchangeRequest.objects.select_for_update().get(id=row_id)
            if row.critical_reminded_at is not None or row.state != State.RESULT_AVAILABLE:
                continue                                   # reviewed or chased meanwhile
            row.critical_reminded_at = utc_now(clock)
            row.entity_version += 1
            row.save(update_fields=["critical_reminded_at", "entity_version", "updated_at"])
            _event(row, "critical_reminder", "platform", "system")
            _audit("system", "exchange.critical_reminder", row)
            chased.append({"request": row.public_id, "clinic": row.from_tenant_ref,
                           "orderer": row.created_by_ref})
    return chased


def escalate_unreviewed_critical(clock: Clock | None = None) -> list[dict[str, str]]:
    """The second chase (DEV-829): CRITICAL results still unreviewed CRITICAL_ESCALATE_MINUTES
    after the first chase. Each is marked once per version, recorded and audited, and returned as
    {request, clinic, orderer, partner} so the caller can tell the clinic's doctors on duty for
    that partner and its administrators. Call with the platform tenant bound."""
    cutoff = utc_now(clock) - timedelta(minutes=CRITICAL_ESCALATE_MINUTES)
    ids = list(
        ExchangeRequest.objects.filter(
            result_flag=ResultFlag.CRITICAL,
            state=State.RESULT_AVAILABLE,
            critical_reminded_at__lte=cutoff,
            critical_escalated_at__isnull=True,
            on_hold_at__isnull=True,
            withdrawn_at__isnull=True,
            **_scope(),
        ).exclude(dispute_state="open").values_list("id", flat=True)
    )
    escalated: list[dict[str, str]] = []
    for row_id in ids:
        with transaction.atomic():
            row = ExchangeRequest.objects.select_for_update().get(id=row_id)
            if row.critical_escalated_at is not None or row.state != State.RESULT_AVAILABLE:
                continue                                   # reviewed or escalated meanwhile
            row.critical_escalated_at = utc_now(clock)
            row.entity_version += 1
            row.save(update_fields=["critical_escalated_at", "entity_version", "updated_at"])
            _event(row, "critical_escalated", "platform", "system")
            _audit("system", "exchange.critical_escalated", row)
            escalated.append({"request": row.public_id, "clinic": row.from_tenant_ref,
                              "orderer": row.created_by_ref, "partner": row.to_tenant_ref})
    return escalated


def _mismatch(row: ExchangeRequest, order_ref: Any, birth_date: Any) -> str:
    """Does what the partner says about the order or the patient disagree with the request? Only
    what the partner states is compared; saying nothing is not a mismatch."""
    if order_ref not in (None, "") and str(order_ref).strip() != row.subject_token:
        return "order_mismatch"
    if birth_date not in (None, ""):
        known = shared_identity(row)
        if known and known.get("birth_date") and str(birth_date).strip() != known["birth_date"]:
            return "patient_mismatch"
    return ""


def birth_date_differs(request_ref: str, birth_date: str) -> bool:
    """Is this another date of birth than the one the patient agreed to share for this order?
    False when there is nothing to compare. For a lab system's message (DEV-583). Call with the
    platform tenant bound."""
    row = ExchangeRequest.objects.filter(public_id=request_ref, **_scope()).first()
    return row is not None and _mismatch(row, None, birth_date) == "patient_mismatch"


def _held_context(row: HeldResult) -> str:
    return f"exchange:{row.request.public_id}:held:{row.public_id}"


_OPEN_HELD = (HeldStatus.HELD, HeldStatus.RELEASE_PROPOSED)
CLOSED_SHOWN_DAYS = 7


def _close_held(req: ExchangeRequest, why: str, actor: str) -> None:
    """What is still held for this request is out of date: nobody may release it any more
    (DEV-584). It stays on record. The caller holds the lock on the request."""
    for h in HeldResult.objects.select_for_update().filter(
            request=req, status__in=_OPEN_HELD, **_scope()):
        h.status, h.note, h.decided_by_ref = HeldStatus.CLOSED, why, actor
        h.entity_version += 1
        h.save()
        _audit(actor, f"exchange.held_closed_{why}", req)


def _same_held(h: HeldResult, reason: str, payload: dict[str, Any]) -> bool:
    """The same result again, whichever message it came in (its source is not compared)."""
    def content(p: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in p.items() if k != "source"}

    try:
        return h.reason == reason and content(_held_payload(h)) == content(
            json.loads(json.dumps(payload)))
    except CryptoError:
        return False


def _hold(req: ExchangeRequest, reason: str, actor: str, payload: dict[str, Any]) -> None:
    """One request has at most one result waiting: the same one sent again adds nothing, and a
    different one takes the older one's place (DEV-584)."""
    if any(_same_held(h, reason, payload) for h in HeldResult.objects.select_related(
            "request").filter(request=req, status__in=_OPEN_HELD, **_scope())):
        return
    _close_held(req, "newer", actor)
    row = HeldResult(request=req, reason=reason, payload_enc="", delivered_by_ref=actor,
                     **_scope())
    row.payload_enc = encrypt(json.dumps(payload), tenant_id=req.tenant_id,
                              context=_held_context(row))
    row.save()
    _audit(actor, f"exchange.result_held_{reason}", req)


def _last_held(r: ExchangeRequest) -> dict[str, Any] | None:
    found = r.held.exclude(status=HeldStatus.CLOSED).order_by("-created_at").first()
    if found is None:
        return None
    return {"status": found.status, "reason": found.reason, "note": found.note}


def _held_payload(h: HeldResult) -> dict[str, Any]:
    """What the partner sent, as it will be filed if released."""
    return dict(json.loads(decrypt(h.payload_enc, tenant_id=h.request.tenant_id,
                                   context=_held_context(h))))


def _is_correction(h: HeldResult) -> bool:
    try:
        return "correction" in _held_payload(h)
    except CryptoError:
        return False


def held_dict(h: HeldResult) -> dict[str, Any]:
    r = h.request
    return {"id": h.public_id, "request": r.public_id, "ref_no": r.ref_no, "token": r.subject_token,
            "label": r.label, "partner": r.to_name, "patient": r.person_ref, "reason": h.reason,
            "status": h.status, "proposed_by": h.proposed_by_ref, "note": h.note,
            "is_correction": _is_correction(h), "replaces": _replaced_count(h),
            "created_at": h.created_at.isoformat()}


def _replaced_count(h: HeldResult) -> int:
    """How many earlier held results this one took the place of, since the last filed result."""
    earlier = h.request.held.filter(status=HeldStatus.CLOSED, note="newer")
    if h.request.result_at is not None:
        earlier = earlier.filter(created_at__gt=h.request.result_at)
    return earlier.count()


def list_closed_held(tenant_ref: str, clock: Clock | None = None) -> list[dict[str, Any]]:
    """Held results the clinic no longer has to decide, closed in the last week because the
    request moved on (DEV-584). Platform tenant bound."""
    rows = HeldResult.objects.select_related("request").filter(
        request__from_tenant_ref=tenant_ref, status=HeldStatus.CLOSED,
        updated_at__gte=utc_now(clock) - timedelta(days=CLOSED_SHOWN_DAYS),
        **_scope()).exclude(note="newer").order_by("-updated_at")
    return [{"id": h.public_id, "ref_no": h.request.ref_no, "token": h.request.subject_token,
             "label": h.request.label, "partner": h.request.to_name, "why": h.note,
             "closed_at": h.updated_at.isoformat()} for h in rows[:20]]


def _out_of_date(h: HeldResult) -> bool:
    """Has the request moved on since this was held? Covers entries held before DEV-584."""
    r = h.request
    return r.state == State.CANCELLED or any(
        at is not None and at > h.created_at for at in (r.result_at, r.withdrawn_at))


def list_held(tenant_ref: str) -> list[dict[str, Any]]:
    """The results held for this clinic (DEV-377), waiting for a person. Platform tenant bound."""
    rows = HeldResult.objects.select_related("request").filter(
        request__from_tenant_ref=tenant_ref, status__in=(HeldStatus.HELD,
                                                          HeldStatus.RELEASE_PROPOSED),
        **_scope()).order_by("created_at")
    return [held_dict(h) for h in rows[:200]]


def decide_held(*, held_ref: str, tenant_ref: str, step: str, actor_ref: str,
                note: Any = "") -> dict[str, Any]:
    """propose | confirm | reject. Releasing needs two different people: one proposes, another
    confirms; confirming files the result exactly as the partner sent it. Rejecting sends it back
    to the partner with a reason (3 to 200 characters)."""
    if step not in ("propose", "confirm", "reject"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    words = " ".join(note.split()) if isinstance(note, str) else ""
    with transaction.atomic():
        # The request first, then what is held for it: the same order as a partner's delivery.
        ExchangeRequest.objects.select_for_update().filter(
            pk__in=HeldResult.objects.filter(public_id=held_ref, **_scope()).values("request_id"),
            from_tenant_ref=tenant_ref, **_scope()).first()
        h = HeldResult.objects.select_for_update().select_related("request").filter(
            public_id=held_ref, request__from_tenant_ref=tenant_ref, **_scope()).first()
        if h is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if step == "reject":
            if h.status not in (HeldStatus.HELD, HeldStatus.RELEASE_PROPOSED):
                raise ZoikoError(ErrorCode.CONFLICT_VERSION)
            if not 3 <= len(words) <= 200:
                raise _bad("note")
            h.status, h.decided_by_ref, h.note = HeldStatus.REJECTED, actor_ref, words
        elif step == "propose":
            if h.status != HeldStatus.HELD:
                raise ZoikoError(ErrorCode.CONFLICT_VERSION)
            h.status, h.proposed_by_ref, h.note = HeldStatus.RELEASE_PROPOSED, actor_ref, words
        else:
            if h.status != HeldStatus.RELEASE_PROPOSED:
                raise ZoikoError(ErrorCode.CONFLICT_VERSION)
            if h.proposed_by_ref == actor_ref:
                raise ZoikoError(ErrorCode.POLICY_DENIED)        # a second person, always
            if _out_of_date(h):
                raise ZoikoError(ErrorCode.CONFLICT_VERSION)
            # no longer waiting, so filing it does not close it with the others
            HeldResult.objects.filter(pk=h.pk, **_scope()).update(status=HeldStatus.RELEASED)
            payload = _held_payload(h)
            filed: dict[str, Any] = {
                "request_ref": h.request.public_id, "tenant_ref": h.request.to_tenant_ref,
                "actor_ref": h.delivered_by_ref, "result_ref": payload["result_ref"],
                "summary": payload["summary"] or None, "flag": payload["flag"] or None,
                "values": payload["values"] or None,
                "preliminary": bool(payload.get("preliminary")), "checked": True,
                "received_at": h.created_at, "source": payload.get("source")}
            if "correction" in payload:                     # DEV-581: filed as a new version
                correct_result(correction=payload["correction"], **filed)
            else:
                partner_step(step="deliver", **filed)
            h.status, h.decided_by_ref = HeldStatus.RELEASED, actor_ref
        h.entity_version += 1
        h.save()
        _audit(actor_ref, f"exchange.held_{step}", h.request)
        return {**held_dict(h), "partner_ref": h.request.to_tenant_ref}


def _withdraw(*, request_ref: str, tenant_ref: str, actor_ref: str, note: Any) -> dict[str, Any]:
    """The partner withdraws a report it delivered (DEV-377): the patient no longer sees it and
    the doctor sees that it was withdrawn and why."""
    words = " ".join(note.split()) if isinstance(note, str) else ""
    if not 3 <= len(words) <= 200:
        raise _bad("note")
    with transaction.atomic():
        row = ExchangeRequest.objects.select_for_update().filter(
            public_id=request_ref, to_tenant_ref=tenant_ref, **_scope()).first()
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state not in (State.RESULT_AVAILABLE, State.REVIEWED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.withdrawn_at is not None:
            return {**partner_dict(row), "changed": False}
        row.withdrawn_at, row.withdrawn_reason = utc_now(), words
        row.entity_version += 1
        row.save()
        _close_held(row, "withdrawn", actor_ref)
        _event(row, "withdraw", "partner", actor_ref)
        _audit(actor_ref, "exchange.result_withdrawn", row)
        return {**partner_dict(row), "changed": True}


def read_result(*, request_ref: str, tenant_ref: str, actor_ref: str) -> dict[str, Any]:
    """The lab's summary and rating for a delivered result, for the ordering clinic. The caller
    has checked that this is a treating doctor of that patient. Every read is audited, without the
    text. A result with no summary has nothing to open."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref, from_tenant_ref=tenant_ref, **_scope()
    ).first()
    if row is None or row.state not in (State.RESULT_AVAILABLE, State.REVIEWED):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if not row.result_summary_enc and not row.result_values_enc:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    try:
        text = decrypt(
            row.result_summary_enc,
            tenant_id=row.tenant_id,
            context=f"exchange:{row.public_id}:result",
        ) if row.result_summary_enc else ""
    except CryptoError:
        text = ""
    _audit(actor_ref, "exchange.result_read", row)
    return {
        "id": row.public_id,
        "flag": row.result_flag,
        "summary": text,
        "result_ref": row.result_ref,
        "delivered_at": row.result_at.isoformat() if row.result_at else None,
        "values": _open_values(row, row.result_values_enc),
        # The reviewing doctor's message for the patient, and the version it is about (DEV-811).
        "patient_message": _open_patient_message(row) or None,
        "patient_message_version": row.patient_message_version,
        "version": row.result_version,
        "correction": row.result_correction or None,
        "preliminary": row.result_preliminary,         # not final: cannot be reviewed (DEV-370)
        "earlier": _earlier_versions(row),
        "source": dict(row.result_source or {}),                         # DEV-852
        "received_at": row.result_received_at.isoformat() if row.result_received_at else None,
        "provenance": _provenance(row),
    }


def _earlier_versions(row: ExchangeRequest) -> list[dict[str, Any]]:
    """The versions a correction replaced, newest first, each exactly as delivered (DEV-325)."""
    out = []
    for v in ExchangeResultVersion.objects.filter(request=row, **_scope()).order_by("-version"):
        try:
            text = decrypt(
                v.summary_enc, tenant_id=row.tenant_id, context=f"exchange:{row.public_id}:result"
            ) if v.summary_enc else ""
        except CryptoError:
            text = ""
        out.append({
            "version": v.version,
            "flag": v.result_flag,
            "summary": text,
            "values": _open_values(row, v.values_enc),
            "result_ref": v.result_ref,
            "correction": v.correction or None,
            "preliminary": v.preliminary,
            "delivered_at": v.delivered_at.isoformat() if v.delivered_at else None,
            "reviewed": v.reviewed_at is not None,
            "replaced_at": v.created_at.isoformat(),
            "source": dict(v.source or {}),                              # DEV-852
            "received_at": v.received_at.isoformat() if v.received_at else None,
        })
    return out


def _already_replaced(row: ExchangeRequest, sent: tuple[Any, ...]) -> bool:
    """Is this exactly a version that a later one has since replaced (GHE-13 T-37)? Then it may be
    an old message arriving late, so a person decides. `sent` is (report number, rating, summary,
    kind of correction, values, preliminary)."""
    for v in ExchangeResultVersion.objects.filter(
            request=row, result_ref=sent[0], result_flag=sent[1], correction=sent[3],
            preliminary=sent[5], **_scope()):
        try:
            text = decrypt(v.summary_enc, tenant_id=row.tenant_id,
                           context=f"exchange:{row.public_id}:result") if v.summary_enc else ""
        except CryptoError:
            continue
        if text == sent[2] and _open_values(row, v.values_enc) == sent[4]:
            return True
    return False


def _provenance(row: ExchangeRequest) -> list[dict[str, Any]]:
    """Every version of the result as a FHIR Provenance, oldest first (T-30, DEV-852): when it
    came, from which partner, in which message, and which version it revises."""
    fid = fhir.to_fhir_id(row.public_id)
    versions = [(v.version, v.received_at or v.delivered_at, v.issued_at, v.source)
                for v in ExchangeResultVersion.objects.filter(
                    request=row, **_scope()).order_by("version")]
    if row.result_version:
        versions.append((row.result_version, row.result_received_at or row.result_at,
                         row.result_issued_at, row.result_source))
    out = []
    for number, received, issued, source in versions:
        src = source or {}
        out.append(fhir.provenance(
            fid, number, recorded=(received or row.created_at).isoformat(),
            source_name=row.to_name, via=str(src.get("via", "")),
            delivery_id=str(src.get("delivery_id", "")), digest=str(src.get("digest", "")),
            issued=issued.isoformat() if issued else ""))
    return out


def correct_result(
    *,
    request_ref: str,
    tenant_ref: str,
    actor_ref: str,
    result_ref: Any,
    summary: Any = None,
    flag: Any = None,
    correction: Any = Correction.CORRECTED,
    clock: Clock | None = None,
    values: Any = None,
    preliminary: bool = False,
    order_ref: Any = None,
    patient_birth_date: Any = None,
    checked: bool = False,
    received_at: Any = None,
    issued_at: dt.datetime | None = None,
    source: Any = None,
) -> dict[str, Any]:
    """The lab sends a later version of a result it already delivered (DEV-325, FHIR step 5). The
    current version is kept as it was (ExchangeResultVersion) and the new one replaces it. The
    result goes back to "result available": a clinician must review the new version, even if the
    old one was reviewed. Sending the same version twice changes nothing. It needs no new
    agreement from the patient: a correction to a result already given must always reach the
    doctor. One that names another order or date of birth is held, like a first result
    (DEV-581): the result already filed stays as it is. Call with the platform tenant bound."""
    if correction not in Correction.values:
        raise _bad("correction")
    if not isinstance(result_ref, str) or not _RESULT.match(result_ref):
        raise _bad("result_ref")
    clean_summary = _clean_summary(summary) if summary not in (None, "") else ""
    clean_values = _clean_values(values)
    if flag not in ResultFlag.values:
        raise _bad("flag")  # a correction always says how the lab now rates the result
    now = utc_now(clock)
    with transaction.atomic():
        row = (
            ExchangeRequest.objects.select_for_update()
            .filter(public_id=request_ref, to_tenant_ref=tenant_ref, **_scope())
            .first()
        )
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state not in (State.RESULT_AVAILABLE, State.REVIEWED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)  # nothing delivered yet to correct
        current = ""
        if row.result_summary_enc:
            try:
                current = decrypt(
                    row.result_summary_enc,
                    tenant_id=row.tenant_id,
                    context=f"exchange:{row.public_id}:result",
                )
            except CryptoError:
                current = ""
        if (row.result_ref, row.result_flag, current, row.result_correction,
                _open_values(row, row.result_values_enc), row.result_preliminary) == (
            result_ref, flag, clean_summary, correction, clean_values, bool(preliminary)
        ):
            return {**partner_dict(row), "changed": False}  # the same correction again
        if older_than_filed(row, issued_at):
            # GHE-13 T-37 (DEV-839): the source issued this version BEFORE the one on file. It
            # arrived late; it never replaces a newer version or a correction. Nothing changes.
            _audit(actor_ref, "exchange.result_older_version", row)
            return {**partner_dict(row), "changed": False, "older": True}
        if not checked:
            mismatch = _mismatch(row, order_ref, patient_birth_date)
            if not mismatch and _already_replaced(
                    row, (result_ref, flag, clean_summary, correction, clean_values,
                          bool(preliminary))):
                mismatch = "older_version"      # T-37: a late copy never undoes a newer one
            if mismatch:
                _hold(row, mismatch, actor_ref, {
                    "correction": str(correction), "result_ref": result_ref,
                    "summary": clean_summary, "flag": flag, "values": clean_values,
                    "preliminary": bool(preliminary), "source": _clean_source(source, actor_ref)})
                return {**partner_dict(row), "changed": False, "held": True}
        ExchangeResultVersion.objects.create(
            request=row,
            version=max(row.result_version, 1),
            result_ref=row.result_ref,
            result_flag=row.result_flag,
            summary_enc=row.result_summary_enc,
            values_enc=row.result_values_enc,
            delivered_at=row.result_at,
            delivered_by_ref=row.responded_by_ref,
            correction=row.result_correction,
            preliminary=row.result_preliminary,
            reviewed_by_ref=row.reviewed_by_ref,
            reviewed_at=row.reviewed_at,
            replaced_by_ref=actor_ref,
            issued_at=row.result_issued_at,
            received_at=row.result_received_at,
            source=dict(row.result_source or {}),     # where the replaced version came from
            **_scope(),
        )
        row.result_version = max(row.result_version, 1) + 1
        row.result_issued_at = issued_at
        row.result_source = _clean_source(source, actor_ref)          # T-30 (DEV-852)
        row.result_correction = correction
        row.result_preliminary = bool(preliminary)
        row.result_ref, row.result_at, row.result_flag = result_ref, now, flag
        row.result_received_at = received_at or now
        row.result_summary_enc = (
            encrypt(
                clean_summary,
                tenant_id=require_context().tenant_id,
                context=f"exchange:{row.public_id}:result",
            )
            if clean_summary
            else ""
        )
        row.result_values_enc = _seal_values(row, clean_values)
        row.state = State.RESULT_AVAILABLE
        if row.reviewed_by_ref:     # maruthi: corrected after a review, so review it again
            row.needs_rereview, row.previous_reviewer_ref = True, row.reviewed_by_ref
        row.withdrawn_at, row.withdrawn_reason = None, ""
        row.reviewed_by_ref, row.reviewed_at, row.reviewed_version = "", None, None
        row.critical_reminded_at = None         # a new version starts its own clock (DEV-853)
        row.critical_escalated_at = None        # ... and its own second chase (DEV-829)
        row.responded_by_ref = actor_ref
        row.entity_version += 1
        row.save()
        _close_held(row, "delivered", actor_ref)
        _event(row, "correct", "partner", actor_ref)
        _audit(actor_ref, "exchange.result_corrected", row)
        return {**partner_dict(row), "changed": True}


SOURCE_VIA = ("fhir", "hl7v2", "partner_app")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_DELIVERY = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def _clean_source(source: Any, actor_ref: str) -> dict[str, str]:
    """Where a version came from (T-30, DEV-852): how it came, who sent it, and for a message the
    delivery id and the SHA-256 of the exact bytes received. Only these fields, only clean values:
    a version typed into the partner app has no message, so no delivery id and no digest."""
    given = source if isinstance(source, dict) else {}
    via = given.get("via") if given.get("via") in SOURCE_VIA else "partner_app"
    out = {"via": str(via), "sender": str(given.get("sender") or actor_ref)[:22]}
    delivery, digest = given.get("delivery_id"), given.get("digest")
    if via != "partner_app" and isinstance(delivery, str) and _DELIVERY.match(delivery):
        out["delivery_id"] = delivery
    if via != "partner_app" and isinstance(digest, str) and _DIGEST.match(digest):
        out["digest"] = digest
    return out


def older_than_filed(row: ExchangeRequest, issued_at: dt.datetime | None) -> bool:
    """Was this version issued by its source before the version on file (T-37, DEV-839)? Only
    when both say when; a source that does not say is judged as before (by content)."""
    return (issued_at is not None and row.result_issued_at is not None
            and issued_at <= row.result_issued_at)


def moved_on(request_ref: str, from_tenant_ref: str, received_at: Any) -> str:
    """Has this clinic's request moved on since a message held at `received_at` arrived? Then the
    message must never be applied (DEV-585): "newer_result", "withdrawn", "cancelled", or "".
    Locks the request until the caller's transaction ends. Call with the platform tenant bound."""
    row = ExchangeRequest.objects.select_for_update().filter(
        public_id=request_ref, from_tenant_ref=from_tenant_ref, **_scope()).first()
    if row is None:
        return ""
    if row.state == State.CANCELLED:
        return "cancelled"
    if row.withdrawn_at is not None and row.withdrawn_at > received_at:
        return "withdrawn"
    filed = row.result_received_at or row.result_at
    return "newer_result" if filed is not None and filed > received_at else ""


def critical_target(*, request_ref: str, tenant_ref: str) -> dict[str, str] | None:
    """For a request delivered to this partner with a CRITICAL rating: the ordering clinic and the
    person who placed the order, so the clinic can alert them (DEV-310). None if it is not
    critical. Call with the platform tenant bound."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref,
        to_tenant_ref=tenant_ref,
        result_flag=ResultFlag.CRITICAL,
        state=State.RESULT_AVAILABLE,
        **_scope(),
    ).first()
    if row is None:
        return None
    return {"clinic": row.from_tenant_ref, "orderer": row.created_by_ref,
            "partner": row.to_tenant_ref}


ORDER_OPERATION = "exchange.order"


def order_to_send(*, request_ref: str, tenant_ref: str) -> dict[str, Any] | None:
    """What goes to the lab's own system once the patient has agreed (DEV-323): references only
    (the request, the clinic's order number, the SNOMED CT code, the kind and urgency, and when the
    agreement was given). None when there is nothing to send: no code, or no current agreement.
    The FHIR ServiceRequest itself is built from these by the adapter at send time
    (`foundation.fhir.service_request`). Call with the platform tenant bound."""
    row = ExchangeRequest.objects.filter(
        public_id=request_ref, from_tenant_ref=tenant_ref, **_scope()
    ).first()
    if (
        row is None
        or not row.order_code
        or consent_of(row) != Consent.GRANTED
        or row.consent_at is None
        or row.state not in OPEN_STATES
    ):
        return None
    return {
        "partner": row.to_tenant_ref,
        "payload": {
            "request_ref": row.public_id,
            "order_no": row.subject_token,
            "order_code": row.order_code,
            "kind": row.kind,
            "urgency": row.urgency,
            "consent_at": row.consent_at.isoformat(),
        },
        "key": f"order-{row.public_id}-{int(row.consent_at.timestamp())}",
    }


def report_number_of_another_patient(request_ref: str, result_ref: str) -> bool:
    """Has this partner already used this report number for somebody else's order (GHE-13 T-27)?
    The same patient may have several orders under one number. Call with the platform tenant
    bound."""
    row = ExchangeRequest.objects.filter(public_id=request_ref, **_scope()).first()
    if row is None:
        return False
    earlier = ExchangeResultVersion.objects.filter(result_ref=result_ref, **_scope())
    used = ExchangeRequest.objects.filter(
        Q(result_ref=result_ref) | Q(pk__in=earlier.values("request_id")),
        to_tenant_ref=row.to_tenant_ref, **_scope())
    return used.exclude(pk=row.pk).exclude(
        from_tenant_ref=row.from_tenant_ref, person_ref=row.person_ref).exists()


def delivery_lookup(request_ref: str) -> dict[str, str] | None:
    """For the FHIR intake (modules/integration/fhir.py): who a request is from and to, and its
    state, so a partner's report can be matched to it. Kept here so no other module reads the
    exchange's tables directly (the import contract). Call with the platform tenant bound: the
    query is scoped to it, so it works under row-level security (DEV-326)."""
    row = ExchangeRequest.objects.filter(public_id=request_ref, **_scope()).first()
    if row is None:
        return None
    return {
        "from_tenant_ref": row.from_tenant_ref,
        "to_tenant_ref": row.to_tenant_ref,
        "person_ref": row.person_ref,
        "state": str(row.state),
        "preliminary": "yes" if row.result_preliminary else "",
        "kind": str(row.kind),                      # GHE-16 TC57 (DEV-450)
        "consent": consent_of(row),
    }



MAX_TREND_POINTS = 100


def value_trend(
    *, person_ref: str, tenant_ref: str, key: Any, actor_ref: str
) -> list[dict[str, Any]]:
    """One measured value across this patient's results at this clinic, oldest first (DEV-339):
    matched by SNOMED CT code, or by name when the value has no code. Only the current version of
    each result counts (a corrected one replaces its earlier version). The caller has checked that
    this is a treating doctor of the patient. Audited once per look. Call with the platform tenant
    bound."""
    if not isinstance(key, str) or not 1 <= len(key.strip()) <= 80:
        raise _bad("key")
    wanted = key.strip().lower()
    rows = ExchangeRequest.objects.filter(
        from_tenant_ref=tenant_ref, person_ref=person_ref,
        state__in=(State.RESULT_AVAILABLE, State.REVIEWED), withdrawn_at__isnull=True,
        **_scope(),
    ).exclude(result_values_enc="").order_by("result_at")      # a withdrawn report: no point
    points: list[dict[str, Any]] = []
    for r in rows:
        for v in _open_values(r, r.result_values_enc):
            code, name = str(v.get("code") or ""), str(v.get("name") or "")
            if code == key.strip() or (not code and name.lower() == wanted):
                points.append({
                    "request": r.public_id, "label": r.label,
                    "at": r.result_at.isoformat() if r.result_at else None,
                    "value": v.get("value"), "unit": v.get("unit") or "",
                    "low": v.get("low"), "high": v.get("high"), "flag": v.get("flag") or "",
                    "reviewed": reviewed_final(r), "version": r.result_version,
                })
    first = rows.first()
    if first is not None:
        _audit(actor_ref, "exchange.trend_read", first)
    return points[-MAX_TREND_POINTS:]


def patient_value_trend(
    *,
    person_ref: str,
    tenant_ref: str,
    key: Any,
    actor_ref: str,
    clock: Clock | None = None,
) -> list[dict[str, Any]]:
    """One measured value across this patient's results at this clinic, oldest first, for the
    patient (DEV-372). Only results whose values are ready for the patient are included
    (_patient_may_see_values: reviewed by a treating doctor, 24h passed, not preliminary). Matched
    by SNOMED CT code or name. Audited once per look. Call with the platform tenant bound."""
    if not isinstance(key, str) or not 1 <= len(key.strip()) <= 80:
        raise _bad("key")
    wanted = key.strip().lower()
    now = utc_now(clock)
    rows = ExchangeRequest.objects.filter(
        from_tenant_ref=tenant_ref, person_ref=person_ref,
        state=State.REVIEWED, **_scope(),
    ).exclude(result_values_enc="").order_by("result_at")
    points: list[dict[str, Any]] = []
    for r in rows:
        if not _patient_may_see_values(r, now):
            continue
        for v in _open_values(r, r.result_values_enc):
            code, name = str(v.get("code") or ""), str(v.get("name") or "")
            if code == key.strip() or (not code and name.lower() == wanted):
                points.append({
                    "request": r.public_id, "label": r.label,
                    "at": r.result_at.isoformat() if r.result_at else None,
                    "value": v.get("value"), "unit": v.get("unit") or "",
                    "low": v.get("low"), "high": v.get("high"), "flag": v.get("flag") or "",
                    "reviewed": True, "version": r.result_version,
                })
    first = rows.first()
    if first is not None:
        _audit(actor_ref, "exchange.patient_trend_read", first)
    return points[-MAX_TREND_POINTS:]




def cancel_open_for_patient(*, person_ref: str, tenant_ref: str, actor_ref: str) -> int:
    """The patient is recorded as having died (DEV-343): the clinic's requests for them that are
    not yet delivered are cancelled, and a name already shared with the partner is erased. A
    delivered result stays as it is. Returns how many were cancelled. Call with the platform
    tenant bound."""
    rows = ExchangeRequest.objects.select_for_update().filter(
        from_tenant_ref=tenant_ref, person_ref=person_ref, state__in=OPEN_STATES, **_scope())
    done = 0
    with transaction.atomic():
        for row in rows:
            row.state = State.CANCELLED
            row.shared_identity_enc = ""
            row.entity_version += 1
            row.save(update_fields=["state", "shared_identity_enc", "entity_version", "updated_at"])
            _close_held(row, "cancelled", actor_ref)
            _event(row, "cancel", "clinic", actor_ref)
            _audit(actor_ref, "exchange.cancel_patient_died", row)
            done += 1
    return done



# ------------------------------------------------------------------ the lab's PDF (DEV-345)
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
MAX_ATTACHMENTS = 5
# Active content a PDF report has no need for, and that can run when the file is opened.
# Whole PDF names only, so a font called /AAAAAB+Arial is not mistaken for /AA.
_ACTIVE_PDF = re.compile(
    rb"/(JavaScript|JS|Launch|EmbeddedFile|OpenAction|AA|RichMedia|XFA)(?![A-Za-z0-9])")
_SAFE_NAME = re.compile(r"[^A-Za-z0-9 ._()-]")


def _attach_context(row: ExchangeRequest) -> str:
    return f"exchange:{row.public_id}:attachment"


def attachment_dict(a: ResultAttachment) -> dict[str, Any]:
    return {
        "id": a.public_id, "filename": a.filename, "size": a.size, "scan": a.scan_state,
        "result_version": a.result_version, "uploaded_at": a.created_at.isoformat(),
    }


def _apply_scan(a: ResultAttachment, data: bytes, clock: Clock | None = None) -> None:
    from foundation import scanner

    verdict = scanner.scan(data)
    if verdict == "pending":
        return
    a.scan_state = ScanState.CLEAN if verdict == "clean" else ScanState.INFECTED
    a.scanned_at = utc_now(clock)
    if a.scan_state == ScanState.INFECTED:
        a.content_enc = ""  # never kept, never opened
    a.entity_version += 1
    a.save(update_fields=["scan_state", "scanned_at", "content_enc", "entity_version",
                          "updated_at"])
    _audit("system", f"exchange.attachment_{a.scan_state}", a.request)


def attach_pdf(
    *, request_ref: str, tenant_ref: str, actor_ref: str, filename: Any, data: bytes,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """The lab attaches its PDF report to a delivered result. A PDF only (checked by its content,
    not its name), at most 5 MB and 5 per result, with no active content. It is scanned at once
    if a scanner is set up; otherwise it waits for the worker. Call with the platform tenant."""
    if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_ATTACHMENT_BYTES:
        raise _bad("file")
    if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
        raise _bad("file")  # not a whole PDF
    if _ACTIVE_PDF.search(data):
        raise _bad("file")  # scripts, launch actions or embedded files: refused
    name = _SAFE_NAME.sub("_", filename.strip())[:100] if isinstance(filename, str) else ""
    if not name.lower().endswith(".pdf"):
        name = (name or "report")[:96] + ".pdf"
    import base64
    import hashlib

    with transaction.atomic():
        row = (ExchangeRequest.objects.select_for_update()
               .filter(public_id=request_ref, to_tenant_ref=tenant_ref, **_scope()).first())
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state not in (State.RESULT_AVAILABLE, State.REVIEWED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)  # attach to a delivered result
        if ResultAttachment.objects.filter(request=row, **_scope()).count() >= MAX_ATTACHMENTS:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        a = ResultAttachment(
            request=row, result_version=max(row.result_version, 1), filename=name,
            size=len(data), sha256=hashlib.sha256(data).hexdigest(), content_enc="",
            uploaded_by_ref=actor_ref, **_scope())
        a.content_enc = encrypt(base64.b64encode(data).decode("ascii"),
                                tenant_id=require_context().tenant_id,
                                context=_attach_context(row))
        a.save()
        _audit(actor_ref, "exchange.attachment_added", row)
        _apply_scan(a, data, clock)
        return attachment_dict(a)


def list_attachments(*, request_ref: str, tenant_ref: str) -> list[dict[str, Any]]:
    """The files on a result, for either party to it (names, sizes and scan state only)."""
    row = ExchangeRequest.objects.filter(public_id=request_ref, **_scope()).first()
    if row is None or tenant_ref not in (row.from_tenant_ref, row.to_tenant_ref):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    rows = ResultAttachment.objects.filter(request=row, **_scope()).order_by("created_at")
    return [attachment_dict(a) for a in rows]


def open_attachment(
    *, request_ref: str, attachment_ref: str, tenant_ref: str, actor_ref: str
) -> tuple[str, bytes]:
    """The file itself, for the ordering clinic's treating doctor (the caller checked that), and
    only once scanned clean. Every opening is audited. Call with the platform tenant bound."""
    import base64

    a = (ResultAttachment.objects.select_related("request")
         .filter(public_id=attachment_ref, request__public_id=request_ref,
                 request__from_tenant_ref=tenant_ref, **_scope()).first())
    if a is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if a.scan_state != ScanState.CLEAN or integrity_flagged("result_attachment", a.public_id):
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)  # not checked yet, a virus, or D-06
    try:
        data = base64.b64decode(decrypt(a.content_enc, tenant_id=a.tenant_id,
                                        context=_attach_context(a.request)))
    except (CryptoError, ValueError):
        raise ZoikoError(ErrorCode.NOT_FOUND) from None
    _audit(actor_ref, "exchange.attachment_opened", a.request)
    return a.filename, data


def check_attachment_hashes() -> tuple[int, int]:
    """D-06 (DEV-745): compare every stored lab report of the bound customer with the hash kept
    when it arrived; one that differs or cannot be read is marked an integrity exception.
    Returns (files checked, files that failed)."""
    import base64
    import hashlib

    checked = failed = 0
    for a in (ResultAttachment.objects.select_related("request").filter(**_scope())
              .exclude(content_enc="").order_by("created_at").iterator()):
        checked += 1
        try:
            data = base64.b64decode(decrypt(a.content_enc, tenant_id=a.tenant_id,
                                            context=_attach_context(a.request)))
            reason = "" if hashlib.sha256(data).hexdigest() == a.sha256 else "hash_differs"
        except (CryptoError, ValueError):
            reason = "unreadable"
        if reason:
            failed += 1
            flag_integrity("result_attachment", a.public_id, reason)
    return checked, failed


def scan_pending_attachments(limit: int = 20, clock: Clock | None = None) -> int:
    """The worker's job: scan files still waiting. Returns how many got a verdict."""
    import base64

    done = 0
    for a in ResultAttachment.objects.select_related("request").filter(
            scan_state=ScanState.PENDING, **_scope()).order_by("created_at")[:limit]:
        try:
            data = base64.b64decode(decrypt(a.content_enc, tenant_id=a.tenant_id,
                                            context=_attach_context(a.request)))
        except (CryptoError, ValueError):
            continue
        with transaction.atomic():
            _apply_scan(a, data, clock)
        done += a.scan_state != ScanState.PENDING
    return done
