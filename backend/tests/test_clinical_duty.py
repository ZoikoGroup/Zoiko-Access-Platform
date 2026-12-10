# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""The duty rota and agreed procedure for critical results (GHE-08 AT20, AT22) and the follow-up
owed after an incident closes (AT54). DEV-593."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.trust import api as trust
from modules.workflow.api import critical_cover
from tests.test_exchange import (
    FAC,
    accepted,
    body,
    give_email,
    mails,
    step,
    world,  # noqa: F401 - a fixture
)
from tests.test_incidents import made
from tests.test_incidents import post as zoiko_post

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
AGREED = "Lab phones the duty doctor; see agreement LA-7."


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def later(**delta):
    return (utc_now() + dt.timedelta(**delta)).isoformat()


def staffed(world):
    _, clinic, lab = world
    clinic.login("boss", FAC, "R13")
    give_email(clinic, clinic.doc, "doc@clinic.test")
    give_email(clinic, clinic.doc2, "duty@clinic.test")
    return clinic, lab


def post(clinic, path, data, subject="boss"):
    return clinic.post(path, data, subject=subject)


def cover(clinic):
    r = clinic.get("staff/critical-cover", subject="boss")
    assert r.status_code == 200, r.content
    return body(r)


def on_duty(clinic):
    r = post(clinic, "staff/critical-cover/shifts", {"doctor": clinic.doc2,
                                                     "ends_at": later(hours=8)})
    assert r.status_code == 201, r.content
    return body(r)["shift"]


def protocol(clinic, lab, **over):
    return post(clinic, "staff/critical-cover/protocols", {
        "partner": lab.tenant_public_id, "agreement": AGREED,
        "review_on": (utc_now() + dt.timedelta(days=90)).date().isoformat(), **over})


def critical(clinic, lab):
    request_id = accepted(clinic, lab)
    r = step(lab, request_id, "deliver", result_ref="RES-1", summary="K 6.9", flag="critical")
    assert r.status_code == 200, r.content


def told(kind):
    return sorted(m.to_address for m in mails(kind))


# ------------------------------------------------------------------ AT22, AT20
def test_no_procedure_can_be_switched_on_with_nobody_on_duty(world):
    clinic, lab = staffed(world)
    r = protocol(clinic, lab)
    assert r.status_code == 422 and "duty_rota" in r.content.decode(), r.content
    assert cover(clinic)["protocols"] == [] and cover(clinic)["covered_now"] is False
    on_duty(clinic)
    assert protocol(clinic, lab).status_code == 201
    assert protocol(clinic, lab).status_code == 409               # one per partner


def test_without_a_procedure_only_the_orderer_is_told(world):
    clinic, lab = staffed(world)
    on_duty(clinic)
    critical(clinic, lab)
    assert told("critical_result_duty") == []


def test_with_a_procedure_the_duty_doctor_is_told_as_well_as_the_orderer(world):
    clinic, lab = staffed(world)
    give_email(clinic, clinic.desk, "desk@clinic.test")
    on_duty(clinic)
    assert protocol(clinic, lab).status_code == 201
    critical(clinic, lab)
    assert told("critical_result") == ["desk@clinic.test"]        # who ordered it: unchanged
    assert told("critical_result_duty") == ["duty@clinic.test"]
    text = mails("critical_result_duty")[0].body
    assert "K 6.9" not in text and clinic.person not in text


def test_a_procedure_past_its_review_day_or_ended_adds_nobody(world):
    clinic, lab = staffed(world)
    shift = on_duty(clinic)
    assert protocol(clinic, lab).status_code == 201
    partner = lab.tenant_public_id
    with tenant_transaction(clinic.clinic.ctx):
        assert critical_cover.duty_for_partner(partner) == [clinic.doc2]
        next_year = FixedClock(utc_now() + dt.timedelta(days=100))
        assert critical_cover.duty_for_partner(partner, next_year) == []
    assert post(clinic, f"staff/critical-cover/shifts/{shift}/end", {}).status_code == 200
    with tenant_transaction(clinic.clinic.ctx):
        assert critical_cover.duty_for_partner(partner) == []     # nobody left on duty
    (found,) = cover(clinic)["protocols"]
    assert post(clinic, f"staff/critical-cover/protocols/{found['id']}/end", {}).status_code == 200
    assert cover(clinic)["protocols"] == []


def test_only_a_doctor_goes_on_the_rota_and_only_an_administrator_sets_it(world):
    clinic, lab = staffed(world)
    r = post(clinic, "staff/critical-cover/shifts", {"doctor": clinic.desk,
                                                     "ends_at": later(hours=1)})
    assert r.status_code == 422
    assert clinic.get("staff/critical-cover", subject="ops").status_code == 403
    assert protocol(clinic, lab, agreement="short").status_code == 422
    assert protocol(clinic, lab, partner="nobody").status_code == 422


# ------------------------------------------------------------------ AT54
def zoiko(world):
    platform, _, _ = world
    platform.sam = platform.staff("zsam", "R11")
    platform.iyer = platform.staff("ziyer", "R12")
    return platform


def staff_post(platform, path, data, subject="zsam"):
    return zoiko_post(platform, path, data, subject)


def follow(platform, ref, data, subject):
    return staff_post(platform, f"platform/incidents/{ref}/follow-up", data, subject)


def test_closing_a_serious_incident_owes_a_follow_up_that_holds_releases_when_late(world):
    platform = zoiko(world)
    ref = made(platform, subject="zsam", severity="sev1")
    early = follow(platform, ref, {"note": "Nothing further found."}, "ziyer")
    assert early.status_code == 409                               # not closed yet
    r = staff_post(platform, f"platform/incidents/{ref}/resolve", {
        "resolution": "Fixed.", "restoration_notice": "All customers were told it is back."})
    assert r.status_code == 200, r.content
    due = body(r)["incident"]["followup_due_on"]
    assert due == (utc_now().date() + dt.timedelta(days=30)).isoformat()
    with tenant_transaction(platform.ctx):
        assert trust.serious_incident_summary()["followups_overdue"] == 0
        month_on = FixedClock(utc_now() + dt.timedelta(days=32))
        assert trust.serious_incident_summary(month_on)["followups_overdue"] == 1
    data = {"note": "Checked the next 20 results: all correct."}
    assert follow(platform, ref, data, "zsam").status_code == 403
    assert follow(platform, ref, data, "ziyer").status_code == 200
    with tenant_transaction(platform.ctx):
        assert trust.serious_incident_summary(month_on)["followups_overdue"] == 0
