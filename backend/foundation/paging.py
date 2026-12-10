"""Paging the on-call person through PagerDuty (decided 27 Nov 2026, DEV-400: PagerDuty for alerts).

What pages: an error-budget alert (DEV-388: fast burn, slow burn, budget used up), checked every
minute by the worker, and a serious incident nobody acknowledged in time (DEV-202). A page says
WHAT is wrong and which runbook to open; never a patient, a customer's name, a login or any free
text. PagerDuty's Events API v2 over HTTPS; the routing key comes only from the environment
(`PAGERDUTY_ROUTING_KEY`) and is never logged. With `PAGER_PROVIDER` empty (development), nothing
is sent and one line naming only the alert is logged.

Each alert has a stable dedup key per cell and day, so a repeated trigger is the same page; when
an alert clears, it is resolved.

Alert storms (GHE-18 E-08, DEV-461): the same page at the same severity is not sent again within
REPEAT_EVERY; a raised severity always goes out at once. When more than STORM_LIMIT pages below
"critical" are triggered within STORM_WINDOW, the rest are held and counted, and ONE summary page
says how many; a critical page (a safety signal) is never held back.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import urllib.error
import urllib.request
from typing import Any

from django.conf import settings

from .timeutil import Clock, utc_now

log = logging.getLogger("zoiko.paging")
ENDPOINT = "https://events.pagerduty.com/v2/enqueue"
_open: set[str] = set()          # dedup keys this process triggered and has not resolved
REPEAT_EVERY = dt.timedelta(minutes=15)
STORM_WINDOW = dt.timedelta(minutes=5)
STORM_LIMIT = 20
_RANK = {"info": 0, "warning": 1, "error": 2, "critical": 3}
_last: dict[str, tuple[dt.datetime, str]] = {}    # key -> when last sent, at which severity
_recent: list[dt.datetime] = []                   # when non-critical pages were sent lately
_held = {"count": 0}                              # non-critical pages held in the current storm


def enabled() -> bool:
    return getattr(settings, "PAGER_PROVIDER", "") == "pagerduty"


def _send(body: dict[str, Any]) -> bool:
    key = getattr(settings, "PAGERDUTY_ROUTING_KEY", "")
    if not key:
        return False
    request = urllib.request.Request(  # noqa: S310 - a fixed https address
        ENDPOINT, data=json.dumps({**body, "routing_key": key}).encode(), method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:  # noqa: S310
            return bool(answer.status < 300)
    except (urllib.error.URLError, TimeoutError, OSError):
        log.warning("paging failed kind=%s", body.get("event_action", ""))
        return False


def _should_send(dedup_key: str, severity: str, now: dt.datetime) -> bool:
    """Storm control (DEV-461). Critical pages and raised severities always go out."""
    last = _last.get(dedup_key)
    raised = last is not None and _RANK.get(severity, 2) > _RANK.get(last[1], 2)
    if last is not None and not raised and now - last[0] < REPEAT_EVERY:
        return False                                   # the same page again: PagerDuty has it
    if severity == "critical" or raised:
        return True
    while _recent and now - _recent[0] > STORM_WINDOW:
        _recent.pop(0)
    if len(_recent) >= STORM_LIMIT:
        _held["count"] += 1
        return False
    _recent.append(now)
    return True


def _storm_summary(now: dt.datetime) -> None:
    """One page saying how many were held in the storm, once the window has room again."""
    if not _held["count"]:
        return
    count, _held["count"] = _held["count"], 0
    key = f"zoiko-{settings.ZOIKO_CELL_ID}-alert-storm-{now.date().isoformat()}"
    _send({"event_action": "trigger", "dedup_key": key, "payload": {
        "summary": f"Alert storm: {count} further page(s) held back; see the monitoring view",
        "source": f"zoiko-{settings.ZOIKO_CELL_ID}", "severity": "warning",
        "custom_details": {"held": count}}})


def forget() -> None:
    """Clear what this process remembers about pages (tests, and a worker restart)."""
    _open.clear()
    _last.clear()
    _recent.clear()
    _held["count"] = 0


def storm_state() -> dict[str, int]:
    return {"held": _held["count"], "recent": len(_recent)}


def trigger(dedup_key: str, summary: str, *, severity: str = "error",
            runbook: str = "", clock: Clock | None = None) -> bool:
    """Open (or repeat) a page. `summary` must be fixed wording, never anything personal."""
    if not enabled():
        log.warning("page (not sent, development) key=%s", dedup_key)
        return False
    now = utc_now(clock)
    if not _should_send(dedup_key, severity, now):
        log.info("page held key=%s", dedup_key)
        return False
    if len(_recent) < STORM_LIMIT:
        _storm_summary(now)
    details: dict[str, Any] = {"runbook": runbook} if runbook else {}
    ok = _send({"event_action": "trigger", "dedup_key": dedup_key, "payload": {
        "summary": summary[:200], "source": f"zoiko-{settings.ZOIKO_CELL_ID}",
        "severity": severity, "custom_details": details}})
    if ok:
        _open.add(dedup_key)
        _last[dedup_key] = (now, severity)
    return ok


def resolve(dedup_key: str) -> bool:
    if not enabled():
        return False
    ok = _send({"event_action": "resolve", "dedup_key": dedup_key})
    if ok:
        _open.discard(dedup_key)
        _last.pop(dedup_key, None)
    return ok


def page_budget_alerts(clock: Clock | None = None) -> int:
    """For the worker, every minute: page each error-budget alert that is on, resolve the ones that
    cleared. Returns how many are on."""
    from . import error_budget

    day = utc_now(clock).date().isoformat()
    found = error_budget.summary(clock)
    on = set()
    for alert in found["alerts"]:
        key = f"zoiko-{settings.ZOIKO_CELL_ID}-{alert['alert']}-{day}"
        on.add(key)
        urgent = alert["alert"].endswith(("_exhausted", "_fast_burn"))
        severity = "critical" if urgent else "warning"
        trigger(key, f"Error budget alert: {alert['alert']}", severity=severity,
                runbook=alert["runbook"])
    for key in sorted(_open - on):
        if "-incident-" not in key:
            resolve(key)
    return len(on)
