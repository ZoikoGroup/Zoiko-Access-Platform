"""A patient who cannot be reached digitally, or who needs another way (GHE-16 TC39, DEV-449).

Two parts:
  * ContactNeeds: how this patient needs to be contacted. The way that works (the app and email, a
    phone call, a letter, in person, through a carer) and access needs from a fixed list. Set by the
    patient, by someone who acts for them, or by their clinic; every change is audited.
  * ContactFallback: when an IMPORTANT update (an appointment cancelled or moved, a missed visit, a
    referral that needs more or was declined) is about a patient with no working digital route, or
    who asked to be contacted another way, the clinic's work queue gets "contact this patient
    another way" until someone records what they did. The in-app notice is still written: the
    follow-up is in addition, so nobody is missed silently.

"No working digital route" means none of: their own login with a confirmed email and updates on, a
device with push on, or a confirmed phone number with texts on in a market where texts are
allowed. A patient whose only login is a guardian's counts as unreachable themselves: the guardian
is told by their own rules, and the clinic decides whether that is enough.
"""
from __future__ import annotations

from typing import Any

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import emit
from foundation.timeutil import utc_now
from modules.evidence.api import AuditOutcome, record
from modules.trust import api as trust

from .market import emails_allowed, pushes_allowed, texts_allowed
from .models import ContactFallback, ContactNeeds
from .phone import phone_verified
from .push import devices
from .services import email_notices_enabled, texts_enabled

WAYS = ("digital", "phone_call", "letter", "in_person", "carer")
NEEDS = (
    "no_digital",        # cannot use the app, email or texts
    "large_print",
    "easy_read",
    "braille",
    "sign_language",     # a sign-language interpreter
    "interpreter",       # a spoken-language interpreter
    "no_phone_calls",    # for example deaf, or cannot hear well on the phone
    "carer_contact",     # contact through their carer
)
# The updates important enough that a patient must hear them some way.
IMPORTANT = frozenset({"booking_cancelled", "booking_rescheduled", "booking_no_show",
                       "referral_needs_info", "referral_declined"})
OUTCOMES = ("reached", "message_left", "letter_sent", "not_reached")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def needs_of(person_ref: str) -> dict[str, Any]:
    row = ContactNeeds.objects.filter(person_ref=person_ref, **_scope()).first()
    if row is None:
        return {"preferred_way": "digital", "needs": [], "note": "", "updated_at": None}
    return {"preferred_way": row.preferred_way, "needs": list(row.needs), "note": row.note,
            "updated_at": row.updated_at.isoformat()}


def set_needs(person_ref: str, *, preferred_way: object, needs: object, note: object,
              by: str) -> dict[str, Any]:
    """Replace this patient's contact needs. Refuses an unknown way or need, or a long note."""
    bad = []
    if preferred_way not in WAYS:
        bad.append("preferred_way")
    chosen = needs if isinstance(needs, list) else None
    if chosen is None or any(n not in NEEDS for n in chosen) or len(chosen) > len(NEEDS):
        bad.append("needs")
    words = " ".join(str(note or "").split())
    if len(words) > 200:
        bad.append("note")
    if bad:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=bad)
    tidy = sorted(set(chosen or []), key=NEEDS.index)
    row = ContactNeeds.objects.select_for_update().filter(person_ref=person_ref, **_scope()).first()
    if row is None:
        row = ContactNeeds.objects.create(person_ref=person_ref, preferred_way=str(preferred_way),
                                          needs=tidy, note=words, recorded_by_ref=by)
    else:
        row.preferred_way, row.needs, row.note, row.recorded_by_ref = (
            str(preferred_way), tidy, words, by)
        row.entity_version += 1
        row.save(update_fields=["preferred_way", "needs", "note", "recorded_by_ref",
                                "entity_version", "updated_at"])
    record(actor_ref=by, action="comms.contact_needs_set", object_type="person",
           object_ref=person_ref, outcome=AuditOutcome.ALLOWED,
           details={"way": row.preferred_way, "needs": len(tidy)})
    return needs_of(person_ref)


