"""Text messages (SMS): queued in the change's own transaction, sent later by the worker (DEV-194).

A text can be read over a shoulder, on a lock screen, or by whoever holds the phone, so a text NEVER
carries care details. That rule is enforced by construction: a text is built only from one of the
approved templates below, with only that template's named values, each checked against a strict
pattern (GHE-16 TC05 and TC49). There is no way to put free text into a text message.

Providers: "twilio" sends through Twilio's REST API (account values come from the environment and
are never logged); "console" is the development stand-in, which sends nothing and logs a masked
number and the template name; "" (the default) sends nothing at all and leaves texts waiting.
"""
from __future__ import annotations

import base64
import contextvars
import datetime as dt
import hashlib
import hmac
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Count, Q

from foundation.errors import ErrorCode, ZoikoError
from foundation.models import MailState, ProviderCircuit, QueuedText
from foundation.timeutil import Clock, utc_now

log = logging.getLogger("zoiko.texts")
REJECTED = "rejected"          # last_error of a message the provider refused (GHE-16 TC23)
UNCONFIRMED = "unconfirmed"    # last_error of a send whose answer never came (GHE-16 TC22)
MARKET_OFF = "market_off"      # last_error of a text withdrawn: its market closed (TC07, DEV-650)
# last_error while a text is with the provider: if the worker stops here, it may have gone.
HANDED_OVER = "handed_over"
# The queued text being handed to the provider right now, so Twilio's delivery receipt can name it
# even when Twilio's own answer (with its id) is lost to a timeout.
_sending_ref: contextvars.ContextVar[str] = contextvars.ContextVar("sending_ref", default="")

# The ONLY texts that can be sent. Changing this list is a reviewed code change, not data.
TEMPLATES: dict[str, tuple[str, dict[str, re.Pattern[str]]]] = {
    "update": ("There is an update for you on Zoiko Access. Sign in to see it.", {}),
    # DEV-898: the "update" text with a link that opens the appointment after sign-in. Like
    # "update" it says nothing about the care (a text can show on a locked or shared phone).
    "appointment": ("There is an update for you on Zoiko Access. Sign in to see it: {link}",
                    {"link": re.compile(r"^https?://[A-Za-z0-9.:/_-]{1,110}$")}),
    "code": ("Your Zoiko Access code is {code}. It expires in 10 minutes. Never share it.",
             {"code": re.compile(r"^[0-9]{4,8}$")}),
    # For a clinician, about a critical result they ordered (DEV-334): never what, never whom.
    "urgent": ("A result needs your attention on Zoiko Access. Please sign in now.", {}),
    # For a clinic administrator: held partner requests need a decision (DEV-336).
    "urgent_staff": ("Something at your clinic needs a decision on Zoiko Access. Please sign in.",
                     {}),
}
# What kind of message each text is (DEV-386, the approval screen): see message_templates.py.
TEXT_CLASSES = {"update": "service", "appointment": "service", "code": "security",
                "urgent": "clinical_alert", "urgent_staff": "admin"}
_NUMBER = re.compile(r"^\+[1-9][0-9]{7,14}$")          # international (E.164) only
MAX_ATTEMPTS = 5
BREAK_AFTER = 5                                        # failures in a row (DEV-200)
BREAK_FOR = dt.timedelta(minutes=5)
CIRCUIT = "texts"
CLAIM_FOR = dt.timedelta(minutes=5)

# H-02 (DEV-480): a monthly budget of texts for each customer (ZOIKO_TEXT_MONTHLY_CAP; 0 = none).
# Cost automation may hold back ROUTINE texts only: over the budget a reminder or clinic news is
# not sent (cancelled, marked over_budget), while every other text, urgent results and sign-in
# codes included, is still sent. Routine ones are taken out of the queue rather than left waiting
# at its front, where they would stand in the way of the texts behind them.
BUDGET_KINDS = frozenset({"booking_reminder", "clinic_notice"})
OVER_BUDGET = "over_budget"


def monthly_cap() -> int:
    try:
        return max(0, int(getattr(settings, "TEXT_MONTHLY_CAP", 0) or 0))
    except (TypeError, ValueError):
        return 0


