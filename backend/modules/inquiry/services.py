"""Demo and partnership requests from the public website (DEV-451).

Anyone may send one, without signing in: a clinic, hospital, lab, pharmacy, payer, employer or
technology partner asking Zoiko to get in touch. It is stored in Zoiko's own platform space (never
a customer's), with the person's name, email, phone and message sealed, and only Zoiko's support
staff (R11) can read it. No health information is asked for, and nothing about a patient.

Protection, since the form is open to everyone:
  * the network address is limited by the sign-in limiter (foundation/middleware.py);
  * a hidden field people never fill (`website`) catches simple robots: they get the same answer
    as everyone, and nothing is stored;
  * the same email again within 10 minutes is answered with the first reference, stored once;
  * consent to be contacted is required, and which wording they agreed to is kept.
A request is deleted KEEP_DAYS after it was sent.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from typing import Any

from foundation.cell_context import require_context, tenant_transaction
from foundation.crypto import decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.ids import new_public_id
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.trust import api as trust

from .models import Inquiry

KINDS = ("clinic", "hospital", "lab", "pharmacy", "home_care", "payer", "employer", "partner",
         "other")
TOPICS = ("demo", "partner")
STEPS = {"contacted": "contacted", "close": "closed", "reopen": "new"}
CONSENT_TEXT = "v1"            # "Zoiko may contact me about this request." (front-end wording)
KEEP_DAYS = 365
REPEAT_WINDOW = dt.timedelta(minutes=10)
PURGE_EVERY_SECONDS = 24 * 3600

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,24}$")
_PHONE = re.compile(r"^\+?[0-9][0-9 ()-]{5,22}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f‎‏‪-‮⁦-⁩]")


def _platform_ctx() -> Any:
    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        raise ZoikoError(ErrorCode.SERVICE_UNAVAILABLE)
    return trust.context_for(platform["public_id"])


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _context(public_id: str, field: str) -> str:
    return f"inquiry:{public_id}:{field}"


def _clean(value: Any, longest: int) -> str | None:
    """Plain one-line text, or None when it is not text or too long."""
    if value is None:
        return ""
    if not isinstance(value, str):
        return None
    words = " ".join(_CONTROL.sub(" ", value).split())
    return words if len(words) <= longest else None


def _digest(email: str) -> str:
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


def submit(body: dict[str, Any], clock: Clock | None = None) -> dict[str, Any]:
    """Store one request and return its reference. Raises VALIDATION_FAILED naming the fields."""
    now = utc_now(clock)
    if str(body.get("website") or "").strip():          # the hidden robot trap
        return {"reference": new_public_id(), "received": True}
    name, organization = _clean(body.get("name"), 80), _clean(body.get("organization"), 120)
    email = (_clean(body.get("email"), 254) or "").lower()
    phone, city = _clean(body.get("phone"), 24), _clean(body.get("city"), 80)
    raw = body.get("message")
    message = " ".join(raw.split()) if isinstance(raw, str) else ("" if raw is None else None)
    bad = []
    if not name or len(name) < 2:
        bad.append("name")
    if not organization or len(organization) < 2:
        bad.append("organization")
    if not _EMAIL.match(email):
        bad.append("email")
    if phone is None or (phone and not _PHONE.match(phone)):
        bad.append("phone")
    if city is None:
        bad.append("city")
    if message is None or len(message) > 1000:
        bad.append("message")
    if body.get("kind") not in KINDS:
        bad.append("kind")
    if body.get("topic", "demo") not in TOPICS:
        bad.append("topic")
    if body.get("consent") is not True:
        bad.append("consent")
    if bad:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=bad)
    digest = _digest(email)
    with tenant_transaction(_platform_ctx()):
        again = Inquiry.objects.filter(email_digest=digest, created_at__gte=now - REPEAT_WINDOW,
                                       **_scope()).order_by("-created_at").first()
        if again is not None:
            return {"reference": again.public_id, "received": True}
        ref = new_public_id()
        tenant_id = require_context().tenant_id

        def seal(field: str, value: str) -> str:
            return encrypt(value, tenant_id=tenant_id, context=_context(ref, field))

        row = Inquiry.objects.create(
            public_id=ref, kind=str(body["kind"]), topic=str(body.get("topic", "demo")),
            organization=organization or "", city=city or "",
            name_enc=seal("name", name or ""), email_enc=seal("email", email),
            phone_enc=seal("phone", phone) if phone else "",
            message_enc=seal("message", message) if message else "",
            email_digest=digest, consent_text=CONSENT_TEXT)
        record(actor_ref="public", action="inquiry.received", object_type="inquiry",
               object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
               details={"kind": row.kind, "topic": row.topic})
    return {"reference": row.public_id, "received": True}


def _open(row: Inquiry, field: str) -> str:
    token = getattr(row, f"{field}_enc")
    if not token:
        return ""
    return decrypt(token, tenant_id=row.tenant_id, context=_context(row.public_id, field))


def inquiry_dict(row: Inquiry) -> dict[str, Any]:
    return {
        "id": row.public_id, "kind": row.kind, "topic": row.topic,
        "organization": row.organization, "city": row.city,
        "name": _open(row, "name"), "email": _open(row, "email"), "phone": _open(row, "phone"),
        "message": _open(row, "message"), "status": row.status, "note": row.note,
        "handled_by": row.handled_by_ref,
        "handled_at": row.handled_at.isoformat() if row.handled_at else None,
        "received_at": row.created_at.isoformat(),
    }


def list_inquiries(*, status: str | None, actor_ref: str, limit: int = 200) -> list[dict[str, Any]]:
    """Zoiko support's list, newest first. Opening the list is recorded. Call with the platform
    tenant bound."""
    rows = Inquiry.objects.filter(**_scope())
    if status:
        if status not in ("new", "contacted", "closed"):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["status"])
        rows = rows.filter(status=status)
    record(actor_ref=actor_ref, action="inquiry.listed", object_type="inquiry",
           object_ref="inquiries", outcome=AuditOutcome.ALLOWED)
    return [inquiry_dict(r) for r in rows.order_by("-created_at")[:limit]]


def step(inquiry_ref: str, name: str, *, note: Any, actor_ref: str,
         clock: Clock | None = None) -> dict[str, Any]:
    """Mark a request contacted, close it, or reopen it, with an optional note."""
    if name not in STEPS:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    words = _clean(note, 300)
    if words is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    row = Inquiry.objects.select_for_update().filter(public_id=inquiry_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    row.status = STEPS[name]
    row.note = words or row.note
    row.handled_by_ref, row.handled_at = actor_ref, utc_now(clock)
    row.entity_version += 1
    row.save(update_fields=["status", "note", "handled_by_ref", "handled_at", "entity_version",
                            "updated_at"])
    record(actor_ref=actor_ref, action=f"inquiry.{name}", object_type="inquiry",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED)
    return inquiry_dict(row)


def purge_old(clock: Clock | None = None) -> int:
    """The worker's daily job: delete requests older than KEEP_DAYS. Returns how many."""
    with tenant_transaction(_platform_ctx()):
        old = Inquiry.objects.filter(created_at__lt=utc_now(clock) - dt.timedelta(days=KEEP_DAYS),
                                     **_scope())
        count = old.count()
        if count:
            old.delete()
            record(actor_ref="system", action="inquiry.purged", object_type="inquiry",
                   object_ref="inquiries", outcome=AuditOutcome.ALLOWED, details={"count": count})
    return count
