"""A critical result nobody has reviewed is reminded about once (GHE-13 T-59): two hours after it
arrived, to the person who ordered it, by the same routes as the first alert; never for a result
that was reviewed, withdrawn, rated normal or already reminded."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.comms import api as comms
from modules.exchange.models import ExchangeRequest
from modules.exchange.services import CRITICAL_REMIND_AFTER
from tests import test_exchange as base
from tests.test_exchange import SUMMARY, accepted, give_email, mails, step

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

world = base.world


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def later(extra=5):
    return FixedClock(utc_now() + CRITICAL_REMIND_AFTER + dt.timedelta(minutes=extra))


def critical(world, flag="critical", ref="RES-0050"):
    _, clinic, lab = world
    give_email(clinic, clinic.desk, "desk@clinic.test")
    request_id = accepted(clinic, lab)
    assert step(lab, request_id, "deliver", result_ref=ref, summary=SUMMARY,
                flag=flag).status_code == 200
    return request_id


def row_of(world, request_id):
    with tenant_transaction(world[0].ctx):
        return ExchangeRequest.objects.get(public_id=request_id)


def test_a_critical_result_still_unreviewed_after_two_hours_is_reminded_once(world):
    request_id = critical(world)
    assert len(mails("critical_result")) == 1 and mails("critical_result_reminder") == []
    soon = FixedClock(utc_now() + CRITICAL_REMIND_AFTER - dt.timedelta(minutes=5))
    assert comms.remind_unreviewed_critical(soon) == 0                       # not yet
    assert comms.remind_unreviewed_critical(later()) == 1
    assert comms.remind_unreviewed_critical(later()) == 0                    # once
    reminders = mails("critical_result_reminder")
    assert len(reminders) == 1 and reminders[0].to_address == "desk@clinic.test"
    assert "Haemoglobin" not in reminders[0].subject + reminders[0].body
    assert len(mails("critical_result")) == 1                               # the first alert stands
    assert row_of(world, request_id).critical_reminded_at is not None


def test_a_reviewed_withdrawn_or_held_result_is_not_reminded(world):
    request_id = critical(world)
    with tenant_transaction(world[0].ctx):
        ExchangeRequest.objects.filter(public_id=request_id).update(state="reviewed")
    assert comms.remind_unreviewed_critical(later()) == 0
    with tenant_transaction(world[0].ctx):
        ExchangeRequest.objects.filter(public_id=request_id).update(
            state="result_available", on_hold_at=utc_now())
    assert comms.remind_unreviewed_critical(later()) == 0
    with tenant_transaction(world[0].ctx):
        ExchangeRequest.objects.filter(public_id=request_id).update(
            on_hold_at=None, withdrawn_at=utc_now())
    assert comms.remind_unreviewed_critical(later()) == 0
    assert mails("critical_result_reminder") == []


def test_a_result_rated_normal_is_never_reminded(world):
    critical(world, flag="normal")
    assert comms.remind_unreviewed_critical(later(60 * 24)) == 0
    assert mails("critical_result_reminder") == []


def test_with_no_confirmed_address_the_reminder_is_marked_and_the_clinic_is_told(world):
    _, clinic, lab = world
    request_id = accepted(clinic, lab)                      # nobody has a confirmed address
    assert step(lab, request_id, "deliver", result_ref="RES-0051", summary=SUMMARY,
                flag="critical").status_code == 200
    assert comms.remind_unreviewed_critical(later()) == 1
    assert mails("critical_result_reminder") == []
    with tenant_transaction(clinic.clinic.ctx):
        assert comms.open_urgent_failures()                 # the clinic is told to reach them
    assert row_of(world, request_id).critical_reminded_at is not None


def test_the_clinic_sees_the_reminder_was_sent(world):
    _, clinic, _ = world
    request_id = critical(world)
    assert comms.remind_unreviewed_critical(later()) == 1
    sent = base.body(clinic.get("exchange/requests", subject="doc"))["requests"]
    mine = next(r for r in sent if r["id"] == request_id)
    assert mine["critical_reminded_at"]
