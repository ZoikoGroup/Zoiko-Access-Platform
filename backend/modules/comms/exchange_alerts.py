"""Email alerts about partner requests (DEV-310, LEAD DECISION): to the person who ordered a
result that came back CRITICAL, and to the clinic administrator when a held request has waited
too long. The emails hold NO patient, no result and no partner: only that something needs a
person, and a link. They go to confirmed addresses only."""

from __future__ import annotations

from django.conf import settings
from django.db import transaction

from foundation.cell_context import require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import queue_email
from foundation.models import QueuedEmail
from foundation.timeutil import Clock, utc_now
from modules.exchange import api as exchange
from modules.trust import api as trust
from modules.workflow.api import critical_cover

from .alert_phone import text_critical, text_hold
from .push import push_to_login

CRITICAL_KIND = "critical_result"
DUTY_KIND = "critical_result_duty"
REMINDER_KIND = "critical_result_reminder"      # T-59: the chase's own wording (DEV-606)
ESCALATED_KIND = "critical_result_escalated"    # the second chase, to others (DEV-829)
ESCALATION_KIND = "hold_escalation"
ESCALATION_EVERY_SECONDS = 3600.0
ADMIN_ROLE = "R13"


def alert_duty_doctors(partner_ref: str, orderer_ref: str) -> int:
    """The doctors on duty for this partner's critical results, as well as whoever ordered it
    (GHE-08 AT20, DEV-593). Runs with the clinic's tenant bound. Returns the emails queued."""
    queued = 0
    for duty in critical_cover.duty_for_partner(partner_ref):
        if duty == orderer_ref:
            continue                                  # told already
        push_to_login(duty, kind=CRITICAL_KIND, template="urgent", urgency="high")
        address = trust.verified_login_email_of_actor(duty)
        if address:
            queue_email(kind=DUTY_KIND, to_address=address, values={
                "doctor_app_url": str(settings.CLINICIAN_APP_URL),
                "staff_app_url": str(settings.STAFF_APP_URL)})
            queued += 1
    return queued


def alert_critical_escalation(orderer_ref: str, partner_ref: str, request_ref: str = "") -> int:
    """The second chase (DEV-829): a critical result still unreviewed after the first chase goes to
    the clinic's doctors on duty for that partner and to its administrators, not to the person who
    ordered it, who has been told twice. Runs with the CLINIC's tenant bound. Returns how many
    people it went to. No patient and no result in it: only that one is waiting, and a link."""
    people = set(critical_cover.duty_for_partner(partner_ref))
    for org in trust.organization_names():
        people.update(trust.actors_with_role(org, ADMIN_ROLE))
    people.discard(orderer_ref)
    for person in sorted(people):
        push_to_login(person, kind=ESCALATED_KIND, template="urgent", urgency="high")
        address = trust.verified_login_email_of_actor(person)
        if address:
            queue_email(kind=ESCALATED_KIND, to_address=address, values={
                "doctor_app_url": str(settings.CLINICIAN_APP_URL),
                "staff_app_url": str(settings.STAFF_APP_URL)})
    if not people:
        _urgent_route_unavailable(orderer_ref, request_ref)   # nobody else: the staff list shows it
    return len(people)


def alert_critical_result(orderer_ref: str, request_ref: str = "", reminder: bool = False) -> int:
    """Tell the person who placed an order that its result came back critical. Runs with the
    CLINIC's tenant bound, inside a transaction. Returns 1 if an email was queued. When no channel
    can reach them, the clinic's staff are told to reach the doctor another way (DEV-381)."""
    if _has_left(orderer_ref) or _registration_lapsed(orderer_ref):
        # Nothing goes to somebody who no longer works here (DEV-588), or to a doctor who may no
        # longer review it because their registration has run out or been withdrawn (GHE-06
        # AT-37, DEV-690): the clinic is told instead, so a critical result is not left with
        # someone who cannot act on it.
        _urgent_route_unavailable(orderer_ref, request_ref)
        return 0
    # GHE-13 T-59 (DEV-730): only the channels this clinic approved for an urgent alert are used.
    allowed = trust.urgent_channels_for_actor(orderer_ref)
    # DEV-334: a text too, if they asked and proved the number
    texted = text_critical(orderer_ref) if "text" in allowed else 0
    # A push to the doctor's own devices too (A11, A11b), marked high priority. It does NOT count
    # as reaching them: nothing confirms a push was seen, so the fallback below is unchanged.
    if "push" in allowed:
        push_to_login(orderer_ref, kind=CRITICAL_KIND, template="urgent", urgency="high")
    address = trust.verified_login_email_of_actor(orderer_ref) if "email" in allowed else None
    if address is None:
        if not texted:
            _urgent_route_unavailable(orderer_ref, request_ref)
        return texted  # no confirmed address: the red mark on their page remains
    kind = REMINDER_KIND if reminder else CRITICAL_KIND
    mail = queue_email(kind=kind, to_address=address, values={
        "doctor_app_url": str(settings.CLINICIAN_APP_URL),
        "staff_app_url": str(settings.STAFF_APP_URL)})
    if not texted:          # TC62 (DEV-458): the email is the only route; watch it
        _urgent_route_unavailable(orderer_ref, request_ref, email_ref=mail.public_id)
    return 1


def _has_left(actor_ref: str) -> bool:
    """A login we know that holds no role any more (suspended, or every role ended)."""
    try:
        return not trust.active_roles(actor_ref)
    except ZoikoError:
        return False