def _month_start(now: dt.datetime) -> dt.datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _sent_this_month(tenant_ids: set[Any], now: dt.datetime) -> dict[Any, int]:
    sent = (QueuedText.objects.filter(tenant_id__in=tenant_ids, state=MailState.SENT,
                                      sent_at__gte=_month_start(now))
            .values("tenant_id").annotate(n=Count("pk")).order_by())
    return {row["tenant_id"]: int(row["n"]) for row in sent}


def _drop_routine_over_budget(rows: list[QueuedText], now: dt.datetime) -> list[QueuedText]:
    """The rows to send. The budget is counted down text by text, oldest first: every text uses
    it up, but only a routine one is ever held back (cancelled) once it is gone."""
    cap = monthly_cap()
    if not cap or not any(r.kind in BUDGET_KINDS for r in rows):
        return rows
    left = {t: cap - n for t, n in _sent_this_month({r.tenant_id for r in rows}, now).items()}
    keep = []
    for row in rows:
        remaining = left.get(row.tenant_id, cap)
        if row.kind in BUDGET_KINDS and remaining <= 0:
            row.state, row.last_error, row.locked_until = MailState.CANCELLED, OVER_BUDGET, None
            row.body, row.to_number = "", mask_number(row.to_number)
            row.save(update_fields=["state", "last_error", "locked_until", "body", "to_number",
                                    "updated_at"])
            continue
        left[row.tenant_id] = remaining - 1
        keep.append(row)
    return keep


def _drop_closed_markets(rows: list[QueuedText], market_open: Callable[[Any], bool],
                         now: dt.datetime) -> list[QueuedText]:
    """TC07 (DEV-650): withdraw the texts whose customer's market is no longer open; the rest go
    on. Each customer is asked once per batch."""
    asked: dict[Any, bool] = {}
    keep = []
    for row in rows:
        if row.tenant_id not in asked:
            asked[row.tenant_id] = market_open(row.tenant_id)
        if asked[row.tenant_id]:
            keep.append(row)
            continue
        row.state, row.last_error, row.locked_until = MailState.FAILED, MARKET_OFF, None
        row.body, row.to_number = "", mask_number(row.to_number)
        row.save(update_fields=["state", "last_error", "locked_until", "body", "to_number",
                                "updated_at"])
    if len(keep) < len(rows):
        log.warning("texts withdrawn, their market is closed: %d", len(rows) - len(keep))
    return keep


def budget_state(clock: Clock | None = None) -> dict[str, int]:
    """This month: the budget, and the routine texts it held back and for how many customers."""
    start = _month_start(utc_now(clock))
    held = QueuedText.objects.filter(state=MailState.CANCELLED, last_error=OVER_BUDGET,
                                     updated_at__gte=start)
    return {"cap": monthly_cap(), "routine_not_sent": held.count(),
            "customers": held.values("tenant_id").distinct().count()}

# (to number, body) -> the provider's own id for the message, if it gives one; raises on failure
Provider = Callable[[str, str], str | None]


class TextError(RuntimeError):
    pass


class TextRejected(TextError):
    """The provider refused THIS message (GHE-16 TC23): its text or number, not the provider being
    down. Sending the same thing again would be refused again, so it is never retried."""


class TextOutcomeUnknown(TextError):
    """The request went to the provider but no answer came back in time (GHE-16 TC22): it may have
    taken the message and be delivering it. Sending again could reach the person twice, so it is
    never resent automatically; a late delivery receipt says what happened."""


# The answers that mean "this message", not "try later": 400 and 422 (a bad body or number).
REJECTED_STATUSES = (400, 422)


def mask_number(number: str) -> str:
    return number[:3] + "*" * max(len(number) - 5, 0) + number[-2:] if len(number) > 5 else "***"


def localized_text(template: str, language: str = "") -> tuple[str, str, dict[str, Any]]:
    """(template key, wording, gaps) in the recipient's language (DEV-408): a translation is its
    own template "<key>:<language>", approved on its own wording; else the English one."""
    from .message_locales import gaps, language_of, text_translation

    wording, allowed = TEMPLATES[template]
    lang = language_of(language)
    found = text_translation(template, lang, gaps(wording))
    return (f"{template}:{lang}", found, allowed) if found is not None else (
        template, wording, allowed)


MAX_BODY = 320          # QueuedText.body


