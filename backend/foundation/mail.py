"""Reliable email: queue it in the same transaction as the change, send it from the worker.

    queue_email(kind="verify_email", to_address=..., values={"link": ...})  # inside a transaction
    send_due()                                                                # the worker loop

Why a queue: sending mail inside a web request means a slow or broken mail server breaks
sign-up, and a rolled-back change can still have sent its email. Queued in the same transaction,
the email exists only if the change committed; the worker sends it later and retries on failure.

Safety rules
- Only approved wording (DEV-386): `kind` names a template (foundation/message_templates.py) and
  only its gaps are filled, each with a value of a fixed shape. A version not yet approved by a
  safety officer and, separately, privacy is HELD (foundation/template_policy.py) and sent once
  it is approved.
- Header injection: addresses and subjects containing line breaks are refused.
- The body may hold a one-time link, so it is erased the moment the mail is sent, and the address is
  replaced by a masked form ("a***@example.org").
- Only the exception CLASS of a failure is kept, never its message (it can echo the address).
- Delivery is at least once: a crash after sending but before recording sends it again.
- "Sent" means the mail server accepted it. That is not delivery to a person, and not that it was
  opened (GHE-16). A fingerprint of what was sent (`content_digest`) is kept after the body is
  wiped.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
import smtplib
from dataclasses import dataclass

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import IntegrityError, connection, transaction

from .errors import ErrorCode, ZoikoError
from .models import EmailAttempt, MailState, ProviderCircuit, QueuedEmail
from .timeutil import Clock, utc_now

MAX_ATTEMPTS = 5
# GHE-08 AT26: when the mail server cannot be reached, stop trying for a while instead of using up
# every email's tries. The mail waits in the queue, untouched, and goes when the server answers.
BREAK_AFTER = 5                                       # failures in a row
BREAK_FOR = dt.timedelta(minutes=5)
CIRCUIT = "email"
REJECTED = "rejected"          # last_error of an email the mail server refused (GHE-16 TC23)
log = logging.getLogger("zoiko.mail")


def _refused(exc: Exception) -> bool:
    """A permanent (5xx) refusal of THIS email (its content or address), not "try later". Sending
    the same thing again would be refused again, so it is never retried."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return all(code >= 500 for code, _ in exc.recipients.values())
    return isinstance(exc, smtplib.SMTPDataError) and exc.smtp_code >= 500
CLAIM_FOR = dt.timedelta(minutes=5)
_ADDRESS = re.compile(r"^[^@\s,;<>]{1,64}@[^@\s,;<>]{1,190}\.[^@\s,;<>]{2,}$")
_KIND = re.compile(r"^[a-z][a-z0-9_]{2,31}$")


class MailError(RuntimeError):
    """The mail queue was used in a way that would break its guarantees."""


def clean_address(address: str) -> str:
    """Lower-case and validate an email address, or raise VALIDATION_FAILED."""
    cleaned = address.strip().lower()
    if len(cleaned) > 254 or not _ADDRESS.match(cleaned):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["email"])
    return cleaned


def mask_address(address: str) -> str:
    local, _, domain = address.partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def queue_email(*, kind: str, to_address: str, values: dict[str, str] | None = None,
                language: str = "", grant_ref: str = "") -> QueuedEmail:
    """Queue one email built from the approved template named `kind`, filling only its gaps, in
    the recipient's `language` when it has a translation (DEV-408), else English. Call inside the
    transaction that makes it necessary. An unapproved template version is held. `grant_ref` names
    the guardian access the email rests on, if any (withdraw_for_grant, AT-17)."""
    from .message_templates import render_email
    from .template_policy import HOLD, decide

    if not connection.in_atomic_block:
        raise MailError("queue_email() must run inside the same transaction as the change")
    address = to_address.strip().lower()
    if not _KIND.match(kind) or len(address) > 254 or not _ADDRESS.match(address):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["email"])
    template, subject, body = render_email(kind, values, language)
    if "\n" in subject or "\r" in subject or not subject.strip():
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subject"])
    if len(subject) > 200 or len(body) > 5000:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["body"])
    cleaned = subject.strip()
    held = decide("email", template.key, template.version) == HOLD
    from .batches import current as current_batch

    return QueuedEmail.objects.create(
        batch_ref=current_batch(), kind=kind, to_address=address, subject=cleaned, body=body,
        template_key=template.key, template_version=template.version, grant_ref=grant_ref[:22],
        state=MailState.HELD if held else MailState.QUEUED,
        content_digest=hashlib.sha256(f"{cleaned}\n{body}".encode()).hexdigest())


def queued_since(*, kind: str, to_address: str, since: dt.datetime) -> bool:
    """Was an email of this kind queued for this address since then? For a "not more than once
    an hour" rule (DEV-669)."""
    return QueuedEmail.objects.filter(kind=kind, to_address=to_address.strip().lower(),
                                      created_at__gte=since).exists()


