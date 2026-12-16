"""Push notifications on a person's own devices (A11).

A login turns push on for a device; from then on, whenever that patient would be emailed or texted
about their own care, each of their devices also gets a push with the fixed "update" wording (never
what changed, never about whom: a lock screen is as public as a text). Guardians and other people a
login acts for get nothing here, as with emails. Sending is foundation/push.py.

Doctors and staff turn push on the same way (A11b) and get two urgent pushes, with the same
wordings their urgent texts use: "A result needs your attention" for a critical result they
ordered, and "Something at your clinic needs a decision" (administrators, once a day) for held
partner requests. They are sent at once, ignoring quiet hours, and at high urgency. A push is a
nudge, not a record: it never counts as having reached someone, so a critical result nobody could
be emailed or texted about still lands on the clinic's "reach the doctor another way" list.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from foundation import push
from foundation.cell_context import CellContext, require_context, tenant_transaction
from foundation.crypto import CryptoError, blind_index, decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.models import QueuedPush
from foundation.timeutil import Clock, utc_now

from .models import PushSubscription

MAX_DEVICES = 10
_KEY = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_LABEL = re.compile(r"^[\w .,()/+-]{0,60}$")
# The push services browsers use. Anything else is refused, so a subscription can never make the
# worker call an address inside Zoiko's own network.
PUSH_HOSTS = (
    "fcm.googleapis.com", ".notify.windows.com", "updates.push.services.mozilla.com",
    "web.push.apple.com", ".push.apple.com",
)


def _host_ok(endpoint: str) -> bool:
    from urllib.parse import urlsplit

    parts = urlsplit(endpoint)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and not parts.port and any(
        host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS)


def _context(public_id: str) -> str:
    return f"comms:push:{public_id}"


def _digest(endpoint: str) -> str:
    return blind_index(endpoint, tenant_id=require_context().tenant_id, context="comms:push")


def subscribe(actor_ref: str, subscription: Any, label: Any = "") -> dict[str, Any]:
    """Turn push on for one device. `subscription` is what the browser's PushManager gives:
    {"endpoint", "keys": {"p256dh", "auth"}}. Signing up the same device again changes nothing."""
    if not push.available():
        raise ZoikoError(ErrorCode.SERVICE_UNAVAILABLE)       # push is not set up on this server
    if not isinstance(subscription, dict) or not isinstance(subscription.get("keys"), dict):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subscription"])
    endpoint = subscription.get("endpoint")
    keys = subscription["keys"]
    if not isinstance(endpoint, str) or len(endpoint) > 1000 or not _host_ok(endpoint):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subscription.endpoint"])
    p256dh, auth = keys.get("p256dh"), keys.get("auth")
    if not (isinstance(p256dh, str) and _KEY.match(p256dh)
            and isinstance(auth, str) and _KEY.match(auth)):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subscription.keys"])
    try:
        push.encrypt_for(push.Target(endpoint, p256dh, auth), b"{}")   # the keys must work
    except (push.PushError, ValueError):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subscription.keys"]) from None
    label = label if isinstance(label, str) else ""
    if not _LABEL.match(label):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["label"])
    ctx = require_context()
    digest = _digest(endpoint)
    live = PushSubscription.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, ended_at__isnull=True)
    found = live.filter(endpoint_digest=digest).first()
    if found is not None and found.actor_ref != actor_ref:
        # the same browser, now signed in as someone else: the earlier login stops getting pushes
        _end(found, "replaced")
        found = None
    if found is None:
        if live.filter(actor_ref=actor_ref).count() >= MAX_DEVICES:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["devices"])
        found = PushSubscription(actor_ref=actor_ref, endpoint_digest=digest,
                                 target_enc="", label=label.strip())
        found.save()
        found.target_enc = encrypt(json.dumps({"e": endpoint, "p": p256dh, "a": auth}),
                                   tenant_id=ctx.tenant_id, context=_context(found.public_id))
        found.save(update_fields=["target_enc", "updated_at"])
    return _shown(found)


def _end(row: PushSubscription, reason: str, clock: Clock | None = None) -> None:
    row.ended_at, row.end_reason, row.target_enc = utc_now(clock), reason, ""
    row.save(update_fields=["ended_at", "end_reason", "target_enc", "updated_at"])


def _shown(row: PushSubscription) -> dict[str, Any]:
    return {"id": row.public_id, "label": row.label, "since": row.created_at.isoformat()}


def devices(actor_ref: str) -> list[dict[str, Any]]:
    ctx = require_context()
    return [_shown(r) for r in PushSubscription.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, actor_ref=actor_ref,
        ended_at__isnull=True).order_by("created_at")]


def turn_off(actor_ref: str, device_id: Any) -> bool:
    """Stop pushes to one of this login's own devices. True if one was on."""
    ctx = require_context()
    if not isinstance(device_id, str):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["device"])
    row = PushSubscription.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, actor_ref=actor_ref,
        public_id=device_id, ended_at__isnull=True).first()
    if row is None:
        return False
    _end(row, "turned_off")
    return True


def push_to_login(actor_ref: str, *, kind: str, language: str = "", urgency: str = "normal",
                  not_before: dt.datetime | None = None, template: str = "update",
                  once_on: dt.date | None = None, grant_ref: str = "") -> int:
    """Queue a push with a fixed, approved wording to each of this login's devices: the "update"
    line for a patient; "urgent" or "urgent_staff" for a doctor or staff member (A11b). Call
    inside the change's transaction, in the login's tenant. `once_on` queues at most one of this
    kind per device on that day (for a daily reminder). Returns how many were queued."""
    if not push.available():
        return 0
    ctx = require_context()
    queued = 0
    for row in PushSubscription.objects.filter(
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, actor_ref=actor_ref,
            ended_at__isnull=True):
        try:
            data = json.loads(decrypt(row.target_enc, tenant_id=ctx.tenant_id,
                                      context=_context(row.public_id)))
        except (CryptoError, ValueError):
            continue
        if once_on is not None and QueuedPush.objects.filter(
                kind=kind[:32], subscription_ref=row.public_id, created_at__date=once_on,
                cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).exists():
            continue
        if push.queue_push(kind=kind, subscription_ref=row.public_id, template=template,
                           target=push.Target(data["e"], data["p"], data["a"]),
                           language=language, urgency=urgency, not_before=not_before,
                           grant_ref=grant_ref):
            queued += 1
    return queued


def end_gone_subscriptions(clock: Clock | None = None) -> int:
    """The worker's follow-up: end, in each customer's own space, every device the push service
    said no longer exists. Returns how many were ended."""
    ended = 0
    by_tenant: dict[tuple[str, Any], list[str]] = {}
    for cell_id, tenant_id, ref in push.gone_subscriptions():
        by_tenant.setdefault((cell_id, tenant_id), []).append(ref)
    for (cell_id, tenant_id), refs in by_tenant.items():
        with tenant_transaction(CellContext(cell_id, tenant_id)):
            for row in PushSubscription.objects.filter(
                    cell_id=cell_id, tenant_id=tenant_id, public_id__in=refs,
                    ended_at__isnull=True):
                _end(row, "gone", clock)
                ended += 1
        push.forget_gone(refs)
    return ended


def send_and_tidy() -> int:
    """The worker's job: send what is due, then end devices that are gone. Returns how many went."""
    sent = push.send_due_pushes()
    end_gone_subscriptions()
    return sent
