"""Inbound FHIR intake and quarantine handling (DEV-315, docs/FHIR-DESIGN.md, GHE-13 T-25, T-60).

A partner sends a signed FHIR resource to POST /api/v1/fhir.
Transport signature (HMAC-SHA256), skew, and rate limit are verified before anything in the body
is trusted.

The resource is validated against the pinned FHIR R4 profile (foundation.fhir.validate) BEFORE
anything is stored.

- Valid resources:
  * DiagnosticReport: mapped to exchange.partner_step('deliver') if referencing an existing
    ServiceRequest and patient consent is active.
  * ServiceRequest: validated and acknowledged.
- Invalid or unmappable resources:
  * Stored in FhirQuarantine (encrypted payload, issues list, state='held').
  * Creates NO clinical state: no request moves, no result appears, no one is notified.
  * Clinic staff inspect held messages via the staff app, and can mark them as discarded
    or request resend.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction

from foundation import fhir as fhir_validator
from foundation import pagination
from foundation.cell_context import require_context, tenant_transaction
from foundation.crypto import CryptoError, decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.exchange import api as exchange
from modules.policy import api as policy
from modules.rights import api as rights
from modules.trust import api as trust

from .inbound import (
    _secret_context,
    read_signature,
)
from .models import (
    ClientState,
    FhirQuarantine,
    FhirQuarantineState,
    PartnerClient,
)

# A message may carry a PDF report of up to 5 MB as base64 (DEV-349); the message itself is still
# held to the checker's 256 KB, measured without the PDF.
MAX_FHIR_BYTES = 7_500_000
WRITE = "write:integration"

_RESULT_REF_CLEAN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,39}$")
_OUR_ID = re.compile(r"^[A-Za-z0-9_-]{22}$")                    # foundation.ids.new_public_id
Answer = tuple[int, dict[str, Any], dict[str, str]]


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _quarantine_context(delivery_id: str) -> str:
    return f"integration:fhir_quarantine:{delivery_id}"


def _reply(status: int, **body: Any) -> Answer:
    return status, body, {}


def quarantine_dict(q: FhirQuarantine) -> dict[str, Any]:
    return {
        "public_id": q.public_id,
        "delivery_id": q.delivery_id,
        "partner_label": q.client.label,
        "partner_client_id": q.client.public_id,
        "resource_type": q.resource_type,
        "partner_ref": q.partner_ref,
        "body_digest": q.body_digest,
        "issues": list(q.issues),
        "profile": q.profile,
        "state": q.state,
        "created_at": q.created_at.isoformat(),
        "decided_at": q.decided_at.isoformat() if q.decided_at else None,
        "decided_by": q.decided_by_ref,
        "decision_note": q.decision_note,
    }


def list_quarantined(
    *, state: str | None = None, limit: int = 100, page: pagination.PageRequest | None = None
) -> list[dict[str, Any]]:
    """List quarantined FHIR messages for the current clinic."""
    rows = FhirQuarantine.objects.select_related("client").filter(**_scope())
    if state:
        if state not in FhirQuarantineState.values:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["state"])
        rows = rows.filter(state=state)
    return [quarantine_dict(q) for q in pagination.apply(rows, page, cap=min(limit, 200))]


def quarantine_step(
    *,
    quarantine_ref: str,
    step: str,
    actor_public_id: str,
    decision: policy.Decision,
    organization_ref: str | None,
    note: Any = "",
    clock: Clock | None = None,
) -> dict[str, Any]:
    """A clinic staff member marks a quarantined message as discarded or requests a resend."""
    policy.check_receipt(
        decision,
        actor_public_id=actor_public_id,
        operation=WRITE,
        organization_public_id=organization_ref,
    )
    targets = {
        "discard": FhirQuarantineState.DISCARDED,
        "re-request": FhirQuarantineState.RESEND_REQUESTED,
    }
    if step not in targets:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    clean_note = " ".join(str(note or "").split())
    if clean_note and not (3 <= len(clean_note) <= 300):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])

    with transaction.atomic():
        row = (
            FhirQuarantine.objects.select_for_update()
            .filter(public_id=quarantine_ref, **_scope())
            .first()
        )
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state != FhirQuarantineState.HELD:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)

        row.state = targets[step]
        row.decided_by_ref = actor_public_id
        row.decision_note = clean_note
        row.decided_at = utc_now(clock)
        row.entity_version += 1
        row.save()

        record(
            actor_ref=actor_public_id,
            action=f"integration.fhir_quarantine_{step}",
            object_type="fhir_quarantine",
            object_ref=row.public_id,
            outcome=AuditOutcome.ALLOWED,
        )
        return quarantine_dict(row)


def _clean_result_ref(val: Any) -> str:
    s = str(val or "").strip()
    if _RESULT_REF_CLEAN.match(s):
        return s
    cleaned = re.sub(r"[^A-Za-z0-9._:-]", "_", s)
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"res_{cleaned}"
    return cleaned[:40]


def _quarantine(
    *,
    client: PartnerClient,
    delivery_id: str,
    resource_type: str,
    partner_ref: str,
    digest: str,
    raw_body: bytes,
    issues: list[dict[str, str]],
    profile: str = "",
) -> FhirQuarantine:
    try:
        with transaction.atomic():
            q = FhirQuarantine.objects.create(
                client=client,
                delivery_id=delivery_id,
                resource_type=resource_type[:64],
                partner_ref=partner_ref[:64],
                body_digest=digest,
                payload_enc=encrypt(
                    raw_body.decode("utf-8", "replace"),
                    tenant_id=client.tenant_id,
                    context=_quarantine_context(delivery_id),
                ),
                issues=issues,
                profile=profile[:64],
                state=FhirQuarantineState.HELD,
                **_scope(),
            )
            record(
                actor_ref=client.public_id,
                action="integration.fhir_quarantined",
                object_type="fhir_quarantine",
                object_ref=q.public_id,
                outcome=AuditOutcome.ALLOWED,
            )
            return q
    except IntegrityError:
        existing = FhirQuarantine.objects.filter(
            client=client, delivery_id=delivery_id, **_scope()
        ).first()
        if existing is not None:
            return existing
        raise


def receive_fhir(
    *, raw_body: bytes, signature: str, delivery_id: str, clock: Clock | None = None,
    fmt: str = "fhir",
) -> Answer:
    """Verify signed partner request, validate FHIR payload, and intake or quarantine. With
    `fmt="hl7v2"` the body is an HL7 v2 ORU^R01 message, read into the same FHIR shape first
    (DEV-340)."""
    now = utc_now(clock)
    if len(raw_body) > MAX_FHIR_BYTES:
        return _reply(413, error="body_too_large")
    signed = read_signature(signature, delivery_id, now)                     # T-10 (DEV-595)
    key_id = signed.key_id
    try:
        ctx = trust.context_for(signed.customer)
    except ZoikoError:
        raise ZoikoError(ErrorCode.UNAUTHENTICATED) from None

    with tenant_transaction(ctx):
        client = (
            PartnerClient.objects.select_for_update()
            .filter(key_id=key_id, state=ClientState.ACTIVE, **_scope())
            .first()
        )
        if client is None:
            raise ZoikoError(ErrorCode.UNAUTHENTICATED)
        try:
            secret = decrypt(
                client.secret_enc,
                tenant_id=client.tenant_id,
                context=_secret_context(client.public_id),
            )
        except CryptoError:
            raise ZoikoError(ErrorCode.UNAUTHENTICATED) from None
        if not signed.matches(secret, delivery_id, raw_body):
            raise ZoikoError(ErrorCode.UNAUTHENTICATED)
        if getattr(client, "environment", "live") != "live":
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["environment"])
        return _accept_fhir(client, raw_body, delivery_id, now, clock, fmt)


def parse_payload(text: str) -> Any:
    """Public: a received body as FHIR data (JSON, or HL7 v2 read into FHIR). ValueError if not."""
    return _parse_payload(text)


def _parse_payload(text: str) -> Any:
    """A message body as data: FHIR JSON, or an HL7 v2 message read into FHIR (DEV-340). Raises
    ValueError when it is neither."""
    if text.startswith("MSH"):
        from .hl7 import to_fhir

        return to_fhir(text)
    return json.loads(text)


def _born(text: str) -> str:
    """The date of birth an HL7 v2 message states, for comparing only (DEV-583); "" for FHIR."""
    if not text.startswith("MSH"):
        return ""
    from .hl7 import birth_date

    return birth_date(text)


def _authorities(text: str) -> set[str]:
    """Who issued the patient numbers an HL7 v2 message states (GHE-06 AT-11); none for FHIR."""
    if not text.startswith("MSH"):
        return set()
    from .hl7 import patient_id_authorities

    return patient_id_authorities(text)


def _accept_fhir(
    client: PartnerClient,
    raw_body: bytes,
    delivery_id: str,
    now: dt.datetime,
    clock: Clock | None,
    fmt: str = "fhir",
) -> Answer:
    digest = hashlib.sha256(raw_body).hexdigest()

    # Rate limiting
    recent = FhirQuarantine.objects.filter(
        client=client, created_at__gte=now - dt.timedelta(minutes=1), **_scope()
    ).count()
    if recent >= client.rate_per_minute:
        return 429, {"error": "rate_limited"}, {"Retry-After": "60"}

    # Idempotency check across quarantine
    seen_q = FhirQuarantine.objects.filter(
        client=client, delivery_id=delivery_id, **_scope()
    ).first()
    if seen_q is not None:
        if seen_q.body_digest == digest:
            return _reply(202, received=True, duplicate=True, quarantined=True, id=seen_q.public_id)
        return _reply(409, error="delivery_id_reused_with_different_content")

    client.last_used_at = now
    client.save(update_fields=["last_used_at", "updated_at"])

    # 0. An HL7 v2 acknowledgement from the partner (T-26, DEV-603) is a transport receipt and
    # nothing more: it is recorded, and no order, result or review changes, whatever its code.
    if fmt == "hl7v2":
        from .hl7 import is_ack

        text = raw_body.decode("utf-8", "replace")
        if is_ack(text):
            record(actor_ref=client.public_id, action="integration.hl7_ack_received",
                   object_type="hl7_message", object_ref=delivery_id,
                   outcome=AuditOutcome.ALLOWED, reason_code="transport_receipt_only")
            return _reply(202, received=True, quarantined=False, acknowledgement=True,
                          clinical_effect="none")

    # 1. Parse: FHIR JSON, or an HL7 v2 message read into the same FHIR shape (DEV-340)
    try:
        text = raw_body.decode("utf-8")
        if fmt == "hl7v2" and not text.startswith("MSH"):
            raise ValueError("not HL7 v2")
        data = _parse_payload(text) if fmt == "hl7v2" else json.loads(text)
    except Exception as exc:  # noqa: BLE001 - any unreadable body is held, never taken in
        hl7 = fmt == "hl7v2"
        q = _quarantine(
            client=client,
            delivery_id=delivery_id,
            resource_type="HL7v2" if hl7 else "unknown",
            partner_ref="",
            digest=digest,
            raw_body=raw_body,
            issues=[{"path": "", "code": "format",
                     "text": (str(exc)[:200] or "unreadable HL7 v2 message") if hl7
                     else "invalid JSON payload"}],
        )
        return _reply(202, received=True, quarantined=True, id=q.public_id,
                      error="invalid_hl7" if hl7 else "invalid_json")

    # A local code with a mapping two Zoiko people approved also carries its SNOMED CT code, so a
    # lab that sends only its own codes is not held for that alone (DEV-327). Nothing else changes.
    data, mapped = _with_approved_mappings(data)

    # 2. Strict FHIR R4 validation (DEV-315) with the UK Core rules the lead switched on (DEV-321)
    issues = fhir_validator.validate(data, profile=fhir_validator.UK_CORE)
    resource_type = str(data.get("resourceType", "unknown"))[:64]
    partner_ref = str(data.get("id", ""))[:64]
    if issues:
        q = _quarantine(
            client=client,
            delivery_id=delivery_id,
            resource_type=resource_type,
            partner_ref=partner_ref,
            digest=digest,
            raw_body=raw_body,
            issues=[{"path": i.path, "code": i.code, "text": i.text} for i in issues],
            profile=fhir_validator.UK_CORE_PACKAGE,
        )
        return _reply(
            202,
            received=True,
            quarantined=True,
            id=q.public_id,
            profile=fhir_validator.UK_CORE_PACKAGE,
            issues=[{"path": i.path, "code": i.code, "text": i.text} for i in issues],
        )

    if mapped:  # which approved mapping let this message through, recorded without content
        record(
            actor_ref=client.public_id,
            action="integration.fhir_code_mapped",
            object_type="fhir_resource",
            object_ref=partner_ref or delivery_id,
            outcome=AuditOutcome.ALLOWED,
            reason_code="approved_code_mapping",
        )

    # 3. Route valid resource. A Bundle is a report with its measured values (DEV-330), each in
    # the unit approved for its test, or converted by an approved factor (DEV-622).
    if resource_type in ("DiagnosticReport", "Bundle"):
        values, unit_issues = _checked_units(data)
        if unit_issues:
            q = _quarantine(client=client, delivery_id=delivery_id, resource_type=resource_type,
                            partner_ref=partner_ref, digest=digest, raw_body=raw_body,
                            issues=unit_issues)
            return _reply(202, received=True, quarantined=True, id=q.public_id, error="unit",
                          issues=unit_issues)
        return _handle_diagnostic_report(
            client, fhir_validator.report_of(data), delivery_id, digest, raw_body, clock,
            values=values, born=_born(text),
            rating=fhir_validator.rating_of(data), authorities=_authorities(text),
        )

    if resource_type in ("CommunicationRequest", "Communication"):   # GHE-16 TC57-TC59
        return _route_notice(client, data, resource_type, delivery_id, digest, raw_body, clock)

    if resource_type == "ImagingStudy":                         # GHE-13 T-28 (DEV-774)
        return _route_imaging(client, data, delivery_id, digest, raw_body)

    if resource_type == "ServiceRequest":
        record(
            actor_ref=client.public_id,
            action="integration.fhir_service_request_received",
            object_type="fhir_resource",
            object_ref=delivery_id,
            outcome=AuditOutcome.ALLOWED,
        )
        return _reply(
            202,
            received=True,
            quarantined=False,
            resource_type=resource_type,
            id=partner_ref,
        )

    q = _quarantine(
        client=client,
        delivery_id=delivery_id,
        resource_type=resource_type,
        partner_ref=partner_ref,
        digest=digest,
        raw_body=raw_body,
        issues=[
            {
                "path": "resourceType",
                "code": "value",
                "text": f"unsupported resource type {resource_type}",
            }
        ],
    )
    return _reply(
        202,
        received=True,
        quarantined=True,
        id=q.public_id,
        error="unsupported_resource",
    )


def _route_imaging(
    client: PartnerClient, data: dict[str, Any], delivery_id: str, digest: str, raw_body: bytes,
) -> Answer:
    """A partner's imaging study, by identity only: see imaging.py. One that fails a check is held
    here like any other message, with the reason."""
    from . import imaging

    def hold(path: str, code: str, text: str, error: str) -> dict[str, Any]:
        q = _quarantine(client=client, delivery_id=delivery_id, resource_type="ImagingStudy",
                        partner_ref=str(data.get("id", ""))[:64], digest=digest,
                        raw_body=raw_body, issues=[{"path": path, "code": code, "text": text}])
        return {"received": True, "quarantined": True, "id": q.public_id, "error": error}

    return _reply(202, **imaging.file_study(client, data, digest, hold))


def _route_notice(
    client: PartnerClient, data: dict[str, Any], resource_type: str, delivery_id: str,
    digest: str, raw_body: bytes, clock: Clock | None,
) -> Answer:
    """A partner notice (CommunicationRequest) or its outcome (Communication): see notices.py. One
    that lost its order, or fails a check, is held here like any other message (TC59)."""
    from . import notices

    def hold(path: str, code: str, text: str, error: str) -> dict[str, Any]:
        q = _quarantine(client=client, delivery_id=delivery_id, resource_type=resource_type,
                        partner_ref=str(data.get("id", ""))[:64], digest=digest,
                        raw_body=raw_body, issues=[{"path": path, "code": code, "text": text}])
        return {"received": True, "quarantined": True, "id": q.public_id, "error": error}

    if resource_type == "CommunicationRequest":
        body = notices.communication_request(client, data, hold)
    else:
        body = notices.communication(client, data, hold, clock)
    return _reply(202, **body)


def _handle_diagnostic_report(
    client: PartnerClient,
    data: dict[str, Any],
    delivery_id: str,
    digest: str,
    raw_body: bytes,
    clock: Clock | None,
    values: list[dict[str, Any]] | None = None,
    born: str = "",
    received_at: dt.datetime | None = None,
    rating: str | None = "unrated",
    authorities: set[str] | None = None,
) -> Answer:
    based_on = data.get("basedOn") or []
    ref_str = based_on[0]["reference"] if based_on else ""
    if not ref_str.startswith("ServiceRequest/"):
        q = _quarantine(
            client=client,
            delivery_id=delivery_id,
            resource_type="DiagnosticReport",
            partner_ref=str(data.get("id", ""))[:64],
            digest=digest,
            raw_body=raw_body,
            issues=[
                {
                    "path": "basedOn[0]",
                    "code": "value",
                    "text": "must point to a ServiceRequest",
                }
            ],
        )
        return _reply(202, received=True, quarantined=True, id=q.public_id, error="bad_based_on")

    # The FHIR id of our request turned back into its Zoiko id ("." stands for "_", DEV-331).
    request_public_id = fhir_validator.from_fhir_id(ref_str.split("/", 1)[1])
    status = str(data.get("status") or "")
    if status in ("", "unknown"):
        # A report whose status nobody knows is never taken as final: a person decides (DEV-370).
        q = _quarantine(
            client=client,
            delivery_id=delivery_id,
            resource_type="DiagnosticReport",
            partner_ref=str(data.get("id", ""))[:64],
            digest=digest,
            raw_body=raw_body,
            issues=[{"path": "status", "code": "business-rule",
                     "text": "a result with no known status needs a person to act on it"}],
        )
        return _reply(202, received=True, quarantined=True, id=q.public_id, error="status_unknown")
    if status in ("cancelled", "entered-in-error"):
        # A withdrawn result is never applied automatically: a person decides (DEV-325).
        q = _quarantine(
            client=client,
            delivery_id=delivery_id,
            resource_type="DiagnosticReport",
            partner_ref=str(data.get("id", ""))[:64],
            digest=digest,
            raw_body=raw_body,
            issues=[{"path": "status", "code": "business-rule",
                     "text": "a withdrawn result needs a person to act on it"}],
        )
        return _reply(202, received=True, quarantined=True, id=q.public_id, error="withdrawn")
    correction = status if status in ("amended", "corrected", "appended") else ""
    # Not final yet (DEV-370): shown labelled and alerted on if critical, never "reviewed".
    preliminary = status in ("registered", "partial", "preliminary")
    summary = str(data.get("conclusion") or "")
    # GHE-08 AT23 (DEV-622): a rating nobody can read sets no priority from the content. It is
    # neither made routine nor guessed critical: the result goes to the doctor as the order's own
    # urgency has it, marked "priority could not be read", for a person to read.
    flag = fhir_validator.UNREADABLE if rating is None else rating
    agreed = client.patient_id_authority.strip().lower()
    result_ref = _clean_result_ref(data.get("id") or delivery_id)
    issued_at = _issued(data.get("issued"))                    # T-37 (DEV-588)

    ctx = require_context()
    clinic_tenant_public = trust.tenant_public_id(ctx.tenant_id)

    # The exchange lives in Zoiko's platform space: look the request up and change it THERE, so it
    # works under the database's row-level security (DEV-326). A quarantine row belongs to the
    # clinic, so it is written after the platform block, back in the clinic's space.
    done: dict[str, Any] = {}
    problem: tuple[str, str, str, str] | None = None
    with tenant_transaction(_platform_ctx()):
        req = exchange.delivery_lookup(request_public_id)
        crossed = req is not None and _names_another_order(data, request_public_id)
        other_birth = bool(born and req is not None
                           and exchange.birth_date_differs(request_public_id, born))
        reused = bool(data.get("id") and req is not None
                      and exchange.report_number_of_another_patient(request_public_id, result_ref))
    if req is None or req["from_tenant_ref"] != clinic_tenant_public:
        problem = ("basedOn[0]", "not_found",
                   "referenced ServiceRequest not found for this clinic", "request_not_found")
    elif client.speaks_for and req["to_tenant_ref"] != client.speaks_for:
        # T-27 (DEV-604): this sender speaks for one partner, and the order went to another. A
        # colliding or mistaken order reference from another source is never filed.
        problem = ("basedOn[0]", "business-rule",
                   "the order answered was sent to a different partner than this sender's",
                   "wrong_source")
    elif agreed and authorities and agreed not in authorities:
        # GHE-06 AT-11: patient numbers from an issuer this connection was not agreed to use.
        problem = ("PID-3", "business-rule",
                   "the patient number comes from an authority this connection does not use",
                   "wrong_authority")
    elif reused:
        # GHE-13 T-27: one report number for two patients could link their records.
        problem = ("id", "business-rule",
                   "this report number is already filed for another patient: the sender must give "
                   "each report its own number", "report_number_reused")
    elif crossed:
        # DEV-582: it answers one order but names the patient reference of another: never filed.
        problem = ("subject", "business-rule",
                   "the patient reference belongs to a different order than the one answered",
                   "wrong_patient")
    elif other_birth:
        # DEV-583: an HL7 message for someone born on another day. The reason names no date.
        problem = ("PID-7", "business-rule",
                   "the date of birth does not match the patient this order is about",
                   "wrong_patient")
    elif req.get("person_ref") and (trust.held_people([req["person_ref"]])
                                    or rights.identity_challenged([req["person_ref"]])):
        # DEV-385: hold arriving results in quarantine while a duplicate-record case is open.
        problem = (
            "subject",
            "identity_check_open",
            "patient is in an open duplicate-record check; decide the case before retrying",
            "identity_check_open",
        )
    else:
        with tenant_transaction(_platform_ctx()):
            try:
                source = {"via": "hl7v2" if raw_body.startswith(b"MSH") else "fhir",
                          "sender": client.public_id, "delivery_id": delivery_id,
                          "digest": digest}                       # T-30 (DEV-605)
                done = _apply_report(req, request_public_id, client.public_id, result_ref,
                                     summary, flag, correction, clock, values or [],
                                     preliminary=preliminary, received_at=received_at,
                                     issued_at=issued_at, source=source)
            except ZoikoError as ze:
                reason_text = "cannot deliver result: patient agreement missing or invalid state"
                if ze.code == ErrorCode.NOT_FOUND:
                    reason_text = "referenced request not found"
                problem = ("status", "conflict", reason_text, "exchange_conflict")
        if done.get("older") is True:
            # T-37 (DEV-588): an older version, late. Nothing filed changes; a person sees it.
            problem = ("issued", "business-rule",
                       "issued before the version already filed: it does not replace it",
                       "older_version")
    if problem is not None:
        path, code, text, error = problem
        q = _quarantine(
            client=client,
            delivery_id=delivery_id,
            resource_type="DiagnosticReport",
            partner_ref=result_ref,
            digest=digest,
            raw_body=raw_body,
            issues=[{"path": path, "code": code, "text": text}],
        )
        return _reply(202, received=True, quarantined=True, id=q.public_id, error=error)
    if req is not None and done.get("changed", True) and done.get("result_flag") == "critical":
        _alert_critical(request_public_id, req["to_tenant_ref"])
    attached, refused = _attach_forms(data, request_public_id, req, client.public_id, clock)
    unread = flag == fhir_validator.UNREADABLE
    if unread:   # AT23: which result came in with no readable priority, recorded without content
        record(actor_ref=client.public_id, action="integration.fhir_priority_not_read",
               object_type="exchange_request", object_ref=request_public_id,
               outcome=AuditOutcome.ALLOWED, reason_code="priority_not_read")

    record(
        actor_ref=client.public_id,
        action=(
            "integration.fhir_report_corrected"
            if correction
            else "integration.fhir_report_delivered"
        ),
        object_type="exchange_request",
        object_ref=request_public_id,
        outcome=AuditOutcome.ALLOWED,
    )
    return _reply(
        202,
        received=True,
        quarantined=False,
        request_id=request_public_id,
        state="result_available",
        changed=done.get("changed", True),
        attachments=attached,
        attachments_refused=refused,
        **({"priority": "not_read"} if unread else {}),
    )


def _names_another_order(report: dict[str, Any], request_ref: str) -> bool:
    """Is the report's patient reference the per-order one Zoiko sent with a DIFFERENT order
    (foundation.fhir.service_request)? A lab's own patient numbers match none of ours and are left
    alone: they cannot be checked. Call with the platform tenant bound."""
    subject = report.get("subject")
    reference = str(subject.get("reference", "")) if isinstance(subject, dict) else ""
    if not reference.startswith("Patient/"):
        return False
    named = fhir_validator.from_fhir_id(reference.split("/", 1)[1])
    if named == request_ref or not _OUR_ID.match(named):
        return False                       # its own, or not shaped like any order of ours
    return exchange.delivery_lookup(named) is not None


def _attach_forms(
    report: dict[str, Any], request_ref: str, req: dict[str, str] | None, actor_ref: str,
    clock: Clock | None,
) -> tuple[int, int]:
    """Attach each PDF the report carries, exactly as a lab's upload (DEV-345, DEV-349): the same
    safety checks, encryption and virus scan, the treating doctor only. A PDF that is refused does
    not undo the delivered result. Returns (attached, refused)."""
    forms = fhir_validator.pdf_forms(report)
    if not forms or req is None:
        return 0, 0
    attached = refused = 0
    with tenant_transaction(_platform_ctx()):
        for title, data in forms:
            try:
                exchange.attach_pdf(request_ref=request_ref, tenant_ref=req["to_tenant_ref"],
                                    actor_ref=actor_ref, filename=title, data=data, clock=clock)
                attached += 1
            except ZoikoError:
                refused += 1
    if refused:
        record(actor_ref=actor_ref, action="integration.fhir_attachment_refused",
               object_type="exchange_request", object_ref=request_ref,
               outcome=AuditOutcome.DENIED)
    return attached, refused


def _platform_ctx() -> Any:
    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if platform is None:
        raise ZoikoError(ErrorCode.SERVICE_UNAVAILABLE)
    return trust.context_for(platform["public_id"])


def _apply_report(
    req: dict[str, str],
    request_ref: str,
    actor_ref: str,
    result_ref: str,
    summary: str,
    flag: str,
    correction: str,
    clock: Clock | None,
    values: list[dict[str, Any]],
    *,
    preliminary: bool = False,
    received_at: dt.datetime | None = None,
    issued_at: dt.datetime | None = None,
    source: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Deliver the result, or a new version of one already delivered (DEV-325), with its measured
    values (DEV-330). Call with the platform tenant bound. A result already delivered as
    preliminary is replaced by the next report as a new version (DEV-370): by the final one
    ("final"), or by a newer preliminary one ("amended", still preliminary)."""
    if not correction and req.get("preliminary") and req["state"] == "result_available":
        correction = "amended" if preliminary else "final"
    if correction and req["state"] in ("result_available", "reviewed"):
        return exchange.correct_result(
            request_ref=request_ref,
            tenant_ref=req["to_tenant_ref"],
            actor_ref=actor_ref,
            result_ref=result_ref,
            summary=summary,
            flag=flag or None,
            correction=correction,
            clock=clock,
            values=values,
            preliminary=preliminary,
            received_at=received_at,
            issued_at=issued_at,
            source=source,
        )
    if req["state"] == "accepted":
        exchange.partner_step(
            request_ref=request_ref,
            tenant_ref=req["to_tenant_ref"],
            step="start",
            actor_ref=actor_ref,
            clock=clock,
        )
    return exchange.partner_step(
        request_ref=request_ref,
        tenant_ref=req["to_tenant_ref"],
        step="deliver",
        actor_ref=actor_ref,
        result_ref=result_ref,
        summary=summary,
        flag=flag,
        clock=clock,
        values=values,
        preliminary=preliminary,
        received_at=received_at,
        issued_at=issued_at,
        source=source,
    )


