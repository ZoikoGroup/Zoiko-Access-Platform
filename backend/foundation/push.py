"""Push notifications to a browser or an installed app (A11): standard Web Push, queued in the
change's own transaction and sent later by the worker, like texts.

A push shows on a lock screen, so like a text it NEVER carries care details: its words are the
approved text wording (foundation/texts.py TEMPLATES, with their translations and the same approval
rule, DEV-386), never free text. The device's push address and keys are encrypted in the queue and
wiped once the push is sent or given up.

Web Push is two standards, both done here with the `cryptography` library already in use:
  * RFC 8291 / RFC 8188: the message is encrypted for the device (aes128gcm), so the push service
    in between (Google, Apple, Mozilla) cannot read it;
  * RFC 8292 (VAPID): each request is signed with Zoiko's own key, so only Zoiko can push to a
    subscription made with Zoiko's public key.

Providers (`PUSH_PROVIDER`): "webpush" sends; "console" is the development stand-in, which sends
nothing and logs only the kind; "" (the default) sends nothing and leaves pushes waiting.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q

from . import breaker
from .crypto import CryptoError, decrypt, encrypt
from .errors import ErrorCode, ZoikoError
from .models import MailState, QueuedPush
from .timeutil import Clock, utc_now

log = logging.getLogger("zoiko.push")

MAX_ATTEMPTS = 5
CIRCUIT = "push"                         # GHE-08 AT26 (DEV-780): see foundation/breaker.py
CLAIM_FOR = dt.timedelta(minutes=5)
TTL_SECONDS = 24 * 3600                  # a push not delivered within a day is no longer useful
RECORD_SIZE = 4096
TITLE = "Zoiko Access"
URGENCIES = ("normal", "high")


class PushError(RuntimeError):
    pass


class Gone(PushError):
    """The push service says this subscription no longer exists (404 or 410)."""


@dataclass(frozen=True)
class Target:
    endpoint: str
    p256dh: str          # the device's public key, base64url (uncompressed P-256 point)
    auth: str            # the device's 16-byte auth secret, base64url


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ------------------------------------------------------------------ Zoiko's own key (VAPID)
def _private_key() -> ec.EllipticCurvePrivateKey | None:
    """VAPID_PRIVATE_KEY: the raw 32-byte P-256 private value, base64url (what the usual tools
    print). Never logged."""
    raw = str(getattr(settings, "VAPID_PRIVATE_KEY", "") or "")
    if not raw:
        return None
    try:
        return ec.derive_private_key(int.from_bytes(unb64u(raw), "big"), ec.SECP256R1())
    except (ValueError, TypeError):
        log.error("VAPID_PRIVATE_KEY is not a base64url P-256 private value")
        return None


def _raw_public(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962,
                            serialization.PublicFormat.UncompressedPoint)


def public_key() -> str:
    """The key a browser subscribes with (applicationServerKey), or "" when push is not set up."""
    key = _private_key()
    return b64u(_raw_public(key.public_key())) if key else ""


def new_vapid_key() -> str:
    """A new VAPID private value for VAPID_PRIVATE_KEY (printed once by the operator, then kept
    only in the server's environment). Changing it means every device must turn push on again."""
    key = ec.generate_private_key(ec.SECP256R1())
    return b64u(key.private_numbers().private_value.to_bytes(32, "big"))


def available() -> bool:
    return bool(getattr(settings, "PUSH_PROVIDER", "")) and bool(public_key())


def vapid_header(endpoint: str, *, now: float | None = None) -> str:
    """The Authorization header for one push service (RFC 8292): a short-lived ES256 token whose
    audience is the push service's origin, and Zoiko's public key."""
    key = _private_key()
    if key is None:
        raise PushError("no VAPID key")
    parts = urllib.parse.urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}",
              "exp": int((now if now is not None else time.time()) + 12 * 3600),
              "sub": str(getattr(settings, "VAPID_SUBJECT", "") or "mailto:support@zoiko.invalid")}
    signing = (b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
               + "." + b64u(json.dumps(claims, separators=(",", ":")).encode()))
    r, s = decode_dss_signature(key.sign(signing.encode("ascii"), ec.ECDSA(hashes.SHA256())))
    token = signing + "." + b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={token}, k={b64u(_raw_public(key.public_key()))}"


