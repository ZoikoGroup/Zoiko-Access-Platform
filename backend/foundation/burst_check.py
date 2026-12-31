"""GHE-18 H-01 (DEV-768): the approved launch estimate multiplied by a stress burst. The estimate
(`deploy/launch_estimate.json`) names the peak load, the burst factor and the few functions that
must keep working however hard the service is pushed (liveness, readiness, refusing an unsigned
caller). Everything else may DEGRADE, but only in a controlled way: a refusal (429 or 503), never
a crash. `scripts/burst_check.py` sends the burst and writes a report; the release gate holds a
release unless the report is recent, ran at the full burst, and shows both. Pure functions here, so
the rules are tested without a server."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

MAX_REPORT_AGE_DAYS = 30
CONTROLLED = frozenset({429, 503})        # a refusal saying "not now": controlled degradation


def _load(path: Path | None) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _positive(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) \
        and value > 0 else None


def target_rps(estimate: dict[str, Any]) -> float:
    """The burst to send: the approved peak times the burst factor (0 when either is unusable)."""
    peak, factor = _positive(estimate.get("peak_requests_per_second")), \
        _positive(estimate.get("burst_factor"))
    return peak * factor if peak and factor else 0.0


def estimate_problems(path: Path | None) -> list[str]:
    """The estimate itself must be approved by a named person on a date, state a usable peak and
    burst, and name at least one essential function with the answer that proves it works."""
    estimate = _load(path)
    if estimate is None:
        return ["held: no launch estimate (deploy/launch_estimate.json)"]
    found = []
    if not str(estimate.get("approved_by") or "").strip() or not str(
            estimate.get("approved_on") or "").strip():
        found.append("held: the launch estimate has not been approved by a named person")
    if target_rps(estimate) <= 0:
        found.append("held: the launch estimate has no usable peak and burst factor")
    essential = estimate.get("essential")
    if not isinstance(essential, list) or not essential or any(
            not isinstance(e, dict) or not e.get("name") or not e.get("path")
            or not isinstance(e.get("expect"), list) or not e["expect"] for e in essential):
        found.append("held: the launch estimate names no essential function that must survive")
    floor = _positive(estimate.get("min_essential_success"))
    if floor is None or floor > 1:
        found.append("held: the launch estimate has no usable success floor for the essentials")
    return found


def summarize(samples: list[tuple[str, bool, int, float]], estimate: dict[str, Any],
              seconds: float, now: dt.datetime) -> dict[str, Any]:
    """A report from what was seen. Each sample is (name, essential, status, milliseconds); status 0
    means no answer at all. An essential call is good only when it gave one of its expected
    answers; any other call is a controlled refusal (429, 503), fine (2xx-4xx), or uncontrolled."""
    expect = {e["name"]: set(e["expect"]) for e in estimate.get("essential", [])}
    essential: dict[str, dict[str, int]] = {n: {"sent": 0, "ok": 0} for n in expect}
    refused = uncontrolled = 0
    for name, is_essential, status, _ms in samples:
        if is_essential and name in essential:
            essential[name]["sent"] += 1
            essential[name]["ok"] += int(status in expect[name])
        elif status in CONTROLLED:
            refused += 1
        elif status == 0 or status >= 500:
            uncontrolled += 1
    return {"generated_at": now.isoformat(), "target_rps": target_rps(estimate),
            "seconds": seconds, "requests": len(samples), "essential": essential,
            "controlled_refusals": refused, "uncontrolled_failures": uncontrolled}


def report_problems(report_path: Path | None, estimate_path: Path | None,
                    now: dt.datetime) -> list[str]:
    """H-01: hold the release unless a recent burst at the FULL approved burst kept every essential
    function working and degraded everything else only by refusing."""
    estimate = _load(estimate_path)
    report = _load(report_path)
    if estimate is None:
        return []                                    # estimate_problems already says so
    if report is None:
        return ["held: no burst test report for this release (scripts/burst_check.py)"]
    found = []
    try:
        made = dt.datetime.fromisoformat(str(report.get("generated_at")))
        if made.tzinfo is None:
            raise ValueError
    except ValueError:
        return ["held: the burst test report has no usable date"]
    if made > now + dt.timedelta(minutes=5):
        return ["held: the burst test report is dated in the future"]
    if now - made > dt.timedelta(days=MAX_REPORT_AGE_DAYS):
        found.append(f"held: the burst test is more than {MAX_REPORT_AGE_DAYS} days old")
    sent = _positive(report.get("target_rps")) or 0.0
    if sent < target_rps(estimate):
        found.append("held: the burst test did not reach the approved burst "
                     f"({sent:g} of {target_rps(estimate):g} requests a second)")
    floor = _positive(estimate.get("min_essential_success")) or 1.0
    seen = report.get("essential")
    results: dict[str, Any] = seen if isinstance(seen, dict) else {}
    for item in estimate.get("essential", []):
        row = results.get(item.get("name"))
        row = row if isinstance(row, dict) else {}
        sent_n, ok_n = row.get("sent"), row.get("ok", 0)
        if not isinstance(sent_n, int) or sent_n <= 0:
            found.append(f"held: the burst test did not try the essential function "
                         f"'{item.get('name')}'")
        elif not isinstance(ok_n, int) or ok_n / sent_n < floor:
            found.append(f"halt: essential function '{item.get('name')}' answered correctly "
                         f"{ok_n} of {sent_n} times in the burst")
    bad = report.get("uncontrolled_failures")
    if not isinstance(bad, int) or isinstance(bad, bool) or bad < 0:
        found.append("held: the burst test does not say how many calls failed without control")
    elif bad:
        found.append(f"halt: {bad} call(s) failed with a crash or no answer in the burst; "
                     "everything but the essentials may refuse (429, 503) but must not fail")
    return sorted(found, key=lambda line: not line.startswith("halt:"))
