"""Turns booking events into notifications for the patient.

Runs inside the event-delivery worker, in the EVENT's tenant. The event only says WHICH booking
changed; everything shown to the patient is read from the booking here, so no personal detail
ever travels in an event payload.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.conf import settings

from foundation.dispatch import subscribe, subscriptions
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import queue_email
from foundation.message_templates import render_inapp, safe_name
from foundation.outbox import PublishedEvent
from foundation.texts import queue_text
from foundation.timeutil import utc_now
from modules.catalog import api as catalog
from modules.clinicalnote import api as clinicalnote
from modules.consent import api as consent
from modules.messaging import api as messaging
from modules.referral import api as referral
from modules.scheduling import api as scheduling
from modules.trust import api as trust
from modules.waitlist import api as waitlist

from .contact_needs import open_fallback
from .market import emails_allowed, pushes_allowed, texts_allowed
from .models import Notification
from .phone import phone_verified
from .push import push_to_login
from .services import email_notices_enabled, next_allowed_send, texts_enabled

CONSUMER = "comms.notifier"

_KINDS = {
    "booking.requested.v1": "booking_requested",
    "booking.confirmed.v1": "booking_confirmed",
    "booking.cancelled.v1": "booking_cancelled",
    "booking.rescheduled.v1": "booking_rescheduled",
    "booking.attendance.v1": "booking_attendance",
    "booking.reminder.v1": "booking_reminder",
    "booking.delayed.v1": "booking_delayed",                       # DEV-902
}


_CLINIC_WHY = {
    "clinic_unavailable": "the clinic is closed or unavailable then",
    "doctor_unavailable": "the doctor is unavailable then",
    "service_changed": "the service has changed",
}


def _clinic_reason(booking: dict[str, Any]) -> str:
    """The clinic's reason in plain words, from a fixed list (never free text). A patient's own
    reason is not repeated back to them."""
    why = _CLINIC_WHY.get(booking.get("cancel_reason", ""))
    return f" The clinic said: {why}." if why else ""


# What an email may say. It names NOTHING about the care (no clinic, service, time or doctor):
# only that something changed, and where to look. Anyone reading over a shoulder or a forwarded
# message learns nothing; the details are behind the sign-in.
_EMAIL_HEADLINE = {
    "booking_confirmed": "An appointment was confirmed.",
    "booking_cancelled": "An appointment was cancelled.",
    "booking_rescheduled": "An appointment was moved.",
    "booking_reminder": "You have an appointment coming up.",
    "booking_delayed": "There is an update about an appointment today.",   # DEV-902
    "message_received": "You have a new message from your clinic.",
    "exchange_reviewed": "Your doctor reviewed a result.",
    "exchange_consent": "A request is waiting for your agreement.",
    "claim_consent": "A claim is waiting for your agreement.",
    "clinic_notice": "Your clinic has posted a notice for you.",       # TC16, DEV-832
    "partner_notice": "A service handling one of your requests has a message for you.",  # TC57
    "follow_up_reminder": "Your doctor asked you to book a visit.",                      # DEV-810
}


# Only these wait for the end of the patient's quiet hours (DEV-181). A cancelled, moved or
# confirmed appointment, a message from the clinic and a reviewed result go out at once.
_ROUTINE = frozenset({"booking_reminder", "clinic_notice", "follow_up_reminder"})


def _deceased(person_ref: str) -> bool:
    """A patient recorded as having died is sent nothing more (DEV-333): no notice, email or text
    that a family member might read, such as "your appointment was cancelled"."""
    return bool(person_ref) and bool(trust.death_dates([person_ref]))


def _notify(*, template: str, values: dict[str, str] | None = None,
            **fields: Any) -> Notification | None:
    """Create the patient's notification from an approved in-app template (GHE-16 TC49: its
    wording is fixed and only its named gaps vary), unless they are recorded as having died."""
    if _deceased(str(fields.get("person_ref", ""))):
        return None
    title, body = render_inapp(template, values)
    return Notification.objects.create(title=title, body=body, **fields)


def _email_the_patient(person_ref: str, kind: str, organization_ref: str = "",
                       link: str = "") -> None:
    """If this patient asked for emails, has a login of their own, and has confirmed their
    address, queue one short email. Never for guardians, never to an unconfirmed address.
    With `link` (DEV-898) the email and text open that appointment after sign-in."""
    if _deceased(person_ref):
        return
    headline = _EMAIL_HEADLINE.get(kind)
    if headline is None:
        return
    _push_the_patient(person_ref, kind, organization_ref)
    target = trust.verified_login_email_of_person(person_ref)
    if target is None:
        return
    actor_ref, address = target
    if not email_notices_enabled(actor_ref):
        return
    if emails_allowed():                      # TC01: the market is switched on
        if link:
            mail = queue_email(kind="appointment_update", to_address=address, values={
                "headline": headline, "link": link},
                language=trust.preferred_language(person_public_id=person_ref))
        else:
            mail = queue_email(kind="patient_update", to_address=address, values={
                "headline": headline, "app_url": str(settings.PATIENT_APP_URL)},
                language=trust.preferred_language(person_public_id=person_ref))  # DEV-408
        if kind in _ROUTINE:                  # TC30: a routine reminder waits out quiet hours
            mail.next_attempt_at = next_allowed_send(actor_ref, utc_now(), organization_ref)
            mail.save(update_fields=["next_attempt_at"])
    _text_the_patient(person_ref, actor_ref, kind, organization_ref, link)


def _push_the_patient(person_ref: str, kind: str, organization_ref: str = "") -> None:
    """A push to each device where the patient's OWN login turned push on (A11), with the fixed
    "update" wording. A routine reminder waits out their quiet hours, like the email."""
    actor_ref = trust.own_login_of_person(person_ref)
    if not actor_ref or not pushes_allowed():
        return
    not_before = (next_allowed_send(actor_ref, utc_now(), organization_ref)
                  if kind in _ROUTINE else None)
    push_to_login(actor_ref, kind=kind, not_before=not_before,
                  language=trust.preferred_language(person_public_id=person_ref))


# Only appointment changes are worth an email to a guardian, and the email says nothing about
# which service, when or where: just that there is an update to look at.
_GUARDIAN_KINDS = frozenset(
    {"booking_confirmed", "booking_cancelled", "booking_rescheduled", "booking_reminder"})
GUARDIAN_PURPOSE = "guardian_email"
REMINDER_PURPOSE = "appointment_reminders"


def _email_the_guardians(person_ref: str, kind: str, organization_ref: str = "") -> int:
    """If the PATIENT agreed (their own yes in the consent register), tell each parent or guardian
    who may see appointments and has confirmed an address and turned emails on that there is an
    update. Returns how many emails were queued."""
    if kind not in _GUARDIAN_KINDS or _deceased(person_ref):
        return 0
    if not consent.is_granted(person_ref, GUARDIAN_PURPOSE):
        return 0
    queued = 0
    targets = trust.guardian_email_targets(person_ref) if emails_allowed() else []      # TC01
    for actor_ref, address, grant_ref in targets:
        if not email_notices_enabled(actor_ref):
            continue                              # the guardian has not asked for emails either
        # The access it rests on: ending or suspending it withdraws this while it waits (AT-17).
        mail = queue_email(kind="guardian_update", to_address=address,
                           values={"app_url": str(settings.PATIENT_APP_URL)}, grant_ref=grant_ref)
        if kind in _ROUTINE:
            mail.next_attempt_at = next_allowed_send(actor_ref, utc_now(), organization_ref)
            mail.save(update_fields=["next_attempt_at"])
        queued += 1
    # A push to each guardian's own devices (A11), under the same consent and grant rules. No
    # email address is needed: turning push on for a device is the guardian's own choice.
    for actor_ref, grant_ref in trust.guardian_logins(person_ref) if pushes_allowed() else []:
        not_before = (next_allowed_send(actor_ref, utc_now(), organization_ref)
                      if kind in _ROUTINE else None)
        push_to_login(actor_ref, kind="guardian_update", not_before=not_before,
                      grant_ref=grant_ref)
    return queued


def _text_the_patient(
        person_ref: str, actor_ref: str, kind: str, organization_ref: str = "",
        link: str = "") -> None:
    """If this patient also asked for texts and their own phone number is in international form,
    queue the generic "there is an update" text: never a care detail (DEV-194)."""
    if not texts_enabled(actor_ref):
        return
    phone = (trust.get_person_profiles([person_ref]).get(person_ref) or {}).get("phone", "")
    number = phone.replace(" ", "")
    if not number.startswith("+"):
        return                                # only an international number can be texted
    if not phone_verified(actor_ref, number):
        return                                # only a number the patient proved they hold
    if not texts_allowed():
        return                                # DEV-228: this market is not switched on
    try:
        language = trust.preferred_language(person_public_id=person_ref)
        if link:
            text = queue_text(kind="patient_update", to_number=number, template="appointment",
                              values={"link": link}, language=language)
        else:
            text = queue_text(kind="patient_update", to_number=number, template="update",
                              language=language)
    except ZoikoError:
        return                                # a number of the wrong shape: nothing is sent
    if kind in _ROUTINE:
        text.next_attempt_at = next_allowed_send(actor_ref, utc_now(), organization_ref)
        text.save(update_fields=["next_attempt_at"])


def _another_way(person_ref: str, organization_ref: str, kind: str,
                 event: PublishedEvent) -> None:
    """GHE-16 TC39 (DEV-449): an important update for a patient nothing digital reaches, or who
    asked to be contacted another way, also goes on the clinic's work queue."""
    if _deceased(person_ref):
        return
    open_fallback(person_ref=person_ref, organization_ref=organization_ref, notice_kind=kind,
                  source_event_id=event.event_id)


