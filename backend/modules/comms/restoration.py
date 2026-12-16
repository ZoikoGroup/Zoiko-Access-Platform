"""Telling customers and partners that service is restored (GHE-18 G-10, DEV-628).

When a SEV-0 or SEV-1 incident is closed, every active customer's administrators, and each
partner's own people, get an email to a confirmed address. It says only that service is restored:
what happened is read after signing in, from the restoration notice.
"""
from __future__ import annotations

from django.conf import settings

from foundation.cell_context import tenant_transaction
from foundation.mail import queue_email
from foundation.timeutil import Clock
from modules.trust import api as trust

CUSTOMER_ROLES = ("R13",)
PARTNER_ROLES = ("R05", "R06", "R09")


def tell_service_restored(day: str, clock: Clock | None = None) -> int:
    """Queue the emails, inside the transaction that closes the incident. Returns how many."""
    queued = 0
    for tenant in trust.list_tenants():
        if tenant["type"] == "platform" or tenant["status"] != "active":
            continue
        partner = tenant["type"] == "partner"
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            addresses: set[str] = set()
            for org in trust.organization_names():
                for role in PARTNER_ROLES if partner else CUSTOMER_ROLES:
                    addresses.update(trust.verified_emails_for_role(org, role, clock))
            url = settings.PARTNER_APP_URL if partner else settings.STAFF_APP_URL
            for address in sorted(addresses):
                queue_email(kind="service_restored", to_address=address,
                            values={"day": day, "app_url": str(url)})
                queued += 1
    return queued
