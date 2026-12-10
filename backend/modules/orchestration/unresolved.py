"""Escalations nobody has taken (GHE-08 AT21, DEV-486).

AT21: "Unavailable primary provider route raises unresolved escalation incident." When a step of a
clinic's journey runs out of time, a timer opens an escalation for a named person, and only a
person recording that a human was reached closes it (GHE-12 WF-08). If the named person, and any
fallback, cannot be reached, the escalation simply waits: that is the unavailable route.

The worker job counts, in every customer, escalations still waiting for a person after
UNRESOLVED_AFTER and opens one platform incident marked as touching patient safety while any exist,
so Zoiko's safety officers see it as well as the clinic. Counts only: no patient, no subject, no
clinic name. The incident closes the normal way, after a safety officer's hand-off; nothing here
closes an escalation or reaches anyone by itself.
"""
from __future__ import annotations

import datetime as dt

from foundation.cell_context import require_context, tenant_transaction
from foundation.timeutil import Clock, utc_now
from modules.trust import api as trust

from .models import Escalation, EscalationStatus

CHECK_EVERY_SECONDS = 5 * 60
UNRESOLVED_AFTER = dt.timedelta(hours=1)
INCIDENT_TITLE = "Escalations waiting for a person"


def waiting_too_long(clock: Clock | None = None) -> int:
    """In the CURRENT customer: open escalations older than UNRESOLVED_AFTER."""
    bound = require_context()
    return Escalation.objects.filter(
        status=EscalationStatus.OPEN, created_at__lte=utc_now(clock) - UNRESOLVED_AFTER,
        cell_id=bound.cell_id, tenant_id=bound.tenant_id).count()


def check(clock: Clock | None = None) -> int:
    """The worker job: one platform incident while any escalation waits too long. Returns how
    many escalations wait."""
    total, customers = 0, 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active" or tenant["type"] == "platform":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            found = waiting_too_long(clock)
        if found:
            total, customers = total + found, customers + 1
    if total:
        minutes = int(UNRESOLVED_AFTER.total_seconds() // 60)
        trust.open_platform_incident(
            title=INCIDENT_TITLE,
            details=(f"{total} escalation(s) in {customers} customer(s) have waited more than "
                     f"{minutes} minutes for a person to take ownership: the named person and any "
                     "fallback could not be reached. Each clinic's exception workbench lists them; "
                     "the clinic records who was reached."),
            safety_impact=True, clock=clock)
    return total