def digitally_reachable(person_ref: str) -> bool:
    """Does any digital route of the patient's OWN reach them now?"""
    login = trust.own_login_of_person(person_ref)
    if not login:
        return False
    if (trust.verified_login_email_of_person(person_ref) and email_notices_enabled(login)
            and emails_allowed()):
        return True
    if devices(login) and pushes_allowed():
        return True
    if texts_enabled(login) and texts_allowed():
        phone = (trust.get_person_profiles([person_ref]).get(person_ref) or {}).get("phone", "")
        number = str(phone).replace(" ", "")
        if number.startswith("+") and phone_verified(login, number):
            return True
    return False


def fallback_reason(person_ref: str) -> str:
    """Why this patient needs another way: "asked" (their own needs say so), "no_channel" (nothing
    digital reaches them), or "" (the usual notices will do)."""
    needs = needs_of(person_ref)
    if needs["preferred_way"] != "digital" or "no_digital" in needs["needs"]:
        return "asked"
    return "" if digitally_reachable(person_ref) else "no_channel"


def open_fallback(*, person_ref: str, organization_ref: str, notice_kind: str,
                  source_event_id: Any) -> ContactFallback | None:
    """After an important update: put "contact this patient another way" on the clinic's queue if
    it is needed. Safe to run twice for the same event."""
    if notice_kind not in IMPORTANT or not organization_ref:
        return None
    reason = fallback_reason(person_ref)
    if not reason:
        return None
    existing = ContactFallback.objects.filter(source_event_id=source_event_id, **_scope()).first()
    if existing is not None:
        return existing
    row = ContactFallback.objects.create(
        person_ref=person_ref, organization_ref=organization_ref, notice_kind=notice_kind,
        reason=reason, source_event_id=source_event_id)
    emit(event_type="comms.contact_needed.v1", aggregate_type="contact_fallback",
         aggregate_ref=row.public_id,
         payload={"fallback_ref": row.public_id, "organization_ref": organization_ref})
    return row


def fallback_dict(row: ContactFallback) -> dict[str, Any]:
    return {"id": row.public_id, "person": row.person_ref, "organization": row.organization_ref,
            "notice_kind": row.notice_kind, "reason": row.reason, "status": row.status,
            "outcome": row.outcome, "note": row.note, "recorded_by": row.recorded_by_ref,
            "opened_at": row.created_at.isoformat(),
            "done_at": row.done_at.isoformat() if row.done_at else None}


def get_fallback(fallback_ref: str, organization_ref: str) -> dict[str, Any]:
    row = ContactFallback.objects.filter(public_id=fallback_ref, organization_ref=organization_ref,
                                         **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return {**fallback_dict(row), "needs": needs_of(row.person_ref)}


def record_contact(fallback_ref: str, organization_ref: str, *, outcome: object, note: object,
                   by: str) -> dict[str, Any]:
    """Staff say what they did. "not_reached" keeps the item open (try again); anything else closes
    it. A note is needed when the patient was not reached."""
    words = " ".join(str(note or "").split())
    if outcome not in OUTCOMES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["outcome"])
    if len(words) > 200 or (outcome == "not_reached" and len(words) < 3):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    row = ContactFallback.objects.select_for_update().filter(
        public_id=fallback_ref, organization_ref=organization_ref, **_scope()).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if row.status != "open":
        raise ZoikoError(ErrorCode.CONFLICT_VERSION)
    row.outcome, row.note, row.recorded_by_ref = str(outcome), words, by
    fields = ["outcome", "note", "recorded_by_ref", "entity_version", "updated_at"]
    if outcome != "not_reached":
        row.status, row.done_at = "done", utc_now()
        fields += ["status", "done_at"]
    row.entity_version += 1
    row.save(update_fields=fields)
    record(actor_ref=by, action="comms.contact_attempt", object_type="contact_fallback",
           object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
           details={"outcome": row.outcome, "person": row.person_ref})
    if row.status == "done":
        emit(event_type="comms.contact_done.v1", aggregate_type="contact_fallback",
             aggregate_ref=row.public_id, payload={"fallback_ref": row.public_id, "actor_ref": by})
    return fallback_dict(row)
