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
from .services import _scope

CHECK_EVERY_SECONDS = 15 * 60
WARN_DAYS = (7, 30)          # the nearest first


def _title(pack: CountryPack, left: int, what: str = "review") -> str | None:
    name = f"{pack.pack_ref} revision {pack.revision}"
    if what != "review":                                  # AT-28: a piece of evidence ran out
        kind = what.split(".", 1)[1]
        if left < 0:
            return f"Country pack evidence out of date ({kind}): {name}"
        for days in WARN_DAYS:
            if left <= days:
                return f"Country pack evidence ({kind}) runs out within {days} days: {name}"
        return None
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
            # Each date is watched on its own: the review date and every dated piece of evidence.
            validity = pack.manifest["validity"]
            dates = [("review", validity["expires_on"])] if validity.get("expires_on") else []
            dated = (validity.get("evidence_until") or {}).items()
            dates += [(f"evidence.{k}", d) for k, d in dated]
            for what, day in dates:
                left = (dt.date.fromisoformat(day) - today).days
                title = _title(pack, left, what)
                if title and not trust.incident_ever_opened(title):
                    due.append((title, pack.country, day, what))
    for title, country, expires, what in due:
        subject = ("the review date" if what == "review"
                   else f"the {what.split('.', 1)[1]} evidence, good until")
        trust.open_platform_incident(
            title=title,
            details=(f"The {country} pack has {subject} {expires}. After that day it stops "
                     "counting and the features it switches on are off. Have a new revision "
                     "reviewed and signed."),
            safety_impact=False, clock=clock)
    return len(due)
