"""One notice from a clinic to many of its patients at once (GHE-16 TC16, DEV-433).

Every recipient is checked on its own before anything is sent. One that is not approved (not a
patient of this clinic, no longer an active record, or recorded as having died) is held back with
a reason code, and the rest of the batch still goes: one bad name never stops the others, and never
lets the notice reach someone it should not. Whoever sent it is told who was held back and why;
the audit keeps the same, with no wording beyond the notice's fixed code.

A notice is one of a fixed list (never free text), so nothing about anyone's care can be put into
it, and each patient's own email, text and push choices and quiet hours apply as for any update.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from django.db import transaction

from foundation import batches
from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.consent import api as consent
from modules.evidence.api import AuditOutcome, record
from modules.trust import api as trust

from .models import NoticeBatch, Notification, PushSubscription
from .subscribers import _email_the_patient, _notify

KIND = "clinic_notice"
MAX_RECIPIENTS = 500
_ID = re.compile(r"^[A-Za-z0-9_-]{1,22}$")          # a public id's characters

# The ONLY notices a clinic can send to many patients. A reviewed code list, not data.
NOTICES: dict[str, tuple[str, str]] = {
    "clinic_closed": (
        "Your clinic will be closed for a time",
        "Your clinic will be closed for a time. Check your appointments and messages: the "
        "clinic will tell you there if anything of yours changes."),
    "contact_clinic": (
        "Please contact your clinic",
        "Your clinic has asked you to get in touch. Send them a message or call them."),
    "service_change": (
        "News from your clinic",
        "Your clinic has changed something about its services. Sign in to see what is new."),
    # Marketing (GHE-16 TC51, DEV-435): only to patients who said yes to "clinic_news".
    "clinic_news": (
        "News and offers from your clinic",
        "Your clinic has shared news and offers. Sign in to see them."),
}
MARKETING = frozenset({"clinic_news"})
MARKETING_CONSENT = "clinic_news"

# Why a recipient was held back.
NOT_FOUND = "not_found"              # no active patient record with that id here
NOT_THIS_CLINIC = "not_this_clinic"  # a patient of the customer, but not connected to this clinic
DECEASED = "deceased"                # recorded as having died: sent nothing more (DEV-333)
NO_CONSENT = "no_marketing_consent"  # marketing, and the patient has not said yes (TC51)


def check(notice: object, people: object) -> tuple[str, list[str]]:
    """The notice code and the recipient ids, in order and without repeats; refuses the whole
    request only when it is malformed (an unknown notice, no recipients, too many, a bad id)."""
    if not isinstance(notice, str) or notice not in NOTICES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["notice"])
    if not isinstance(people, list) or not people or len(people) > MAX_RECIPIENTS:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["people"])
    if not all(isinstance(p, str) and _ID.match(p) for p in people):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["people"])
    return notice, list(dict.fromkeys(people))


def send_clinic_notice(
    *, organization_ref: str, notice: str, people: list[str], by: str,
) -> dict[str, Any]:
    """Send `notice` to each approved patient in `people` (already checked by `check`), in the
    caller's tenant transaction. Returns {"batch", "notice", "sent",
    "withheld": [{"person", "reason"}]}."""
    batch = NoticeBatch.objects.create(organization_ref=organization_ref, notice=notice,
                                       created_by_ref=by)
    at_site = trust.people_at_site(people, organization_ref)
    dead = set(trust.death_dates(people))
    agreed = (consent.allowed_for(people, MARKETING_CONSENT) if notice in MARKETING
              else set(people))
    title, body = NOTICES[notice]
    sent, withheld = 0, []
    for person in people:
        reason = (NOT_FOUND if not trust.person_exists(person) else
                  NOT_THIS_CLINIC if person not in at_site else
                  DECEASED if person in dead else
                NO_CONSENT if person not in agreed else "")
        if reason:
            withheld.append({"person": person, "reason": reason})
            record(actor_ref=by, action="comms.clinic_notice_withheld", object_type="person",
                   object_ref=person, outcome=AuditOutcome.DENIED, reason_code=reason)
            continue
        if _notify(person_ref=person, kind=KIND, title=title, body=body,
                   batch_ref=batch.public_id, source_event_id=uuid.uuid4()) is None:
            continue                                 # (died between the check and now)
        with batches.tagged(batch.public_id):        # every email, text, push: recallable (TC24)
            _email_the_patient(person, KIND)          # their own channels and quiet hours
        sent += 1
    batch.sent, batch.withheld = sent, len(withheld)
    batch.save(update_fields=["sent", "withheld", "updated_at"])
    record(actor_ref=by, action="comms.clinic_notice_sent", object_type="notice_batch",
           object_ref=batch.public_id, outcome=AuditOutcome.ALLOWED,
           reason_code=notice, details={"sent": sent, "withheld": len(withheld)})
    return {"batch": batch.public_id, "notice": notice, "sent": sent, "withheld": withheld}


def batch_dict(b: NoticeBatch) -> dict[str, Any]:
    return {
        "id": b.public_id, "notice": b.notice, "sent": b.sent, "withheld": b.withheld,
        "sent_at": b.created_at.isoformat(),
        "recalled_at": b.withdrawn_at.isoformat() if b.withdrawn_at else None,
        "removed_in_app": b.removed_in_app, "seen_before": b.seen_before,
        "stopped": b.stopped, "already_out": b.already_out,
    }


def list_batches(organization_ref: str, *, limit: int = 20) -> list[dict[str, Any]]:
    """This clinic's latest notice batches, newest first."""
    ctx = require_context()
    rows = NoticeBatch.objects.filter(organization_ref=organization_ref, cell_id=ctx.cell_id,
                                      tenant_id=ctx.tenant_id).order_by("-created_at")[:limit]
    return [batch_dict(b) for b in rows]