def _body(template: str, wording: str, given: dict[str, Any]) -> str:
    from .message_locales import is_rtl, isolate, mark_rtl

    rtl = ":" in template and is_rtl(template.rsplit(":", 1)[-1])    # a right-to-left translation
    body = wording.format(**({k: isolate(v) for k, v in given.items()} if rtl else given))
    return mark_rtl(body) if rtl else body                          # GHE-16 TC35 (DEV-448)


def _fits(body: str) -> bool:
    from .sms_length import fits

    return len(body) <= MAX_BODY and fits(body)


def queue_text(*, kind: str, to_number: str, template: str,
               values: dict[str, Any] | None = None, language: str = "") -> QueuedText:
    """Queue one text built from an approved template, in the recipient's `language` when it has
    a translation. Call inside the change's transaction. Refuses an unknown template, a missing or
    extra value, or a value of the wrong shape."""
    if not connection.in_atomic_block:
        raise TextError("queue_text() must run inside the same transaction as the change")
    if template not in TEMPLATES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["template"])
    template, wording, allowed = localized_text(template, language)
    given = values or {}
    if set(given) != set(allowed):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["values"])
    for name, pattern in allowed.items():
        if not isinstance(given[name], str) or not pattern.match(given[name]):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[f"values.{name}"])
    number = (to_number or "").replace(" ", "")
    if not _NUMBER.match(number):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["to_number"])
    body = _body(template, wording, given)
    if ":" in template and not _fits(body):
        # TC35 (DEV-873): a translation too long for MAX_PARTS parts goes in approved English.
        log.warning("text translation %s is too long; English sent instead", template)
        template, wording = template.split(":", 1)[0], TEMPLATES[template.split(":", 1)[0]][0]
        body = _body(template, wording, given)
    if not _fits(body):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["template"])
    from .message_templates import version_of
    from .template_policy import HOLD, decide

    version = version_of("text", wording, allowed)
    held = decide("text", template, version) == HOLD     # DEV-386: approved wording only
    from .batches import current as current_batch

    return QueuedText.objects.create(
        batch_ref=current_batch(), kind=kind[:32], to_number=number, template=template, body=body,
        template_version=version, state=MailState.HELD if held else MailState.QUEUED,
        content_digest=hashlib.sha256(f"{template}\n{body}".encode()).hexdigest())


MARKET_OFF = "market_off"       # last_error of a text withdrawn because its market was switched off


def withdraw_waiting_for(tenant_ids: set[Any]) -> int:
    """Cancel every text still waiting for these customers (GHE-16 TC07, DEV-639): the country pack
    that let them go has been suspended, has expired or is gone, so nothing queued before may be
    sent now. The body is wiped and the number masked, as after a send; one already handed to the
    provider cannot be taken back. Returns how many were stopped."""
    stopped = 0
    with transaction.atomic():
        for row in QueuedText.objects.select_for_update(skip_locked=True).filter(
                tenant_id__in=tenant_ids, state__in=[MailState.QUEUED, MailState.HELD]):
            row.state, row.last_error, row.body = MailState.CANCELLED, MARKET_OFF, ""
            row.to_number, row.locked_until = mask_number(row.to_number), None
            row.save(update_fields=["state", "last_error", "body", "to_number", "locked_until",
                                    "updated_at"])
            stopped += 1
    return stopped


def cancel_texts_to(to_number: str, kind: str = "") -> int:
    """Cancel every text still waiting for this number (GHE-16 TC15/TC46): the number reaches the
    wrong person, so nothing queued for it may go, and nothing is resent automatically. One already
    being sent cannot be taken back, but it is never tried again (DEV-587). The body is wiped and
    the number masked, as after a send; the content fingerprint stays as evidence. Returns how many
    were stopped before sending. With a `kind`, only texts of that kind are stopped (a person
    turning one kind off, TC37)."""
    number = (to_number or "").replace(" ", "")
    if not number:
        return 0
    gone = {"state": MailState.CANCELLED, "body": "", "to_number": mask_number(number)}
    rows = QueuedText.objects.filter(to_number=number, **({"kind": kind} if kind else {}))
    stopped = rows.filter(state__in=[MailState.QUEUED, MailState.HELD]).update(**gone)
    rows.filter(state=MailState.SENDING).update(locked_until=None, **gone)
    return stopped


# ------------------------------------------------------------------ providers
def _console(number: str, body: str) -> str | None:
    log.info("text (not sent, development) to %s: %d characters", mask_number(number), len(body))
    return None


