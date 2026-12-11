# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""T-59 (DEV-606): a CRITICAL result nobody has reviewed is chased, through our own channels.

An hour after it arrived, the person who ordered it is alerted again (once per version), the
request says so on the clinic's list and the doctor's page, and the clinic's home screen counts it
until a doctor reviews it. A partner's own message never stands in for that alert.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from foundation.cell_context import tenant_transaction
from modules.exchange import jobs
from modules.exchange.models import CRITICAL_REMIND_MINUTES, ExchangeRequest
from tests.test_exchange import (
    accepted,
    body,
    correct,
    delivered_with,
    dev_login,  # noqa: F401 - a fixture
    give_email,
    mails,
    review_result,
    world,  # noqa: F401 - a fixture
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def _age(platform, request_id: str, minutes: int) -> None:
    with tenant_transaction(platform.ctx):
        row = ExchangeRequest.objects.get(public_id=request_id)
        assert row.result_at is not None
        row.result_at = row.result_at - timedelta(minutes=minutes)
        row.save(update_fields=["result_at"])


def _row(clinic, request_id: str) -> dict:
    rows = body(clinic.get("exchange/requests", subject="ops"))["requests"]
    return next(r for r in rows if r["id"] == request_id)


def _overdue(clinic) -> int:
    return body(clinic.get("staff/dashboard", subject="ops"))["attention"][
        "partner_critical_overdue"]


def test_an_unreviewed_critical_result_is_chased_once_after_an_hour(world):
    platform, clinic, lab = world
    give_email(clinic, clinic.desk, "desk@clinic.test")
    request_id = delivered_with(clinic, lab, "critical")
    assert len(mails("critical_result")) == 1                      # the first alert
    assert CRITICAL_REMIND_MINUTES == 60 and jobs.chase_critical_all() == 0   # too early
    assert _row(clinic, request_id)["critical_overdue"] is False and _overdue(clinic) == 0

    _age(platform, request_id, 61)
    assert jobs.chase_critical_all() == 1 and jobs.chase_critical_all() == 0  # once only
    assert len(mails("critical_result")) == 2                      # alerted again
    assert _row(clinic, request_id)["critical_overdue"] is True and _overdue(clinic) == 1
    hist = body(clinic.get(f"exchange/requests/{request_id}/history", subject="ops"))["history"]
    assert hist[-1]["what"] == "critical_reminder"

    assert review_result(clinic, request_id, subject="doc").status_code == 200
    assert _row(clinic, request_id)["critical_overdue"] is False and _overdue(clinic) == 0


def test_a_reviewed_or_not_critical_result_is_never_chased(world):
    platform, clinic, lab = world
    reviewed = delivered_with(clinic, lab, "critical")
    assert review_result(clinic, reviewed, subject="doc").status_code == 200
    abnormal = delivered_with(clinic, lab, "abnormal", token="ORD-0051")
    pending = accepted(clinic, lab, token="ORD-0052")              # no result yet
    for request_id in (reviewed, abnormal):
        _age(platform, request_id, 120)
    assert jobs.chase_critical_all() == 0
    assert _row(clinic, pending)["critical_overdue"] is False


def test_a_correction_starts_a_new_clock(world):
    platform, clinic, lab = world
    request_id = delivered_with(clinic, lab, "critical")
    _age(platform, request_id, 61)
    assert jobs.chase_critical_all() == 1
    assert correct(lab, request_id, flag="critical", summary="Potassium 6.9 mmol/L.").status_code \
        == 200
    assert _row(clinic, request_id)["critical_overdue"] is False   # the new version: not yet due
    assert jobs.chase_critical_all() == 0
    _age(platform, request_id, 61)
    assert jobs.chase_critical_all() == 1                          # chased again for version 2


def test_a_failed_alert_still_leaves_it_overdue_for_staff(world, monkeypatch):
    from modules.comms import api as comms

    platform, clinic, lab = world
    request_id = delivered_with(clinic, lab, "critical")
    _age(platform, request_id, 61)

    def broken(*_a, **_k):
        raise RuntimeError("mail down")

    monkeypatch.setattr(comms, "alert_critical_result", broken)
    assert jobs.chase_critical_all() == 1
    assert _overdue(clinic) == 1
