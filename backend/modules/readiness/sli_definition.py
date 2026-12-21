"""How the service levels are measured is pinned, and a change shows (GHE-20 E-07, DEV-468).

GHE-20 E-07: "Nonurgent partner delay removed from SLI without agreement -> Configuration test
fails and records definition change." The rules that decide what counts as a good or a failed
request are code and settings spread over several places: the targets and the routes left out
(foundation/metrics.py), the 30-day budget (foundation/error_budget.py), wrong answers counted as
failures (foundation/sli.py, DEV-464) and the partner delivery target with what counts as a
partner failure (integration/partner_slo.py, DEV-463). Quietly changing any of them would make the
figures look better without the service being better.

So `current()` gathers the whole definition, and `sli_definition.json` next to this file holds the
AGREED one with the decision that agreed it. They must be equal:
  * `tests/test_sli_definition.py` fails when they differ (the configuration test), and
  * readiness requirement `sli_definition` (G3) is "missing" while they differ, naming both
    fingerprints, so no release goes out on an unagreed definition and the change is recorded with
    the release's other changes.
To change the definition: agree it, record it in REGISTER.md, then update the JSON (its
`agreed_in` names that entry).

GHE-20 E-04 (DEV-705): "SLO set only for pod uptime -> Rejected; journey-level SLI required." The
definition also names the JOURNEYS a person takes, each measured by the scheduled pretend user
(synthetic.py, DEV-469) over the steps it lists. `shape_problems()` refuses a definition with no
journey, a journey made only of uptime steps, a step the pretend user never takes, or a journey
with no failed-run threshold; the readiness requirement holds every release while any is found,
even if the JSON was changed to match.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from foundation import error_budget, metrics
from foundation import journeys as journey_runs
from modules.integration import api as integration

from . import synthetic

PINNED = Path(__file__).with_name("sli_definition.json")

# The journeys a person takes, by the pretend user's steps (synthetic.STEPS).
JOURNEYS: dict[str, list[str]] = {
    "find_care": ["readiness", "capabilities", "clinics"],
    "sign_in": ["readiness", "sign_in", "me"],
}


def journeys() -> dict[str, dict[str, Any]]:
    return {name: {"steps": list(steps), "every_seconds": synthetic.CHECK_EVERY_SECONDS,
                   "alert_after_failed_runs": synthetic.FAIL_RUNS}
            for name, steps in JOURNEYS.items()}


def shape_problems(definition: dict[str, Any]) -> list[str]:
    """Why this definition is not acceptable whatever was agreed (empty when it is)."""
    found = definition.get("journeys")
    if not isinstance(found, dict) or not found:
        return ["no journey-level indicator: a definition that measures only uptime is refused"]
    problems = []
    for name, journey in sorted(found.items()):
        steps = journey.get("steps") if isinstance(journey, dict) else None
        if not isinstance(steps, list) or not steps:
            problems.append(f"journey {name} has no steps")
            continue
        unknown = [s for s in steps if s not in synthetic.STEPS]
        if unknown:
            problems.append(f"journey {name} names steps the pretend user never takes: "
                            f"{', '.join(map(str, unknown))}")
        elif set(steps) <= synthetic.UPTIME_STEPS:
            problems.append(f"journey {name} measures only uptime")
        threshold = journey.get("alert_after_failed_runs")
        if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold < 1:
            problems.append(f"journey {name} has no failed-run threshold")
    return problems


def current() -> dict[str, Any]:
    slo = integration.partner_slo
    return {
        "availability_target": metrics.AVAILABILITY_TARGET,
        "latency_threshold_seconds": metrics.LATENCY_THRESHOLD,
        "latency_target": metrics.LATENCY_TARGET,
        "excluded_routes": sorted(metrics.EXCLUDED),
        "server_error_from_status": 500,
        "invalid_results_count_as_failures": True,
        "budget_window_days": error_budget.WINDOW.days,
        "budget_min_requests": error_budget.MIN_REQUESTS,
        "fast_burn": [error_budget.FAST_BURN[0].total_seconds(), error_budget.FAST_BURN[1]],
        "slow_burn": [error_budget.SLOW_BURN[0].total_seconds(), error_budget.SLOW_BURN[1]],
        "partner_target": slo.target(),
        "partner_window_hours": slo.WINDOW.total_seconds() / 3600,
        "partner_min_deliveries": slo.MIN_DELIVERIES,
        "partner_failures": sorted(state.value for state in slo.FAILING_STATES),
        "journeys": journeys(),
        "journey_target": journey_runs.TARGET,            # DEV-710
        "journey_min_runs": journey_runs.MIN_RUNS,
    }


def fingerprint(definition: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest()[:16]


def pinned() -> dict[str, Any]:
    return dict(json.loads(PINNED.read_text(encoding="utf-8")))


def differences() -> list[str]:
    """The keys whose value differs from the agreed definition (empty when they agree)."""
    agreed = pinned()["definition"]
    now = current()
    return sorted(k for k in set(agreed) | set(now) if agreed.get(k) != now.get(k))
