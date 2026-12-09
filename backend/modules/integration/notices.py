"""Partner notices to patients over FHIR (GHE-16 TC57, TC58, TC59; DEV-450).

TC57, a FHIR CommunicationRequest: a partner (a lab, pharmacy or home-care service) asks Zoiko to
tell a patient something about one order: a sample is needed, a visit must be booked, or please
contact us. It becomes ONE notice to the patient, worded by Zoiko (the partner chooses which
notice, never the words), sent by the patient's own notice rules (in the app, and email, push or
text if they turned those on). It is sent only when:
  * it names the order it is about (basedOn ServiceRequest/<order>), and that order is this
    clinic's and still open (accepted, in progress, or with a result);
  * the patient agreed to the partner knowing who they are, and that agreement still stands;
  * its patient reference is not another order's;
  * its status is "active".
The same request sent again sends nothing twice.

TC58, a FHIR Communication: the partner says what happened when it contacted the patient itself
(done, could not, in progress; when; by which means). Kept on the notice as a fact; it tells the
patient nothing, and no content of what was said is taken.

TC59: a message that lost its link to the order (no basedOn, an order or notice Zoiko does not
know, or another clinic's) is never guessed at: it is held in the clinic's FHIR quarantine with the
reason "correlation", and nothing is sent or recorded.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.db import IntegrityError, transaction

from foundation import fhir as fhir_validator
from foundation.cell_context import require_context, tenant_transaction
from foundation.outbox import emit
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.exchange import api as exchange
from modules.trust import api as trust

from .models import PartnerClient, PartnerNotice

OPEN_ORDER = ("accepted", "in_progress", "result_available", "reviewed")
LOST = "correlation"            # TC59: the issue code of a message that lost its order


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def notice_dict(n: PartnerNotice) -> dict[str, Any]:
    return {
        "id": n.public_id, "request": n.request_ref, "notice": n.notice, "priority": n.priority,
        "state": n.state, "partner": n.client.label, "sent_at": n.created_at.isoformat(),
        "fact": None if not n.fact_ref else {
            "status": n.fact_status, "medium": n.fact_medium,
            "sent_at": n.fact_sent_at.isoformat() if n.fact_sent_at else None,
            "recorded_at": n.fact_at.isoformat() if n.fact_at else None,
        },
    }


def list_notices(request_ref: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """This clinic's partner notices, newest first; one order's only when `request_ref` is given."""
    rows = PartnerNotice.objects.select_related("client").filter(**_scope())
    if request_ref:
        rows = rows.filter(request_ref=request_ref)
    return [notice_dict(n) for n in rows.order_by("-created_at")[:limit]]


def _first_ref(data: dict[str, Any], kind: str) -> str:
    """The id named by the first basedOn of this kind, or "" (TC59: the link is lost)."""
    for ref in data.get("basedOn") or []:
        value = str(ref.get("reference", "")) if isinstance(ref, dict) else ""
        if value.startswith(f"{kind}/"):
            return value.split("/", 1)[1]
    return ""


def communication_request(
    client: PartnerClient, data: dict[str, Any], hold: Any,
) -> dict[str, Any]:
    """TC57. `hold(path, code, text, error)` quarantines the message and returns the answer body.
    Returns the answer body. Call with the clinic's tenant bound."""
    from .fhir import _names_another_order, _platform_ctx

    partner_ref = str(data.get("id", ""))[:64]
    order_fhir_id = _first_ref(data, "ServiceRequest")
    if not order_fhir_id:
        return hold("basedOn", LOST, "it does not say which order it is about, so nothing was "
                    "sent: ask the partner to resend it with basedOn ServiceRequest/<order>",
                    "correlation_lost")
    if data.get("status") != "active":
        return hold("status", "business-rule", "only an active request is sent to a patient",
                    "not_active")
    request_ref = fhir_validator.from_fhir_id(order_fhir_id)
    clinic = trust.tenant_public_id(require_context().tenant_id)
    with tenant_transaction(_platform_ctx()):
        order = exchange.delivery_lookup(request_ref)
        crossed = order is not None and _names_another_order(data, request_ref)
    if order is None or order["from_tenant_ref"] != clinic:
        return hold("basedOn[0]", LOST, "the order it names is not one of this clinic's, so "
                    "nothing was sent", "correlation_lost")
    if crossed:
        return hold("subject", "business-rule", "the patient reference belongs to a different "
                    "order than the one named", "wrong_patient")
    if order["state"] not in OPEN_ORDER:
        return hold("basedOn[0]", "business-rule", "the order is not open (not accepted, "
                    "declined or cancelled), so the patient was not told", "order_not_open")
    if order["consent"] != "granted":
        return hold("subject", "consent", "the patient has not agreed (or no longer agrees) to "
                    "this partner knowing who they are", "no_consent")
    notice = fhir_validator.partner_notice_of(data)
    existing = PartnerNotice.objects.filter(client=client, partner_ref=partner_ref,
                                            **_scope()).first()
    if existing is not None:
        if existing.request_ref != request_ref or existing.notice != notice:
            return hold("id", "business-rule", "this id was already used for another notice",
                        "id_reused")
        return {"received": True, "quarantined": False, "duplicate": True, "id": existing.public_id}
    try:
        with transaction.atomic():
            row = PartnerNotice.objects.create(
                client=client, partner_ref=partner_ref, request_ref=request_ref,
                person_ref=order["person_ref"], notice=notice,
                priority="urgent" if data.get("priority") in ("urgent", "asap", "stat")
                else "routine")
    except IntegrityError:
        row = PartnerNotice.objects.get(client=client, partner_ref=partner_ref, **_scope())
        return {"received": True, "quarantined": False, "duplicate": True, "id": row.public_id}
    emit(event_type="integration.partner_notice.v1", aggregate_type="partner_notice",
         aggregate_ref=row.public_id,
         payload={"notice_ref": row.public_id, "person_ref": row.person_ref,
                  "notice": notice, "kind": order.get("kind", "")})
    record(actor_ref=client.public_id, action="integration.partner_notice_sent",
           object_type="exchange_request", object_ref=request_ref, outcome=AuditOutcome.ALLOWED,
           details={"notice": notice, "notice_ref": row.public_id})
    return {"received": True, "quarantined": False, "id": row.public_id, "state": "sent"}


