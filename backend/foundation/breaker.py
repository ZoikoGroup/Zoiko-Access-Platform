"""One circuit breaker for outside services that are reached over a network (GHE-08 AT26).

Five failures in a row to REACH the service pause it for five minutes: the work waits in its queue
with every try intact, and one good call closes the breaker. The state is a row in
`ProviderCircuit` (one per service name), not memory, because the worker runs as fresh jobs. The
texts breaker keeps its own copy (DEV-200); email (DEV-779) and push (DEV-780) use this one."""
from __future__ import annotations

import datetime as dt
import logging

from django.db import transaction

from .models import ProviderCircuit

BREAK_AFTER = 5                                       # failures in a row
BREAK_FOR = dt.timedelta(minutes=5)
log = logging.getLogger("zoiko.breaker")


def is_open(name: str, now: dt.datetime) -> bool:
    row = ProviderCircuit.objects.filter(name=name).first()
    return bool(row and row.open_until and row.open_until > now)


def note(name: str, ok: bool, now: dt.datetime) -> None:
    """Record one outcome of reaching the service."""
    with transaction.atomic():
        row, _ = ProviderCircuit.objects.select_for_update().get_or_create(name=name)
        if ok:
            if row.failures or row.open_until:
                row.failures, row.open_until, row.last_change = 0, None, now
                row.save(update_fields=["failures", "open_until", "last_change"])
            return
        row.failures += 1
        if row.failures >= BREAK_AFTER and not (row.open_until and row.open_until > now):
            row.open_until, row.last_change = now + BREAK_FOR, now
            row.opened_count += 1
            log.warning("%s breaker opened after %d failures", name, row.failures)
        row.save(update_fields=["failures", "open_until", "opened_count", "last_change"])


def state(name: str, now: dt.datetime) -> dict[str, object]:
    """Counts and times only."""
    row = ProviderCircuit.objects.filter(name=name).first()
    opened = bool(row and row.open_until and row.open_until > now)
    return {
        "breaker": "open" if opened else "closed",
        "failures_in_a_row": row.failures if row else 0,
        "open_until": row.open_until.isoformat() if opened and row and row.open_until else None,
        "times_opened": row.opened_count if row else 0,
    }