# DEV-898: messages about an appointment still to come carry a link that opens it after sign-in.
_LINK_KINDS = frozenset(
    {"booking_confirmed", "booking_rescheduled", "booking_reminder", "booking_delayed"})


def appointment_link(booking_ref: str) -> str:
    """The patient app address that opens this appointment once the patient has signed in."""
    return f"{settings.PATIENT_APP_URL}/a/{scheduling.appointment_link_token(booking_ref)}"


def _when(local_start: str) -> str:
    return dt.datetime.fromisoformat(local_start).strftime("%a %d %b %Y, %H:%M")


def on_booking_event(event: PublishedEvent) -> None:
    kind = _KINDS.get(event.event_type)
    if kind is None:
        return
    try:
        booking = scheduling.get_booking(str(event.payload["booking_ref"]))
    except (KeyError, ZoikoError) as exc:
        if isinstance(exc, ZoikoError) and exc.code != ErrorCode.NOT_FOUND:
            raise
        return                                   # the booking no longer exists: nothing to say
    if kind == "booking_attendance":
        # Worded from what the EVENT recorded, so a late worker still tells each step as it was.
        kind = {"attended": "booking_attended", "no_show": "booking_no_show"}.get(
            str(event.payload.get("attendance")), "")
        if not kind:
            return
    if kind == "booking_reminder" and booking["status"] != "confirmed":
        return                                       # cancelled since: do not remind
    if kind == "booking_reminder" and not consent.is_granted(
            str(booking["person_ref"]), REMINDER_PURPOSE):
        return                     # the patient said no to reminders (DEV-358): nothing at all
    if kind == "booking_delayed" and (booking["status"] != "confirmed" or booking.get(
            "attendance") or not booking.get("clinic_delay_minutes")):
        return                     # DEV-902: seen, cancelled or back on time since: say nothing
    slot = booking["slot"]
    values = {
        "service": safe_name(catalog.get_service(slot["service_ref"])["name"], "the service"),
        "org": safe_name((trust.get_organization(slot["organization_ref"]) or {}).get("name")),
        "when": f"{_when(slot['local_start'])} ({slot['local_zone']})"}
    if kind == "booking_cancelled":
        values["reason"] = _clinic_reason(booking)
    if kind == "booking_rescheduled":
        values["outcome"] = (" It is confirmed." if booking["status"] == "confirmed"
                             else " The clinic will confirm the new time.")
    if kind == "booking_delayed":
        values["minutes"] = str(booking["clinic_delay_minutes"])
    _notify(
        template=kind, values=values, person_ref=booking["person_ref"], kind=kind,
        booking_ref=booking["public_id"], source_event_id=event.event_id)
    link = (appointment_link(booking["public_id"]) if kind in _LINK_KINDS else "")
    _email_the_patient(booking["person_ref"], kind, slot["organization_ref"], link)
    _email_the_guardians(booking["person_ref"], kind, slot["organization_ref"])
    if event.payload.get("side") != "patient" and kind != "booking_delayed":
        # Not for themselves (nothing to tell them), nor for a delay: by the time someone calls,
        # the doctor may have caught up.
        _another_way(booking["person_ref"], slot["organization_ref"], kind, event)


