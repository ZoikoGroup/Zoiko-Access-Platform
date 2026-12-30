"""Partners sending to us: credentials, and checking one signed message (GHE-13 WF-04, WF-08).

`receive()` is the whole of WF-08, in this order, and stops at the first failure:

  1  body not over 4 KB                              -> 413
  2  headers well formed                             -> 401 (one answer for every identity failure)
  3  timestamp within 5 minutes of now               -> 401
  4  the key names a live partner of a live customer -> 401
  5  signature over `time.delivery id.exact body`    -> 401 (constant-time comparison)
  6  the partner is within its per-minute budget     -> 429
  7  a delivery id seen before:
       same fingerprint  -> 202 "duplicate" (safe acceptance, nothing happens twice)
       different one     -> 409, nothing stored
  8  the body is JSON of the allowed shape and kind  -> 422, the message is HELD (fingerprint only)
  9  accepted: stored                                -> 202

Nothing here changes any booking, patient or clinical record. A checked message whose type
starts "partner.workflow." (and only from a key the clinic allowed that type) goes, through the
outbox, to the workflow engine for its semantic checks (DEV-499); one the engine refuses is held
here for a person (`hold_workflow_message`), never retried for ever.
Signature proves transport origin only, not that a named licensed person attested anything.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction

from foundation import pagination
from foundation.cell_context import require_context, tenant_transaction
from foundation.crypto import CryptoError, decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.identifiers import PUBLIC_ID
from foundation.outbox import emit
from foundation.payloads import PayloadError, check_reference_payload
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, count_recent, record
from modules.policy import api as policy
from modules.trust import api as trust

from .delivery import sign, sign_v2
from .key_expiry import new_term, refuse_if_expired
from .models import ClientState, InboundEvent, InboundState, PartnerClient
from .subprocessors import is_held, refuse_if_held

WRITE = "write:integration"
WRITE_PLATFORM = "write:platform"
# T-43: what Zoiko records before a secret exists. Decided 27 Nov 2026 (DEV-401): identity, a
# signed contract ("legal"), the security questionnaire, and a passed sandbox test run.
CHECKS = ("identity", "legal", "security", "sandbox_test")
# GHE-13 T-31 (DEV-719): a pharmacy that handles medicines also needs its local licence to be
# recorded as seen before it can go live. Sandbox keys, which see only synthetic data, do not.
LICENCE = "licence"
LICENCE_KINDS = ("partner.pharmacy.",)
# GHE-13 T-64 (DEV-766): a LIVE partner also needs proof that its interface was tested by someone
# other than the person who recorded the sandbox test run, naming the report that proves it.
INDEPENDENT = "independent_test"
# GHE-13 T-46 (DEV-770): a LIVE partner also needs its data-protection impact assessment (DPIA)
# recorded as reviewed, naming it, before it has a secret. Sandbox keys see only synthetic data.
DPIA = "dpia"
CHECK_WORDS = {"identity": "Identity checked", INDEPENDENT: "Independent test proof",
               DPIA: "Privacy impact assessment reviewed",
               "legal": "Signed contract",
               "security": "Security questionnaire", "sandbox_test": "Passed sandbox test run",
               LICENCE: "Local licence seen"}


def checks_needed(c: PartnerClient) -> tuple[str, ...]:
    """The checks this partner needs before it has a secret: the four every partner needs, and
    for a live pharmacy its local licence as well."""
    needs_licence = c.environment == "live" and any(
        str(t).startswith(LICENCE_KINDS) for t in (c.allowed_types or []))
    needs = CHECKS + (LICENCE,) if needs_licence else CHECKS
    return needs + (INDEPENDENT, DPIA) if c.environment == "live" else needs
# R10: a partner developer manages its own keys and webhooks (DEV-161)
MANAGING_ROLES = frozenset({"R13", "R10"})
MAX_BODY = 4096
WORKFLOW_PREFIX = "partner.workflow."          # partner updates for the workflow engine (DEV-499)
MAX_SKEW = dt.timedelta(minutes=5)
MAX_CLIENTS = 10
MAX_TYPES = 10
_KEY = re.compile(r"^pc\.([A-Za-z0-9_-]{8,40})\.([0-9a-f]{8})$")
_DELIVERY = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_SIGNATURE = re.compile(r"^t=(?P<t>\d{9,12}),kid=(?P<kid>[A-Za-z0-9._-]{10,80})"
                        r"(?:,aud=(?P<aud>[A-Za-z0-9:._-]{1,80}))?,(?P<v>v1|v2)=(?P<sig>[0-9a-f]{64})$")


@dataclass(frozen=True)
class Signed:
    """A partner's Zoiko-Signature header, read (API trace T-10, DEV-595)."""

    stamp: int
    key_id: str
    customer: str                  # the customer the key id names
    version: str                   # v1 (no audience) or v2 (signs its audience)
    given: str

    def matches(self, secret: str, delivery_id: str, raw_body: bytes) -> bool:
        if self.version == "v2":
            expected = sign_v2(secret, self.stamp, audience(), delivery_id, raw_body)
        else:
            expected = sign(secret, self.stamp, delivery_id, raw_body)
        return hmac.compare_digest(expected, self.given)


