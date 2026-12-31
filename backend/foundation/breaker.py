"""One circuit breaker for outside services that are reached over a network (GHE-08 AT26).

Five failures in a row to REACH the service pause it for five minutes: the work waits in its queue
with every try intact, and one good call closes the breaker. The state is a row in
`ProviderCircuit` (one per service name), not memory, because the worker runs as fresh jobs. The
texts breaker keeps its own copy (DEV-200); email (DEV-779) and push (DEV-780) use this one."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from django.db import transaction

from .models import CircuitChange, ProviderCircuit

BREAK_AFTER = 5                                       # failures in a row
BREAK_FOR = dt.timedelta(minutes=5)
log = logging.getLogger("zoiko.breaker")


KEEP = 500                                            # changes kept per service


def record_change(name: str, kind: str, now: dt.datetime, *, failures: int = 0,
                  opened_at: dt.datetime | None = None) -> None:
    """Add one opened/closed entry (DEV-787). A close is only recorded when there was an open to
    close; its length runs from when it opened. The oldest beyond `KEEP` are dropped."""
    seconds = None
    if kind == "closed" and opened_at is not None:
        seconds = max(0, int((now - opened_at).total_seconds()))
    CircuitChange.objects.create(name=name, kind=kind, at=now, failures=failures,
                                 seconds_open=seconds)
    old = list(CircuitChange.objects.filter(name=name).order_by("-at").values_list(
        "pk", flat=True)[KEEP:])
    if old:
        CircuitChange.objects.filter(pk__in=old).delete()


def history(limit: int = 20) -> list[dict[str, Any]]:
    """The newest changes across every service, newest first. Counts and times only."""
    rows = CircuitChange.objects.order_by("-at")[:limit]
    return [{"service": r.name, "kind": r.kind, "at": r.at.isoformat(),
             "failures": r.failures, "seconds_open": r.seconds_open} for r in rows]


def is_open(name: str, now: dt.datetime) -> bool:
    row = ProviderCircuit.objects.filter(name=name).first()
    return bool(row and row.open_until and row.open_until > now)


def note(name: str, ok: bool, now: dt.datetime) -> None:
    """Record one outcome of reaching the service."""
    with transaction.atomic():
        row, _ = ProviderCircuit.objects.select_for_update().get_or_create(name=name)
        if ok:
            if row.failures or row.open_until:
                was_open, opened_at = row.open_until is not None, row.last_change
                row.failures, row.open_until, row.last_change = 0, None, now
                row.save(update_fields=["failures", "open_until", "last_change"])
                if was_open:
                    record_change(name, "closed", now, opened_at=opened_at)
            return
        row.failures += 1
        if row.failures >= BREAK_AFTER and not (row.open_until and row.open_until > now):
            row.open_until, row.last_change = now + BREAK_FOR, now
            row.opened_count += 1
            log.warning("%s breaker opened after %d failures", name, row.failures)
            record_change(name, "opened", now, failures=row.failures)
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