REFERRAL_CONSUMER = "comms.referral_notifier"
_REFERRAL_STATES = {"issued": "referral_issued", "accepted": "referral_accepted",
                    "needs_info": "referral_needs_info", "declined": "referral_declined"}


def on_referral_event(event: PublishedEvent) -> None:
    """One notification per referral change. The wording is read from the referral here."""
    try:
        found = referral.get_referral(str(event.payload["referral_ref"]))
    except (KeyError, ZoikoError) as exc:
        if isinstance(exc, ZoikoError) and exc.code != ErrorCode.NOT_FOUND:
            raise
        return
    # The state AT THE TIME of the event (it carries no personal detail), not the current one:
    # if the worker is behind, each step must still be told as it happened.
    state = str(event.payload.get("state") or found["state"])
    kind = _REFERRAL_STATES.get(state, "")
    if not kind:
        return
    values = {
        "service": safe_name(catalog.get_service(found["service_ref"])["name"], "the service"),
        "org": safe_name((trust.get_organization(found["destination_organization_ref"]) or {}
                          ).get("name"))}
    _notify(template=kind, values=values, person_ref=found["person_ref"], kind=kind,
            source_event_id=event.event_id)
    # The clinic that referred them follows up (TC39).
    _another_way(found["person_ref"], found["from_organization_ref"], kind, event)