# ------------------------------------------------------------------ the message (RFC 8291)
def encrypt_for(target: Target, payload: bytes, *, salt: bytes | None = None,
                server_key: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """One aes128gcm record readable only by the device. `salt` and `server_key` are for tests;
    normally both are new for every message."""
    device_raw = unb64u(target.p256dh)
    auth = unb64u(target.auth)
    if len(device_raw) != 65 or len(auth) != 16:
        raise PushError("bad subscription keys")
    device = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), device_raw)
    server = server_key or ec.generate_private_key(ec.SECP256R1())
    server_raw = _raw_public(server.public_key())
    shared = server.exchange(ec.ECDH(), device)
    ikm = HKDF(hashes.SHA256(), 32, salt=auth,
               info=b"WebPush: info\x00" + device_raw + server_raw).derive(shared)
    salt = salt or os.urandom(16)
    cek = HKDF(hashes.SHA256(), 16, salt=salt, info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt=salt, info=b"Content-Encoding: nonce\x00").derive(ikm)
    if len(payload) + 1 + 16 > RECORD_SIZE:
        raise PushError("message too long")
    sealed = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)     # \x02: the last record
    return salt + struct.pack("!IB", RECORD_SIZE, len(server_raw)) + server_raw + sealed


# ------------------------------------------------------------------ queueing
def _target_context(subscription_ref: str) -> str:
    return f"push:{subscription_ref}:target"


def queue_push(*, kind: str, subscription_ref: str, target: Target, template: str = "update",
               language: str = "", urgency: str = "normal",
               not_before: dt.datetime | None = None, grant_ref: str = "") -> QueuedPush | None:
    """Queue one push with an approved text wording, in the recipient's language when it has a
    translation. Call inside the change's transaction, in the recipient's tenant. Returns None
    (nothing queued) when that wording is not approved yet: a push is a nudge, not a record, so
    it is not kept waiting the way a held email or text is."""
    from .message_templates import version_of
    from .template_policy import HOLD, decide
    from .texts import TEMPLATES, localized_text

    if not connection.in_atomic_block:
        raise PushError("queue_push() must run inside the same transaction as the change")
    if template not in TEMPLATES or TEMPLATES[template][1]:
        # only wordings with no gaps: a push never carries a value
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["template"])
    if urgency not in URGENCIES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["urgency"])
    key, wording, allowed = localized_text(template, language)
    if decide("text", key, version_of("text", wording, allowed)) == HOLD:
        return None
    from .cell_context import require_context

    ctx = require_context()
    sealed = encrypt(json.dumps({"e": target.endpoint, "p": target.p256dh, "a": target.auth}),
                     tenant_id=ctx.tenant_id, context=_target_context(subscription_ref))
    from .batches import current as current_batch

    return QueuedPush.objects.create(
        batch_ref=current_batch(), cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, kind=kind[:32],
        subscription_ref=subscription_ref, target_enc=sealed, title=TITLE, body=wording,
        urgency=urgency, next_attempt_at=not_before or utc_now(), grant_ref=grant_ref[:22])


def withdraw_for_grant(grant_ref: str) -> int:
    """Cancel every push still waiting that rests on this guardian access (GHE-06 AT-17,
    DEV-666), wiping its device address and text. Returns how many."""
    if not grant_ref:
        return 0
    return QueuedPush.objects.filter(grant_ref=grant_ref, state=MailState.QUEUED).update(
        state=MailState.CANCELLED, body="", target_enc="")


# ------------------------------------------------------------------ providers
# (target, encrypted body, urgency) -> None; raises Gone or another error on failure.
Provider = Callable[[Target, bytes, str], None]


def _console(target: Target, body: bytes, urgency: str) -> None:
    log.info("push (not sent, development): %d bytes, urgency %s", len(body), urgency)