def audience() -> str:
    """Who a partner's message must be for: this region's partner API (DEV-595)."""
    return f"zoiko:{settings.ZOIKO_CELL_ID}:partner"


def audience_required() -> bool:
    value = str(getattr(settings, "ZOIKO_PARTNER_AUDIENCE", "required")).strip().lower()
    return value != "optional"


def read_signature(signature: str, delivery_id: str, now: dt.datetime) -> Signed:
    """The header's parts, or UNAUTHENTICATED (the same answer for every identity failure). A v2
    signature must name this region's partner API; one for another region or service is refused.
    The older v1, which names no audience, is accepted only where the setting allows it."""
    parsed = _SIGNATURE.match(signature or "")
    key = _KEY.match(parsed.group("kid")) if parsed else None
    if not parsed or not key or not _DELIVERY.match(delivery_id or ""):
        raise ZoikoError(ErrorCode.UNAUTHENTICATED)
    version, aud = parsed.group("v"), parsed.group("aud")
    if version == "v2":
        if aud is None or not hmac.compare_digest(aud, audience()):
            raise ZoikoError(ErrorCode.UNAUTHENTICATED)
    elif aud is not None or audience_required():
        raise ZoikoError(ErrorCode.UNAUTHENTICATED)
    stamp = int(parsed.group("t"))
    if abs(now - dt.datetime.fromtimestamp(stamp, dt.timezone.utc)) > MAX_SKEW:
        raise ZoikoError(ErrorCode.UNAUTHENTICATED)
    return Signed(stamp, parsed.group("kid"), key.group(1), version, parsed.group("sig"))
_EVENT_TYPE = re.compile(r"^[a-z][a-z0-9_.]{2,90}\.v[0-9]{1,3}$")
_PREFIX = re.compile(r"^partner\.[a-z][a-z0-9_.]{0,60}$")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _secret_context(public_id: str) -> str:
    return f"integration:{public_id}:client-secret"


# Senders of results (T-27, DEV-604/DEV-826): these must name the partner they speak for.
RESULT_TYPES = ("partner.lab.", "partner.imaging.")


def sends_results(types: list[str] | None) -> bool:
    return any(str(t).startswith(RESULT_TYPES) for t in (types or []))


def client_dict(c: PartnerClient) -> dict[str, Any]:
    return {
        "public_id": c.public_id, "label": c.label, "key_id": c.key_id,
        "allowed_types": list(c.allowed_types), "state": c.state,
        "rate_per_minute": c.rate_per_minute, "created_at": c.created_at.isoformat(),
        "scopes": scopes_of(c), "environment": c.environment,
        "speaks_for": c.speaks_for, "redirect_uris": list(c.redirect_uris or []),
        # DEV-826: a results sender registered before the link was required, still without it.
        "needs_partner_link": (sends_results(c.allowed_types) and not c.speaks_for
                               and c.state != ClientState.REVOKED),
        "patient_id_authority": c.patient_id_authority,
        "checks": {name: name in (c.validation or {}) for name in checks_needed(c)},
        "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None,
        "secret_expires_at": c.secret_expires_at.isoformat() if c.secret_expires_at else None,
        "previous_secret_until": (c.previous_secret_until.isoformat()
                                  if c.previous_secret_enc and c.previous_secret_until else None),
        "subprocessors": list(c.subprocessors or []),
        "proposed_subprocessors": c.proposed_subprocessors, "held": is_held(c),
    }