def _issued(value: Any) -> dt.datetime | None:
    """The report's `issued` instant (already checked to carry a time zone), or None."""
    if not isinstance(value, str):
        return None
    try:
        at = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


def _alert_critical(request_ref: str, partner_ref: str) -> None:
    """A critical result from a lab's system emails the person who ordered it, as the partner
    app's delivery does (DEV-310, DEV-326). The delivery stands even if the alert fails."""
    from modules.comms import api as comms  # late: comms is only needed for this alert

    try:
        with tenant_transaction(_platform_ctx()):
            target = exchange.critical_target(request_ref=request_ref, tenant_ref=partner_ref)
        if target is not None:
            with tenant_transaction(trust.context_for(target["clinic"])):
                comms.alert_critical_result(target["orderer"], request_ref=request_ref)
                comms.alert_duty_doctors(target["partner"], target["orderer"])
    except Exception as exc:  # noqa: BLE001 - never let an alert undo a delivery
        logging.getLogger("zoiko.alerts").warning("critical alert failed: %s", type(exc).__name__)


def _map_one(resource: Any, lookup: Any) -> tuple[Any, list[dict[str, str]]]:
    """One resource with the approved SNOMED CT code added to its `code`, when it has none of its
    own and one of its local codes was mapped and approved. A copy when changed."""
    if not isinstance(resource, dict) or not isinstance(resource.get("code"), dict):
        return resource, []
    codings = resource["code"].get("coding")
    if not isinstance(codings, list) or not codings:
        return resource, []
    if any(isinstance(c, dict) and c.get("system") == fhir_validator.SNOMED for c in codings):
        return resource, []
    for c in codings:
        if not (isinstance(c, dict) and isinstance(c.get("system"), str)
                and isinstance(c.get("code"), str)):
            continue
        target = lookup(c["system"], c["code"])
        if target:
            added = {"system": fhir_validator.SNOMED, "code": target}
            copy = {**resource, "code": {**resource["code"], "coding": [*codings, added]}}
            return copy, [{"system": c["system"], "code": c["code"], "snomed": target}]
    return resource, []


