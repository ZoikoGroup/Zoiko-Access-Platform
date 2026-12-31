"""Country-pack capabilities checked on EVERY customer endpoint, from one table (DEV-383).

GHE-08 SAF-01: "No function activates for a market until the intended-purpose version and active
market pack match"; SAF-10: "country and feature flags fail closed". A signed, current country pack
for the customer's country switches capabilities on (`jurisdiction.customer_capabilities`). Until
this, only workflow starts, partner booking systems and real texts read them (DEV-156, DEV-224,
DEV-228); booking, messages, referrals, the waiting list and the provider directory ran whatever the
packs said.

How it works: `GATED` maps each API route to the capability it needs; `UNGATED` lists every other
route with the reason it needs none. `test_capability_gate.py` fails when a route is in neither, so
a new endpoint cannot slip past. The `endpoint` wrapper (support.py) calls `check()` after sign-in.

ZOIKO_PACK_GATING decides what happens when the capability is off:
  enforce  refuse: 403 JURISDICTION_INACTIVE with the capability's name (production must use this:
           the release check refuses to start otherwise)
  report   allow, and log one warning line naming the route and the capability (no person, no
           data): development and tests, where demo customers have no signed pack
  off      do nothing
Zoiko's own platform tenant is never gated: it is not a market.
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.http import HttpRequest

from foundation.cell_context import tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.jurisdiction import api as jurisdiction
from modules.safety import api as safety
from modules.trust import api as trust

log = logging.getLogger("zoiko.pack_gating")

ENFORCE, REPORT, OFF = "enforce", "report", "off"
MODES = (ENFORCE, REPORT, OFF)

BOOKING, MESSAGING, REFERRALS = "booking", "messaging", "referrals"
WAITING_LIST, DIRECTORY = "waiting_list", "provider_directory"

# route (as in api/urls.py) -> the capability it needs
GATED: dict[str, str] = {
    # booking: appointments and the times they are booked into
    "bookings/<str:booking_id>/ask-provider": BOOKING,
    "bookings/<str:booking_id>/keep": BOOKING,
    "bookings/<str:booking_id>/confirm": BOOKING,
    "bookings/<str:booking_id>/doctor": BOOKING,                    # DEV-803
    "bookings/<str:booking_id>/provider-stage": BOOKING,
    "bookings/<str:booking_id>/reschedule": BOOKING,
    "services/<str:service_id>/slots": BOOKING,
    "services/<str:service_id>/slots/withdraw": BOOKING,
    "slots/<str:slot_id>/withdraw": BOOKING,
    "clinician/schedule": BOOKING,
    "clinician/times": BOOKING,                                       # DEV-736
    "clinician/times/<str:slot_id>/withdraw": BOOKING,
    "staff/booking-system": BOOKING,
    "staff/follow-ups": BOOKING,                                     # DEV-809
    "staff/follow-ups/<str:note_id>/close": BOOKING,
    # messaging: message threads between patients and the clinic
    "messages/threads/<str:thread_id>/reply": MESSAGING,
    "messages/threads/<str:thread_id>/draft-reply": MESSAGING,      # DEV-399
    "staff/clinic-notices": MESSAGING,                               # TC16, DEV-832
    # referrals
    # waiting list
    "waitlist": WAITING_LIST,
    "waitlist/<str:entry_id>/leave": WAITING_LIST,
    "staff/waitlist": WAITING_LIST,
    "staff/waitlist/<str:entry_id>/priority": WAITING_LIST,
    # provider directory: the services and places patients look up
    "services": DIRECTORY,
    # from the maruthi branch (merged 30 Nov 2026)
    "directory/doctors": DIRECTORY,
    "staff/waitlist-rules": WAITING_LIST,
    "bookings/<str:booking_id>/intent": BOOKING,
    "bookings/<str:booking_id>/stages": BOOKING,
    "services/<str:service_id>/listing": DIRECTORY,
    "services/<str:service_id>/status": DIRECTORY,
    "locations": DIRECTORY,
    "locations/<str:location_id>/contact": DIRECTORY,
    "staff/providers": DIRECTORY,
    "staff/providers/<str:provider_id>/unverify": DIRECTORY,
    "staff/providers/<str:provider_id>/verify": DIRECTORY,
}

# Every other route, and why no capability gates it.
_ACCOUNT = "signing in and the person's own account"
_PUBLIC = "a public description of the API, no data"
_PLATFORM = "Zoiko's own platform console (not a market)"
_RIGHTS = "data-protection rights and the person's own record: never switched off by a market"
_SAFETY = "clinic safety, records and administration that every market needs"
_ADMIN = "the clinic's own team, settings and audit"
_MONEY = "billing, claims, coverage and programmes (governed by their own contracts)"
_PARTNER = "partners' own portal and inbound feeds (governed by partner agreements and permits)"
_UNDECIDED = ("lab results and record exchange: starting something new is checked in the view, by "
              "what is asked for (support.require_feature: a lab order needs diagnostics, sending "
              "to a partner record_exchange, DEV-365); reading and settling what already exists "
              "is never switched off (GHE-08 AT04, DEV-496)")
_CLINICAL = "consultation notes and the care team (clinical records, not a market feature)"
_WIND_DOWN = ("work already in flight when a market is switched off (GHE-04 AT-20, AT-29, "
              "DEV-645): "
              "seeing it, cancelling it, recording attendance and adding it to a calendar stay "
              "possible; making, confirming or moving a booking is gated")
_WIND_DOWN_COMMS = (
    "messages and referrals already open when a market is switched off (GHE-04 AT-20, AT-29, "
    "DEV-688): they can still be read, a thread closed, a notice recalled, a referral "
    "acknowledged, asked about or declined; starting a thread or a referral, replying and "
    "accepting one are refused")
_IN_VIEW = ("emergency access: the view checks the `emergency_access` capability itself "
            "(support.require_feature), under the same mode")

UNGATED: dict[str, str] = {
    "clinician/emergency-access/<str:access_id>/end": (
        "ending your own emergency access is always allowed, even where the country switches "
        "emergency access off (GHE-06 AT-35, DEV-646)"),
    **{r: _WIND_DOWN for r in (
        "bookings",                    # listing is never off; making one is checked in the view
        "bookings/<str:booking_id>/attendance", "bookings/<str:booking_id>/calendar",
        "bookings/<str:booking_id>/cancel", "bookings/<str:booking_id>/history")},
    **{r: _WIND_DOWN_COMMS for r in (
        "messages/threads",            # listing is never off; starting one is checked in the view
        "messages/threads/<str:thread_id>", "messages/threads/<str:thread_id>/close",
        "messages/attachments/<str:attachment_id>", "clinician/messages",
        "staff/clinic-notices/<str:batch_id>/recall",
        "messages/threads/<str:thread_id>/evidence",   # TC53 (DEV-822): reading, for a complaint
        "referrals", "clinician/referrals",      # listing is never off; sending is in the view
        "referrals/incoming", "referrals/<str:referral_id>/stages",
        "referrals/<str:referral_id>/acknowledge", "referrals/<str:referral_id>/decide",
        "clinician/referral-inbox", "staff/referral-inbox")},
    **{r: _ACCOUNT for r in (
        "me", "profile", "notifications", "notifications/<str:notification_id>/read", "family",
        "family/<str:grant_id>/withdraw", "auth/change-password", "auth/display-name",
        "auth/email", "auth/forgot-password", "auth/login",
        "auth/login/second-step",
        "auth/logout", "auth/sessions", "auth/sessions/<str:session_id>/end", "auth/providers",
        "auth/register", "auth/resend-verification",
        "auth/reset-password", "auth/two-step", "auth/two-step/confirm", "auth/two-step/off",
        "auth/two-step/recheck", "auth/two-step/recovery-codes", "auth/two-step/set-up",
        "auth/verify-email", "my/email-notices", "my/push", "my/language", "my/phone-check",
        "my/phone-check/confirm", "my/contact-problem",
        "my/emergency")},
    **{r: _PUBLIC for r in ("openapi.json", "asyncapi.json", "version")},
    "service-notices": "Zoiko telling its customers a fault is fixed: no patient data",
    # DEV-451: the public website's demo form, and which clinics let patients sign up themselves.
    **{r: "the public website: no account, no patient data" for r in (
        "public/inquiries", "public/clinics", "public/capabilities")},
    **{r: _PLATFORM for r in (
        "platform/inquiries", "platform/inquiries/<str:inquiry_id>/<str:step>")},
    **{r: _RIGHTS for r in (
        "rights", "rights/<str:case_id>/withdraw", "my/export", "access-log", "staff/rights",
        "staff/rights/<str:case_id>/<str:step>", "staff/retention",
        "staff/retention/<str:rule_id>/<str:step>", "staff/retention-batches",
        "staff/retention-batches/<str:batch_id>/<str:step>")},
    **{r: _CLINICAL for r in (
        "care-team", "clinician/notes", "clinician/notes/<str:note_id>",
        "clinician/notes/<str:note_id>/<str:step>", "clinician/notes/<str:note_id>/attachments",
        "clinician/notes/<str:note_id>/attachments/<str:attachment_id>", "clinician/patients",
        "clinician/patients/<str:person_id>/references",
        "clinician/references/<str:reference_id>/withdraw", "my/notes",
        "clinician/patients/<str:person_id>/conditions",
        "clinician/conditions/<str:condition_id>/clear", "my/conditions",
        "my/notes/<str:note_id>", "my/notes/<str:note_id>/attachments/<str:attachment_id>",
        "my/references")},
    **{r: _UNDECIDED for r in (
        "exchange/incoming", "exchange/incoming/<str:request_id>/<str:step>",
        "exchange/incoming/<str:request_id>/attachment", "exchange/mine",
        "exchange/mine/<str:request_id>/<str:step>", "exchange/mine/<str:request_id>/trend",
        "exchange/mine/<str:request_id>", "exchange/mine/<str:request_id>/values",
        "exchange/partners", "exchange/requests",
        "exchange/partners/<str:partner_id>/<str:step>",                  # T-39, DEV-610
        "exchange/mine/<str:request_id>/dispute", "exchange/requests/<str:request_id>/dispute",
        "exchange/requests/<str:request_id>/<str:step>",
        "exchange/requests/<str:request_id>/handoff",                     # T-57, DEV-615
        "exchange/requests/<str:request_id>/attachments",
        "exchange/requests/<str:request_id>/attachments/<str:attachment_id>",
        "exchange/requests/<str:request_id>/history", "exchange/requests/<str:request_id>/result",
        "exchange/requests/<str:request_id>/trend", "fhir", "hl7", "staff/fhir/quarantine",
        "staff/fhir/quarantine/<str:quarantine_id>/<str:step>",
        "staff/fhir/partner-notices", "staff/fhir/imaging")},            # GHE-16 TC57-58, T-28
    **{r: _SAFETY for r in (
        "people/<str:person_id>/coverage", "people/<str:person_id>/death",
        "people/<str:person_id>/contact-problems",
        "people/<str:person_id>/contact-needs", "staff/contact-tasks/<str:task_id>",
        "staff/contact-needs",   # TC39
        "staff/contact-tasks/<str:task_id>/letter",                                   # DEV-620
        "staff/incident-notices",                                                     # AT40
        "staff/incident-notices/<str:notice_id>/acknowledge",
        "people/<str:person_id>/legal-hold", "people/<str:person_id>/legal-hold/lift",   # TC54
        "people/<str:person_id>/death/withdraw", "people/<str:person_id>/identity",
        "people/<str:person_id>/identity/check", "people/<str:person_id>/identity/withdraw",
        "people/<str:person_id>/profile", "staff/patients", "staff/matches",
        "staff/matches/<str:case_id>/decide", "staff/matches/<str:case_id>/merge",
        "staff/matches/<str:case_id>/export",
        "staff/matches/<str:case_id>/unmerge", "staff/family-requests",
        "staff/family-requests/<str:grant_id>/approve",
        "staff/family-requests/<str:grant_id>/proof-needed",
        "staff/family-requests/<str:grant_id>/proof-received",
        "staff/family-requests/<str:grant_id>/reject",
        "staff/family-requests/<str:grant_id>/resume",
        "staff/family-requests/<str:grant_id>/review",
        "staff/family-requests/<str:grant_id>/suspend", "staff/alert-phone",
        "staff/alert-phone/confirm", "staff/work", "staff/work/<str:item_id>/claim",
        "staff/work/<str:item_id>/history", "staff/work/<str:item_id>/release",
        "staff/work/<str:item_id>/partner-told",      # DEV-589: tidying up after a cancellation
        "staff/workflows", "staff/workflows/<str:instance_id>",
        "staff/workflows/<str:instance_id>/closure-export",                   # WF-T34
        "staff/workflows/<str:instance_id>/ask-partner",                      # TC57
        "staff/workflows/<str:instance_id>/<str:step>", "staff/workflows/definitions",
        "staff/workflows/escalations", "staff/workflows/definitions/<str:definition_id>/<str:step>",
        "staff/workflows/escalations/<str:escalation_id>/record", "staff/ai/permits",
        "staff/ai/permits/<str:permit_id>/advance", "staff/ai/permits/<str:permit_id>/sign")},
    **{r: _ADMIN for r in (
        "staff/dashboard", "staff/directory", "staff/members",
        "staff/on-call", "staff/on-call/<str:shift_id>/end",
        "staff/members/<str:member_id>/resend-invite",
        "staff/members/<str:member_id>/reset-two-step",
        "staff/members/<str:member_id>/roles",
        "staff/members/<str:member_id>/roles/<str:role_code>/end",
        "staff/members/<str:member_id>/status",
        "staff/departed-work",                        # DEV-588: what a leaver still holds
        "staff/critical-cover", "staff/critical-cover/shifts",                  # DEV-593
        "staff/critical-cover/shifts/<str:shift_id>/end", "staff/critical-cover/protocols",
        "staff/critical-cover/protocols/<str:protocol_id>/end",
        "staff/settings", "staff/business-hours", "staff/compliance", "staff/reports",
        "staff/audit", "staff/audit/<int:seq>",
        "staff/two-step-rule", "staff/sso-rule", "staff/identity-rule", "staff/support-access",
        "staff/support-access/<str:access_id>/<str:step>", "staff/insurance-status")},
    **{r: _MONEY for r in (
        "billing/invoices", "billing/invoices/<str:invoice_id>/payments",
        "billing/payments/<str:payment_id>/refresh", "claims/<str:claim_id>/history",
        "claims/incoming", "claims/incoming/<str:claim_id>/<str:step>",
        "claims/incoming/<str:claim_id>/check", "claims/mine",
        "claims/authorizations/mine", "claims/authorizations/mine/<str:auth_id>",
        "claims/mine/<str:claim_id>/<str:step>", "claims/payers", "claims/sent",
        "claims/sent/<str:claim_id>/withdraw", "coverage", "coverage/<str:coverage_id>/end",
        "claims/sent/<str:claim_id>/attachments",
        "claims/sent/<str:claim_id>/attachments/<str:attachment_id>",
        "claims/incoming/<str:claim_id>/attachments/<str:attachment_id>",
        "coverage/sharing", "staff/billing/fees", "staff/billing/invoices",
        "staff/billing/invoices/<str:invoice_id>",
        "staff/billing/invoices/<str:invoice_id>/<str:action>", "staff/billing/payments",
        "staff/billing/payments-to-reconcile",
        "staff/billing/payments/to-check",                              # DEV-737
        "staff/billing/payments/<str:payment_id>/check",
        "programme/activity", "programme/benefits", "programme/codes",
        "programme/handoffs", "programme/handoffs/<str:handoff_id>/<str:step>",
        "programme/mine/<str:link_id>/occupational-health/<str:step>",
        "programme/codes/<str:member_ref>/revoke",
        "programme/mine", "programme/mine/<str:link_id>/leave", "programme/redeem")},
    **{r: _PARTNER for r in (
        "partner-events", "portal/dashboard", "portal/entitlement", "portal/members",
        "portal/members/<str:member_id>/end", "portal/order-system", "portal/overview",
        "portal/plans", "portal/plans/<str:plan_id>", "portal/program",
        "portal/program/<str:step>", "portal/sandbox", "portal/sandbox/check",
        "portal/sandbox/orders", "portal/sandbox/orders/<str:order_id>/review",
        "portal/sandbox/orders/<str:order_id>/cancel", "portal/team",
        "portal/team/<str:member_id>/<str:step>", "staff/connector",
        "staff/connector/<str:operation_id>/history",
        "staff/connector/<str:operation_id>/redrive",
        "staff/connector/<str:operation_id>/resolve", "staff/connector/circuits",
        "staff/connector/circuits/<str:connector_key>/reset", "staff/integrations/deliveries",
        "staff/integrations/deliveries/<str:delivery_id>/redrive",
        "staff/integrations/inbound", "staff/integrations/offboard", "staff/integrations/partners",
        "staff/integrations/partners/<str:client_id>/<str:step>", "staff/oauth/authorize",
        "staff/integrations/webhooks", "staff/integrations/webhooks/<str:endpoint_id>/<str:step>",
        "webhooks/sendgrid/events", "webhooks/twilio/status", "webhooks/ses/events",
        "webhooks/stripe/events")},
    # ---- from the maruthi branch (merged 30 Nov 2026)
    **{r: _ACCOUNT for r in (
        "auth/identities", "auth/identities/<str:identity_id>/<str:step>", "auth/sso/start",
        "auth/sso/finish")},
    **{r: _CLINICAL for r in (
        "clinician/patients/<str:person_id>/prescriptions",
        "clinician/prescriptions/<str:prescription_id>/<str:step>", "my/prescriptions",
        "clinician/patients/<str:person_id>/care-plans", "care-plans/<str:plan_id>/<str:step>",
        "care-tasks/<str:task_id>/<str:status>", "my/care-plans", "clinician/handoffs",
        "care-tasks/<str:task_id>/owner",             # DEV-588
        "clinician/handoffs/<str:handoff_id>/<str:step>", "my/care-handoffs")},
    **{r: _UNDECIDED for r in ("exchange/held", "exchange/held/<str:held_id>/<str:step>")},
    **{r: _IN_VIEW for r in (
        "clinician/emergency-access/search", "clinician/emergency-access")},
    **{r: _SAFETY for r in (
        "staff/urgent-failures/<str:failure_id>/resolve", "staff/emergency-access",
        "staff/emergency-access/<str:access_id>/review", "staff/exceptions",
        "staff/cross-matching", "staff/cross-matching/<str:case_id>/<str:answer>")},
    **{r: _RIGHTS for r in (
        "my/emergency-access", "access", "disclosures", "access/consent",
        "access/delegates/<str:grant_id>/<str:action>", "staff/disclosures", "my/health")},
    **{r: _ADMIN for r in (
        "clinician/qualifications", "staff/providers/<str:provider_id>/qualifications",
        "staff/providers/<str:provider_id>/qualifications/<str:qualification_id>/<str:step>",
        "staff/providers/<str:provider_id>/privileges",
        "staff/providers/<str:provider_id>/privileges/<str:privilege_id>/withdraw",
        "staff/forecast")},
    **{r: _MONEY for r in (
        "claims/authorizations", "claims/authorizations/<str:auth_id>/answer",
        "claims/payer-authorizations", "claims/payer-authorizations/<str:auth_id>/<str:step>",
        "coverage/<str:coverage_id>/check", "coverage/<str:coverage_id>/checks",
        "staff/billing", "staff/billing/ledger", "staff/billing/ledger/journal",
        "staff/billing/ledger/history", "staff/billing/ledger/apply",
        "staff/billing/ledger/refund", "staff/billing/money",
        "staff/billing/money/statement")},
    **{r: _PARTNER for r in ("portal/certification",)},
}

PLATFORM_PREFIX = "platform/"          # every platform/... route: Zoiko's own console


def mode() -> str:
    value = str(getattr(settings, "ZOIKO_PACK_GATING", ENFORCE)).strip().lower()
    return value if value in MODES else ENFORCE          # anything unknown fails closed


def capability_for(route: str) -> str | None:
    return GATED.get(route)


# Capabilities whose routes are mostly open for work already in flight, with the starting of new
# work checked in the view (DEV-645, DEV-688): they still count as switchable.
IN_VIEW_CAPABILITIES = frozenset({BOOKING, MESSAGING, REFERRALS})


def all_capabilities() -> frozenset[str]:
    return frozenset(GATED.values()) | IN_VIEW_CAPABILITIES


def switched_off(auth: trust.Authenticated) -> list[str]:
    """The capabilities this customer's market has NOT switched on, for the apps to hide those
    screens. Empty unless gating is enforced (in report or off mode nothing is refused)."""
    if mode() != ENFORCE or auth.tenant_type == "platform":
        return []
    on = jurisdiction.customer_capabilities(auth.context.tenant_id)
    return sorted(all_capabilities() - on)


def require(capability: str, tenant_id: object) -> None:
    """The same rule for a capability that depends on what the request asks for, so is checked
    inside the view rather than from `GATED` (`support.require_feature`)."""
    current = mode()
    if current == OFF or capability in jurisdiction.customer_capabilities(tenant_id):
        return
    if current == REPORT:
        log.warning("pack_gating would_refuse capability=%s", capability)
        return
    raise ZoikoError(ErrorCode.JURISDICTION_INACTIVE, fields=[capability])


def _has_specialty(capability: str, auth: trust.Authenticated) -> bool:
    """GHE-08 AT07 (DEV-701): when the approved statement names the specialties a doctor must
    hold, a doctor without a checked, in-date one for it may not use the capability. Anyone who is
    not a doctor is limited by the roles list alone."""
    needed = jurisdiction.specialties_required(capability)
    if not needed or auth.actor_type != trust.ActorType.CLINICIAN:
        return True
    with tenant_transaction(auth.context):          # the gate runs before the customer is bound
        return trust.holds_specialty(auth.actor_public_id, needed)


def _within_population(capability: str, auth: trust.Authenticated) -> bool:
    """GHE-08 AT07 (DEV-702): when the approved statement limits the patients' age, a patient
    outside it, or whose age is not on record, may not use the capability for themselves. Clinic
    staff and doctors are limited by the roles and specialties above, not by this. A guardian
    (R02) is not judged by their own age here: they act for a dependant, and what they start for
    one is checked against that person's age in the view (`require_patient_age`, DEV-704/705)."""
    low, high = jurisdiction.age_limits(capability)
    barred = jurisdiction.excluded_conditions(capability)
    if (low is None and high is None and not barred) or "R01" not in auth.roles \
            or "R02" in auth.roles:
        return True
    with tenant_transaction(auth.context):
        person = trust.own_person_of(auth.actor_public_id)
        age = trust.patient_age(person) if person else None
        flagged = bool(barred & safety.conditions.active_codes(person)) if person else False
    if flagged:                          # DEV-786: a clinician-recorded condition it is not for
        return False
    return (low is None and high is None) or _age_in_range(age, low, high)


