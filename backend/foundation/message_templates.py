"""Every email Zoiko sends, as an approved template (DEV-386, GHE-16 TemplateDefinition and WF-15).

A template is fixed wording with named gaps. Only the gaps vary, and each gap has a strict shape
(the "variable whitelist"), so nothing else can be slipped into a message: no care details, no
free text from a request. Its VERSION is a fingerprint of the wording and the gaps, so any change
to the words is a new version, which must be approved again before it is sent (foundation/mail.py).

Texts have their own list (foundation/texts.py TEMPLATES) and so do the notices a patient reads in
the app (INAPP_TEMPLATES below); `catalogue()` lists all three, so the approval screen covers every
message.

Changing this list is a reviewed code change, never data.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from foundation.errors import ErrorCode, ZoikoError

# Classes (GHE-16 policy order): security notices and clinical alerts can never be turned off by a
# preference; service updates follow the person's choices; admin goes to staff only.
SECURITY, SERVICE, CLINICAL_ALERT, ADMIN = "security", "service", "clinical_alert", "admin"

_URL = re.compile(r"^https?://[A-Za-z0-9.:/?=&_%#-]{1,300}$")
_NAME = re.compile(r"^[^\x00-\x1f<>{}]{1,120}$")          # a clinic, role or organization name
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUMBER = re.compile(r"^\d{1,4}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}$")
_MASKED = re.compile(r"^[^\s]{1,64}@[^\s]{1,190}$")
_SENTENCE = re.compile(r"^[A-Za-z0-9 ,.'()-]{3,160}[.!]$")   # a fixed headline from the code
_TICKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._#/-]{1,39}$")
_SCOPES = re.compile(r"^[a-z_]+(, [a-z_]+){0,4}$")
_DIGEST = re.compile(r"^(- \d{1,4} [a-z ]{3,60}(\n|$)){1,3}$")
_REQUESTS = re.compile(r"^\d{1,4} partner requests? ha(s|ve)$")
# Also "reset by an administrator" (DEV-391's admin reset sent it, but the gap refused it: DEV-408).
_SWITCHED = re.compile(r"^(switched (on|OFF)|reset by an administrator)$")
# The weekly summary's lines (DEV-392): counts, "fewer than 5" or "not shown", never a name.
_SUMMARY = re.compile(r"^(- [A-Za-z0-9 ,().%:-]{3,120}(\n|$)){1,6}$")


@dataclass(frozen=True)
class EmailTemplate:
    key: str
    klass: str
    audience: str                      # patient | staff | any
    subject: str
    body: str
    variables: dict[str, re.Pattern[str]] = field(default_factory=dict)
    exposure: str = "none"             # health information it may carry: none, by design

    @property
    def version(self) -> str:
        return version_of("email", self.subject + "\n" + self.body, self.variables)


def version_of(channel: str, wording: str, variables: dict[str, re.Pattern[str]]) -> str:
    gaps = ";".join(f"{k}={v.pattern}" for k, v in sorted(variables.items()))
    return hashlib.sha256(f"{channel}\n{wording}\n{gaps}".encode()).hexdigest()[:16]


_SIGN = "\n\nZoiko Access\n"

EMAIL_TEMPLATES: dict[str, EmailTemplate] = {t.key: t for t in (
    EmailTemplate(
        "verify_email", SECURITY, "any", "Verify your email for Zoiko Access",
        "Hello,\n\nPlease confirm this email address for your Zoiko Access account by opening "
        "this link (it works once and expires in 48 hours):\n\n{link}\n\n"
        "If you did not create an account, you can ignore this email." + _SIGN,
        {"link": _URL}),
    EmailTemplate(
        "reset_password", SECURITY, "any", "Reset your Zoiko Access password",
        "Hello,\n\nSomeone asked to reset the password for your Zoiko Access account. "
        "To choose a new one, open this link (it works once and expires in 1 hour):"
        "\n\n{link}\n\nIf this was not you, ignore this email: your password "
        "has not changed." + _SIGN,
        {"link": _URL}),
    EmailTemplate(
        "sign_in_code", SECURITY, "patient", "Your Zoiko Access sign-in code",
        "Hello,\n\nYour code to sign in to Zoiko Access is {code}. It expires in 10 minutes.\n\n"
        "Never share this code: Zoiko and your clinic will never ask you for it. If you did not "
        "try to sign in, ignore this email." + _SIGN,
        {"code": re.compile(r"^[0-9]{6}$")}),
    EmailTemplate(
        "password_changed", SECURITY, "any", "Your Zoiko Access password was changed",
        "Hello,\n\nThe password of your Zoiko Access account was just changed and "
        "every other device was signed out.\n\nIf this was not you, reset your "
        "password now from the sign-in page and contact your clinic." + _SIGN),
    EmailTemplate(
        "email_changed", SECURITY, "any", "The email of your Zoiko Access account changed",
        "Hello,\n\nThe email address of your Zoiko Access account was just changed to "
        "{masked_address}.\n\nIf this was not you, open this link to put this address back, "
        "choose a new password and sign out every device (it works once and expires in "
        "7 days):\n\n{link}\n\nThen contact your clinic." + _SIGN,
        {"masked_address": _MASKED, "link": _URL}),
    # GHE-06 AT-28 (DEV-669): sign-up is finished from the address, and an address that already
    # has an account is told someone tried; the screen says the same in both cases.
    EmailTemplate(
        "finish_signup", SECURITY, "patient", "Finish creating your Zoiko Access account",
        "Hello,\n\nTo finish creating your Zoiko Access account, open this link and choose "
        "your password (it works once and expires in 48 hours):\n\n{link}\n\n"
        "If you did not ask for an account, ignore this email: nothing has been set up "
        "that anyone can sign in to." + _SIGN,
        {"link": _URL}),
    EmailTemplate(
        "signup_attempt", SECURITY, "patient", "Someone tried to sign up with your email",
        "Hello,\n\nSomeone tried to create a Zoiko Access account at {tenant_name} with this "
        "email address. You already have an account there, so nothing was changed.\n\n"
        "If it was you, sign in, or reset your password from the sign-in page. If it was "
        "not you, you can ignore this email." + _SIGN,
        {"tenant_name": _NAME}),
    EmailTemplate(
        "invite_staff", SECURITY, "staff",
        "You have been invited to {organization_name} on Zoiko Access",
        "Hello,\n\nYou have been added to {organization_name} on Zoiko Access as "
        "{role_label}. To choose your password and sign in, open this link (it works "
        "once and expires in 7 days):\n\n{link}\n\n"
        "To sign in, use organization '{tenant_name}' and login {login}."
        "\n\nIf you were not expecting this, ignore this email." + _SIGN,
        {"organization_name": _NAME, "role_label": _NAME, "link": _URL, "tenant_name": _NAME,
         "login": _EMAIL}),
    EmailTemplate(
        "two_step_changed", SECURITY, "any",
        "Two-step sign-in was {what} for your Zoiko Access account",
        "Hello,\n\nTwo-step sign-in was just {what} for your Zoiko Access account, and "
        "every other device was signed out.\n\nIf this was not you, contact your "
        "administrator now." + _SIGN,
        {"what": _SWITCHED}),
    EmailTemplate(
        "recovery_code_used", SECURITY, "any",
        "A recovery code was used on your Zoiko Access account",
        "Hello,\n\nOne of your two-step sign-in recovery codes was just used. "
        "{left} are left.\n\nIf this was not you, contact your administrator now." + _SIGN,
        {"left": _NUMBER}),
    EmailTemplate(
        "patient_update", SERVICE, "patient", "An update on Zoiko Access",
        "Hello,\n\n{headline}\n\nSign in to see the details: {app_url}/?page=notifications\n\n"
        "You are getting this because you turned on email updates. You can turn them off "
        "on the Notifications page." + _SIGN,
        {"headline": _SENTENCE, "app_url": _URL}),
    EmailTemplate(
        # DEV-898: about one appointment. The link opens it after sign-in; it names nothing.
        "appointment_update", SERVICE, "patient", "An update on Zoiko Access",
        "Hello,\n\n{headline}\n\nSign in to see your appointment: {link}\n\n"
        "You are getting this because you turned on email updates. You can turn them off "
        "on the Notifications page." + _SIGN,
        {"headline": _SENTENCE, "link": _URL}),
    EmailTemplate(
        # A parent or guardian, only when the patient agreed and the guardian turned emails on.
        "guardian_update", SERVICE, "patient", "An update on Zoiko Access",
        "Hello,\n\nThere is an update about an appointment for someone you act for.\n\n"
        "Sign in to see the details: {app_url}/?page=notifications\n\n"
        "You are getting this because they agreed to it and you turned on email updates. You can "
        "turn them off on the Notifications page." + _SIGN,
        {"app_url": _URL}),
    EmailTemplate(
        "critical_result", CLINICAL_ALERT, "staff", "A critical result is waiting for you",
        "A result you ordered has come back rated critical.\n\n"
        "Open the doctor app: {doctor_app_url}\n(or the staff app: {staff_app_url})\n",
        {"doctor_app_url": _URL, "staff_app_url": _URL}),
    EmailTemplate(
        "critical_result_reminder", CLINICAL_ALERT, "staff",
        "A critical result is still waiting for you",
        "A result you ordered came back rated critical and nobody has reviewed it yet."
        + "\n\nOpen the doctor app: {doctor_app_url}\n(or the staff app: {staff_app_url})\n",
        {"doctor_app_url": _URL, "staff_app_url": _URL}),
    EmailTemplate(
        "critical_result_escalated", CLINICAL_ALERT, "staff",
        "A critical result has waited two hours unreviewed",
        "A critical result at your clinic has not been reviewed, two hours after it arrived and "
        "after the doctor who ordered it was reminded. Please make sure someone reviews it now."
        + "\n\nOpen the doctor app: {doctor_app_url}\n(or the staff app: {staff_app_url})\n",
        {"doctor_app_url": _URL, "staff_app_url": _URL}),
    EmailTemplate(
        "critical_result_duty", CLINICAL_ALERT, "staff",
        "A critical result is waiting and you are on duty",
        "A result has come back rated critical, and you are on duty for it.\n\n"
        "Open the doctor app: {doctor_app_url}\n(or the staff app: {staff_app_url})\n",
        {"doctor_app_url": _URL, "staff_app_url": _URL}),
    EmailTemplate(
        "late_digest", ADMIN, "staff", "Running late at {name}: {day}",
        "{name} has work waiting longer than {hours} hours:\n\n{items}"
        "\n\nOpen the staff app: {app_url}\n",
        {"name": _NAME, "day": _DAY, "hours": _NUMBER, "items": _DIGEST, "app_url": _URL}),
    EmailTemplate(
        "hold_escalation", ADMIN, "staff",
        "Held partner requests need a decision at {name}: {day}",
        "{requests} been on hold for more than 3 days and need a decision (cancel, or keep "
        "waiting).\n\nOpen the staff app: {app_url}\n",
        {"name": _NAME, "day": _DAY, "requests": _REQUESTS, "app_url": _URL}),
    EmailTemplate(
        "service_restored", ADMIN, "staff", "Zoiko Access service restored on {day}",
        "Hello,\n\nThe problem with Zoiko Access was resolved on {day}. Sign in to read what "
        "happened: {app_url}" + _SIGN,
        {"day": _DAY, "app_url": _URL}),
    EmailTemplate(
        "incident_escalation", ADMIN, "staff", "A Zoiko incident needs you",
        "Hello,\n\nAn incident you are deputy for was not acknowledged in time. "
        "Sign in to see it: {app_url}/?page=incidents" + _SIGN,
        {"app_url": re.compile(r"^(https?://[A-Za-z0-9.:/_-]{1,200})?$")}),
    EmailTemplate(
        "workflow_overdue", ADMIN, "staff", "A step you are responsible for is overdue",
        "Hello,\n\nA step in a care journey at {name} that you are responsible for has been "
        "overdue since {day}. Please take it, or hand it to someone who can, in the staff app: "
        "{app_url}" + _SIGN,
        {"name": _NAME, "day": _DAY,
         "app_url": re.compile(r"^(https?://[A-Za-z0-9.:/_-]{1,200})?$")}),
    EmailTemplate(       # GHE-12 WF-T59 (DEV-680)
        "workflow_partner_stopped", ADMIN, "staff",
        "A care journey you are responsible for needs a new partner",
        "Hello,\n\nSince {day}, a care journey at {name} that you are responsible for cannot move "
        "forward, because the partner connection it relied on has been suspended or ended. Please "
        "decide what should happen to it, in the staff app: {app_url}" + _SIGN,
        {"name": _NAME, "day": _DAY,
         "app_url": re.compile(r"^(https?://[A-Za-z0-9.:/_-]{1,200})?$")}),
    EmailTemplate(
        "workflow_unreachable", ADMIN, "staff", "Nobody could be reached for an overdue care step",
        "Hello,\n\nSince {day}, a care step at {name} has been overdue, and neither the person "
        "responsible nor their backup could be reached. Please make sure someone takes it on, in "
        "the staff app: {app_url}" + _SIGN,
        {"name": _NAME, "day": _DAY,
         "app_url": re.compile(r"^(https?://[A-Za-z0-9.:/_-]{1,200})?$")}),
    EmailTemplate(
        "incident_restored", ADMIN, "staff", "Zoiko Access: service restored",
        "Hello,\n\nAn incident that affected your organization's use of Zoiko Access, starting "
        "on {since}, was resolved on {day}. The service is working normally again.\n\n"
        "If you see anything still wrong, or want to know more, contact Zoiko support."
        + _SIGN,
        {"since": _DAY, "day": _DAY}),
    EmailTemplate(
        "incident_unattended", ADMIN, "staff", "A Zoiko incident has nobody answering for it",
        "Hello,\n\nA serious incident has not been acknowledged by anyone. "
        "Sign in and take it: {app_url}/?page=incidents" + _SIGN,
        {"app_url": re.compile(r"^(https?://[A-Za-z0-9.:/_-]{1,200})?$")}),
    EmailTemplate(
        "partner_key_expiry", ADMIN, "staff", "A partner's key at {name} {state} on {day}",
        "Hello,\n\nThe partner key '{label}' {state} on {day}. After that day the partner's "
        "messages are refused until the key's secret is rotated (staff console, Integrations) "
        "and the partner is given the new one." + _SIGN,
        {"name": _NAME, "label": _NAME, "day": _DAY,
         "state": re.compile(r"^(runs out|ran out)$")}),
    EmailTemplate(
        "support_access_requested", ADMIN, "staff",
        "Zoiko support asks for short access to your organization",
        "Hello,\n\nZoiko support ({requester}) asks for {minutes} minutes of access, for ticket "
        "{ticket}.\n\nWhat they would see: {scopes} (setup and status only, never patients).\n\n"
        "Approve or refuse it in the staff console, under Settings > Support access. If you did "
        "not expect this, refuse it." + _SIGN,
        {"requester": _NAME, "minutes": _NUMBER, "ticket": _TICKET, "scopes": _SCOPES}),
    EmailTemplate(
        "weekly_report", ADMIN, "staff", "Weekly summary for {name}: {week}",
        "{name}: the week {first} to {last}\n\n{summary}\n\nCounts under 5 are not shown, so "
        "nobody can be picked out.\n\nOpen the staff app for the full report: {app_url}\n",
        {"name": _NAME, "week": re.compile(r"^\d{4}-W\d{2}$"), "first": _DAY, "last": _DAY,
         "summary": _SUMMARY, "app_url": _URL}),
)}


@dataclass(frozen=True)
class InAppTemplate:
    key: str
    klass: str
    title: str
    body: str
    variables: dict[str, re.Pattern[str]] = field(default_factory=dict)

    @property
    def version(self) -> str:
        return version_of("in_app", self.title + "\n" + self.body, self.variables)


# The gaps of an in-app notice (GHE-16 TC49): a name, a time, a thing from a fixed list, or one
# of a few fixed sentences. Nothing else can be put into a notice a patient reads.
_WHEN = re.compile(r"^[A-Za-z0-9 ,:()/+_-]{3,80}$")
_THING = re.compile(r"^(test or scan|pharmacy request|request)$")
_WHY = re.compile(r"^( The clinic said: [a-z ,]{3,80}\.)?$")
_RESCHEDULED = re.compile(r"^ (It is confirmed\.|The clinic will confirm the new time\.)$")
_BOOKING = {"service": _NAME, "org": _NAME, "when": _WHEN}
_DELAY = re.compile(r"^(10|20|30|45|60|90)$")                   # DEV-902
_REFERRAL = {"service": _NAME, "org": _NAME}
_TESTS = "Open My Tests & Requests to see which one, or ask your clinic."


def _inapp(
    *rows: tuple[str, str, str, str, dict[str, re.Pattern[str]]]
) -> dict[str, InAppTemplate]:
    return {k: InAppTemplate(k, klass, title, body, variables)
            for k, klass, title, body, variables in rows}


INAPP_TEMPLATES: dict[str, InAppTemplate] = _inapp(
    ("booking_requested", SERVICE, "Appointment requested",
     "Your request for {service} at {org} on {when} was sent. The clinic will confirm it.",
     _BOOKING),
    ("booking_confirmed", SERVICE, "Appointment confirmed",
     "{org} confirmed your {service} on {when}.", _BOOKING),
    ("booking_cancelled", SERVICE, "Appointment cancelled",
     "Your {service} on {when} at {org} was cancelled.{reason}", {**_BOOKING, "reason": _WHY}),
    ("booking_reminder", SERVICE, "Appointment reminder",
     "Reminder: your {service} at {org} is on {when}.", _BOOKING),
    ("booking_delayed", SERVICE, "Your doctor is running late",            # DEV-902
     "Your doctor is running about {minutes} minutes behind for your {service} at {org} on "
     "{when}. Your time is kept: please still arrive as planned unless the clinic tells you "
     "otherwise.", {**_BOOKING, "minutes": _DELAY}),
    ("booking_attended", SERVICE, "Visit recorded",
     "{org} recorded that you attended your {service} on {when}.", _BOOKING),
    ("booking_no_show", SERVICE, "Missed appointment",
     "{org} recorded that you did not attend your {service} on {when}. "
     "Contact the clinic to book again.", _BOOKING),
    ("booking_rescheduled", SERVICE, "Appointment moved",
     "Your {service} at {org} was moved to {when}.{outcome}",
     {**_BOOKING, "outcome": _RESCHEDULED}),
    ("referral_issued", SERVICE, "Referral sent",
     "Your doctor referred you to {service} at {org}. They will review it.", _REFERRAL),
    ("referral_accepted", SERVICE, "Referral accepted by the clinic",
     "{org} accepted your referral to {service}.", _REFERRAL),
    ("referral_needs_info", SERVICE, "Referral needs more information",
     "{org} needs more information about your referral to {service}.", _REFERRAL),
    ("referral_declined", SERVICE, "Referral declined",
     "{org} could not accept your referral to {service}. Ask your doctor.", _REFERRAL),
    ("claim_consent", SERVICE, "A claim needs your agreement",
     "Your clinic has asked your insurer to cover something. It can only be sent if you agree. "
     "Open My Claims to see what would be sent and answer.", {}),
    ("exchange_consent", SERVICE, "A request needs your agreement",
     "Your clinic asked for a {thing} for you. It can only go ahead if you agree to tell the "
     "service your name and date of birth. Open My Tests & Requests to answer.",
     {"thing": _THING}),
    ("exchange_reviewed", SERVICE, "Your doctor reviewed a result",
     "Your doctor has reviewed the result of your {thing}. "
     "Open My Tests & Requests to see where it stands.", {"thing": _THING}),
    ("partner_notice_sample_needed", SERVICE, "A sample is needed",
     "The service doing your {thing} needs a sample from you. " + _TESTS, {"thing": _THING}),
    ("partner_notice_appointment_needed", SERVICE, "A visit needs booking",
     "The service doing your {thing} needs you to book a visit. " + _TESTS, {"thing": _THING}),
    ("partner_notice_please_contact", SERVICE, "Please get in touch",
     "The service doing your {thing} asked you to contact them. " + _TESTS, {"thing": _THING}),
    ("waitlist_offer", SERVICE, "A time opened up",
     "A time opened up for {service} at {org}. Book it soon, before it is taken.", _REFERRAL),
    ("family_approved", SERVICE, "Family request approved",
     "The clinic approved your request. You can now book and see appointments for that person "
     "under Find Healthcare.", {}),
    ("family_rejected", SERVICE, "Family request not approved",
     "The clinic could not approve your request. Please speak to the clinic and bring proof of "
     "identity.", {}),
    ("message_received", SERVICE, "New message",
     "{org} sent you a message. Open Messages to read it.", {"org": _NAME}),
    ("reference_erased", SERVICE, "Record pointers removed",
     "{org} removed pointers to records it keeps about you, because the agreed keeping period "
     "ended. Ask the clinic if you need a copy.", {"org": _NAME}),
    ("clinic_notice_clinic_closed", SERVICE, "Your clinic will be closed for a time",
     "Your clinic will be closed for a time. Check your appointments and messages: the clinic "
     "will tell you there if anything of yours changes.", {}),
    ("clinic_notice_contact_clinic", SERVICE, "Please contact your clinic",
     "Your clinic has asked you to get in touch. Send them a message or call them.", {}),
    ("clinic_notice_service_change", SERVICE, "News from your clinic",
     "Your clinic has changed something about its services. Sign in to see what is new.", {}),
    ("clinic_notice_clinic_news", SERVICE, "News and offers from your clinic",
     "Your clinic has shared news and offers. Sign in to see them.", {}),
    # DEV-810: the follow-up visit the doctor asked for is near and not booked.
    ("follow_up_reminder", SERVICE, "Book your follow-up visit",
     "Your doctor at {org} asked you to come back around {when} for {service}. "
     "Open My Notes to book it, or contact the clinic.", _BOOKING),
)


def render_inapp(key: str, values: dict[str, str] | None = None) -> tuple[str, str]:
    """(title, body) of an in-app notice. Refuses an unknown template, a missing or extra value,
    or a value that does not have its gap's shape (GHE-16 TC49), as emails and texts do."""
    template = INAPP_TEMPLATES.get(key)
    if template is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["template"])
    given = values or {}
    if set(given) != set(template.variables):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["values"])
    for name, pattern in template.variables.items():
        if not isinstance(given[name], str) or not pattern.match(given[name]):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[f"values.{name}"])
    title, body = template.title, template.body
    for name, value in given.items():                   # inserted literally, never formatted
        body = body.replace("{" + name + "}", value)
    return title[:120], body[:300]