CLAIM_CONSUMER = "comms.claim_notifier"


def on_claim_event(event: PublishedEvent) -> None:
    """Tell the patient a claim is waiting for their agreement. Worded from the event alone: no
    payer, no amount and no service (DEV-313)."""
    if event.event_type != "claim.consent_needed.v1":
        return
    person = str(event.payload.get("person_ref", ""))
    if not person:
        return
    _notify(template="claim_consent", person_ref=person, kind="claim_consent",
            source_event_id=event.event_id)
    _email_the_patient(person, "claim_consent")


EXCHANGE_CONSUMER = "comms.exchange_notifier"
_EXCHANGE_THING = {"lab_order": "test or scan", "pharmacy_request": "pharmacy request",
                   "homecare_referral": "home-care request"}


def on_exchange_event(event: PublishedEvent) -> None:
    """Tell the patient their doctor has reviewed a result. Worded from the event alone: it says
    nothing about what the result was (DEV-166)."""
    if event.event_type not in ("exchange.reviewed.v1", "exchange.consent_needed.v1"):
        return
    person = str(event.payload.get("person_ref", ""))
    if not person:
        return
    thing = _EXCHANGE_THING.get(str(event.payload.get("kind")), "request")
    if event.event_type == "exchange.consent_needed.v1":
        # said from the event alone: no partner name, no order, nothing about the person (DEV-302)
        _notify(template="exchange_consent", values={"thing": thing}, person_ref=person,
                kind="exchange_consent", source_event_id=event.event_id)
        _email_the_patient(person, "exchange_consent")
        return
    _notify(template="exchange_reviewed", values={"thing": thing}, person_ref=person,
            kind="exchange_reviewed", source_event_id=event.event_id)
    _email_the_patient(person, "exchange_reviewed")


