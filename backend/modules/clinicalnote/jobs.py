"""The worker's daily job that erases note text whose NHS retention period has run out (DEV-324).

It runs whether or not the notes switch is on: text already stored must still go on time.
"""

from __future__ import annotations

from foundation.cell_context import tenant_transaction
from modules.trust import api as trust

from .services import erase_expired, people_with_notes

RETENTION_EVERY_SECONDS = 86_400.0


def erase_expired_all_tenants() -> int:
    total = 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            people = people_with_notes()
            if not people:
                continue
            births = {
                ref: p.get("birth_date", "")
                for ref, p in trust.get_person_profiles(people).items()
            }
            total += erase_expired(births, death_dates=trust.death_dates(people))
    return total


FOLLOW_UP_EVERY_SECONDS = 3600.0


def follow_up_reminders_all_tenants() -> int:
    """DEV-810: remind patients of a follow-up their doctor asked for and they have not booked."""
    import datetime as dt

    from foundation.timeutil import utc_now
    from modules.scheduling import api as scheduling

    from .services import follow_up_reminders_due, remind_follow_up

    total = 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            # UTC days: a day either way does not matter for a reminder 3 days ahead
            due = follow_up_reminders_due(today=utc_now().date())
            for row in due:
                after = dt.date.fromisoformat(row["note_date"]) + dt.timedelta(days=1)
                visits = scheduling.visits_since(row["organization"], [row["person"]], after)
                if any(not v["missed"] and (not row["service"] or v["service"] == row["service"])
                       for v in visits):                # a missed visit is not booked (DEV-817)
                    continue                     # booked already: nothing to remind
                total += remind_follow_up(row["note"])
    return total


def scan_attachments_all_tenants() -> int:
    """Scan note attachments still waiting for the virus check (DEV-376)."""
    from .services import scan_pending_attachments

    total = 0
    for tenant in trust.list_tenants():
        if tenant["status"] != "active":
            continue
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            total += scan_pending_attachments()
    return total
