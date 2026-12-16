"""A country pack's review date is warned about before it arrives (GHE-04 AT-28, DEV-604).

A signed pack stops counting after its review date, which switches its features off. This job tells
support ahead of time: one platform incident 30 days before, one 7 days before, and one once the
date has passed. Each is raised once for a pack revision, so closing it does not bring it back; a
new revision starts again. Nothing is renewed or re-signed here.
"""
from __future__ import annotations

import datetime as dt

from foundation.cell_context import tenant_transaction
from foundation.timeutil import Clock, utc_now

from .models import CountryPack, PackStatus
from .services import _scope, days_left

CHECK_EVERY_SECONDS = 15 * 60
WARN_DAYS = (7, 30)          # the nearest first


def _title(pack: CountryPack, left: int) -> str | None:
    name = f"{pack.pack_ref} revision {pack.revision}"
    if left < 0:
        return f"Country pack review date passed: {name}"
    for days in WARN_DAYS:
        if left <= days:
            return f"Country pack review due within {days} days: {name}"
    return None


def check(clock: Clock | None = None) -> int:
    """The worker job. Returns how many incidents it opened."""
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return 0
    today: dt.date = utc_now(clock).date()
    due = []
    with tenant_transaction(trust.context_for(platform["public_id"])):
        for pack in CountryPack.objects.filter(status=PackStatus.SIGNED, **_scope()):
            left = days_left(pack, today)
            title = None if left is None else _title(pack, left)
            if title and not trust.incident_ever_opened(title):
                expires = pack.manifest["validity"]["expires_on"]
                due.append((title, pack.country, expires))
    for title, country, expires in due:
        trust.open_platform_incident(
            title=title,
            details=(f"The {country} pack has the review date {expires}. After that day it stops "
                     "counting and the features it switches on are off. Have a new revision "
                     "reviewed and signed."),
            safety_impact=False, clock=clock)
    return len(due)