def safe_name(value: object, fallback: str = "the clinic") -> str:
    """A clinic, service or role name as a gap accepts it: control characters and the characters
    a template could misread are dropped, and it is cut at 120 characters."""
    cleaned = re.sub(r"[\x00-\x1f<>{}]", "", str(value or "")).strip()[:120]
    return cleaned or fallback


def localized(key: str, language: str = "") -> EmailTemplate:
    """The template in the recipient's language (DEV-408): the translation, as its own template
    "<key>:<language>" with its own version, or else the English one."""
    from .message_locales import email_translation, gaps, language_of

    template = EMAIL_TEMPLATES.get(key)
    if template is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["template"])
    lang = language_of(language)
    found = email_translation(key, lang, gaps(template.subject, template.body))
    if found is None:
        return template
    return EmailTemplate(f"{key}:{lang}", template.klass, template.audience, found[0], found[1],
                         template.variables, template.exposure)


def render_email(key: str, values: dict[str, str] | None = None,
                 language: str = "") -> tuple[EmailTemplate, str, str]:
    """(template, subject, body), in `language` when there is an approved-able translation, else
    English. Refuses an unknown template, a missing or extra value, or a value that does not have
    its gap's shape."""
    template = localized(key, language)
    given = values or {}
    if set(given) != set(template.variables):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["values"])
    for name, pattern in template.variables.items():
        if not isinstance(given[name], str) or not pattern.match(given[name]):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[f"values.{name}"])
    # str.format would read "{x.y}" or "{0}" in a value; values are inserted literally instead.
    from foundation.message_locales import is_rtl, isolate, mark_rtl

    rtl = template.key != key and is_rtl(template.key.rsplit(":", 1)[-1])   # a translation, RTL
    subject, body = template.subject, template.body
    for name, value in given.items():
        shown = isolate(value) if rtl else value
        subject = subject.replace("{" + name + "}", shown)
        body = body.replace("{" + name + "}", shown)
    if rtl:
        subject, body = mark_rtl(subject), mark_rtl(body)
    return template, subject, body