def _age_in_range(age: int | None, low: int | None, high: int | None) -> bool:
    """An age that is not on record is outside any limit (it cannot be shown to be inside)."""
    return age is not None and (low is None or age >= low) and (high is None or age <= high)


def require_patient_age(capability: str, person_ref: str) -> None:
    """GHE-08 AT07 (DEV-704): the age limit of a capability's approved statement, checked for the
    patient a request is about, where that is not the person asking: a doctor, a guardian or the
    clinic starting something for a patient. Called inside the view, once the caller is known to
    be allowed to act for that patient, and only where something new is started. Follows the same
    ZOIKO_PACK_GATING mode as the route table."""
    current = mode()
    if current == OFF:
        return
    low, high = jurisdiction.age_limits(capability)
    barred = jurisdiction.excluded_conditions(capability)
    if low is None and high is None and not barred:
        return
    with tenant_transaction():
        age = trust.patient_age(person_ref)
        flagged = bool(barred & safety.conditions.active_codes(person_ref))
    if not flagged and ((low is None and high is None) or _age_in_range(age, low, high)):
        return
    if current == REPORT:
        log.warning("pack_gating would_refuse patient age capability=%s", capability)
        return
    raise ZoikoError(ErrorCode.POLICY_DENIED, fields=[capability])


