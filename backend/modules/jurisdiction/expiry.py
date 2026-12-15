"""A signed country pack whose review date is close (GHE-04 Packs AT-28, DEV-616).

AT-28: "Expired evidence triggers alert ahead of deadline and suspension at required point." The
suspension half was already there: a pack past its `validity.expires_on` gives nothing (its
features switch off that day, `services._in_force`). What was missing is the warning before it.

`expiring()` names every signed, still-valid pack whose date falls within WARN_DAYS, with the date
and the days left. The worker job opens one platform incident while any exists, so support and the
safety officers have time to review the evidence and sign a new revision before the features stop.
Nothing here extends, re-signs or suspends a pack.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from foundation.cell_context import tenant_transaction
from foundation.timeutil import Clock, utc_now

from . import signing
from .models import CountryPack, PackStatus
from .services import EXPIRY_WARN_DAYS, _scope

WARN_DAYS = EXPIRY_WARN_DAYS         # the developer's choice: a month to review and re-sign
CHECK_EVERY_SECONDS = 6 * 60 * 60
INCIDENT_TITLE = "Country pack review date is close"


def _expires_on(pack: CountryPack) -> dt.date | None:
    raw = (pack.manifest.get("validity") or {}).get("expires_on")
    try:
        return dt.date.fromisoformat(str(raw)) if raw else None
    except ValueError:
        return None


def days_left(pack: CountryPack, clock: Clock | None = None) -> int | None:
    """Days until this pack stops counting (0 = its last day), or None without a date."""
    expires = _expires_on(pack)
    return None if expires is None else (expires - utc_now(clock).date()).days


def expiring(clock: Clock | None = None) -> list[dict[str, Any]]:
    """Signed packs that still count today but stop within WARN_DAYS, soonest first. Call with
    the platform tenant bound."""
    found = []
    for pack in CountryPack.objects.filter(status=PackStatus.SIGNED, **_scope()):
        left = days_left(pack, clock)
        if left is None or not 0 <= left <= WARN_DAYS or not signing.is_valid(pack):
            continue
        found.append({"pack": f"{pack.pack_ref}@{pack.revision}", "country": pack.country,
                      "expires_on": str(_expires_on(pack)), "days_left": left})
    return sorted(found, key=lambda d: (d["days_left"], d["pack"]))


def check(clock: Clock | None = None) -> int:
    """The worker job: one platform incident while any signed pack expires soon. Returns how
    many."""
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return 0
    with tenant_transaction(trust.context_for(platform["public_id"])):
        found = expiring(clock)
    if found:
        listed = "; ".join(f"{d['pack']} ({d['country']}): {d['expires_on']}, "
                           f"{d['days_left']} day(s) left" for d in found[:10])
        trust.open_platform_incident(
            title=INCIDENT_TITLE,
            details=(f"{len(found)} signed country pack(s) reach their review date within "
                     f"{WARN_DAYS} days. On that date every feature they switch on stops: "
                     f"{listed}. Review the evidence and have a new revision signed by two "
                     "people before then."),
            safety_impact=False, clock=clock)
    return len(found)