def recall_batch(
    *, organization_ref: str, batch_ref: str, by: str, clock: Clock | None = None,
) -> dict[str, Any]:
    """Recall a notice batch sent by mistake (GHE-16 TC24). What is still ours is taken back: the
    in-app notices are removed and any email, text or push not yet sent is stopped. What already
    left (sent, or being handed to the provider) cannot be: it is counted and shown, never hidden,
    so the clinic knows who may still have it and can follow up. A batch is recalled once."""
    ctx = require_context()
    with transaction.atomic():
        b = NoticeBatch.objects.select_for_update().filter(
            public_id=batch_ref, organization_ref=organization_ref, cell_id=ctx.cell_id,
            tenant_id=ctx.tenant_id).first()
        if b is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if b.withdrawn_at is not None:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["batch"])   # already recalled
        notices = Notification.objects.filter(batch_ref=b.public_id, cell_id=ctx.cell_id,
                                              tenant_id=ctx.tenant_id)
        b.seen_before = notices.filter(read_at__isnull=False).count()
        b.removed_in_app, _ = notices.delete()
        done = batches.recall(b.public_id)
        b.stopped, b.already_out = done["stopped"], done["already_out"]
        b.withdrawn_at, b.withdrawn_by_ref = utc_now(clock), by
        b.entity_version += 1
        b.save()
        record(actor_ref=by, action="comms.clinic_notice_recalled", object_type="notice_batch",
               object_ref=b.public_id,
               outcome=AuditOutcome.ALLOWED, reason_code=b.notice,
               details={"removed_in_app": b.removed_in_app, "seen_before": b.seen_before,
                        "stopped": b.stopped, "already_out": b.already_out})
    return batch_dict(b)


def stop_marketing(person_ref: str, *, by: str) -> int:
    """The patient withdrew consent to clinic news (GHE-16 TC51): every marketing email, text and
    push still waiting for them is stopped, and their unread marketing notices in the app are
    removed. Care messages are never touched. Returns how many messages were stopped."""
    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    refs = list(NoticeBatch.objects.filter(notice__in=MARKETING, **scope)
                .values_list("public_id", flat=True))
    if not refs:
        return 0
    target = trust.verified_login_email_of_person(person_ref)
    login = trust.own_login_of_person(person_ref)
    phone = (trust.get_person_profiles([person_ref]).get(person_ref) or {}).get("phone", "")
    devices = list(PushSubscription.objects.filter(actor_ref=login, **scope).values_list(
        "public_id", flat=True)) if login else []
    stopped = batches.recall_to(refs, address=target[1] if target else "",
                                number=phone.replace(" ", ""), subscriptions=devices)
    removed, _ = Notification.objects.filter(
        person_ref=person_ref, batch_ref__in=refs, read_at__isnull=True, **scope).delete()
    record(actor_ref=by, action="comms.marketing_stopped", object_type="person",
           object_ref=person_ref, outcome=AuditOutcome.ALLOWED,
           details={"stopped": stopped, "removed_in_app": removed})
    return stopped
