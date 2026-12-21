"""How often each journey got through over 30 days (GHE-20 E-04, DEV-751).

The pretend user (modules/readiness/synthetic.py, DEV-469) walks the journeys named in the agreed
service-level definition (DEV-748) every five minutes. Each journey's result is kept here, one row
per run, so its share of good runs over the same 30-day window as the error budget survives
restarts and can be shown next to the request indicators. Names and steps only. They share
the JourneyRun table with DEV-686's whole-walk rows, which have no journey name and are not
counted here.

TARGET (DEV-753, decided 21 Dec 2026): 99% of a journey's runs must get through. With at least
MIN_RUNS runs in the window (one day of runs) a journey below it is "below_target", and the
error-budget release hold (modules/readiness/services.py) holds every release, with the same
safety officer's override. Fewer runs are "not_enough_runs", never below target.
"""
from __future__ import annotations

from typing import Any

from django.db.models import Count, Q

from .error_budget import KEEP_FOR, WINDOW
from .models import JourneyRun
from .timeutil import Clock, utc_now

TARGET = 0.99
MIN_RUNS = 288                         # one day of runs, one every five minutes


def record(journey: str, ok: bool, failed_step: str = "", clock: Clock | None = None) -> None:
    JourneyRun.objects.create(at=utc_now(clock), journey=journey[:32], ok=ok,
                              failed_step="" if ok else failed_step[:32])


def summary(clock: Clock | None = None) -> dict[str, dict[str, Any]]:
    """Per journey over the window: runs, good runs, their share, the latest failed step."""
    since = utc_now(clock) - WINDOW
    rows = (JourneyRun.objects.filter(at__gte=since).exclude(journey="").values("journey")
            .annotate(runs=Count("id"), good=Count("id", filter=Q(ok=True))))
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        last_bad = (JourneyRun.objects.filter(journey=row["journey"], at__gte=since, ok=False)
                    .order_by("-at").values_list("failed_step", flat=True).first())
        out[row["journey"]] = {
            "runs": row["runs"], "good": row["good"],
            "share": round(row["good"] / row["runs"], 4) if row["runs"] else None,
            "last_failed_step": last_bad or "",
            "target": TARGET,
            "state": ("not_enough_runs" if row["runs"] < MIN_RUNS
                      else "below_target" if row["good"] / row["runs"] < TARGET else "healthy"),
        }
    return dict(sorted(out.items()))


def below_target(clock: Clock | None = None) -> list[str]:
    """The journeys whose share of good runs is below TARGET over enough runs."""
    return [name for name, j in summary(clock).items() if j["state"] == "below_target"]


def forget_old(clock: Clock | None = None) -> int:
    """For the worker: runs older than 35 days (error_budget.forget_old deletes them too)."""
    deleted, _ = JourneyRun.objects.filter(at__lt=utc_now(clock) - KEEP_FOR).delete()
    return int(deleted)