PARTNER_NOTICE_CONSUMER = "comms.partner_notice_notifier"
# GHE-16 TC57 (DEV-450): the partner picks which notice; Zoiko words it. Nothing names the partner,
# the order or the patient, so a notice seen over a shoulder says no more than a reminder would.
_PARTNER_NOTICE = frozenset({"sample_needed", "appointment_needed", "please_contact"})


def on_partner_notice(event: PublishedEvent) -> None:
    """A partner asked us to tell the patient something about an order (a FHIR
    CommunicationRequest that passed every check in integration/notices.py)."""
    if event.event_type != "integration.partner_notice.v1":
        return
    person = str(event.payload.get("person_ref", ""))
    notice = str(event.payload.get("notice", ""))
    if not person or notice not in _PARTNER_NOTICE:
        return
    thing = _EXCHANGE_THING.get(str(event.payload.get("kind")), "request")
    if _notify(template=f"partner_notice_{notice}", values={"thing": thing}, person_ref=person,
               kind="partner_notice", source_event_id=event.event_id) is not None:
        _email_the_patient(person, "partner_notice")


FOLLOW_UP_CONSUMER = "comms.follow_up_notifier"


def on_note_event(event: PublishedEvent) -> None:
    """DEV-810: remind the patient to book the follow-up their doctor asked for. It says the date,
    the service and the clinic, never the doctor's reason. Like an appointment reminder it needs
    the patient's yes to reminders and waits out their quiet hours."""
    if event.event_type != "note.follow_up_due.v1":
        return
    found = clinicalnote.latest_reminded_follow_up(
        str(event.payload.get("person_ref", "")), str(event.payload.get("organization_ref", "")))
    if found is None:
        return                                   # closed or replaced since: nothing to say
    person = found["person"]
    if not consent.is_granted(person, REMINDER_PURPOSE):
        return
    org = (trust.get_organization(found["organization"]) or {}).get("name", "your clinic")
    service = ""
    if found["service"]:
        try:
            service = catalog.get_service(found["service"])["name"]
        except ZoikoError:
            service = ""
    day = dt.date.fromisoformat(found["due_date"]).strftime("%a %d %b %Y")
    what = service or "a visit"                 # "for Orthopaedics" or "for a visit"
    if _notify(template="follow_up_reminder",
               values={"org": org[:120], "when": day, "service": what[:120]},
               person_ref=person, kind="follow_up_reminder",
               source_event_id=event.event_id) is not None:
        _email_the_patient(person, "follow_up_reminder")


WAITLIST_CONSUMER = "comms.waitlist_notifier"


def on_waitlist_event(event: PublishedEvent) -> None:
    """Tell a waiting patient a time opened up. Skipped if they already booked or left."""
    if event.event_type != "waitlist.offered.v1":
        return
    try:
        entry = waitlist.get_entry(str(event.payload["entry_ref"]))
    except (KeyError, ZoikoError) as exc:
        if isinstance(exc, ZoikoError) and exc.code != ErrorCode.NOT_FOUND:
            raise
        return
    if entry["state"] != "offered":
        return
    _notify(
        template="waitlist_offer", person_ref=entry["person_ref"], kind="waitlist_offer",
        values={"service": safe_name(catalog.get_service(entry["service_ref"])["name"],
                                     "the service"),
                "org": safe_name((trust.get_organization(entry["organization_ref"]) or {}
                                  ).get("name"))},
        source_event_id=event.event_id)


FAMILY_CONSUMER = "comms.family_notifier"