def event_dict(e: InboundEvent) -> dict[str, Any]:
    return {
        "public_id": e.public_id, "client": e.client.public_id, "client_label": e.client.label,
        "delivery_id": e.delivery_id, "event_type": e.event_type, "state": e.state,
        "reason": e.reason, "body_digest": e.body_digest, "created_at": e.created_at.isoformat(),
    }


# ------------------------------------------------------------------ the partner's credential
def _managed(decision: policy.Decision, actor: str, organization_ref: str | None) -> None:
    policy.check_receipt(decision, actor_public_id=actor, operation=WRITE,
                         organization_public_id=organization_ref)
    if decision.role_code not in MANAGING_ROLES:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _own(ref: str) -> PartnerClient:
    found = PartnerClient.objects.select_for_update().filter(public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def _clean_types(types: Any) -> list[str]:
    if not isinstance(types, list) or not 1 <= len(types) <= MAX_TYPES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["allowed_types"])
    clean = sorted({str(t) for t in types})
    if any(not _PREFIX.match(t) for t in clean):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["allowed_types"])
    return clean


# What a key may do on the public API (DEV-393). events:send is what every key always did.
SCOPES = ("events:send", "catalog:read", "orders:read")
ENVIRONMENTS = ("live", "sandbox")


def scopes_of(c: PartnerClient) -> list[str]:
    """A key made before scopes existed (none recorded) does what keys always did: send events."""
    return sorted(c.scopes) if c.scopes else ["events:send"]


def _clean_scopes(scopes: Any) -> list[str]:
    if scopes is None:
        return ["events:send"]
    if not isinstance(scopes, list) or not scopes or any(s not in SCOPES for s in scopes):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["scopes"])
    return sorted(set(scopes))


