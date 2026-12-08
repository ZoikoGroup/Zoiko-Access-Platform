"""GHE-18 E-06 (DEV-460): is the record of privileged disclosures complete?

A privileged disclosure (a patient's data exported, emergency access, a closure record handed
out, a line of the disclosure log) must say WHO did it and, for something a person did, WHICH
request it was (the request id that ties it to the logs). An entry missing either is a gap, and
a release cannot be signed off while any gap stands in the window looked at. Counts and
references only: never the entry's details.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.db.models import Q

from foundation.cell_context import require_context
from foundation.timeutil import Clock, utc_now

from .models import AuditEvent, Disclosure

PRIVILEGED_ACTIONS = ("data.export", "trust.emergency_access", "workflow.closure_export")
WINDOW_DAYS = 30
_NO_ACTOR = ("", "-")
_NO_REQUEST = ("", "-")


def privileged_gaps(days: int = WINDOW_DAYS, clock: Clock | None = None) -> dict[str, Any]:
    """For the bound tenant: privileged entries in the last `days` days that lack an actor or a
    request id, and disclosure-log lines with no actor."""
    ctx = require_context()
    since = utc_now(clock) - dt.timedelta(days=days)
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    events = AuditEvent.objects.filter(
        action__in=PRIVILEGED_ACTIONS, occurred_at__gte=since, **scope).filter(
        Q(actor_ref__in=_NO_ACTOR) | Q(actor_ref="system") | Q(request_id__in=_NO_REQUEST))
    lines = Disclosure.objects.filter(created_at__gte=since, actor_ref__in=_NO_ACTOR, **scope)
    return {"events": events.count(), "disclosures": lines.count(),
            "examples": [e.public_id for e in events.order_by("-occurred_at")[:5]]}


__all__ = ["PRIVILEGED_ACTIONS", "WINDOW_DAYS", "privileged_gaps"]
