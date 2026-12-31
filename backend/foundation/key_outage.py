"""A key-service outage is noticed, reported once, and its protected backlog is visible
(GHE-18 B-10, DEV-759).

The readiness probe already fails closed when the field key cannot be loaded (no weaker key is
used). This remembers WHEN that began, so that an outage that lasts longer than a grace period
opens ONE platform incident and the platform overview can say "keys unreachable since ..., N events
and M emails are waiting". Held in memory per process, like the other probes' counts: the
incident list keeps the history. Never holds an error text, a key id or a key."""
from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable

from .timeutil import utc_now

GRACE_SECONDS = 120            # shorter blips are not worth waking anyone for
_lock = threading.Lock()
_since: dt.datetime | None = None
_reported = False
_reporter: list[Callable[[int], None]] = []


def set_reporter(fn: Callable[[int], None]) -> None:
    _reporter[:] = [fn]


def reset() -> None:
    global _since, _reported
    with _lock:
        _since, _reported = None, False


def note(ok: bool, now: dt.datetime | None = None) -> None:
    """Called by the readiness probe with the result of the key check."""
    global _since, _reported
    moment = now or utc_now()
    with _lock:
        if ok:
            _since, _reported = None, False
        elif _since is None:
            _since = moment


def seconds_down(now: dt.datetime | None = None) -> int | None:
    with _lock:
        if _since is None:
            return None
        return max(0, int(((now or utc_now()) - _since).total_seconds()))


def report_if_long(now: dt.datetime | None = None) -> bool:
    """Open the incident once the outage has outlasted the grace period. True when it reported.
    A failed report is tried again next time."""
    global _reported
    down = seconds_down(now)
    with _lock:
        if down is None or down < GRACE_SECONDS or _reported or not _reporter:
            return False
        fn = _reporter[0]
    try:
        fn(down)
    except Exception:  # noqa: BLE001 - reporting must never break a probe
        return False
    with _lock:
        _reported = True
    return True


def status(now: dt.datetime | None = None) -> dict[str, object]:
    down = seconds_down(now)
    return {"down": down is not None, "down_seconds": down,
            "grace_seconds": GRACE_SECONDS, "incident_open": _reported}