def create_client(
    *, label: str, allowed_types: Any, organization_ref: str | None, actor_public_id: str,
    decision: policy.Decision, scopes: Any = None, environment: Any = "live",
    speaks_for: Any = "",
) -> dict[str, Any]:
    """Register a partner. It has NO secret yet (T-43): a Zoiko support person records the
    identity, legal and security checks first, then `issue_client_secret` shows the secret once.
    `speaks_for`: the partner organisation whose results it sends (T-27, DEV-604)."""
    _managed(decision, actor_public_id, organization_ref)
    name = " ".join((label or "").split())
    if not 2 <= len(name) <= 80 or any(ord(ch) < 32 for ch in name):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["label"])
    chosen = _clean_types(allowed_types)
    granted = _clean_scopes(scopes)
    if environment not in ENVIRONMENTS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["environment"])
    source = speaks_for or ""
    if source and not (isinstance(source, str) and PUBLIC_ID.match(source)):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["speaks_for"])
    if (not source and environment == "live" and sends_results(chosen)
            and getattr(settings, "PARTNER_RESULTS_NEED_SOURCE", True)):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["speaks_for"])   # DEV-826
    ctx = require_context()
    tenant_public = trust.tenant_public_id(ctx.tenant_id)
    with transaction.atomic():
        live = PartnerClient.objects.filter(
            environment=str(environment), **_scope()
        ).exclude(state=ClientState.REVOKED)
        if live.count() >= MAX_CLIENTS:
            raise ZoikoError(ErrorCode.RATE_LIMITED)
        row = PartnerClient(label=name, key_id=f"pc.{tenant_public}.{secrets.token_hex(4)}",
                            secret_enc="", allowed_types=chosen, created_by_ref=actor_public_id,
                            scopes=granted, environment=str(environment), speaks_for=source,
                            state=ClientState.PENDING, **_scope())
        row.save()
        record(actor_ref=actor_public_id, action="integration.partner_created",
               object_type="partner_client", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        return client_dict(row)


def set_client_state(
    *, client_ref: str, step: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """suspend (denies at once, keeps the evidence), resume, or revoke (final)."""
    _managed(decision, actor_public_id, organization_ref)
    targets = {"suspend": ClientState.SUSPENDED, "resume": ClientState.ACTIVE,
               "revoke": ClientState.REVOKED}
    if step not in targets:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with transaction.atomic():
        row = _own(client_ref)
        if row.state == ClientState.REVOKED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if row.state == ClientState.PENDING and step != "revoke":
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)     # only issuing the secret activates
        if row.state != targets[step]:
            row.state = targets[step]
            if step != "resume":           # an overlap ends with the key's use (T-14, DEV-503)
                row.previous_secret_enc, row.previous_secret_until = "", None
            row.entity_version += 1
            row.save(update_fields=["state", "previous_secret_enc", "previous_secret_until",
                                    "entity_version", "updated_at"])
            record(actor_ref=actor_public_id, action=f"integration.partner_{step}",
                   object_type="partner_client", object_ref=row.public_id,
                   outcome=AuditOutcome.ALLOWED)
        return client_dict(row)


def set_patient_id_authority(
    *, client_ref: str, authority: Any, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """Record who issues the patient numbers this system sends, or "" for no check."""
    _managed(decision, actor_public_id, organization_ref)
    if not isinstance(authority, str) or not re.fullmatch(r"[A-Za-z0-9 ._:\-]{0,60}", authority):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["authority"])
    with transaction.atomic():
        row = _own(client_ref)
        if row.state == ClientState.REVOKED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.patient_id_authority = authority.strip()
        row.entity_version += 1
        row.save(update_fields=["patient_id_authority", "entity_version", "updated_at"])
        record(actor_ref=actor_public_id, action="integration.partner_authority_set",
               object_type="partner_client", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        return client_dict(row)


def set_speaks_for(
    *, client_ref: str, speaks_for: Any, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """DEV-826: name the partner organisation an existing sender speaks for (T-27). It can be
    changed but never cleared: from then on a result for an order sent elsewhere is held."""
    _managed(decision, actor_public_id, organization_ref)
    if not (isinstance(speaks_for, str) and PUBLIC_ID.match(speaks_for)):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["speaks_for"])
    with transaction.atomic():
        row = _own(client_ref)
        if row.state == ClientState.REVOKED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.speaks_for = speaks_for
        row.entity_version += 1
        row.save(update_fields=["speaks_for", "entity_version", "updated_at"])
        record(actor_ref=actor_public_id, action="integration.partner_source_set",
               object_type="partner_client", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        return client_dict(row)


MAX_OVERLAP_HOURS = 72


def rotate_client_secret(
    *, client_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None, overlap_hours: Any = 0, clock: Clock | None = None,
) -> dict[str, Any]:
    """A new secret, shown once. The old one stops working at once, or, when the administrator
    approves an overlap (GHE-13 T-14, DEV-503: a whole number of hours, at most 72), keeps working
    until the overlap ends, so the partner can switch without losing messages. Never longer."""
    _managed(decision, actor_public_id, organization_ref)
    if (isinstance(overlap_hours, bool) or not isinstance(overlap_hours, int)
            or not 0 <= overlap_hours <= MAX_OVERLAP_HOURS):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["overlap_hours"])
    now = utc_now(clock)
    with transaction.atomic():
        row = _own(client_ref)
        if row.state in (ClientState.REVOKED, ClientState.PENDING):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        secret = f"pcsec_{secrets.token_urlsafe(32)}"
        row.previous_secret_enc = row.secret_enc if overlap_hours else ""
        row.previous_secret_until = (now + dt.timedelta(hours=overlap_hours)
                                     if overlap_hours else None)
        row.secret_enc = encrypt(secret, tenant_id=row.tenant_id,
                                 context=_secret_context(row.public_id))
        row.entity_version += 1
        term = new_term(row, now)                                # T-53: a fresh term
        row.save(update_fields=["secret_enc", "previous_secret_enc", "previous_secret_until",
                                "entity_version", "updated_at", *term])
        record(actor_ref=actor_public_id, action="integration.partner_secret_rotated",
               object_type="partner_client", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED, details={"overlap_hours": overlap_hours})
        return {**client_dict(row), "secret": secret}


def _signed_by_previous(client: PartnerClient, signed: Signed, delivery_id: str, raw_body: bytes,
                        now: dt.datetime) -> bool:
    """Within an approved overlap only: was it signed with the secret before the rotation?"""
    if (not client.previous_secret_enc or client.previous_secret_until is None
            or now >= client.previous_secret_until):
        return False
    try:
        old = decrypt(client.previous_secret_enc, tenant_id=client.tenant_id,
                      context=_secret_context(client.public_id))
    except CryptoError:
        return False
    return signed.matches(old, delivery_id, raw_body)


def record_check(
    *, customer_ref: str, client_ref: str, check: str, note: Any, actor_public_id: str,
    decision: policy.Decision, platform_organization_ref: str | None, clock: Clock | None = None,
) -> dict[str, Any]:
    """A Zoiko support person records ONE of the identity, legal or security checks for a
    customer's partner, with a note saying what was looked at (T-43). Only for a partner that has
    no secret yet. Nothing is checked automatically: this is a person's statement."""
    policy.check_receipt(decision, actor_public_id=actor_public_id, operation=WRITE_PLATFORM,
                         organization_public_id=platform_organization_ref)
    if check not in CHECKS + (LICENCE, INDEPENDENT, DPIA):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    clean = " ".join(str(note or "").split())
    if not 3 <= len(clean) <= 300 or any(ord(ch) < 32 for ch in clean):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    target = next((t for t in trust.list_tenants() if t["public_id"] == customer_ref), None)
    if target is None or target["type"] == "platform":
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction(trust.context_for(customer_ref)), transaction.atomic():
        row = _own(client_ref)
        if row.state != ClientState.PENDING:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if check not in checks_needed(row):
            raise ZoikoError(ErrorCode.NOT_FOUND)           # this partner has no such check
        # T-64: the person who ran the sandbox test cannot also be its independent proof.
        other = {"sandbox_test": INDEPENDENT, INDEPENDENT: "sandbox_test"}.get(check)
        if other and (row.validation or {}).get(other, {}).get("by") == actor_public_id:
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["independent"])
        row.validation = {**(row.validation or {}), check: {
            "by": actor_public_id, "note": clean, "at": utc_now(clock).isoformat()}}
        row.entity_version += 1
        row.save(update_fields=["validation", "entity_version", "updated_at"])
        record(actor_ref=actor_public_id, action=f"integration.partner_check_{check}",
               object_type="partner_client", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        return client_dict(row)


def pending_for_platform() -> list[dict[str, Any]]:
    """For Zoiko support: every customer's partners still waiting for checks (no secrets, no
    notes), oldest first."""
    found: list[dict[str, Any]] = []
    for tenant in trust.list_tenants():
        if tenant["type"] == "platform":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            for c in PartnerClient.objects.filter(state=ClientState.PENDING, **_scope()):
                found.append({"customer_ref": tenant["public_id"],
                              "customer_name": tenant["name"], **client_dict(c)})
    return sorted(found, key=lambda r: r["created_at"])


def issue_client_secret(
    *, client_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """Only after all three checks are recorded: make the secret, show it ONCE, go live."""
    _managed(decision, actor_public_id, organization_ref)
    with transaction.atomic():
        row = _own(client_ref)
        if row.state != ClientState.PENDING:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if any(name not in (row.validation or {}) for name in checks_needed(row)):
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        # DEV-401: the first partners are a laboratory and a pharmacy; other kinds wait.
        # Sandbox keys (DEV-404) are isolated from live clinic queues, so any kind may test.
        live = tuple(getattr(settings, "PARTNER_LIVE_KINDS", ()))
        if row.environment == "live" and any(
            not t.startswith(live) for t in (row.allowed_types or [])
        ):
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["partner_kind"])
        # DEV-824: live workflow updates only for a laboratory or home-care key.
        types = row.allowed_types or []
        carriers = tuple(getattr(settings, "PARTNER_WORKFLOW_LIVE_WITH", ()))
        if (row.environment == "live" and any(t.startswith("partner.workflow.") for t in types)
                and not any(t.startswith(carriers) for t in types)):
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["partner_kind"])
        secret = f"pcsec_{secrets.token_urlsafe(32)}"
        row.secret_enc = encrypt(secret, tenant_id=row.tenant_id,
                                 context=_secret_context(row.public_id))
        row.state = ClientState.ACTIVE
        row.entity_version += 1
        term = new_term(row, utc_now())                          # T-53
        row.save(update_fields=["secret_enc", "state", "entity_version", "updated_at", *term])
        record(actor_ref=actor_public_id, action="integration.partner_secret_issued",
               object_type="partner_client", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
        return {**client_dict(row), "secret": secret}


def list_clients() -> list[dict[str, Any]]:
    rows = PartnerClient.objects.filter(**_scope()).order_by("-created_at")
    return [client_dict(r) for r in rows]


def list_events(
    state: str | None = None, limit: int = 100, page: pagination.PageRequest | None = None
) -> list[dict[str, Any]]:
    rows = InboundEvent.objects.select_related("client").filter(**_scope())
    if state:
        if state not in InboundState.values:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["state"])
        rows = rows.filter(state=state)
    return [event_dict(e) for e in pagination.apply(rows, page, cap=min(limit, 200))]


# ------------------------------------------------------------------ one signed message arriving
Answer = tuple[int, dict[str, Any], dict[str, str]]     # status, body, extra headers


def _reply(status: int, **body: Any) -> Answer:
    return status, body, {}


def receive(*, raw_body: bytes, signature: str, delivery_id: str, clock: Clock | None = None
            ) -> Answer:
    """Check and store one partner message. Raises UNAUTHENTICATED for every identity failure."""
    now = utc_now(clock)
    if len(raw_body) > MAX_BODY:
        return _reply(413, error="body_too_large")
    signed = read_signature(signature, delivery_id, now)
    key_id = signed.key_id
    try:
        ctx = trust.context_for(signed.customer)
    except ZoikoError:
        raise ZoikoError(ErrorCode.UNAUTHENTICATED) from None
    with tenant_transaction(ctx):
        client = (PartnerClient.objects.select_for_update()
                  .filter(key_id=key_id, state=ClientState.ACTIVE, **_scope()).first())
        if client is None:
            raise ZoikoError(ErrorCode.UNAUTHENTICATED)
        try:
            secret = decrypt(client.secret_enc, tenant_id=client.tenant_id,
                             context=_secret_context(client.public_id))
        except CryptoError:
            raise ZoikoError(ErrorCode.UNAUTHENTICATED) from None
        forged = not (signed.matches(secret, delivery_id, raw_body)
                      or _signed_by_previous(client, signed, delivery_id, raw_body, now))
        if not forged:
            return _checked(client, raw_body, delivery_id, now)
    # A live key with a wrong signature: someone has the key id but not the secret. Refused as
    # every identity failure is, and counted outside the refused request (T-52, DEV-502).
    _note_forged(ctx, client.public_id, now)
    raise ZoikoError(ErrorCode.UNAUTHENTICATED)


FORGED_WINDOW = dt.timedelta(minutes=15)
FORGED_ALERT_AT = 5
FORGED_TITLE = "Partner messages with forged signatures"


def _note_forged(ctx: Any, client_ref: str, now: dt.datetime) -> None:
    """GHE-13 T-52 (DEV-502): each forged signature on a live key is audited; the fifth within 15
    minutes for one key opens one platform security incident (counts only: no key, customer or
    message) and tells the clinic's administrators on their audit trail."""
    with tenant_transaction(ctx):
        record(actor_ref="system", action="integration.partner_signature_forged",
               object_type="partner_client", object_ref=client_ref,
               outcome=AuditOutcome.DENIED)
        recent = count_recent(action="integration.partner_signature_forged",
                              object_ref=client_ref, since=now - FORGED_WINDOW)
    if recent >= FORGED_ALERT_AT:
        trust.open_platform_incident(
            title=FORGED_TITLE,
            details=(f"{recent} partner messages in 15 minutes carried a live key id with a wrong "
                     "signature. They were all refused. Someone may hold a partner's key id "
                     "without its secret: check the partner's audit trail and rotate the key."))


def _checked(client: PartnerClient, raw_body: bytes, delivery_id: str, now: dt.datetime
             ) -> Answer:
    """The signature is right: the rest of the door, in order."""
    refuse_if_expired(client, now)                               # T-53 (DEV-457)
    refuse_if_held(client)                                       # TC56 (DEV-459)
    if getattr(client, "environment", "live") != "live":      # sandbox keys cannot hit live queues
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["environment"])
    if "events:send" not in scopes_of(client):                 # a read-only key (DEV-393)
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return _accept(client, raw_body, delivery_id, now)