def _twilio(number: str, body: str) -> str | None:
    sid = getattr(settings, "TWILIO_ACCOUNT_SID", "")
    token = getattr(settings, "TWILIO_AUTH_TOKEN", "")
    sender = getattr(settings, "TWILIO_FROM", "")
    if not (sid and token and sender):
        raise TextError("twilio is not configured")
    url = f"https://api.twilio.com/2010-04-01/Accounts/{urllib.parse.quote(sid)}/Messages.json"
    field = "MessagingServiceSid" if sender.startswith("MG") else "From"
    fields = {"To": number, field: sender, "Body": body}
    callback = getattr(settings, "TWILIO_STATUS_URL", "")
    if callback:
        # Delivery receipts come back here (DEV-199), naming our own row too: if Twilio's answer is
        # lost to a timeout, its receipt can still be matched to the text (TC22).
        ref = _sending_ref.get()
        joiner = "&" if "?" in callback else "?"
        fields["StatusCallback"] = (f"{callback}{joiner}{urllib.parse.urlencode({'ref': ref})}"
                                    if ref else callback)
    data = urllib.parse.urlencode(fields).encode()
    auth = base64.b64encode(f"{sid}:{token}".encode()).decode()
    request = urllib.request.Request(  # noqa: S310 - a fixed https address
        url, data=data, method="POST", headers={"Authorization": f"Basic {auth}"})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:  # noqa: S310
            if answer.status >= 300:
                raise TextError(f"twilio answered {answer.status}")
            sid = json.load(answer).get("sid")
            return str(sid)[:64] if sid else None
    except urllib.error.HTTPError as exc:
        # Only the status: Twilio's answer may quote the message back, so it is never read.
        kind = TextRejected if exc.code in REJECTED_STATUSES else TextError
        raise kind(f"twilio answered {exc.code}") from None
    except TimeoutError:
        raise TextOutcomeUnknown("twilio did not answer in time") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise TextOutcomeUnknown("twilio did not answer in time") from None
        raise TextError("twilio could not be reached") from None


def _sns(number: str, body: str) -> str | None:
    """AWS SNS (DEV-400): one transactional SMS, signed with SigV4 (foundation/aws.py)."""
    from . import aws

    fields = {
        "Action": "Publish", "Version": "2010-03-31", "PhoneNumber": number, "Message": body,
        "MessageAttributes.entry.1.Name": "AWS.SNS.SMS.SMSType",
        "MessageAttributes.entry.1.Value.DataType": "String",
        "MessageAttributes.entry.1.Value.StringValue": "Transactional",
    }
    try:
        raw = aws.call(service="sns", url=f"https://sns.{aws.region()}.amazonaws.com/",
                       body=urllib.parse.urlencode(fields).encode(),
                       headers={"Content-Type": "application/x-www-form-urlencoded"})
    except aws.AwsError as exc:
        if "timed out" in str(exc):
            raise TextOutcomeUnknown(str(exc)) from None
        refused = any(f"answered {code}" in str(exc) for code in REJECTED_STATUSES)
        raise (TextRejected if refused else TextError)(str(exc)) from None
    found = re.search(rb"<MessageId>([A-Za-z0-9-]{1,64})</MessageId>", raw)
    return found.group(1).decode() if found else None


def provider() -> Provider | None:
    name = getattr(settings, "TEXT_PROVIDER", "")
    return {"sns": _sns, "twilio": _twilio, "console": _console}.get(name)


# ------------------------------------------------------------------ the circuit breaker (DEV-200)
def _breaker_open(now: dt.datetime) -> bool:
    row = ProviderCircuit.objects.filter(name=CIRCUIT).first()
    return bool(row and row.open_until and row.open_until > now)


def _note(ok: bool, now: dt.datetime) -> bool:
    """Record one outcome. Returns True when the breaker is (now) open."""
    with transaction.atomic():
        row, _ = ProviderCircuit.objects.select_for_update().get_or_create(name=CIRCUIT)
        if ok:
            if row.failures or row.open_until:
                row.failures, row.open_until, row.last_change = 0, None, now
                row.save(update_fields=["failures", "open_until", "last_change"])
            return False
        row.failures += 1
        if row.failures >= BREAK_AFTER and not (row.open_until and row.open_until > now):
            row.open_until, row.last_change = now + BREAK_FOR, now
            row.opened_count += 1
            log.warning("text provider breaker opened after %d failures", row.failures)
        row.save(update_fields=["failures", "open_until", "opened_count", "last_change"])
        return bool(row.open_until and row.open_until > now)