def _webpush(target: Target, body: bytes, urgency: str) -> None:
    if not target.endpoint.startswith("https://"):
        raise PushError("push address must be https")
    req = urllib.request.Request(target.endpoint, data=body, method="POST", headers={  # noqa: S310
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
        "TTL": str(TTL_SECONDS), "Urgency": urgency, "Authorization": vapid_header(target.endpoint),
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 - https checked above
            if resp.status not in (200, 201, 202):
                raise PushError(f"status {resp.status}")
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 410):
            raise Gone(str(exc.code)) from None
        raise PushError(f"status {exc.code}") from None


def _unreachable(exc: Exception) -> bool:
    """Did the push service fail to ANSWER (a timeout, no connection, a 5xx or "slow down")? Its
    refusing one device, or our own bad data, is an answer and does not count."""
    if isinstance(exc, (CryptoError, KeyError, ValueError)):
        return False
    if isinstance(exc, PushError):
        return str(exc).startswith(("status 5", "status 429"))
    return isinstance(exc, OSError)


def circuit_state(clock: Clock | None = None) -> dict[str, Any]:
    """For the platform screen: the breaker and how many pushes wait. Counts only."""
    return {**breaker.state(CIRCUIT, utc_now(clock)), "waiting": QueuedPush.objects.filter(
        state__in=[MailState.QUEUED, MailState.SENDING]).count()}


def provider() -> Provider | None:
    return {"webpush": _webpush, "console": _console}.get(
        str(getattr(settings, "PUSH_PROVIDER", "") or ""))


# ------------------------------------------------------------------ the worker
def _wipe() -> dict[str, Any]:
    return {"target_enc": "", "body": "", "title": "", "locked_until": None}


def send_due_pushes(*, limit: int = 50, clock: Clock | None = None,
                    send: Provider | None = None) -> int:
    """Send due pushes. With no provider configured nothing is sent and pushes keep waiting.
    Claims rows briefly, sends outside the transaction, then records the result."""
    deliver = send or provider()
    if deliver is None:
        return 0
    now = utc_now(clock)
    if breaker.is_open(CIRCUIT, now):
        return 0                                   # the push service is resting: pushes wait
    with transaction.atomic():
        # due ones, and ones a worker took and never finished (it stopped), as for email
        rows = list(QueuedPush.objects.select_for_update(skip_locked=True).filter(
            Q(state=MailState.QUEUED, next_attempt_at__lte=now)
            | Q(state=MailState.SENDING, locked_until__lt=now)).order_by("created_at")[:limit])
        for row in rows:
            row.state, row.attempts = MailState.SENDING, row.attempts + 1
            row.locked_until = now + CLAIM_FOR
            row.save(update_fields=["state", "attempts", "locked_until", "updated_at"])
    sent = 0
    for row in rows:
        if breaker.is_open(CIRCUIT, now):          # it opened part-way: give the rest back intact
            QueuedPush.objects.filter(pk=row.pk, state=MailState.SENDING).update(
                state=MailState.QUEUED, attempts=row.attempts - 1, locked_until=None)
            continue
        try:
            data = json.loads(decrypt(row.target_enc, tenant_id=row.tenant_id,
                                      context=_target_context(row.subscription_ref)))
            target = Target(data["e"], data["p"], data["a"])
            payload = json.dumps({"title": row.title, "body": row.body}).encode()
            deliver(target, encrypt_for(target, payload), row.urgency)
        except Gone:
            breaker.note(CIRCUIT, True, now)
            QueuedPush.objects.filter(pk=row.pk).update(
                state=MailState.FAILED, last_error="gone", gone=True, **_wipe())
        except (CryptoError, KeyError, ValueError, PushError, OSError) as exc:
            if not isinstance(exc, (CryptoError, KeyError, ValueError)):
                breaker.note(CIRCUIT, not _unreachable(exc), now)
            error = type(exc).__name__[:64]
            if row.attempts >= MAX_ATTEMPTS or isinstance(exc, (CryptoError, KeyError)):
                QueuedPush.objects.filter(pk=row.pk).update(
                    state=MailState.FAILED, last_error=error, **_wipe())
            else:
                QueuedPush.objects.filter(pk=row.pk).update(
                    state=MailState.QUEUED, last_error=error, locked_until=None,
                    next_attempt_at=now + dt.timedelta(seconds=min(3600, 30 * 2 ** row.attempts)))
        else:
            breaker.note(CIRCUIT, True, now)
            QueuedPush.objects.filter(pk=row.pk).update(
                state=MailState.SENT, sent_at=now, last_error="", **_wipe())
            sent += 1
    return sent


def gone_subscriptions() -> list[tuple[str, Any, str]]:
    """(cell id, tenant id, subscription ref) of every device the push service said is gone and
    not yet ended in its customer's space (comms ends them, then calls `forget_gone`)."""
    return list(QueuedPush.objects.filter(gone=True).values_list(
        "cell_id", "tenant_id", "subscription_ref").distinct())


def forget_gone(subscription_refs: list[str]) -> None:
    QueuedPush.objects.filter(gone=True, subscription_ref__in=subscription_refs).update(gone=False)


def queue_stats() -> dict[str, int]:
    """Counts only, for the platform screen."""
    return {str(s): QueuedPush.objects.filter(state=s).count()
            for s in (MailState.QUEUED, MailState.SENT, MailState.FAILED)}
