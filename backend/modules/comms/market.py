"""Patient messages go only to a market that is switched on (GHE-16 TC01, TC07; DEV-228, DEV-601).

A text, email or push through a real provider reaches somebody in some country. A patient's may only
be sent while a signed, current country pack for the customer's country switches on messaging; when
the pack is suspended, expires or was never signed, nothing is sent. The development stand-ins
(`console`, the SMTP mailbox) and "no provider" send nothing real, so they are not checked. Account
and security emails and messages to staff are not patient content and are not held back.
"""
from __future__ import annotations

from django.conf import settings

from foundation.cell_context import require_context
from foundation.models import MailState, QueuedText
from foundation.texts import withdraw_waiting_for
from foundation.timeutil import Clock
from modules.jurisdiction import api as jurisdiction

CAPABILITY = "messaging"


def _allowed(setting: str, real: tuple[str, ...]) -> bool:
    if getattr(settings, setting, "") not in real:
        return True
    return CAPABILITY in jurisdiction.customer_capabilities(require_context().tenant_id)


def texts_allowed() -> bool:
    return _allowed("TEXT_PROVIDER", ("twilio", "sns"))


def withdraw_unlicensed_texts(clock: Clock | None = None) -> int:
    """GHE-16 TC07 (DEV-639): a real text already queued is not sent once its customer's market is
    off. Every customer with a text waiting is checked, so a pack that expires, is suspended or
    loses its signature stops what was queued before it did, not only what is queued after."""
    if getattr(settings, "TEXT_PROVIDER", "") not in ("twilio", "sns"):
        return 0                                    # the stand-ins send nothing real
    waiting = QueuedText.objects.filter(state__in=[MailState.QUEUED, MailState.HELD])
    off = {tenant for tenant in set(waiting.values_list("tenant_id", flat=True))
           if CAPABILITY not in jurisdiction.customer_capabilities(tenant, clock)}
    return withdraw_waiting_for(off) if off else 0


def emails_allowed() -> bool:
    return _allowed("MAIL_PROVIDER", ("sendgrid", "ses"))


def pushes_allowed() -> bool:
    return _allowed("PUSH_PROVIDER", ("webpush",))