def circuit_state(clock: Clock | None = None) -> dict[str, Any]:
    """For the platform screen: the breaker, and how many texts are in each state. Counts only."""
    now = utc_now(clock)
    row = ProviderCircuit.objects.filter(name=CIRCUIT).first()
    counts = {state: QueuedText.objects.filter(state=state).count()
              for state in (MailState.QUEUED, MailState.SENT, MailState.FAILED)}
    delivery = {status: QueuedText.objects.filter(delivery_status=status).count()
                for status in ("delivered", "undelivered", "failed")}
    return {
        "provider": getattr(settings, "TEXT_PROVIDER", "") or "none",
        "breaker": "open" if row and row.open_until and row.open_until > now else "closed",
        "failures_in_a_row": row.failures if row else 0,
        "open_until": row.open_until.isoformat() if row and row.open_until and
        row.open_until > now else None,
        "times_opened": row.opened_count if row else 0,
        "queue": {str(k): v for k, v in counts.items()},
        "rejected": QueuedText.objects.filter(state=MailState.FAILED, last_error=REJECTED).count(),
        "unconfirmed": QueuedText.objects.filter(
            state=MailState.SENT, last_error=UNCONFIRMED, delivery_status="").count(),
        "receipts": delivery,
    }


# ------------------------------------------------------------------ the worker
def send_due_texts(*, limit: int = 20, clock: Clock | None = None,
                   send: Provider | None = None,
                   market_open: Callable[[Any], bool] | None = None) -> int:
    """Send due texts. With no provider configured nothing is sent and texts keep waiting. Claims
    rows briefly, sends outside the transaction, then records the result. Returns how many went.

    `market_open(tenant_id)` (GHE-16 TC07, DEV-650) is asked again for each text as it is picked
    up: a text queued while its customer's country pack allowed messaging, whose pack has since
    expired, been suspended or lost its signature, is withdrawn, never sent (body wiped, number
    masked, `market_off`). Withdrawn, not held: a pack coming back does not send stale texts."""
    deliver = send or provider()
    if deliver is None:
        return 0
    now = utc_now(clock)
    if _breaker_open(now):
        return 0                                   # the provider is resting: texts wait (DEV-200)
    with transaction.atomic():
        # A worker that stopped with a text already handed over: it may have gone, so it is never
        # sent again (TC22), and is recorded like a send that timed out.
        for row in QueuedText.objects.select_for_update(skip_locked=True).filter(
                state=MailState.SENDING, last_error=HANDED_OVER, locked_until__lt=now):
            row.state, row.sent_at, row.last_error = MailState.SENT, now, UNCONFIRMED
            row.body, row.to_number, row.locked_until = "", mask_number(row.to_number), None
            row.save(update_fields=["state", "sent_at", "last_error", "body", "to_number",
                                    "locked_until", "updated_at"])
        # due ones, and ones a worker took but never handed over (it stopped first)
        rows = list(QueuedText.objects.select_for_update(skip_locked=True).filter(
            Q(state=MailState.QUEUED, next_attempt_at__lte=now)
            | Q(state=MailState.SENDING, locked_until__lt=now)).order_by("created_at")[:limit])
        rows = _drop_routine_over_budget(rows, now)          # H-02: never an essential text
        if market_open is not None:
            rows = _drop_closed_markets(rows, market_open, now)
        for row in rows:
            row.state, row.attempts = MailState.SENDING, row.attempts + 1
            row.locked_until = now + CLAIM_FOR
            row.save(update_fields=["state", "attempts", "locked_until", "updated_at"])
        claimed = [(r.pk, r.public_id, r.to_number, r.body, r.attempts) for r in rows]
    sent = 0
    tripped = False
    for pk, public_id, number, body, attempts in claimed:
        # Only while it is still ours: one cancelled meanwhile is not sent, and a failure never
        # puts a cancelled one back in the queue.
        mine = QueuedText.objects.filter(pk=pk, state=MailState.SENDING)
        if tripped:
            # The breaker opened during this batch: put the rest back untouched, try not used up.
            mine.update(state=MailState.QUEUED, attempts=attempts - 1, locked_until=None)
            continue
        if not mine.update(last_error=HANDED_OVER):
            continue                               # cancelled since it was picked up
        token = _sending_ref.set(public_id)
        try:
            ref = deliver(number, body)
        except TextOutcomeUnknown:
            # The provider may already have it (TC22): never sent again, so the person is not
            # texted twice. Kept as sent-but-unconfirmed; a late receipt fills in the rest. Counts
            # against the provider (no answer is a provider problem).
            tripped = _note(False, now)
            log.warning("text sent but not confirmed, not resent: to %s", mask_number(number))
            QueuedText.objects.filter(pk=pk).update(
                state=MailState.SENT, sent_at=now, body="", to_number=mask_number(number),
                last_error=UNCONFIRMED, locked_until=None)
            continue
        except TextRejected:
            # The message itself was refused (TC23): failed now, no retry, and the provider is not
            # blamed (the breaker is for an unreachable provider). Logged with no text and only
            # the masked number; counted as "rejected" on the platform screen.
            log.warning("text refused by the provider, not retried: to %s", mask_number(number))
            mine.update(state=MailState.FAILED, last_error=REJECTED, locked_until=None,
                        body="", to_number=mask_number(number))
            continue
        except Exception as exc:  # noqa: BLE001 - any failure means "try again later"
            tripped = _note(False, now)
            error = type(exc).__name__[:64]
            if attempts >= MAX_ATTEMPTS:
                mine.update(state=MailState.FAILED, last_error=error, locked_until=None,
                            body="", to_number=mask_number(number))
            else:
                mine.update(
                    state=MailState.QUEUED, last_error=error, locked_until=None,
                    next_attempt_at=now + dt.timedelta(seconds=min(3600, 30 * 2 ** attempts)))
        else:
            _note(True, now)
            QueuedText.objects.filter(pk=pk).update(
                state=MailState.SENT, sent_at=now, body="", to_number=mask_number(number),
                last_error="", locked_until=None, provider_ref=ref or "")
            sent += 1
        finally:
            _sending_ref.reset(token)
    return sent