def _with_approved_mappings(data: Any) -> tuple[Any, list[dict[str, str]]]:
    """The message with approved SNOMED CT codes added where a code has none of its own (DEV-322,
    DEV-327): the resource itself, or every report and value inside a Bundle (DEV-338). Returns
    the message (a copy when changed) and what was mapped. Any failure leaves it as it came."""
    if not isinstance(data, dict):
        return data, []
    from modules.codemap import api as codemap  # late: only needed here

    try:
        with tenant_transaction(_platform_ctx()):
            entries = data.get("entry")
            if data.get("resourceType") == "Bundle" and isinstance(entries, list):
                mapped: list[dict[str, str]] = []
                new_entries = []
                for e in entries:
                    if isinstance(e, dict) and "resource" in e:
                        res, found = _map_one(e["resource"], codemap.lookup)
                        mapped += found
                        new_entries.append({**e, "resource": res})
                    else:
                        new_entries.append(e)
                return ({**data, "entry": new_entries} if mapped else data), mapped
            return _map_one(data, codemap.lookup)
    except Exception as exc:  # noqa: BLE001 - mapping is a help, never a reason to fail
        logging.getLogger("zoiko.codemap").warning("mapping lookup failed: %s", type(exc).__name__)
    return data, []


# ------------------------------------------------------------ units of measured values (DEV-622)
def _significant(number: Decimal) -> float | int:
    """A converted value, to 6 significant figures (no more precise than the lab measured)."""
    out = float(f"{float(number):.6g}")
    return int(out) if out.is_integer() and abs(out) < 1e15 else out


