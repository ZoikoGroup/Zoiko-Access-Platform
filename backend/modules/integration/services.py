"""Webhook endpoints and their deliveries (GHE-13 WF-09, WF-10).

Only a clinic administrator (R13) manages endpoints. An endpoint starts unverified and becomes
active only when its address answers a signed challenge. Events reach it through the same outbox
the rest of the system uses, as small reference-only messages (the receiver fetches details through
the normal, authorized API). Nothing here is exactly-once: a receiver must ignore a repeated
delivery id.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import re
import secrets
import uuid
from typing import Any

from django.conf import settings
from django.db import transaction

from foundation import pagination
from foundation.cell_context import require_context, tenant_transaction
from foundation.crypto import CryptoError, decrypt, encrypt
from foundation.dispatch import subscribe
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import PublishedEvent
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy
from modules.trust import api as trust

from . import egress
from .delivery import (
    TIMEOUT_SECONDS,
    Transport,
    UnsafeTarget,
    check_url_shape,
    http_post,
    signature_header,
)
from .models import DeliveryState, EndpointState, WebhookDelivery, WebhookEndpoint

WRITE = "write:integration"
READ = "read:integration"
# R10: a partner developer manages its own keys and webhooks (DEV-161)
MANAGING_ROLES = frozenset({"R13", "R10"})
FAMILIES = ("booking.", "delegation.", "family.", "message.", "professional.", "slot.", "waitlist.")
# Who an address belongs to and which event families it may ever be sent (API trace T-61,
# DEV-592). The customer's own system may take every family. An employer or a payer may take only
# families that never concern a person (a clinician's listing, a free time): bookings, messages,
# family links, delegations and waiting lists say that someone is seeking or receiving care, which
# is health information an employer or payer is not entitled to through this channel. No law or
# role that would allow more is modelled, so none is allowed.
RECEIVER_FAMILIES: dict[str, tuple[str, ...]] = {
    "clinic_system": FAMILIES,
    "employer": ("professional.", "slot."),
    "payer": ("professional.", "slot."),
    # DEV-827 (WF-T27): a partner's own address, tied to its key: only news of workflows that key
    # acted on, by reference. No clinic family is ever sent to a partner this way.
    "partner": ("partner_workflow.",),
}
PARTNER_FAMILIES = ("partner_workflow.",)
MAX_ENDPOINTS = 10
MAX_TOPICS = 10
MAX_ATTEMPTS = 8
DEFAULT_DLQ_ALERT_THRESHOLD = 5
BASE_DELAY_SECONDS = 30
MAX_DELAY_SECONDS = 3600
PAUSE_AFTER_DEAD_LETTERS = 10
_TOPIC = re.compile(r"^[a-z][a-z0-9_.]{0,60}$")
_RETRYABLE_STATUS = frozenset({408, 425, 429})


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _secret_context(public_id: str) -> str:
    return f"integration:{public_id}:secret"


def _secret_of(ep: WebhookEndpoint) -> str:
    try:
        return decrypt(ep.secret_enc, tenant_id=ep.tenant_id, context=_secret_context(ep.public_id))
    except CryptoError as exc:
        raise ZoikoError(ErrorCode.INTERNAL_ERROR) from exc


class EgressNotPermitted(UnsafeTarget):
    """Zoiko has not approved this host for this customer (DEV-384)."""


def _customer_ref() -> str:
    return trust.tenant_public_id(require_context().tenant_id)


def endpoint_dict(ep: WebhookEndpoint, *, with_permit: bool = False) -> dict[str, Any]:
    out = {
        "public_id": ep.public_id, "label": ep.label, "url": ep.url, "topics": list(ep.topics),
        "key_id": ep.key_id, "state": ep.state, "created_at": ep.created_at.isoformat(),
        "verified_at": ep.verified_at.isoformat() if ep.verified_at else None,
        "failure_streak": ep.failure_streak, "receiver_kind": ep.receiver_kind,
        "partner_client": ep.partner_client_ref or None,
    }
    if with_permit:   # Zoiko's approval of the address (DEV-384): none, proposed, approved ...
        out["address_permit"] = egress.state_for(
            _customer_ref(), egress.host_of(ep.url), egress.EgressPurpose.WEBHOOK)
    return out


def delivery_dict(d: WebhookDelivery) -> dict[str, Any]:
    return {
        "public_id": d.public_id, "endpoint": d.endpoint.public_id, "event_type": d.event_type,
        "delivery_id": str(d.delivery_id), "state": d.state, "attempts": d.attempts,
        "next_attempt_at": d.next_attempt_at.isoformat(), "last_status": d.last_status,
        "last_error": d.last_error, "created_at": d.created_at.isoformat(),
        "owner": d.owner_ref, "policy_digest": d.policy_digest, "body_digest": d.body_digest,
        "delivered_at": d.delivered_at.isoformat() if d.delivered_at else None,
    }


def _clean_label(value: str) -> str:
    text = " ".join((value or "").split())
    if not 2 <= len(text) <= 80 or any(ord(ch) < 32 for ch in text):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["label"])
    return text


def may_receive(receiver_kind: str, event_type: str) -> bool:
    """May an address of this kind be sent an event of this type (DEV-592)? Unknown kinds: no."""
    return event_type.startswith(RECEIVER_FAMILIES.get(receiver_kind, ()))


def _clean_topics(topics: list[str], receiver_kind: str = "clinic_system") -> list[str]:
    if not isinstance(topics, list) or not 1 <= len(topics) <= MAX_TOPICS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["topics"])
    clean = sorted({str(t) for t in topics})
    for topic in clean:
        if not _TOPIC.match(topic) or not may_receive(receiver_kind, topic):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["topics"])
    return clean


def _new_secret() -> tuple[str, str]:
    return f"whk_{secrets.token_hex(4)}", f"whsec_{secrets.token_urlsafe(32)}"


def _managed(decision: policy.Decision, actor: str, organization_ref: str | None) -> None:
    policy.check_receipt(decision, actor_public_id=actor, operation=WRITE,
                         organization_public_id=organization_ref)
    if decision.role_code not in MANAGING_ROLES:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _own(ref: str) -> WebhookEndpoint:
    found = WebhookEndpoint.objects.select_for_update().filter(public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def create_endpoint(
    *, label: str, url: str, topics: list[str], organization_ref: str | None,
    actor_public_id: str, decision: policy.Decision, receiver_kind: Any = "clinic_system",
    partner_client: Any = "",
) -> dict[str, Any]:
    """Register an address. The signing secret is returned ONCE, here; it is stored sealed. An
    employer's or payer's address may only ask for events that never concern a person (DEV-592):
    anything else is refused with field "topics"."""
    _managed(decision, actor_public_id, organization_ref)
    name = _clean_label(label)
    if not isinstance(receiver_kind, str) or receiver_kind not in RECEIVER_FAMILIES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["receiver_kind"])
    chosen = _clean_topics(topics, receiver_kind)
    partner_ref = _partner_key(receiver_kind, partner_client)            # DEV-827
    try:
        check_url_shape(url)
    except UnsafeTarget as exc:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["url"]) from exc
    with transaction.atomic():
        live = WebhookEndpoint.objects.filter(**_scope()).exclude(state=EndpointState.REVOKED)
        if live.count() >= MAX_ENDPOINTS:
            raise ZoikoError(ErrorCode.RATE_LIMITED)
        key_id, secret = _new_secret()
        row = WebhookEndpoint(label=name, url=url, topics=chosen, key_id=key_id, secret_enc="",
                              created_by_ref=actor_public_id, receiver_kind=receiver_kind,
                              partner_client_ref=partner_ref, **_scope())
        row.secret_enc = encrypt(secret, tenant_id=row.tenant_id,
                                 context=_secret_context(row.public_id))
        row.save()
        record(actor_ref=actor_public_id, action="integration.endpoint_created",
               object_type="webhook_endpoint", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED, details={"receiver_kind": receiver_kind})
        # Ask Zoiko to approve the address before anything is sent there (DEV-384). A raw IP
        # number can never be approved, so it is not asked for (it then receives nothing).
        host = egress.host_of(url)
        if egress.is_host_name(host):
            egress.ask(_customer_ref(), host, egress.EgressPurpose.WEBHOOK,
                       label=trust.actor_labels().get(actor_public_id, ""))
        return {**endpoint_dict(row, with_permit=True), "secret": secret}


def _partner_key(receiver_kind: str, partner_client: Any) -> str:
    """DEV-827: a partner address names one of this customer's partner keys that is not revoked;
    no other kind of address may name one."""
    if receiver_kind != "partner":
        if partner_client:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["partner_client"])
        return ""
    from .models import ClientState, PartnerClient

    if not isinstance(partner_client, str) or not PartnerClient.objects.filter(
            public_id=partner_client, **_scope()).exclude(state=ClientState.REVOKED).exists():
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["partner_client"])
    return partner_client


def partner_keys_among(refs: set[str]) -> set[str]:
    """Which of these actor references are this customer's partner keys (DEV-827)."""
    from .models import PartnerClient

    if not refs:
        return set()
    return set(PartnerClient.objects.filter(public_id__in=refs, **_scope())
               .values_list("public_id", flat=True))