def withdraw_for_grant(grant_ref: str) -> int:
    """Cancel every email still waiting (queued or held) that rests on this guardian access: the
    access was ended or suspended (GHE-06 AT-17, DEV-666). One already being sent cannot be taken
    back. Wiped and masked as after a send. Returns how many."""
    if not grant_ref:
        return 0
    withdrawn = 0
    for row in QueuedEmail.objects.filter(
            grant_ref=grant_ref, state__in=(MailState.QUEUED, MailState.HELD)):
        withdrawn += QueuedEmail.objects.filter(pk=row.pk, state=row.state).update(
            state=MailState.CANCELLED, body="", to_address=mask_address(row.to_address))
    return withdrawn


def cancel_queued(*, kind: str, to_address: str) -> int:
    """Cancel emails of this kind still waiting for this address (TC37, DEV-182): the person turned
    them off after they were queued. Only QUEUED rows: one already being sent cannot be taken
    back. The text is wiped and the address masked, as after a send. Returns how many."""
    address = to_address.strip().lower()
    rows = QueuedEmail.objects.filter(kind=kind, to_address=address, state=MailState.QUEUED)
    return rows.update(state=MailState.CANCELLED, body="", to_address=mask_address(address))


def cancel_all_to(to_address: str) -> int:
    """Cancel every email still waiting for this address, of any kind (GHE-16 TC15/TC46): the
    address reaches the wrong person, so nothing queued for it may go, and nothing is resent
    automatically. One already being sent cannot be taken back, but it is never tried again
    (DEV-587). Wiped and masked as after a send; the content fingerprint stays as evidence.
    Returns how many were stopped before sending."""
    address = to_address.strip().lower()
    gone = {"state": MailState.CANCELLED, "body": "", "to_address": mask_address(address)}
    rows = QueuedEmail.objects.filter(to_address=address)
    stopped = rows.filter(state__in=[MailState.QUEUED, MailState.HELD]).update(**gone)
    rows.filter(state=MailState.SENDING).update(locked_until=None, **gone)
    return stopped


@dataclass(frozen=True)
class SendResult:
    sent: int
    retrying: int
    failed: int


def _backoff(attempts: int) -> dt.timedelta:
    return dt.timedelta(seconds=min(3600, 30 * 2 ** max(attempts - 1, 0)))


def _breaker_open(now: dt.datetime) -> bool:
    row = ProviderCircuit.objects.filter(name=CIRCUIT).first()
    return bool(row and row.open_until and row.open_until > now)


def _note(ok: bool, now: dt.datetime) -> None:
    """Record one outcome of reaching the mail server. A server refusing one email's content or
    address is an answer, so it counts as reached."""
    with transaction.atomic():
        row, _ = ProviderCircuit.objects.select_for_update().get_or_create(name=CIRCUIT)
        if ok:
            if row.failures or row.open_until:
                row.failures, row.open_until, row.last_change = 0, None, now
                row.save(update_fields=["failures", "open_until", "last_change"])
            return
        row.failures += 1
        if row.failures >= BREAK_AFTER and not (row.open_until and row.open_until > now):
            row.open_until, row.last_change = now + BREAK_FOR, now
            row.opened_count += 1
            log.warning("mail breaker opened after %d failures", row.failures)
        row.save(update_fields=["failures", "open_until", "opened_count", "last_change"])


def circuit_state(clock: Clock | None = None) -> dict[str, object]:
    """For the platform screen: the breaker and what is waiting. Counts only, never an address."""
    now = utc_now(clock)
    row = ProviderCircuit.objects.filter(name=CIRCUIT).first()
    is_open = bool(row and row.open_until and row.open_until > now)
    return {
        "breaker": "open" if is_open else "closed",
        "failures_in_a_row": row.failures if row else 0,
        "open_until": row.open_until.isoformat() if is_open and row and row.open_until else None,
        "times_opened": row.opened_count if row else 0,
        "waiting": QueuedEmail.objects.filter(
            state__in=[MailState.QUEUED, MailState.SENDING]).count(),
    }


