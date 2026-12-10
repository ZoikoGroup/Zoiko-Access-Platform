"""Which batch a queued email, text or push belongs to, so a batch sent by mistake can be recalled
(GHE-16 TC24, DEV-434).

While a batch is being sent, `tagged(batch_ref)` marks it as the current one; `queue_email`,
`queue_text` and `queue_push` stamp every row they make with it. `recall` then stops whatever of
that batch is still waiting, and counts, without hiding them, the messages that already left: an
email, text or push that has gone out cannot be taken back, so the caller is told how many."""
from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager

from .models import MailState, QueuedEmail, QueuedPush, QueuedText

_current: contextvars.ContextVar[str] = contextvars.ContextVar("batch_ref", default="")

WAITING = (MailState.QUEUED, MailState.HELD)
# Gone, or being handed to the provider right now: either way out of our hands.
OUT = (MailState.SENT, MailState.SENDING)


def current() -> str:
    """The batch being sent right now, or ""."""
    return _current.get()


@contextmanager
def tagged(batch_ref: str) -> Iterator[None]:
    token = _current.set(batch_ref)
    try:
        yield
    finally:
        _current.reset(token)


def recall(batch_ref: str) -> dict[str, int]:
    """Cancel every email, text and push of this batch that has not left yet (wiped and masked as
    after a send), and count those that have. Returns {"stopped", "already_out"}. Repeating it
    stops nothing more."""
    from .mail import mask_address  # here: mail and texts import this module
    from .texts import mask_number

    if not batch_ref:
        return {"stopped": 0, "already_out": 0}
    stopped = out = 0
    for row in QueuedEmail.objects.filter(batch_ref=batch_ref, state__in=WAITING):
        row.state, row.body, row.to_address = (
            MailState.CANCELLED, "", mask_address(row.to_address))
        row.save(update_fields=["state", "body", "to_address", "updated_at"])
        stopped += 1
    for text in QueuedText.objects.filter(batch_ref=batch_ref, state__in=WAITING):
        text.state, text.body, text.to_number = (
            MailState.CANCELLED, "", mask_number(text.to_number))
        text.save(update_fields=["state", "body", "to_number", "updated_at"])
        stopped += 1
    stopped += QueuedPush.objects.filter(batch_ref=batch_ref, state__in=WAITING).update(
        state=MailState.CANCELLED, body="", target_enc="")
    for model in (QueuedEmail, QueuedText, QueuedPush):
        out += model.objects.filter(batch_ref=batch_ref, state__in=OUT).count()
    return {"stopped": stopped, "already_out": out}


def recall_to(
    batch_refs: list[str], *, address: str = "", number: str = "",
    subscriptions: list[str] | None = None,
) -> int:
    """Cancel what of these batches is still waiting for ONE person: to this email address, this
    phone number, or these push devices (GHE-16 TC51: they withdrew consent). What already left is
    not touched. Returns how many were stopped."""
    from .mail import mask_address
    from .texts import mask_number

    if not batch_refs:
        return 0
    stopped = 0
    if address:
        for row in QueuedEmail.objects.filter(batch_ref__in=batch_refs, state__in=WAITING,
                                              to_address=address.strip().lower()):
            row.state, row.body, row.to_address = (
                MailState.CANCELLED, "", mask_address(row.to_address))
            row.save(update_fields=["state", "body", "to_address", "updated_at"])
            stopped += 1
    if number:
        for text in QueuedText.objects.filter(batch_ref__in=batch_refs, state__in=WAITING,
                                              to_number=number):
            text.state, text.body, text.to_number = (
                MailState.CANCELLED, "", mask_number(text.to_number))
            text.save(update_fields=["state", "body", "to_number", "updated_at"])
            stopped += 1
    if subscriptions:
        stopped += QueuedPush.objects.filter(
            batch_ref__in=batch_refs, state__in=WAITING, subscription_ref__in=subscriptions,
        ).update(state=MailState.CANCELLED, body="", target_enc="")
    return stopped
