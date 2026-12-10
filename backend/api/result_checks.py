"""Checks a patient's result before it is sent, and counts a wrong one as a failed request
(GHE-20 E-02, DEV-464).

A result can come back with status 200 and still be wrong: about someone else, with its versions
disagreeing, with values shown before the patient may see them, or missing values the patient may
see. `problem()` names the first such fault as a short code. The view marks the request
(foundation/sli.py) so the 30-day budget counts it as failed, and never sends what is unsafe:
another person's result is refused, and values shown too early are removed.
"""
from __future__ import annotations

from typing import Any

from foundation import sli
from foundation.errors import ErrorCode, ZoikoError

WRONG_PATIENT = "wrong_patient"
VERSIONS = "version_mismatch"
TOO_EARLY = "values_too_early"
MISSING = "values_missing"


def problem(got: dict[str, Any], person_ref: str) -> str | None:
    if got.get("person") not in (None, person_ref):
        return WRONG_PATIENT
    current = [v for v in got.get("versions") or [] if v.get("current")]
    if len(current) > 1 or (got.get("version") and (
            not current or current[0].get("version") != got.get("version"))):
        return VERSIONS
    if got.get("values") is not None and not got.get("values_ready"):
        return TOO_EARLY
    if got.get("values_ready") and not got.get("values") and not got.get("held"):
        return MISSING
    return None


def checked(got: dict[str, Any], person_ref: str) -> dict[str, Any]:
    """The result to send, after marking the request failed if it is wrong (see the module)."""
    fault = problem(got, person_ref)
    if fault is None:
        return got
    sli.mark_invalid(fault)
    if fault == WRONG_PATIENT:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if fault == TOO_EARLY:
        got["values"] = None
    return got