def _accept(client: PartnerClient, raw_body: bytes, delivery_id: str, now: dt.datetime) -> Answer:
    digest = hashlib.sha256(raw_body).hexdigest()
    recent = InboundEvent.objects.filter(
        client=client, created_at__gte=now - dt.timedelta(minutes=1), **_scope()).count()
    if recent >= client.rate_per_minute:
        return 429, {"error": "rate_limited"}, {"Retry-After": "60"}
    seen = InboundEvent.objects.filter(client=client, delivery_id=delivery_id, **_scope()).first()
    if seen is not None:
        if seen.body_digest == digest:
            return _reply(202, received=True, duplicate=True, id=seen.public_id)
        return _reply(409, error="delivery_id_reused_with_different_content")
    client.last_used_at = now
    client.save(update_fields=["last_used_at", "updated_at"])
    event_type, reason = "", ""
    try:
        data = json.loads(raw_body)
        if not isinstance(data, dict) or set(data) - {"type", "data"}:
            raise ValueError
        event_type = str(data.get("type", ""))
        if not _EVENT_TYPE.match(event_type):
            raise ValueError
        check_reference_payload(data.get("data") or {})
        if not any(event_type.startswith(p) for p in client.allowed_types):
            reason = "unsupported_event"
    except (ValueError, TypeError, PayloadError):
        reason = "schema"
    try:
        with transaction.atomic():
            row = InboundEvent.objects.create(
                client=client, delivery_id=delivery_id, event_type=event_type[:100],
                body_digest=digest, body="" if reason else raw_body.decode("utf-8", "replace"),
                state=InboundState.QUARANTINED if reason else InboundState.RECEIVED,
                reason=reason, **_scope())
            if not reason and event_type.startswith(WORKFLOW_PREFIX):
                emit(event_type="integration.partner_workflow.v1", aggregate_type="inbound_event",
                     aggregate_ref=row.public_id,
                     payload={"message_ref": row.public_id, "kind": event_type[:64]})
    except IntegrityError:          # two copies arrived at once: the other one won
        return _reply(202, received=True, duplicate=True)
    if reason:
        return _reply(422, error=reason, held=True, id=row.public_id)
    return _reply(202, received=True, duplicate=False, id=row.public_id)


