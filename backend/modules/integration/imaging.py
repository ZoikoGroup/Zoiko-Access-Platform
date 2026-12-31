"""Imaging evidence from a partner, by identity only (GHE-13 T-28, DEV-774).

A partner (a scan centre, a lab) tells Zoiko which imaging study it holds for one order: a FHIR
ImagingStudy naming the study's DICOM UID, its version and its series. Zoiko never receives or
opens an image. Before the study can be listed for staff to see, and so before it can be viewed or
forwarded, these must hold:
  * the UIDs are well formed (foundation/dicom.py, checked with the rest of the message);
  * it names the order it is about (basedOn ServiceRequest/<order>), that order is this clinic's,
    still open, and was sent to the partner this key speaks for;
  * its patient reference is not another order's;
  * the study is not already filed under a DIFFERENT order, and none of its series is already filed
    under a different study;
  * a new version is newer than the one on file, keeps every series that was on file, and a version
    already filed is never overwritten with different content.
A message that fails any of these is held in the clinic's FHIR quarantine with the reason, like
every other message (see notices.py), and nothing is filed. The same message sent again files
nothing twice."""
from __future__ import annotations

import hashlib
from typing import Any

from django.db import IntegrityError, transaction

from foundation import dicom
from foundation import fhir as fhir_validator
from foundation.cell_context import require_context, tenant_transaction
from modules.evidence.api import AuditOutcome, record
from modules.exchange import api as exchange
from modules.trust import api as trust

from .models import ImagingEvidence, PartnerClient
from .notices import LOST, OPEN_ORDER, _first_ref

WITHDRAWN = ("cancelled", "entered-in-error")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def evidence_dict(e: ImagingEvidence) -> dict[str, Any]:
    return {"id": e.public_id, "request": e.request_ref, "study_uid": e.study_uid,
            "version": e.version, "series": len(e.series or []), "state": e.state,
            "partner": e.client.label, "received_at": e.created_at.isoformat()}


def list_studies(request_ref: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """This clinic's verified imaging evidence, newest first; one order's only when given."""
    rows = ImagingEvidence.objects.select_related("client").filter(**_scope())
    if request_ref:
        rows = rows.filter(request_ref=request_ref)
    return [evidence_dict(e) for e in rows.order_by("-created_at")[:limit]]


def file_study(client: PartnerClient, data: dict[str, Any], digest: str, hold: Any,
               ) -> dict[str, Any]:
    """File one ImagingStudy or hold it. `hold(path, code, text, error)` quarantines the message and
    returns the answer body. Call with the clinic's tenant bound."""
    from .fhir import _names_another_order, _platform_ctx

    partner_ref = str(data.get("id", ""))[:64]
    study, version = dicom.study_uid(data), dicom.version_of(data)
    series = dicom.series_uids(data)
    if data.get("status") in WITHDRAWN or data.get("status") == "unknown":
        return hold("status", "business-rule", "a withdrawn or unknown study needs a person to act "
                    "on it", "withdrawn")
    order_fhir_id = _first_ref(data, "ServiceRequest")
    if not order_fhir_id:
        return hold("basedOn", LOST, "it does not say which order it is about, so nothing was "
                    "filed: ask the partner to resend it with basedOn ServiceRequest/<order>",
                    "correlation_lost")
    request_ref = fhir_validator.from_fhir_id(order_fhir_id)
    clinic = trust.tenant_public_id(require_context().tenant_id)
    with tenant_transaction(_platform_ctx()):
        order = exchange.delivery_lookup(request_ref)
        crossed = order is not None and _names_another_order(data, request_ref)
    if order is None or order["from_tenant_ref"] != clinic:
        return hold("basedOn[0]", LOST, "the order it names is not one of this clinic's, so "
                    "nothing was filed", "correlation_lost")
    if client.speaks_for and order["to_tenant_ref"] != client.speaks_for:
        return hold("basedOn[0]", "business-rule", "the order was sent to a different partner "
                    "than this sender's", "wrong_source")
    if crossed:
        return hold("subject", "business-rule", "the patient reference belongs to a different "
                    "order than the one named", "wrong_patient")
    if order["state"] not in OPEN_ORDER:
        return hold("basedOn[0]", "business-rule", "the order is not open, so no imaging was "
                    "filed", "order_not_open")

    known = ImagingEvidence.objects.filter(study_uid=study, **_scope())
    if known.exclude(request_ref=request_ref).exists():
        return hold("identifier", "business-rule", "this study is already filed under a "
                    "different order: one study belongs to one order", "study_in_another_order")
    for uid in series:
        if ImagingEvidence.objects.filter(series__contains=[uid], **_scope()
                                          ).exclude(study_uid=study).exists():
            return hold("series", "business-rule", "a series in it is already filed under a "
                        "different study: a series never moves between studies",
                        "series_in_another_study")
    same = known.filter(version=version).first()
    if same is not None:
        if same.digest == digest:
            return {"received": True, "quarantined": False, "duplicate": True,
                    "id": same.public_id, "version": version}
        return hold("identifier", "business-rule", "this version of the study is already filed "
                    "with different content: send a newer version instead", "version_conflict")
    newest = known.order_by("-version").first()
    if newest is not None and version < newest.version:
        return hold("identifier", "business-rule", "an older version than the one filed: it does "
                    "not replace it", "older_version")
    if newest is not None and set(newest.series or []) - set(series):
        return hold("series", "business-rule", "a series filed in the earlier version is missing "
                    "from this one: evidence is not removed by a newer version", "series_removed")
    try:
        with transaction.atomic():
            known.filter(state="current").update(state="superseded")
            row = ImagingEvidence.objects.create(
                client=client, partner_ref=partner_ref, study_uid=study, version=version,
                request_ref=request_ref, person_ref=order["person_ref"], series=series,
                digest=digest or hashlib.sha256(partner_ref.encode()).hexdigest())
    except IntegrityError:
        row = ImagingEvidence.objects.get(study_uid=study, version=version, **_scope())
        return {"received": True, "quarantined": False, "duplicate": True, "id": row.public_id,
                "version": version}
    record(actor_ref=client.public_id, action="integration.imaging_study_filed",
           object_type="exchange_request", object_ref=request_ref, outcome=AuditOutcome.ALLOWED,
           details={"evidence_ref": row.public_id, "version": version, "series": len(series)})
    return {"received": True, "quarantined": False, "id": row.public_id, "version": version,
            "state": "current"}