def _send(
    ep: WebhookEndpoint, body: bytes, delivery_id: str, transport: Transport, now: dt.datetime
) -> tuple[int, bytes]:
    if not egress.may_send(_customer_ref(), ep.url, egress.EgressPurpose.WEBHOOK):
        # Every refused send is audited here, in the customer's own record (AT-22, DEV-635): the
        # endpoint, the purpose and the host only, never what would have been sent.
        record(actor_ref="system", action="egress.refused", object_type="webhook_endpoint",
               object_ref=ep.public_id, outcome=AuditOutcome.DENIED,
               reason_code="address_not_approved",
               details={"purpose": egress.EgressPurpose.WEBHOOK.value,
                        "host": egress.host_of(ep.url)})
        raise EgressNotPermitted("address not approved")
    stamp = int(now.timestamp())
    headers = {
        "Content-Type": "application/json", "User-Agent": "Zoiko-Webhooks/1",
        "Zoiko-Delivery-Id": delivery_id,
        "Zoiko-Signature": signature_header(
            _secret_of(ep), ep.key_id, stamp, delivery_id, body),
    }
    return transport(ep.url, headers, body, TIMEOUT_SECONDS)


def verify_endpoint(
    *, endpoint_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None, transport: Transport | None = None, clock: Clock | None = None,
) -> dict[str, Any]:
    """Prove the address is the registrant's: send a signed challenge, which the receiver must
    answer with 2xx and JSON `{"challenge": "<same value>"}`. Only then is the endpoint active."""
    _managed(decision, actor_public_id, organization_ref)
    send = transport or http_post
    now = utc_now(clock)
    with transaction.atomic():
        ep = _own(endpoint_ref)
        if ep.state == EndpointState.REVOKED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        challenge = secrets.token_urlsafe(16)
        not_approved = False
        body = json.dumps({"type": "webhook.ping.v1", "challenge": challenge},
                          separators=(",", ":"), sort_keys=True).encode()
        try:
            status, answer = _send(ep, body, secrets.token_hex(16), send, now)
            ok = 200 <= status < 300 and json.loads(answer or b"{}").get("challenge") == challenge
        except EgressNotPermitted:
            ok, not_approved = False, True
        except (UnsafeTarget, OSError, ValueError, AttributeError):
            ok = False
        if not ok:
            record(actor_ref=actor_public_id, action="integration.verify_failed",
                   object_type="webhook_endpoint", object_ref=ep.public_id,
                   outcome=AuditOutcome.DENIED,
                   reason_code="address_not_approved" if not_approved else "")
            if not_approved:       # Zoiko has not approved the address yet (DEV-384)
                raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["address_not_approved"])
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["url"])
        if ep.state == EndpointState.PENDING:
            ep.state = EndpointState.ACTIVE
        ep.verified_at = now
        ep.entity_version += 1
        ep.save(update_fields=["state", "verified_at", "entity_version", "updated_at"])
        record(actor_ref=actor_public_id, action="integration.verified",
               object_type="webhook_endpoint", object_ref=ep.public_id,
               outcome=AuditOutcome.ALLOWED)
        return endpoint_dict(ep)