def text_length(key: str, wording: str, variables: dict[str, re.Pattern[str]]
                ) -> dict[str, object]:
    """How many parts a text takes at its longest (each value at its longest allowed shape, with
    the direction marks a right-to-left translation carries), for the approval screen (TC35,
    DEV-873). `fits` is False when it would be sent in English instead."""
    from foundation.sms_length import MAX_PARTS, measure
    from foundation.texts import _body

    longest = {name: "8" * 8 for name in variables}       # today's only value is a 4-8 digit code
    body = _body(key, wording, longest)
    found = measure(body)
    return {**found.as_dict(), "max_parts": MAX_PARTS,
            "fits": found.parts <= MAX_PARTS and len(body) <= 320}


def catalogue() -> list[dict[str, object]]:
    """Every message Zoiko can send, emails and texts, with its current version and wording."""
    from foundation.texts import TEMPLATES as TEXTS
    from foundation.texts import TEXT_CLASSES

    out: list[dict[str, object]] = [
        {"key": t.key, "channel": "email", "class": t.klass, "audience": t.audience,
         "subject": t.subject, "body": t.body, "variables": sorted(t.variables),
         "exposure": t.exposure, "version": t.version}
        for t in EMAIL_TEMPLATES.values()]
    for key, (wording, variables) in TEXTS.items():
        out.append({"key": key, "channel": "text", "class": TEXT_CLASSES.get(key, SERVICE),
                    "audience": "any", "subject": "", "body": wording,
                    "variables": sorted(variables), "exposure": "none",
                    "version": version_of("text", wording, variables),
                    "length": text_length(key, wording, variables)})
    # Translations (DEV-408): each its own entry, approved on its own wording.
    from foundation.message_locales import translated_keys
    from foundation.texts import localized_text

    for channel, key, lang in translated_keys():
        if channel == "email" and key in EMAIL_TEMPLATES:
            t = localized(key, lang)
            if t.key != key:
                out.append({"key": t.key, "channel": "email", "class": t.klass,
                            "audience": t.audience, "subject": t.subject, "body": t.body,
                            "variables": sorted(t.variables), "exposure": t.exposure,
                            "version": t.version, "language": lang})
        elif channel == "text" and key in TEXTS:
            text_key, wording, variables = localized_text(key, lang)
            if text_key != key:
                out.append({"key": text_key, "channel": "text",
                            "class": TEXT_CLASSES.get(key, SERVICE), "audience": "any",
                            "subject": "", "body": wording, "variables": sorted(variables),
                            "exposure": "none", "version": version_of("text", wording, variables),
                            "language": lang,
                            "length": text_length(text_key, wording, variables)})
    out.extend({"key": t.key, "channel": "in_app", "class": t.klass, "audience": "patient",
                "subject": t.title, "body": t.body, "variables": sorted(t.variables),
                "exposure": "none", "version": t.version} for t in INAPP_TEMPLATES.values())
    from foundation.measures import catalogue_rows  # report measures (DEV-389)

    out.extend(catalogue_rows())
    return out


def current_version(channel: str, key: str) -> str | None:
    for row in catalogue():
        if row["channel"] == channel and row["key"] == key:
            return str(row["version"])
    return None
