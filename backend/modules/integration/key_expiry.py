"""GHE-13 T-53 (DEV-457): a partner's key does not last for ever.

A secret is good for PARTNER_SECRET_DAYS (365 unless set) from when it is issued or rotated.
Past that, the key is refused with a stable reason (`credential_expired`) after its signature
checks out, so only its owner learns why; nothing it sends is accepted or half-processed, and
other partners are untouched. Rotating the secret starts a new term. A daily job emails the
clinic's administrators once WARN_DAYS before the end and once when it has run out. Keys
issued before this rule have no end.
"""
from __future__ import annotations

import datetime as dt

from django.conf import settings
from django.db import transaction

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import queue_email
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.trust import api as trust

from .models import ClientState, PartnerClient

WARN_DAYS = 14
CHECK_EVERY_SECONDS = 24 * 3600
ADMIN_ROLE = "R13"


def lifetime() -> dt.timedelta:
    return dt.timedelta(days=int(getattr(settings, "PARTNER_SECRET_DAYS", 365)))


def new_term(row: PartnerClient, now: dt.datetime) -> list[str]:
    """Start a fresh term for a newly issued or rotated secret. Returns the changed fields."""
    row.secret_expires_at = now + lifetime()
    row.expiry_warned_at = None
    row.expired_alerted_at = None
    return ["secret_expires_at", "expiry_warned_at", "expired_alerted_at"]


def refuse_if_expired(row: PartnerClient, now: dt.datetime) -> None:
    """Call only after the signature or secret has been checked."""
    if row.secret_expires_at is not None and now >= row.secret_expires_at:
        raise ZoikoError(ErrorCode.UNAUTHENTICATED, fields=["credential_expired"])


def _tell_admins(row: PartnerClient, state: str) -> int:
    sent = 0
    day = row.secret_expires_at.date().isoformat() if row.secret_expires_at else ""
    for org, name in trust.organization_names().items():
        for address in trust.verified_emails_for_role(org, ADMIN_ROLE):
            queue_email(kind="partner_key_expiry", to_address=address, values={
                "name": name[:120], "label": row.label[:120], "day": day, "state": state})
            sent += 1
    return sent


def check_expiry(clock: Clock | None = None) -> int:
    """For the bound clinic: warn once before the end, alert once after it. Returns emails."""
    now = utc_now(clock)
    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    queued = 0
    with transaction.atomic():
        rows = PartnerClient.objects.select_for_update(skip_locked=True).filter(
            state=ClientState.ACTIVE, secret_expires_at__isnull=False, **scope)
        for row in rows:
            ends = row.secret_expires_at
            if ends is None:
                continue
            if now >= ends and row.expired_alerted_at is None:
                row.expired_alerted_at = now
                row.save(update_fields=["expired_alerted_at", "updated_at"])
                queued += _tell_admins(row, "ran out")
                record(actor_ref="system", action="integration.partner_key_expired",
                       object_type="partner_client", object_ref=row.public_id,
                       outcome=AuditOutcome.ALLOWED)
            elif (now < ends and now >= ends - dt.timedelta(days=WARN_DAYS)
                  and row.expiry_warned_at is None):
                row.expiry_warned_at = now
                row.save(update_fields=["expiry_warned_at", "updated_at"])
                queued += _tell_admins(row, "runs out")
    return queued


def check_all_tenants() -> int:
    total = 0
    for tenant in trust.list_tenants():
        if tenant["status"] == "active" and tenant["type"] != "platform":
            with tenant_transaction(trust.context_for(tenant["public_id"])):
                total += check_expiry()
    return total
