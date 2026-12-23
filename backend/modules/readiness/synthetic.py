"""A pretend person walks the main journey on a schedule; when they cannot, it is an incident even
if every monitor is green (GHE-20 G-07, DEV-469).

GHE-20 G-07: "False monitoring all-green while user journey fails -> Synthetic UX failure triggers
incident." Request counts and the error budget only see requests that arrive. A broken address, a
bad proxy rule or a sign-in that no longer works can leave them green. So every CHECK_EVERY_SECONDS
the worker goes the way a person does, over the real address (ZOIKO_SYNTHETIC_BASE_URL):

  1. readiness      GET  /readyz                         200
  2. capabilities   GET  /api/v1/public/capabilities     200, a list of what may be claimed
  3. clinics        GET  /api/v1/public/clinics          200, the sign-up picker's list
  4. sign_in        POST /api/v1/auth/login              200 and a token  (only when a synthetic
  5. me             GET  /api/v1/me                      200 with it       login is configured)

The synthetic login (ZOIKO_SYNTHETIC_ORG, _LOGIN, _PASSWORD) is an account in a test customer that
holds no patient data. After FAIL_RUNS failed runs in a row, one incident opens on Zoiko's console
naming the step and the on-call person is paged. The next good run resolves the page. Nothing
personal is logged: the step name and the status only.
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from django.conf import settings

from foundation import error_budget, journeys, paging
from modules.trust import api as trust

log = logging.getLogger("zoiko.synthetic")

CHECK_EVERY_SECONDS = 5 * 60
FAIL_RUNS = 2
TIMEOUT_SECONDS = 10
PAGE_KEY = "synthetic-journey"
RUNBOOK = "docs/runbooks/09-synthetic-journey-failing.md"

# (method, url, body, headers) -> (status, parsed JSON or None)
Fetch = Callable[[str, str, dict[str, Any] | None, dict[str, str]], tuple[int, Any]]
_state = {"failed_runs": 0}

# The steps `run()` takes, in order, and those that only show the service is up (GHE-20 E-04,
# DEV-820: a journey made only of these measures uptime, not a person's journey).
STEPS = ("readiness", "capabilities", "clinics", "sign_in", "me")
UPTIME_STEPS = frozenset({"readiness"})


def forget() -> None:
    _state["failed_runs"] = 0


def _fetch(method: str, url: str, body: dict[str, Any] | None,
           headers: dict[str, str]) -> tuple[int, Any]:
    if not url.startswith(("https://", "http://")):
        return 0, None                                    # only web addresses, never file:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={  # noqa: S310
        "Content-Type": "application/json", "User-Agent": "zoiko-synthetic", **headers})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:  # noqa: S310
            raw = answer.read()
            status = answer.status
    except urllib.error.HTTPError as error:
        return error.code, None
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, None
    try:
        return status, json.loads(raw or b"null")
    except ValueError:
        return status, None


def base_url() -> str:
    return str(getattr(settings, "ZOIKO_SYNTHETIC_BASE_URL", "") or "").rstrip("/")


def run(fetch: Fetch | None = None) -> dict[str, Any]:
    """Walk the journey once. Returns each step's result; stops at the first failed step."""
    go = fetch or _fetch
    base = base_url()
    steps: list[dict[str, Any]] = []

    def step(name: str, method: str, path: str, body: dict[str, Any] | None = None,
             headers: dict[str, str] | None = None,
             good: Callable[[Any], bool] = lambda _: True) -> tuple[bool, Any]:
        status, data = go(method, base + path, body, headers or {})
        ok = status == 200 and good(data)
        steps.append({"step": name, "status": status, "ok": ok})
        return ok, data

    def done() -> dict[str, Any]:
        failed = next((s for s in steps if not s["ok"]), None)
        return {"ok": failed is None, "failed_step": failed["step"] if failed else "",
                "steps": steps}

    if not step("readiness", "GET", "/readyz")[0]:
        return done()
    if not step("capabilities", "GET", "/api/v1/public/capabilities",
                good=lambda d: isinstance(d, dict) and isinstance(d.get("approved"), list))[0]:
        return done()
    if not step("clinics", "GET", "/api/v1/public/clinics",
                good=lambda d: isinstance(d, dict) and isinstance(d.get("clinics"), list))[0]:
        return done()
    login = str(getattr(settings, "ZOIKO_SYNTHETIC_LOGIN", "") or "")
    if login:
        ok, signed = step("sign_in", "POST", "/api/v1/auth/login", body={
            "organization": str(getattr(settings, "ZOIKO_SYNTHETIC_ORG", "") or ""),
            "login": login, "password": str(getattr(settings, "ZOIKO_SYNTHETIC_PASSWORD", ""))},
            good=lambda d: isinstance(d, dict) and bool(d.get("token")))
        if not ok:
            return done()
        step("me", "GET", "/api/v1/me", headers={"Authorization": f"Bearer {signed['token']}"})
    return done()


def journey_results(result: dict[str, Any]) -> dict[str, tuple[bool, str]]:
    """Each agreed journey's result in this run (GHE-20 E-04, DEV-823): good when every one of its
    steps was taken and passed; failed at the first of its steps that failed. A journey whose steps
    were not all taken, with none failed (no synthetic login set), was not measured this time."""
    from .sli_definition import JOURNEYS

    taken = {s["step"]: s["ok"] for s in result["steps"]}
    out: dict[str, tuple[bool, str]] = {}
    for name, steps in JOURNEYS.items():
        failed = next((s for s in steps if taken.get(s) is False), None)
        if failed is not None:
            out[name] = (False, failed)
        elif result["failed_step"] and result["failed_step"] not in steps \
                and any(s not in taken for s in steps):
            out[name] = (False, result["failed_step"])     # stopped before it could start
        elif all(taken.get(s) for s in steps):
            out[name] = (True, "")
    return out


def keep_journeys(result: dict[str, Any]) -> None:
    for name, (ok, step) in journey_results(result).items():
        journeys.record(name, ok, step)


def check(fetch: Fetch | None = None) -> int:
    """For the worker. Returns 1 when an incident was opened this time, else 0."""
    if not base_url():
        return 0                                    # not configured (development)
    result = run(fetch)
    error_budget.record_journey(result["ok"], result["failed_step"])   # E-04: the whole walk
    keep_journeys(result)                     # ... and each agreed journey on its own (DEV-823)
    if result["ok"]:
        if _state["failed_runs"] >= FAIL_RUNS:
            paging.resolve(PAGE_KEY)
        _state["failed_runs"] = 0
        return 0
    _state["failed_runs"] += 1
    failed = next(s for s in result["steps"] if not s["ok"])
    log.warning("synthetic_journey_failed step=%s status=%s run=%s",
                failed["step"], failed["status"], _state["failed_runs"])
    if _state["failed_runs"] < FAIL_RUNS:
        return 0
    paging.trigger(PAGE_KEY, f"Synthetic journey failing at {failed['step']}",
                   severity="critical", runbook=RUNBOOK)
    opened = trust.open_platform_incident(
        title=f"Synthetic journey failing at {failed['step']}",
        details=(f"The scheduled pretend user could not complete step {failed['step']!r} "
                 f"(status {failed['status']}) {_state['failed_runs']} runs in a row, whatever "
                 "the request monitors show. Follow " + RUNBOOK + "."),
        safety_impact=False)
    return 1 if opened else 0
