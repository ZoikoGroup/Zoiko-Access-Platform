"""Patient messages go only to a market that is switched on (GHE-16 TC01, TC07; DEV-228, DEV-601).

A text, email or push through a real provider reaches somebody in some country. A patient's may only
be sent while a signed, current country pack for the customer's country switches on messaging; when
the pack is suspended, expires or was never signed, nothing is sent. The development stand-ins
(`console`, the SMTP mailbox) and "no provider" send nothing real, so they are not checked. Account
and security emails and messages to staff are not patient content and are not held back.
"""
from __future__ import annotations

from typing import Any

from django.conf import settings

from foundation.cell_context import require_context
from modules.jurisdiction import api as jurisdiction

CAPABILITY = "messaging"


def _allowed(setting: str, real: tuple[str, ...], tenant_id: Any = None) -> bool:
    if getattr(settings, setting, "") not in real:      # only real providers are held back
        return True
    tenant = tenant_id if tenant_id is not None else require_context().tenant_id
    return CAPABILITY in jurisdiction.customer_capabilities(tenant)


def texts_allowed() -> bool:
    return _allowed("TEXT_PROVIDER", ("twilio", "sns"))


def market_open(tenant_id: Any) -> bool:
    """For one customer by id, also outside its space: the text worker asks it again for every
    text it picks up, so a text queued before the pack changed is withdrawn (TC07, DEV-650)."""
    return _allowed("TEXT_PROVIDER", ("twilio", "sns"), tenant_id)


def emails_allowed() -> bool:
    return _allowed("MAIL_PROVIDER", ("sendgrid", "ses"))


def pushes_allowed() -> bool:
    return _allowed("PUSH_PROVIDER", ("webpush",))
