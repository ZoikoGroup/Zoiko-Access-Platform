"""Checks a rollout runs before a release goes wider (GHE-18 B-09, F-01, F-09; DEV-753). Plain
Python with no Django, like `pipeline_checks`, so CI and the release person run them from
`scripts/release_gate.py`.

* `drift_problems(report, now)` (B-09): a release is HELD while the infrastructure is known to
  differ from the files. It wants a recent drift check (`scripts/drift_report.py`, written from the
  weekly plan) that found no difference; a check that is missing, too old or found a difference
  holds the release until the infrastructure is reconciled and checked again.
* `canary_problems(report, envelope)` (F-01, F-09): a canary's own report says how many safety
  sentinel violations it saw and how much load it carried. ANY safety violation halts the
  deployment, however healthy CPU, latency and errors look; a report that does not say is treated
  as a violation, never as none. Load above the capacity envelope (requests a second, 95th
  percentile time, error rate, CPU) pauses it for a capacity investigation. Halt outranks pause.

Each problem starts with "held:", "halt:" or "pause:" so the person releasing knows which.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any
from xml.etree import ElementTree  # noqa: S405 - the build's own report, never outside input

DRIFT_MAX_AGE_DAYS = 8                 # the check runs weekly, with a day to spare


def _load(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def make_drift_report(plan_exit_code: int, now: dt.datetime) -> dict[str, Any]:
    """From `terraform plan -detailed-exitcode`: 0 no change, 2 a difference, 1 it could not run
    (which is neither: the report says it is unknown)."""
    return {"checked_at": now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "result": {0: "same", 2: "differs"}.get(plan_exit_code, "unknown")}


def drift_problems(path: Path | None, now: dt.datetime) -> list[str]:
    """B-09: hold the release unless a recent check found the infrastructure same as the files."""
    report = _load(path)
    if report is None:
        return ["held: no infrastructure drift check on record (scripts/drift_report.py)"]
    try:
        checked = dt.datetime.fromisoformat(str(report["checked_at"]).replace("Z", "+00:00"))
        if checked.tzinfo is None:
            raise ValueError
    except (KeyError, ValueError):
        return ["held: the drift check on record cannot be read"]
    result = report.get("result")
    if result == "differs":
        return ["held: the infrastructure differs from the files; reconcile it and check again"]
    if result != "same":
        return ["held: the last drift check could not tell whether the infrastructure differs"]
    if checked > now + dt.timedelta(minutes=5):
        return ["held: the drift check is dated in the future"]
    if now - checked > dt.timedelta(days=DRIFT_MAX_AGE_DAYS):
        return [f"held: the last drift check is more than {DRIFT_MAX_AGE_DAYS} days old"]
    return []


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) \
        and value >= 0 else None


def canary_problems(report_path: Path | None, envelope_path: Path | None) -> list[str]:
    """F-01 and F-09: halt on any safety violation, pause on load past the capacity envelope."""
    report, envelope = _load(report_path), _load(envelope_path)
    if report is None:
        return ["halt: no canary report for this release"]
    if envelope is None:
        return ["pause: no capacity envelope to judge the canary against "
                "(deploy/capacity_envelope.json)"]
    found = []
    violations = report.get("safety_violations")
    if not isinstance(violations, int) or isinstance(violations, bool) or violations < 0:
        found.append("halt: the canary report does not say how many safety violations it saw")
    elif violations > 0:
        found.append(f"halt: the canary saw {violations} safety sentinel violation(s); "
                     "healthy load numbers do not change that")
    for key, label in (("peak_requests_per_second", "requests a second"),
                       ("p95_ms", "95th percentile ms"), ("error_rate", "error rate"),
                       ("cpu_percent", "CPU percent")):
        limit = _number(envelope.get("max_" + {
            "peak_requests_per_second": "requests_per_second", "p95_ms": "p95_ms",
            "error_rate": "error_rate", "cpu_percent": "cpu_percent"}[key]))
        seen = _number(report.get(key))
        if limit is None:
            found.append(f"pause: the capacity envelope has no usable limit for {label}")
        elif seen is None:
            found.append(f"pause: the canary report does not give {label}")
        elif seen > limit:
            found.append(f"pause: the canary's {label} was {seen:g}, above the envelope of "
                         f"{limit:g}; investigate capacity before going wider")
    return sorted(found, key=lambda line: not line.startswith("halt:"))


def accessibility_problems(junit_path: Path | None) -> list[str]:
    """H-06 (DEV-764): a release is HELD unless the build's own robot report shows the WCAG 2.2 AA
    accessibility scan (robot 10) ran, ran at least once and passed every time. A missing or
    unreadable report, no scan in it, or a skipped, failed or errored scan all hold the release:
    a scan that did not run is not a pass."""
    if junit_path is None or not junit_path.is_file():
        return ["held: no robot report with the accessibility scan for this build (--robot-report)"]
    try:
        root = ElementTree.parse(junit_path).getroot()  # noqa: S314
    except (OSError, ElementTree.ParseError):
        return ["held: the robot report cannot be read"]
    scans = [c for c in root.iter("testcase") if "10-accessibility" in (c.get("classname") or "")
             or "10-accessibility" in (c.get("file") or "")]
    if not scans:
        return ["held: the robot report holds no accessibility scan (robot 10)"]
    bad = [c for c in scans if c.find("failure") is not None or c.find("error") is not None
           or c.find("skipped") is not None]
    if bad:
        return [f"held: {len(bad)} of {len(scans)} accessibility scan(s) failed or did not run"]
    return []