def on_family_event(event: PublishedEvent) -> None:
    """Tell a patient the clinic decided on their request to act for a family member. The text
    names nobody: it is written in the patient's cell, not sent with the event."""
    if event.event_type != "family.decided.v1":
        return
    outcome = str(event.payload.get("outcome"))
    if outcome not in ("approved", "rejected"):
        return
    try:
        grant = trust.get_family_grant(str(event.payload["grant_ref"]))
    except (KeyError, ZoikoError) as exc:
        if isinstance(exc, ZoikoError) and exc.code != ErrorCode.NOT_FOUND:
            raise
        return
    own = trust.own_person_of(grant["delegate_ref"])
    if not own:
        return                                    # the requester no longer has a patient record
    _notify(template=f"family_{outcome}", person_ref=own, kind=f"family_{outcome}",
            source_event_id=event.event_id)


MESSAGE_CONSUMER = "comms.message_notifier"


def on_message_event(event: PublishedEvent) -> None:
    """Tell a patient the clinic wrote to them. The notice never contains the message."""
    if event.event_type != "message.sent.v1" or event.payload.get("side") != "staff":
        return
    try:
        thread = messaging.get_thread(str(event.payload["thread_ref"]))
    except (KeyError, ZoikoError) as exc:
        if isinstance(exc, ZoikoError) and exc.code != ErrorCode.NOT_FOUND:
            raise
        return
    org = safe_name((trust.get_organization(thread["organization_ref"]) or {}).get("name"))
    _notify(
        template="message_received", values={"org": org}, person_ref=thread["person_ref"],
        kind="message_received", source_event_id=event.event_id)
    _email_the_patient(thread["person_ref"], "message_received")


ERASE_CONSUMER = "comms.erase_notifier"


def on_reference_event(event: PublishedEvent) -> None:
    """Tell a patient a clinic removed pointers to records it keeps about them, because the agreed
    keeping period ended (DEV-369). Never which record."""
    if event.event_type != "reference.erased.v1":
        return
    org = safe_name((trust.get_organization(str(event.payload["organization_ref"])) or {}).get(
        "name"), "Your clinic")
    _notify(
        template="reference_erased", values={"org": org},
        person_ref=str(event.payload["person_ref"]), kind="reference_erased",
        source_event_id=event.event_id)


def register_subscribers() -> None:
    """Idempotent: safe to call at start-up and again from tests."""
    if not any(s.consumer == CONSUMER for s in subscriptions()):
        subscribe(CONSUMER, "booking.", on_booking_event)
    if not any(s.consumer == REFERRAL_CONSUMER for s in subscriptions()):
        subscribe(REFERRAL_CONSUMER, "referral.", on_referral_event)
    if not any(s.consumer == WAITLIST_CONSUMER for s in subscriptions()):
        subscribe(WAITLIST_CONSUMER, "waitlist.", on_waitlist_event)
    if not any(s.consumer == FAMILY_CONSUMER for s in subscriptions()):
        subscribe(FAMILY_CONSUMER, "family.", on_family_event)
    if not any(s.consumer == MESSAGE_CONSUMER for s in subscriptions()):
        subscribe(MESSAGE_CONSUMER, "message.", on_message_event)
    if not any(s.consumer == EXCHANGE_CONSUMER for s in subscriptions()):
        subscribe(EXCHANGE_CONSUMER, "exchange.", on_exchange_event)
    if not any(s.consumer == PARTNER_NOTICE_CONSUMER for s in subscriptions()):
        subscribe(PARTNER_NOTICE_CONSUMER, "integration.partner_notice", on_partner_notice)
    if not any(s.consumer == CLAIM_CONSUMER for s in subscriptions()):
        subscribe(CLAIM_CONSUMER, "claim.", on_claim_event)
    if not any(s.consumer == FOLLOW_UP_CONSUMER for s in subscriptions()):
        subscribe(FOLLOW_UP_CONSUMER, "note.", on_note_event)                 # DEV-810
    if not any(s.consumer == ERASE_CONSUMER for s in subscriptions()):
        subscribe(ERASE_CONSUMER, "reference.", on_reference_event)