_FACT_STATE = {"completed": "delivered", "not-done": "not_delivered", "stopped": "not_delivered",
               "in-progress": "in_progress", "preparation": "in_progress",
               "on-hold": "in_progress"}


def communication(
    client: PartnerClient, data: dict[str, Any], hold: Any, clock: Clock | None = None,
) -> dict[str, Any]:
    """TC58. Record what the partner says happened. Call with the clinic's tenant bound."""
    from .fhir import _names_another_order, _platform_ctx

    fact_ref = str(data.get("id", ""))[:64]
    asked = _first_ref(data, "CommunicationRequest")
    if not asked:
        return hold("basedOn", LOST, "it does not say which request it answers, so nothing was "
                    "recorded: resend it with basedOn CommunicationRequest/<id>",
                    "correlation_lost")
    status = str(data.get("status", ""))
    if status not in _FACT_STATE:
        return hold("status", "business-rule", "a message with no known outcome, or withdrawn, "
                    "needs a person to act on it", "status_unknown")
    with transaction.atomic():
        row = (PartnerNotice.objects.select_for_update().select_related("client")
               .filter(client=client, partner_ref=asked[:64], **_scope()).first())
        if row is None:
            return hold("basedOn[0]", LOST, "the request it answers is not one this partner "
                        "sent here, so nothing was recorded", "correlation_lost")
        with tenant_transaction(_platform_ctx()):
            crossed = _names_another_order(data, row.request_ref)
        if crossed:
            return hold("subject", "business-rule", "the patient reference belongs to a "
                        "different order", "wrong_patient")
        if row.fact_ref == fact_ref and row.fact_status == status:
            return {"received": True, "quarantined": False, "duplicate": True,
                    "id": row.public_id, "state": row.state}
        sent = data.get("sent")
        row.fact_ref, row.fact_status = fact_ref, status
        row.fact_medium = fhir_validator.medium_of(data)
        row.fact_sent_at = dt.datetime.fromisoformat(str(sent).replace("Z", "+00:00")) \
            if sent else None
        row.fact_at = utc_now(clock)
        row.state = _FACT_STATE[status]
        row.entity_version += 1
        row.save(update_fields=["fact_ref", "fact_status", "fact_medium", "fact_sent_at",
                                "fact_at", "state", "entity_version", "updated_at"])
        record(actor_ref=client.public_id, action="integration.partner_contact_fact",
               object_type="exchange_request", object_ref=row.request_ref,
               outcome=AuditOutcome.ALLOWED,
               details={"notice_ref": row.public_id, "status": status,
                        "medium": row.fact_medium})
    return {"received": True, "quarantined": False, "id": row.public_id, "state": row.state}
