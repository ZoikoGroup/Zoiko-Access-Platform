"""A confirmed phone number or email address that reaches the wrong person (GHE-16 TC15, TC46).

Two ways it happens:
  * recycled: the number was given to someone else, or the address is no longer the person's
    (TC15: "destination invalidated and no automatic resend");
  * wrong_recipient: someone reports getting a message meant for this person (TC46: "suspend the
    endpoint, preserve evidence, start the local incident process").

Either way: the address stops counting as confirmed (texts and emails need a confirmed address, so
nothing more goes to it until the person confirms one again), every message still waiting for it
is cancelled rather than sent or retried, and a report row is written that the database never lets
anyone change or remove. A wrong recipient also opens a safety incident on Zoiko's platform log,
with no patient details in it. The address itself is never stored: only a keyed fingerprint.
"""
from __future__ import annotations

from typing import Any

from foundation.cell_context import require_context
from foundation.crypto import blind_index
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import cancel_all_to
from foundation.texts import cancel_texts_to
from modules.evidence.api import AuditOutcome, record
from modules.trust import api as trust

from .alert_phone import alert_number
from .models import ContactProblem, EmailPreference
from .phone import _number_digest

CHANNELS = ("phone", "email")
KINDS = ("recycled", "wrong_recipient")


def check_report(*, channel: object, kind: object, note: object = "", source: str) -> str:
    """Refuse a malformed report before anything changes; returns the cleaned note. A person
    reporting their own contact may only say it is no longer theirs (recycled); a wrong recipient
    is reported by the clinic, which heard it from whoever got the message."""
    bad = []
    if channel not in CHANNELS:
        bad.append("channel")
    if kind not in KINDS or (source == "self" and kind != "recycled"):
        bad.append("kind")
    words = " ".join(str(note or "").split())
    if len(words) > 200 or (source == "staff" and kind == "wrong_recipient" and len(words) < 3):
        bad.append("note")
    if bad:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=bad)
    return words


def _phone(actor_ref: str, person_ref: str) -> tuple[str, int]:
    """Withdraw a confirmed phone number. Returns (fingerprint, messages cancelled)."""
    scope = {"cell_id": require_context().cell_id, "tenant_id": require_context().tenant_id}
    pref = EmailPreference.objects.select_for_update().filter(actor_ref=actor_ref, **scope).first()
    if pref is None or not pref.phone_digest:
        return "", 0
    digest = pref.phone_digest
    # The numbers this login can be texted at: its own patient profile's and its alert number.
    candidates = {alert_number(actor_ref)}
    if person_ref:
        profile = trust.get_person_profiles([person_ref]).get(person_ref) or {}
        candidates.add(str(profile.get("phone", "")))
    cancelled = sum(cancel_texts_to(n.replace(" ", "")) for n in candidates
                    if n and _number_digest(n) == digest)
    pref.phone_digest, pref.phone_verified_at = "", None
    pref.save(update_fields=["phone_digest", "phone_verified_at", "updated_at"])
    return digest, cancelled


def _email(actor_ref: str) -> tuple[str, int]:
    """Withdraw a confirmed email address. Returns (fingerprint, messages cancelled)."""
    address = trust.withdraw_email_verification(actor_ref)
    if not address:
        return "", 0
    digest = blind_index(address.strip().lower(), tenant_id=require_context().tenant_id,
                         context="comms:email-address")
    return digest, cancel_all_to(address)


def report_contact_problem(
    *, actor_ref: str, person_ref: str = "", channel: str, kind: str, source: str,
    reported_by: str, note: str = "", incident_ref: str = "",
) -> dict[str, Any]:
    """Record the report and act on it, in the caller's transaction (the clinic's own space).
    `incident_ref` is the platform incident already opened for a wrong recipient. Refuses when
    there is no confirmed address on that channel: there is nothing to withdraw."""
    words = check_report(channel=channel, kind=kind, note=note, source=source)
    digest, cancelled = _phone(actor_ref, person_ref) if channel == "phone" else _email(actor_ref)
    if not digest:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["channel"])
    row = ContactProblem.objects.create(
        actor_ref=actor_ref, person_ref=person_ref, channel=channel, kind=kind,
        destination_digest=digest, source=source, reported_by_ref=reported_by, note=words,
        cancelled=cancelled, incident_ref=incident_ref)
    record(actor_ref=reported_by, action=f"comms.contact_{kind}", object_type="contact_problem",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
           details={"channel": channel, "source": source, "cancelled": cancelled})
    return problem_dict(row)


def problem_dict(row: ContactProblem) -> dict[str, Any]:
    return {"id": row.public_id, "channel": row.channel, "kind": row.kind, "source": row.source,
            "person": row.person_ref, "reported_by": row.reported_by_ref, "note": row.note,
            "cancelled": row.cancelled, "incident": row.incident_ref,
            "reported_at": row.created_at.isoformat()}


def list_contact_problems(*, person_ref: str = "", actor_ref: str = "",
                          limit: int = 50) -> list[dict[str, Any]]:
    """Reports in this clinic, newest first; for one patient or one login when given."""
    ctx = require_context()
    rows = ContactProblem.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
    if person_ref:
        rows = rows.filter(person_ref=person_ref)
    if actor_ref:
        rows = rows.filter(actor_ref=actor_ref)
    return [problem_dict(r) for r in rows.order_by("-created_at")[:limit]]