def set_state(
    *, endpoint_ref: str, step: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """pause, resume (only an already-verified address) or revoke (final)."""
    _managed(decision, actor_public_id, organization_ref)
    with transaction.atomic():
        ep = _own(endpoint_ref)
        if ep.state == EndpointState.REVOKED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if step == "pause":
            target = EndpointState.PAUSED
        elif step == "resume":
            if ep.verified_at is None:
                raise ZoikoError(ErrorCode.CONFLICT_VERSION)   # verify first
            target = EndpointState.ACTIVE
        elif step == "revoke":
            target = EndpointState.REVOKED
        else:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if ep.state != target:
            ep.state = target
            if target == EndpointState.ACTIVE:
                ep.failure_streak = 0
            ep.entity_version += 1
            ep.save(update_fields=["state", "failure_streak", "entity_version", "updated_at"])
            record(actor_ref=actor_public_id, action=f"integration.{step}",
                   object_type="webhook_endpoint", object_ref=ep.public_id,
                   outcome=AuditOutcome.ALLOWED)
        return endpoint_dict(ep)


def rotate_secret(
    *, endpoint_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """A new secret and key id, shown once. The old secret stops working at once."""
    _managed(decision, actor_public_id, organization_ref)
    with transaction.atomic():
        ep = _own(endpoint_ref)
        if ep.state == EndpointState.REVOKED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        ep.key_id, secret = _new_secret()
        ep.secret_enc = encrypt(secret, tenant_id=ep.tenant_id,
                                context=_secret_context(ep.public_id))
        ep.entity_version += 1
        ep.save(update_fields=["key_id", "secret_enc", "entity_version", "updated_at"])
        record(actor_ref=actor_public_id, action="integration.secret_rotated",
               object_type="webhook_endpoint", object_ref=ep.public_id,
               outcome=AuditOutcome.ALLOWED)
        return {**endpoint_dict(ep), "secret": secret}


def list_endpoints() -> list[dict[str, Any]]:
    rows = WebhookEndpoint.objects.filter(**_scope()).order_by("-created_at")
    return [endpoint_dict(r, with_permit=True) for r in rows]


def undelivered_count() -> int:
    """Deliveries not yet made: waiting, retrying or given up (a number only, DEV-465)."""
    return WebhookDelivery.objects.filter(**_scope()).exclude(
        state=DeliveryState.DELIVERED).count()


def gave_up_count() -> int:
    """How many deliveries have given up and wait for a person (a number only)."""
    return WebhookDelivery.objects.filter(state=DeliveryState.DEAD_LETTER, **_scope()).count()


def list_deliveries(
    state: str | None = None, limit: int = 100, page: pagination.PageRequest | None = None
) -> list[dict[str, Any]]:
    rows = WebhookDelivery.objects.select_related("endpoint").filter(**_scope())
    if state:
        if state not in DeliveryState.values:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["state"])
        rows = rows.filter(state=state)
    return [delivery_dict(d) for d in pagination.apply(rows, page, cap=min(limit, 200))]


def redrive(
    *, delivery_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None, clock: Clock | None = None,
) -> dict[str, Any]:
    """Put a dead-lettered delivery back in the queue (a person decided it is worth another go)."""
    _managed(decision, actor_public_id, organization_ref)
    with transaction.atomic():
        row = (WebhookDelivery.objects.select_for_update(of=("self",)).select_related("endpoint")
               .filter(public_id=delivery_ref, **_scope()).first())
        if row is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if row.state != DeliveryState.DEAD_LETTER or row.endpoint.state == EndpointState.REVOKED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.state = DeliveryState.PENDING
        row.attempts = 0
        row.last_error = ""
        row.next_attempt_at = utc_now(clock)
        row.entity_version += 1
        row.save(update_fields=["state", "attempts", "last_error", "next_attempt_at",
                                "entity_version", "updated_at"])
        record(actor_ref=actor_public_id, action="integration.redrive",
               object_type="webhook_delivery", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        return delivery_dict(row)


# ------------------------------------------------------------------ queueing events
UPDATE_REQUEST = "partner_workflow.update_requested.v1"
REQUEST_CODES = "https://zoiko.example/fhir/CodeSystem/partner-request"
WORKFLOW_IDS = "https://zoiko.example/fhir/NamingSystem/workflow"


def update_request_resource(event: PublishedEvent) -> dict[str, Any]:
    """GHE-16 TC57 (DEV-769): Zoiko's own ask of a partner, as a FHIR CommunicationRequest. It
    names the workflow by reference and holds nothing about a person: no subject, no text."""
    return {
        "resourceType": "CommunicationRequest", "id": str(event.payload.get("request_ref", "")),
        "status": "active",
        "category": [{"coding": [{"system": REQUEST_CODES, "code": "update-requested"}]}],
        "authoredOn": event.occurred_at.isoformat(),
        "about": [{"identifier": {"system": WORKFLOW_IDS,
                                  "value": str(event.payload.get("instance_ref", ""))}}],
    }


def _body_of(event: PublishedEvent) -> str:
    data = (update_request_resource(event) if event.event_type == UPDATE_REQUEST
            else event.payload)
    return json.dumps({
        "id": str(event.event_id), "type": event.event_type,
        "occurred_at": event.occurred_at.isoformat(),
        "aggregate": {"type": event.aggregate_type, "ref": event.aggregate_ref},
        "data": data,
    }, separators=(",", ":"), sort_keys=True)


def enqueue(event: PublishedEvent) -> None:
    """Called inside the event's own tenant: queue one delivery per matching active endpoint."""
    body = _body_of(event)
    now = utc_now()
    for ep in WebhookEndpoint.objects.filter(state=EndpointState.ACTIVE, **_scope()):
        if not any(event.event_type.startswith(t) for t in ep.topics):
            continue
        if not may_receive(ep.receiver_kind, event.event_type):    # never, whatever it asked for
            continue
        if ep.receiver_kind == "partner" and (
                not ep.partner_client_ref
                or event.payload.get("partner_client_ref") != ep.partner_client_ref):
            continue                                   # DEV-827: only that partner's own news
        WebhookDelivery.objects.get_or_create(
            endpoint=ep, event_id=event.event_id,
            defaults={"event_type": event.event_type, "body": body, "next_attempt_at": now,
                      "owner_ref": ep.created_by_ref, "policy_digest": policy.POLICY_DIGEST,
                      "body_digest": hashlib.sha256(body.encode()).hexdigest(), **_scope()})


def register_subscribers() -> None:
    for family in FAMILIES + PARTNER_FAMILIES:
        try:
            subscribe(f"integration.webhooks.{family.rstrip('.')}", family, enqueue)
        except ValueError:      # already registered (the app registry was loaded twice in a test)
            pass


# ------------------------------------------------------------------ sending
def _delay(attempts: int) -> dt.timedelta:
    seconds = min(MAX_DELAY_SECONDS, BASE_DELAY_SECONDS * 2 ** max(attempts - 1, 0))
    return dt.timedelta(seconds=seconds * random.uniform(0.5, 1.5))  # noqa: S311


def _attempt(row: WebhookDelivery, transport: Transport, now: dt.datetime) -> None:
    ep = row.endpoint
    if ep.state == EndpointState.REVOKED:
        row.state, row.last_error = DeliveryState.DEAD_LETTER, "endpoint_revoked"
        return
    row.attempts += 1
    status: int | None = None
    error = ""
    try:
        status, _ = _send(ep, row.body.encode(), str(row.delivery_id), transport, now)
    except EgressNotPermitted:
        error = "address_not_approved"      # DEV-384: resend it once Zoiko has approved it
    except UnsafeTarget:
        error = "unsafe_target"
    except Exception as exc:    # noqa: BLE001 - only the class name is kept (messages can hold data)
        error = type(exc).__name__
    row.last_status, row.last_error = status, error
    if status is not None and 200 <= status < 300:
        row.state, row.delivered_at, row.last_error = DeliveryState.DELIVERED, now, ""
        ep.failure_streak = 0
    elif error in ("unsafe_target", "address_not_approved") or (
        status is not None and 400 <= status < 500 and status not in _RETRYABLE_STATUS
    ):
        row.state = DeliveryState.DEAD_LETTER               # a clear "no": do not hammer it
    elif row.attempts >= MAX_ATTEMPTS:
        row.state = DeliveryState.DEAD_LETTER
    else:
        row.state, row.next_attempt_at = DeliveryState.RETRYING, now + _delay(row.attempts)
    if row.state == DeliveryState.DEAD_LETTER and error != "address_not_approved":
        ep.failure_streak += 1
        if ep.failure_streak >= PAUSE_AFTER_DEAD_LETTERS and ep.state == EndpointState.ACTIVE:
            ep.state = EndpointState.PAUSED                  # stop sending until a person looks
    ep.save(update_fields=["failure_streak", "state", "updated_at"])


PER_ENDPOINT = 10     # deliveries one receiver may take in one pass (C-02, DEV-639)


def deliver_due(
    *, transport: Transport | None = None, limit: int = 50, clock: Clock | None = None
) -> dict[str, int]:
    """Send what is due in the CURRENT tenant. A paused endpoint's deliveries wait.

    Fair between receivers (GHE-18 C-02, DEV-639): each address gets at most PER_ENDPOINT
    deliveries a pass, and once one fails in a pass the rest of that address's wait for the next
    pass, so a receiver that is down never holds the others up, however much it has queued."""
    send = transport or http_post
    now = utc_now(clock)
    counts = {"delivered": 0, "retrying": 0, "dead_letter": 0}
    with transaction.atomic():
        waiting = (WebhookDelivery.objects
                   .filter(state__in=(DeliveryState.PENDING, DeliveryState.RETRYING),
                           next_attempt_at__lte=now, **_scope())
                   .exclude(endpoint__state=EndpointState.PAUSED))
        due: list[WebhookDelivery] = []
        for endpoint_id in sorted(set(waiting.values_list("endpoint_id", flat=True))):
            due.extend(waiting.filter(endpoint_id=endpoint_id)
                       .select_for_update(skip_locked=True, of=("self",))
                       .select_related("endpoint").order_by("next_attempt_at")[:PER_ENDPOINT])
        due = sorted(due, key=lambda d: d.next_attempt_at)[:limit]
        failing: set[uuid.UUID] = set()
        for row in due:
            if row.endpoint_id in failing:
                continue                     # this address failed already in this pass
            _attempt(row, send, now)
            if row.state != DeliveryState.DELIVERED:
                failing.add(row.endpoint_id)
            row.entity_version += 1
            row.save(update_fields=["state", "attempts", "next_attempt_at", "last_status",
                                    "last_error", "delivered_at", "entity_version", "updated_at"])
            if row.state in counts:
                counts[row.state] += 1
    return counts


def dlq_alert_threshold() -> int:
    raw = int(getattr(settings, "WEBHOOK_DLQ_ALERT_THRESHOLD", DEFAULT_DLQ_ALERT_THRESHOLD))
    return max(1, raw)


def deliver_all_tenants(*, transport: Transport | None = None, limit: int = 50) -> dict[str, int]:
    """For the worker: every tenant in turn, alerting the platform log when dead letters cross
    the configured threshold (TC43)."""
    total = {"delivered": 0, "retrying": 0, "dead_letter": 0}
    threshold = dlq_alert_threshold()
    over: list[tuple[str, str, int]] = []
    for tenant in trust.list_tenants():
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            # AT34 (DEV-608): a suspended customer's queued messages wait until it is reinstated.
            if tenant["status"] == "active":
                for key, value in deliver_due(transport=transport, limit=limit).items():
                    total[key] += value
            gave_up = gave_up_count()
            if gave_up >= threshold:
                over.append((tenant["public_id"], tenant.get("name", ""), gave_up))
    for tid, tname, count in over:
        trust.open_platform_incident(
            title=f"Webhook dead-letter threshold exceeded ({tid})",
            details=(
                f"{tname or tid} ({tid}) has {count} webhook deliveries in dead_letter "
                f"(threshold {threshold}). Review delivery attempts and redrive once healthy."
            ),
            safety_impact=False,
        )
    return total



# ------------------------------------------------------------------ regional support (T-54)
SUPPORT_FIELDS = (
    "public_id", "event_type", "state", "attempts", "next_attempt_at", "last_status",
    "last_error", "created_at", "delivered_at",
)


def support_attempts(limit: int = 50) -> dict[str, Any]:
    """What Zoiko's regional support may see of this customer's delivery attempts (GHE-13 T-54,
    DEV-328): counts by state, and the attempts not yet delivered with STATUS ONLY. Never the
    message, its fingerprint, the address it goes to, or who registered it. Plus how many FHIR
    messages are held for the customer's staff (a count only)."""
    from .models import FhirQuarantine, FhirQuarantineState

    rows = WebhookDelivery.objects.filter(**_scope())
    counts = {state: rows.filter(state=state).count() for state in DeliveryState.values}
    stuck = rows.exclude(state=DeliveryState.DELIVERED).order_by("next_attempt_at")
    attempts = []
    for d in stuck[: min(limit, 200)]:
        full = {
            "public_id": d.public_id, "event_type": d.event_type, "state": d.state,
            "attempts": d.attempts, "next_attempt_at": d.next_attempt_at.isoformat(),
            "last_status": d.last_status, "last_error": d.last_error,
            "created_at": d.created_at.isoformat(),
            "delivered_at": d.delivered_at.isoformat() if d.delivered_at else None,
        }
        attempts.append({k: full[k] for k in SUPPORT_FIELDS})
    held = FhirQuarantine.objects.filter(state=FhirQuarantineState.HELD, **_scope()).count()
    return {"counts": counts, "attempts": attempts, "fhir_held": held}
