# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""DEV-757 (T-59, the lead's answer to DEV-606): the second chase. A CRITICAL result still
unreviewed an hour after the first chase goes to the clinic's administrators (and the doctors on
duty for that partner), not only to the person who ordered it. Once per version."""

from __future__ import annotations

from datetime import timedelta

import pytest

from foundation.cell_context import tenant_transaction
from modules.exchange import jobs
from modules.exchange.models import (
    CRITICAL_ESCALATE_MINUTES,
    CRITICAL_REMIND_MINUTES,
    ExchangeRequest,
)
from modules.trust import api as trust_api
from tests.test_exchange import (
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


def _age(platform, request_id: str, field: str, minutes: int) -> None:
    with tenant_transaction(platform.ctx):
        row = ExchangeRequest.objects.get(public_id=request_id)
        setattr(row, field, getattr(row, field) - timedelta(minutes=minutes))
        row.save(update_fields=[field])


def _chased(platform, request_id: str) -> None:
    _age(platform, request_id, "result_at", CRITICAL_REMIND_MINUTES + 1)
    assert jobs.chase_critical_all() == 1


def _boss(clinic) -> str:
    boss = clinic.login("boss", trust_api.ActorType.FACILITY_USER, "R13")
    give_email(clinic, boss, "boss@clinic.test")
    return boss


def test_an_hour_after_the_first_chase_the_administrators_are_told(world):
    platform, clinic, lab = world
    give_email(clinic, clinic.desk, "desk@clinic.test")
    _boss(clinic)
    request_id = delivered_with(clinic, lab, "critical")
    _chased(platform, request_id)
    assert CRITICAL_ESCALATE_MINUTES == 60 and jobs.escalate_critical_all() == 0   # too early

    _age(platform, request_id, "critical_reminded_at", 61)
    assert jobs.escalate_critical_all() == 1 and jobs.escalate_critical_all() == 0  # once only
    [mail] = mails("critical_result_escalated")
    assert mail.to_address == "boss@clinic.test"                # not the orderer again
    assert "Haemoglobin" not in mail.subject + mail.body        # no result values
    hist = body(clinic.get(f"exchange/requests/{request_id}/history", subject="ops"))["history"]
    assert hist[-1]["what"] == "critical_escalated"


def test_a_reviewed_result_is_never_escalated(world):
    platform, clinic, lab = world
    _boss(clinic)
    request_id = delivered_with(clinic, lab, "critical")
    _chased(platform, request_id)
    assert review_result(clinic, request_id, subject="doc").status_code == 200
    _age(platform, request_id, "critical_reminded_at", 120)
    assert jobs.escalate_critical_all() == 0
    assert mails("critical_result_escalated") == []


def test_a_correction_starts_both_chases_again(world):
    platform, clinic, lab = world
    _boss(clinic)
    request_id = delivered_with(clinic, lab, "critical")
    _chased(platform, request_id)
    _age(platform, request_id, "critical_reminded_at", 61)
    assert jobs.escalate_critical_all() == 1
    assert correct(lab, request_id, flag="critical", summary="Potassium 6.9 mmol/L.").status_code \
        == 200
    with tenant_transaction(platform.ctx):
        row = ExchangeRequest.objects.get(public_id=request_id)
        assert row.critical_reminded_at is None and row.critical_escalated_at is None
    assert jobs.escalate_critical_all() == 0                    # version 2: first chase first
    _chased(platform, request_id)
    _age(platform, request_id, "critical_reminded_at", 61)
    assert jobs.escalate_critical_all() == 1


def test_with_nobody_else_to_tell_the_clinic_list_shows_it(world):
    from modules.comms import api as comms

    platform, clinic, lab = world                                # no administrator, no duty rota
    request_id = delivered_with(clinic, lab, "critical")
    _chased(platform, request_id)
    with tenant_transaction(clinic.clinic.ctx):
        before = len(comms.open_urgent_failures())
    _age(platform, request_id, "critical_reminded_at", 61)
    assert jobs.escalate_critical_all() == 1
    with tenant_transaction(clinic.clinic.ctx):
        assert len(comms.open_urgent_failures()) == before + 1


def test_a_failed_alert_keeps_the_mark(world, monkeypatch):
    from modules.comms import api as comms

    platform, clinic, lab = world
    request_id = delivered_with(clinic, lab, "critical")
    _chased(platform, request_id)
    _age(platform, request_id, "critical_reminded_at", 61)

    def broken(*_a, **_k):
        raise RuntimeError("mail down")

    monkeypatch.setattr(comms, "alert_critical_escalation", broken)
    assert jobs.escalate_critical_all() == 1 and jobs.escalate_critical_all() == 0