# ------------------------------------------------------------------ for the workflow engine
def workflow_message(message_ref: str) -> dict[str, Any] | None:
    """In the CURRENT customer: one accepted partner update for the workflow engine (DEV-499), or
    None when it is not one (or was held since)."""
    row = (InboundEvent.objects.select_related("client")
           .filter(public_id=message_ref, state=InboundState.RECEIVED, **_scope()).first())
    if row is None or not row.event_type.startswith(WORKFLOW_PREFIX):
        return None
    try:
        data = json.loads(row.body).get("data") or {}
    except (ValueError, AttributeError):
        data = {}
    return {"message_ref": row.public_id, "client_ref": row.client.public_id,
            "type": row.event_type, "data": data if isinstance(data, dict) else {}}


def hold_workflow_message(message_ref: str, reason: str) -> None:
    """The engine refused it: held for a person, like any message that cannot be used. Only its
    fingerprint and the reason are kept; the partner is not asked again by us."""
    held = InboundEvent.objects.filter(
        public_id=message_ref, state=InboundState.RECEIVED, **_scope()).update(
        state=InboundState.QUARANTINED, reason=reason[:32], body="")
    if held:
        record(actor_ref="system", action="integration.partner_message_held",
               object_type="inbound_event", object_ref=message_ref, outcome=AuditOutcome.DENIED,
               details={"reason": reason[:32]}, source_ref=message_ref)