def _unit_issue(i: int, text: str) -> dict[str, str]:
    return {"path": f"result[{i}].valueQuantity.unit", "code": "unit", "text": text}


def _checked_units(
    data: Any, *, note: bool = True
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """The measured values of a report, each number in the unit approved for its test (GHE-08
    AT44): a value already in that unit passes; one in another unit is converted ONLY by a factor
    two Zoiko people approved, and keeps what the lab sent beside it (`sent_value`, `sent_unit`).
    A missing, unapproved or unconvertible unit is an issue (code "unit"): the message is held,
    never filed, shown or released. A test with no unit approved yet is listed for review; it is
    held too when ZOIKO_UNITS_STRICT is on. Returns (values, issues). A check that cannot be made
    holds the message: it is never skipped."""
    from django.conf import settings

    values = fhir_validator.values_of(data)
    observations = fhir_validator.observations_of(data)
    numbers = [i for i, v in enumerate(values)
               if isinstance(v["value"], (int, float)) and not isinstance(v["value"], bool)]
    if not numbers:
        return values, []
    strict = bool(getattr(settings, "ZOIKO_UNITS_STRICT", False))
    from modules.codemap import api as codemap  # late: only needed here

    issues: list[dict[str, str]] = []
    try:
        with tenant_transaction(_platform_ctx()):
            for i in numbers:
                v, unit = values[i], fhir_validator.unit_of(observations[i].get("valueQuantity"))
                rules: dict[str, Any] = (codemap.unit_rules(v["code"]) if v["code"]
                                         else {"target": "", "factors": {}})
                target, factors = rules["target"], rules["factors"]
                if not unit:
                    if target or strict:
                        issues.append(_unit_issue(i, "a measured value has no unit"))
                    continue
                if target and unit == target:
                    continue
                if target and unit in factors:
                    factor = factors[unit]
                    sent = v["value"]
                    v["sent_value"], v["sent_unit"] = sent, unit[:20]
                    v["value"] = _significant(Decimal(str(sent)) * factor)
                    for end in ("low", "high"):
                        if isinstance(v.get(end), (int, float)):
                            v[end] = _significant(Decimal(str(v[end])) * factor)
                    v["unit"] = target
                    continue
                if note and v["code"]:
                    codemap.note_unit(v["code"], unit)
                if target:
                    issues.append(_unit_issue(
                        i, f"the unit {unit[:40]} has no approved conversion to {target} "
                           "for this test"))
                elif strict:
                    issues.append(_unit_issue(i, "no unit is approved for this test yet"))
    except Exception as exc:  # noqa: BLE001 - a check that cannot be made holds, never passes
        logging.getLogger("zoiko.codemap").warning("unit check failed: %s", type(exc).__name__)
        return values, [{"path": "result", "code": "unit",
                         "text": "the units could not be checked: try again"}]
    return values, issues



# ------------------------------------------------------------ retrying held messages (DEV-338)
def _code_held(issues: list[dict[str, Any]]) -> bool:
    """Was this message held over a code or a unit (one a newly approved mapping or unit rule
    might now fix, DEV-622)?"""
    return any(i.get("code") == "unit"
               or str(i.get("path", "")).split(".")[-1].startswith("code")
               or str(i.get("path", "")).endswith("code") for i in issues)


def _unit_held(issues: list[dict[str, Any]]) -> bool:
    return any(i.get("code") == "unit" for i in issues)


def _opened(row: FhirQuarantine) -> tuple[str, Any]:
    """A held message as it was received, and as data; ("", None) if it cannot be read."""
    try:
        text = decrypt(row.payload_enc, tenant_id=row.tenant_id,
                       context=_quarantine_context(row.delivery_id))
        return text, _parse_payload(text)
    except (CryptoError, ValueError):
        return "", None


def _order_of(data: Any) -> str:
    """The Zoiko order a report says it answers, or "" if it does not say."""
    if not isinstance(data, dict) or data.get("resourceType") not in ("DiagnosticReport", "Bundle"):
        return ""
    try:
        report = fhir_validator.report_of(data)
        reference = str(report["basedOn"][0]["reference"])
    except (AttributeError, KeyError, IndexError, TypeError):
        return ""
    kind, _, ident = reference.partition("/")
    return fhir_validator.from_fhir_id(ident) if kind == "ServiceRequest" and ident else ""


def _close_if_out_of_date(
    row: FhirQuarantine, data: Any, actor_ref: str, clock: Clock | None
) -> bool:
    """DEV-585: a held message whose order has moved on is closed, never applied. It stays on
    record. Call with the clinic's tenant bound, inside a transaction."""
    order = _order_of(data)
    if not order:
        return False
    clinic = trust.tenant_public_id(row.tenant_id)
    with tenant_transaction(_platform_ctx()):
        why = exchange.moved_on(order, clinic, row.created_at)
    if not why:
        return False
    row.state, row.decision_note = FhirQuarantineState.SUPERSEDED, why
    row.decided_by_ref, row.decided_at = actor_ref, utc_now(clock)
    row.entity_version += 1
    row.save(update_fields=["state", "decided_by_ref", "decided_at", "decision_note",
                            "entity_version", "updated_at"])
    record(actor_ref=actor_ref, action="integration.fhir_quarantine_superseded",
           object_type="fhir_quarantine", object_ref=row.public_id,
           outcome=AuditOutcome.ALLOWED)
    return True


def _retry_row(row: FhirQuarantine, actor_ref: str, clock: Clock | None) -> dict[str, Any]:
    """Take a held message in again, as if it had just arrived: approved code mappings first, then
    the same checks. Passes: it is delivered and marked "released". Fails: it stays held, with its
    problems brought up to date. Call with the clinic's tenant bound."""
    text, data = _opened(row)
    if data is None:
        return quarantine_dict(row)
    if _close_if_out_of_date(row, data, actor_ref, clock):
        return quarantine_dict(row)
    data, mapped = _with_approved_mappings(data)
    issues = fhir_validator.validate(data, profile=fhir_validator.UK_CORE)
    if issues:
        row.issues = [{"path": i.path, "code": i.code, "text": i.text} for i in issues]
        row.profile = fhir_validator.UK_CORE_PACKAGE          # checked against today's pin
        row.entity_version += 1
        row.save(update_fields=["issues", "profile", "entity_version", "updated_at"])
        return quarantine_dict(row)
    answer: Answer = _reply(202, quarantined=False)
    if data.get("resourceType") in ("CommunicationRequest", "Communication"):   # TC59
        answer = _route_notice(row.client, data, str(data["resourceType"]), row.delivery_id,
                               row.body_digest, text.encode("utf-8"), clock)
    if data.get("resourceType") in ("DiagnosticReport", "Bundle"):
        values, unit_issues = _checked_units(data, note=False)
        if unit_issues:                  # still no approved unit: held, and the row says why
            row.issues = unit_issues
            row.entity_version += 1
            row.save(update_fields=["issues", "entity_version", "updated_at"])
            return quarantine_dict(row)
        answer = _handle_diagnostic_report(
            row.client, fhir_validator.report_of(data), row.delivery_id, row.body_digest,
            text.encode("utf-8"), clock, values=values, born=_born(text),
            received_at=row.created_at, rating=fhir_validator.rating_of(data),
            authorities=_authorities(text))
    if answer[1].get("quarantined"):
        return quarantine_dict(row)  # held again for another reason; the row says why
    row.state = FhirQuarantineState.RELEASED
    row.decided_by_ref, row.decided_at = actor_ref, utc_now(clock)
    row.decision_note = ("approved code mapping" if mapped
                         else "approved unit" if _unit_held(list(row.issues)) else "")
    row.entity_version += 1
    row.save(update_fields=["state", "decided_by_ref", "decided_at", "decision_note",
                            "entity_version", "updated_at"])
    record(actor_ref=actor_ref, action="integration.fhir_quarantine_released",
           object_type="fhir_quarantine", object_ref=row.public_id,
           outcome=AuditOutcome.ALLOWED)
    return quarantine_dict(row)


def retry_quarantined(
    *, quarantine_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None, clock: Clock | None = None,
) -> dict[str, Any]:
    """A clinic staff member asks for a held message to be tried again (DEV-338)."""
    policy.check_receipt(decision, actor_public_id=actor_public_id, operation=WRITE,
                         organization_public_id=organization_ref)
    with transaction.atomic():
        row = (FhirQuarantine.objects.select_for_update().select_related("client")
               .filter(public_id=quarantine_ref, **_scope()).first())
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state != FhirQuarantineState.HELD:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        return _retry_row(row, actor_public_id, clock)


def retry_code_held(limit: int = 50, clock: Clock | None = None) -> int:
    """The worker's job: try again the messages this clinic holds over a code, so a mapping
    approved since lets them in without anyone asking the partner to resend, and close every
    held message whose order has moved on (DEV-585). Returns how many
    were taken in. Call with the clinic's tenant bound."""
    released = 0
    rows = (FhirQuarantine.objects.select_related("client")
            .filter(state=FhirQuarantineState.HELD, **_scope()).order_by("created_at")[:limit])
    for row in rows:
        with transaction.atomic():
            locked = (FhirQuarantine.objects.select_for_update().select_related("client")
                      .filter(pk=row.pk, state=FhirQuarantineState.HELD).first())
            if locked is None:
                continue
            if not _code_held(list(locked.issues)):
                _close_if_out_of_date(locked, _opened(locked)[1], "system", clock)
            elif _retry_row(locked, "system", clock)["state"] == "released":
                released += 1
    return released