def _registration_lapsed(actor_ref: str) -> bool:
    """A doctor whose registration is not in force at the clinic, where the clinic checks
    registrations ("Doctors' privileges", DEV-366). Anyone else, and any clinic that does not
    check, is never held back."""
    try:
        doctor_at = [org for role, org in trust.active_roles(actor_ref) if role == "R03"]
    except ZoikoError:
        return False
    return bool(doctor_at) and not any(trust.credentials_allow(actor_ref, org)
                                       for org in doctor_at)


def _urgent_route_unavailable(orderer_ref: str, request_ref: str, email_ref: str = "") -> None:
    from .models import UrgentFailure

    ctx = require_context()
    UrgentFailure.objects.create(orderer_ref=orderer_ref, request_ref=request_ref,
                                 email_ref=email_ref, waiting_on_email=bool(email_ref),
                                 cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)


def settle_watched_emails() -> int:
    """GHE-16 TC62 (DEV-458): for each critical alert whose only route was an email, look at that
    email. Failed after every retry, refused, bounced or dropped: no urgent route worked, so it
    opens on the Dashboard for a person to reach the doctor another way. Accepted by the mail
    server: closed by the system. Still trying: left waiting. Bound to one clinic. Returns how
    many opened."""
    from foundation.models import MailState

    from .models import UrgentFailure

    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    opened = 0
    with transaction.atomic():
        for row in UrgentFailure.objects.select_for_update(skip_locked=True).filter(
                waiting_on_email=True, **scope):
            mail = QueuedEmail.objects.filter(public_id=row.email_ref, **scope).first()
            failed = (mail is None or mail.state == MailState.FAILED
                      or mail.delivery_status in ("bounced", "dropped"))
            if failed:
                row.waiting_on_email = False
                row.save(update_fields=["waiting_on_email", "updated_at"])
                opened += 1
            elif mail is not None and mail.state == MailState.SENT:
                row.waiting_on_email = False
                row.resolved_by_ref, row.resolved_at = "system", utc_now()
                row.note = "The email was accepted by the mail server"
                row.save(update_fields=["waiting_on_email", "resolved_by_ref", "resolved_at",
                                        "note", "updated_at"])
    return opened


def settle_all_tenants() -> int:
    total = 0
    for tenant in trust.list_tenants():
        if tenant["status"] == "active":
            with tenant_transaction(trust.context_for(tenant["public_id"])):
                total += settle_watched_emails()
    return total


def open_urgent_failures() -> list[dict[str, str]]:
    """Critical results whose doctor nobody could reach yet (DEV-381)."""
    from .models import UrgentFailure

    ctx = require_context()
    rows = UrgentFailure.objects.filter(resolved_by_ref="", waiting_on_email=False,
                                        cell_id=ctx.cell_id,
                                        tenant_id=ctx.tenant_id).order_by("created_at")[:50]
    return [{"id": r.public_id, "orderer": r.orderer_ref, "request": r.request_ref,
             "created_at": r.created_at.isoformat()} for r in rows]


def resolve_urgent_failure(failure_ref: str, *, by: str, note: str) -> None:
    """A person reached the doctor (by phone, pager or in person) and says how."""
    from .models import UrgentFailure

    words = " ".join((note or "").split())
    if not 3 <= len(words) <= 200:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    ctx = require_context()
    row = UrgentFailure.objects.filter(public_id=failure_ref, cell_id=ctx.cell_id,
                                       tenant_id=ctx.tenant_id).first()
    if row is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if row.resolved_by_ref:
        return
    row.resolved_by_ref, row.resolved_at, row.note = by, utc_now(), words
    row.save(update_fields=["resolved_by_ref", "resolved_at", "note", "updated_at"])


def send_escalation_alerts(clock: Clock | None = None) -> int:
    """The worker job: for every clinic with a partner request held for more than 3 days, email its
    administrators once a day. Returns how many emails were queued."""
    day = utc_now(clock).date().isoformat()
    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if platform is None:
        return 0
    queued = 0
    for tenant in trust.list_tenants():
        if tenant["type"] != "provider_org" or tenant["status"] != "active":
            continue
        with tenant_transaction(trust.context_for(platform["public_id"])):
            waiting = exchange.clinic_counts(tenant["public_id"])["escalated"]
        if waiting == 0:
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            ctx = require_context()
            today = utc_now(clock).date()
            for org in trust.organization_names():
                for admin in trust.actors_with_role(org, ADMIN_ROLE, clock):
                    queued += text_hold(admin, today)  # DEV-336: once a day, if they asked
                    # A push to each administrator's own devices too, once a day (A11, A11b).
                    push_to_login(admin, kind=ESCALATION_KIND, template="urgent_staff",
                                  urgency="high", once_on=today)
            for org, name in trust.organization_names().items():
                subject = f"Held partner requests need a decision at {name}: {day}"[:200]
                if QueuedEmail.objects.filter(
                    kind=ESCALATION_KIND,
                    subject=subject,
                    cell_id=ctx.cell_id,
                    tenant_id=ctx.tenant_id,
                ).exists():
                    continue  # already told them today
                recipients = trust.verified_emails_for_role(org, ADMIN_ROLE, clock)
                values = {
                    "name": name, "day": day, "app_url": str(settings.STAFF_APP_URL),
                    "requests": f"{waiting} partner request{' has' if waiting == 1 else 's have'}",
                }
                with transaction.atomic():
                    for address in recipients:
                        queue_email(kind=ESCALATION_KIND, to_address=address, values=values)
                        queued += 1
    return queued