def require_user_fit(capability: str, auth: trust.Authenticated) -> None:
    """GHE-08 AT07: the roles, doctor specialties and patient age an approved statement limits a
    capability to, for a request whose capability is checked inside the view (a new booking, thread,
    referral or exchange). The route table does this for the routes it holds (`check`); these
    starters sit outside it, so without this call the limits would not apply to them. Follows the
    same ZOIKO_PACK_GATING mode."""
    current = mode()
    if current == OFF or auth.tenant_type == "platform":
        return
    users = jurisdiction.users_allowed(capability)
    if ((not users or users & set(auth.roles)) and _has_specialty(capability, auth)
            and _within_population(capability, auth)):
        return
    if current == REPORT:
        log.warning("pack_gating would_refuse user capability=%s", capability)
        return
    raise ZoikoError(ErrorCode.POLICY_DENIED, fields=[capability])


def check(request: HttpRequest, auth: trust.Authenticated) -> None:
    """Refuse (or report) a request whose capability the customer's market has not switched on."""
    current = mode()
    if current == OFF or auth.tenant_type == "platform":
        return
    match = getattr(request, "resolver_match", None)
    route = (match.route if match is not None else "").removeprefix("api/v1/")
    needed = capability_for(route)
    if needed is None:
        return
    if needed in jurisdiction.customer_capabilities(auth.context.tenant_id):
        users = jurisdiction.users_allowed(needed)      # GHE-08 AT07: who it was approved for
        if ((not users or users & set(auth.roles)) and _has_specialty(needed, auth)
                and _within_population(needed, auth)):
            return
        if current == REPORT:
            log.warning("pack_gating would_refuse user capability=%s route=%s", needed, route)
            return
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=[needed])
    if current == REPORT:
        log.warning("pack_gating would_refuse capability=%s route=%s", needed, route)
        return
    raise ZoikoError(ErrorCode.JURISDICTION_INACTIVE, fields=[needed])

