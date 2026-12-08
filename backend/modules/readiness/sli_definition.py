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
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from foundation import error_budget, metrics
from modules.integration import api as integration

PINNED = Path(__file__).with_name("sli_definition.json")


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