def send_due(*, limit: int = 20, clock: Clock | None = None) -> SendResult:
    """Send due emails. Claims rows in a short transaction, sends OUTSIDE it (no database
    transaction is held open during the network call), then records the result."""
    now = utc_now(clock)
    if _breaker_open(now):
        return SendResult(0, 0, 0)                 # the mail server is resting: mail waits (AT26)
    with transaction.atomic():
        due = (
            QueuedEmail.objects.select_for_update(skip_locked=True)
            .filter(next_attempt_at__lte=now)
            .filter(state=MailState.QUEUED)
            .order_by("created_at")[:limit]
        )
        stuck = (
            QueuedEmail.objects.select_for_update(skip_locked=True)
            .filter(state=MailState.SENDING, locked_until__lt=now)[:limit]
        )
        rows = list(due) + list(stuck)
        for row in rows:
            row.state, row.attempts = MailState.SENDING, row.attempts + 1
            row.locked_until = now + CLAIM_FOR
            row.save(update_fields=["state", "attempts", "locked_until", "updated_at"])
        claimed = [(row.pk, row.public_id, row.to_address, row.subject, row.body, row.attempts)
                   for row in rows]

    sent = retrying = failed = 0
    for pk, ref, address, subject, body, attempts in claimed:
        # Only while it is still ours: one cancelled meanwhile is not sent, and a failure never
        # puts a cancelled one back in the queue (DEV-587).
        mine = QueuedEmail.objects.filter(pk=pk, state=MailState.SENDING)
        if not mine.exists():
            continue
        if _breaker_open(now):
            # It opened part-way through this batch: give the rest back with their tries intact.
            mine.update(state=MailState.QUEUED, attempts=attempts - 1, locked_until=None)
            continue
        try:
            EmailMessage(subject=subject, body=body, to=[address],
                         from_email=settings.DEFAULT_FROM_EMAIL,
                         headers={"X-Zoiko-Ref": ref}).send(fail_silently=False)
        except Exception as exc:  # noqa: BLE001 - any failure means "try again later"
            error = type(exc).__name__[:64]
            _note(_refused(exc), now)
            if _refused(exc):
                # TC23: failed now, no retry, body wiped; logged with no content and no address
                # (the server's answer may quote the message, so it is never kept).
                _record_attempt(ref, attempts, "failed", REJECTED)
                log.warning("email %s refused by the mail server, not retried", ref)
                mine.update(state=MailState.FAILED, last_error=REJECTED, locked_until=None,
                            body="", to_address=mask_address(address))
                failed += 1
                continue
            _record_attempt(ref, attempts, "failed", error)
            if attempts >= MAX_ATTEMPTS:
                mine.update(state=MailState.FAILED, last_error=error, locked_until=None)
                failed += 1
            else:
                mine.update(state=MailState.QUEUED, last_error=error, locked_until=None,
                            next_attempt_at=now + _backoff(attempts))
                retrying += 1
        else:
            _note(True, now)
            _record_attempt(ref, attempts, "accepted")
            # Wipe the body (it may hold a one-time link) and keep only a masked address.
            QueuedEmail.objects.filter(pk=pk).update(
                state=MailState.SENT, sent_at=now, body="", to_address=mask_address(address),
                last_error="", locked_until=None)
            sent += 1
    return SendResult(sent, retrying, failed)


def _record_attempt(email_ref: str, attempt_no: int, outcome: str, error: str = "") -> None:
    """Add this try to the email's permanent history. A repeat of the same number is ignored
    (a crashed worker may report the same attempt again)."""
    try:
        with transaction.atomic():
            EmailAttempt.objects.create(
                email_ref=email_ref, attempt_no=attempt_no, outcome=outcome, error=error)
    except IntegrityError:
        pass


def mail_stats(clock: Clock | None = None) -> dict[str, int]:
    """Cell-wide numbers only, for the platform console."""
    rows = QueuedEmail.objects
    since = utc_now(clock) - dt.timedelta(hours=24)
    tries = EmailAttempt.objects.filter(created_at__gte=since)
    return {
        "queued": rows.filter(state__in=[MailState.QUEUED, MailState.SENDING]).count(),
        "failed": rows.filter(state=MailState.FAILED).count(),
        "held": rows.filter(state=MailState.HELD).count(),        # template not approved yet
        "rejected": rows.filter(state=MailState.FAILED, last_error=REJECTED).count(),   # TC23
        "failed_attempts_24h": tries.filter(outcome="failed").count(),
        "accepted_attempts_24h": tries.filter(outcome="accepted").count(),
        **{f"receipt_{s}": rows.filter(delivery_status=s).count() for s in DELIVERY_STATES},
    }


DELIVERY_STATES = ("delivered", "bounced", "dropped", "deferred")
# A later word never undoes a final one: delivered, bounced and dropped are final.
_FINAL = ("delivered", "bounced", "dropped")


def record_delivery(ref: str, status: str, at: dt.datetime) -> bool:
    """The provider's receipt for one email (DEV-354). Unknown ids and statuses are ignored; a
    final outcome is never replaced by a later "deferred". Returns True if something changed."""
    if status not in DELIVERY_STATES or not isinstance(ref, str) or not 1 <= len(ref) <= 32:
        return False
    with transaction.atomic():
        row = QueuedEmail.objects.select_for_update().filter(public_id=ref).first()
        if row is None or row.delivery_status in _FINAL:
            return False
        row.delivery_status, row.delivery_at = status, at
        row.save(update_fields=["delivery_status", "delivery_at", "updated_at"])
        return True