# ------------------------------------------------------------------ delivery receipts (DEV-199)
# How far a text has got. A receipt only ever moves it FORWARD: a late "sent" arriving after
# "delivered" changes nothing, and a repeat changes nothing (GHE-16 TC21).
_RANK = {"accepted": 1, "queued": 1, "scheduled": 1, "sending": 2, "sent": 3,
         "delivered": 4, "undelivered": 4, "failed": 4, "read": 5}


def twilio_signature(url: str, params: dict[str, str], token: str) -> str:
    """Twilio's request signature: HMAC-SHA1 over the URL and the sorted form fields, base64."""
    payload = url + "".join(f"{key}{params[key]}" for key in sorted(params))
    digest = hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def record_receipt(*, url: str, params: dict[str, str], signature: str,
                   clock: Clock | None = None) -> int:
    """Check a Twilio status callback and apply it. Returns the HTTP status to answer with:
    403 when the signature is wrong (nothing is read), 200 otherwise, including for a message we do
    not know (so nothing is learned by guessing ids)."""
    token = getattr(settings, "TWILIO_AUTH_TOKEN", "")
    if not token or not signature or not hmac.compare_digest(
            twilio_signature(url, params, token), signature):
        return 403
    sid = params.get("MessageSid", "")[:64]
    status = params.get("MessageStatus", "")
    if not sid or status not in _RANK:
        return 200
    with transaction.atomic():
        row = QueuedText.objects.select_for_update().filter(provider_ref=sid).first()
        if row is None:
            # A text whose send timed out (TC22) has no Twilio id yet: the signed address names
            # our own row instead. Only an unconfirmed text can be claimed this way, and only once.
            ref = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("ref", [""])[0]
            row = (
                QueuedText.objects.select_for_update()
                .filter(public_id=ref[:22], provider_ref="", last_error=UNCONFIRMED)
                .first()
                if ref
                else None
            )
            if row is None:
                return 200
            row.provider_ref = sid
            row.save(update_fields=["provider_ref", "updated_at"])
        if _RANK[status] > _RANK.get(row.delivery_status, 0):
            row.delivery_status, row.delivery_updated_at = status, utc_now(clock)
            row.save(update_fields=["delivery_status", "delivery_updated_at", "updated_at"])
    return 200
