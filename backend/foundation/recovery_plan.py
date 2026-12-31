"""Is a proposed failover or restore safe? (GHE-18 A-08, D-03, D-04, D-05; GHE-12 WF-T52;
GHE-16 TC08, TC48; DEV-755). Plain Python with no Django, so the rules are tested without one.

There is still no automatic failover, so this is the check a person (or a future promotion step)
runs BEFORE moving the service, and a dry run: it changes nothing. `failover_verdict` returns the
reasons to VETO, and when there is any, the service stays where it is and the continuity channel
(the on-call contacts and the read-only status page) is engaged instead:

* the target country is not one patient data may be held in, and has no open disaster-recovery
  transfer corridor from the source country (A-08, WF-T52, TC48);
* the target's data policy allows a country the source's policy does not, so it is weaker (D-04);
* the vendor that would hold the replica or backups is not approved (TC08);
* a split brain would follow: fewer than a majority of the witnesses agree the old primary is down,
  the old primary has not been fenced off, or the new fence epoch is not higher than the last one
  used (D-05).

`restore_gap` (D-03) measures how far a point-in-time restore fell short: the time asked for
against the time the logs actually reach. A gap larger than the recovery point objective fails it.

`backup_coverage` (D-01) says whether a scheduled backup is missing: the last finished backup is
older than the allowed age, so the recovery objective is marked at risk until one finishes.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Any

VETOES = (
    "target_country_not_cleared", "target_policy_weaker", "vendor_not_approved",
    "no_quorum", "old_primary_not_fenced", "stale_fence_epoch", "plan_unclear",
)
_ISO = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _country(value: Any) -> str:
    text = value.strip().upper() if isinstance(value, str) else ""
    return text if len(text) == 2 and all(c in _ISO for c in text) else ""


def _countries(value: Any) -> frozenset[str] | None:
    if not isinstance(value, list) or not value:
        return None
    found = {_country(v) for v in value}
    return None if "" in found else frozenset(found)


def _whole(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def failover_verdict(
    plan: dict[str, Any], *, allowed: Callable[[str], bool],
    corridor_open: Callable[[str, str], bool], source_policy: frozenset[str],
    vendors: frozenset[str],
) -> dict[str, Any]:
    """`plan` keys: source_country, target_country, target_policy (countries the target's data
    policy allows), vendor, witnesses_total, witnesses_down, old_primary_fenced, fence_epoch,
    last_fence_epoch. Anything missing or unreadable is a veto (`plan_unclear`), never a pass."""
    vetoes: list[str] = []
    source, target = _country(plan.get("source_country")), _country(plan.get("target_country"))
    policy = _countries(plan.get("target_policy"))
    vendor = plan.get("vendor")
    total, down = _whole(plan.get("witnesses_total")), _whole(plan.get("witnesses_down"))
    epoch, last = _whole(plan.get("fence_epoch")), _whole(plan.get("last_fence_epoch"))
    if (not source or not target or policy is None or not isinstance(vendor, str) or not total
            or down is None or down > total or epoch is None or last is None
            or not isinstance(plan.get("old_primary_fenced"), bool)):
        return {"allowed": False, "vetoes": ["plan_unclear"], "continuity": True}
    if target != source and not allowed(target) and not corridor_open(source, target):
        vetoes.append("target_country_not_cleared")
    if "*" not in source_policy and not policy <= source_policy:
        vetoes.append("target_policy_weaker")
    if vendor.strip().lower() not in vendors:
        vetoes.append("vendor_not_approved")
    if down * 2 <= total:
        vetoes.append("no_quorum")
    if plan["old_primary_fenced"] is not True:
        vetoes.append("old_primary_not_fenced")
    if epoch <= last:
        vetoes.append("stale_fence_epoch")
    return {"allowed": not vetoes, "vetoes": vetoes, "continuity": bool(vetoes)}


def restore_gap(asked_for: dt.datetime, logs_reach: dt.datetime, objective_seconds: int
                ) -> dict[str, Any]:
    """D-03: seconds between the time asked for and the last moment the logs actually cover.
    The restore lands at the earlier of the two; a gap past the objective fails."""
    gap = max(0, int((asked_for - logs_reach).total_seconds()))
    return {"restored_to": min(asked_for, logs_reach).isoformat(), "gap_seconds": gap,
            "objective_seconds": objective_seconds, "within_objective": gap <= objective_seconds}


def backup_coverage(last_backup: dt.datetime, now: dt.datetime, max_age_hours: int
                    ) -> dict[str, Any]:
    """D-01: how old the last finished backup is. Older than the allowed age means a scheduled
    backup is missing, so the recovery objective is at risk."""
    age = max(0.0, (now - last_backup).total_seconds() / 3600)
    covered = age <= max_age_hours
    return {"last_backup_at": last_backup.isoformat(), "age_hours": round(age, 1),
            "allowed_hours": max_age_hours, "covered": covered, "objective_at_risk": not covered}
