# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""Safety behaviour that was built but not proven (DEV-581): results for the wrong patient or order
(corrections too), a doctor's registration that has run out or been withdrawn, emergency access
without a reason or after it has ended, and an urgent contact nobody has confirmed lately."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.trust import api as trust
from modules.trust.models import (
    Actor,
    CareRelationship,
    EmergencyAccess,
    Organization,
    Qualification,
)
from tests.test_batch9_batch10 import PASSWORD, body, review, sent_row, started
from tests.test_exchange import give_profile, step
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
BIRTH = "1990-04-12"                       # what give_profile records
OTHER = {"patient_birth_date": "1955-01-30"}, {"order_ref": "SOMETHING-ELSE"}


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def known_patient(world):
    """A request whose patient agreed to share their name and date of birth with the lab."""
    _, clinic, lab = world
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    give_profile(clinic, birth=BIRTH)
    return clinic, lab, started(clinic, lab)


def held(clinic):
    return body(clinic.get("exchange/held", subject="ops"))["held"]


def release(clinic, held_id):
    url = f"exchange/held/{held_id}/"
    assert clinic.post(url + "propose", {}, subject="ops").status_code == 200
    done = clinic.post(url + "confirm", {}, subject="boss")
    assert done.status_code == 200, done.content


# ------------------------------------------------------------------ the wrong patient or order
def test_a_result_with_another_date_of_birth_is_held(exchange_world):
    clinic, lab, request_id = known_patient(exchange_world)
    r = step(lab, request_id, "deliver", result_ref="RES-0001", patient_birth_date="1955-01-30")
    assert r.status_code == 200 and body(r)["request"]["held"] is True, r.content
    assert sent_row(clinic, request_id)["state"] == "in_progress"           # reached nobody
    (one,) = held(clinic)
    assert one["reason"] == "patient_mismatch"


def test_a_result_with_the_right_date_of_birth_is_filed(exchange_world):
    clinic, lab, request_id = known_patient(exchange_world)
    r = step(lab, request_id, "deliver", result_ref="RES-0001", patient_birth_date=BIRTH)
    assert r.status_code == 200 and not body(r)["request"].get("held")


@pytest.mark.parametrize("wrong", OTHER)
def test_a_correction_for_another_patient_or_order_is_held_and_changes_nothing(
        exchange_world, wrong):
    clinic, lab, request_id = known_patient(exchange_world)
    step(lab, request_id, "deliver", result_ref="RES-0001", summary="Right", flag="normal")
    assert review(clinic, request_id).status_code == 200
    r = step(lab, request_id, "correct", result_ref="RES-0001", summary="Someone else",
             flag="critical", **wrong)
    assert r.status_code == 200 and body(r)["request"]["held"] is True, r.content
    row = sent_row(clinic, request_id)
    assert row["state"] == "reviewed" and row["result_version"] == 1        # untouched
    assert not row["needs_rereview"] and row["result_flag"] == "normal"
    (one,) = held(clinic)
    assert one["reason"] in ("patient_mismatch", "order_mismatch")


def test_a_held_correction_released_by_two_people_is_filed_as_a_correction(exchange_world):
    clinic, lab, request_id = known_patient(exchange_world)
    step(lab, request_id, "deliver", result_ref="RES-0001", summary="First", flag="normal")
    assert review(clinic, request_id).status_code == 200
    step(lab, request_id, "correct", result_ref="RES-0001", summary="Second", flag="abnormal",
         correction="amended", order_ref="SOMETHING-ELSE")
    (one,) = held(clinic)
    release(clinic, one["id"])
    row = sent_row(clinic, request_id)
    assert row["state"] == "result_available" and row["result_version"] == 2
    assert row["needs_rereview"] is True and row["result_flag"] == "abnormal"


# ------------------------------------------------------------------ a doctor's registration
def registration(clinic, **over):
    with tenant_transaction(clinic.clinic.ctx):
        return Qualification.objects.create(
            actor=Actor.objects.get(public_id=clinic.doc), kind="registration", title="GMC",
            issuer="GMC", added_by_ref="system", cell_id=clinic.clinic.ctx.cell_id,
            tenant_id=clinic.clinic.ctx.tenant_id,
            **{"status": "verified", "expires_on": dt.date.today() + dt.timedelta(days=90),
               **over})


@pytest.mark.parametrize("lapsed", [
    {"expires_on": dt.date.today() - dt.timedelta(days=1)}, {"status": "withdrawn"}],
    ids=["expired", "withdrawn"])
def test_a_registration_that_lapses_after_the_result_arrived_blocks_the_review(
        exchange_world, lapsed):
    clinic, lab, request_id = known_patient(exchange_world)
    assert clinic.post("staff/settings", {"privileges_enforced": True},
                       subject="boss").status_code == 200
    mine = registration(clinic)                                  # in force when it was asked for
    step(lab, request_id, "deliver", result_ref="RES-0001")
    with tenant_transaction(clinic.clinic.ctx):
        Qualification.objects.filter(pk=mine.pk).update(**lapsed)
    refused = review(clinic, request_id)
    assert refused.status_code == 403 and "credentials" in body(refused).get("fields", [])
    assert sent_row(clinic, request_id)["state"] == "result_available"


# ------------------------------------------------------------------ emergency access
def emergency(world, **over):
    _, clinic, _ = world
    give_profile(clinic, birth=BIRTH)
    with tenant_transaction(clinic.clinic.ctx):
        trust.set_password(clinic.doc2, login="doc2@example.org", password=PASSWORD, by="system")
    ask = {"person": clinic.person, "reason": "unconscious", "note": "Brought in unresponsive",
           "password": PASSWORD, **over}
    return clinic, clinic.post("clinician/emergency-access", ask, subject="doc2")


@pytest.mark.parametrize("reason", ["", "curious", None])
def test_emergency_access_without_a_listed_reason_is_refused(exchange_world, reason):
    clinic, r = emergency(exchange_world, reason=reason)
    assert r.status_code == 422 and "reason" in body(r).get("fields", []), r.content
    with tenant_transaction(clinic.clinic.ctx):
        assert not CareRelationship.objects.filter(actor__public_id=clinic.doc2,
                                                   basis="emergency").exists()


def test_once_emergency_access_has_ended_nothing_more_can_be_done(exchange_world):
    clinic, r = emergency(exchange_world)
    assert r.status_code == 201, r.content
    plans = f"clinician/patients/{clinic.person}/care-plans"
    assert clinic.get(plans, subject="doc2").status_code == 200
    with tenant_transaction(clinic.clinic.ctx):                  # the hour has passed
        CareRelationship.objects.filter(actor__public_id=clinic.doc2).update(
            valid_from=utc_now() - dt.timedelta(hours=2),
            valid_until=utc_now() - dt.timedelta(minutes=1))
    assert clinic.get(plans, subject="doc2").status_code == 403
    assert clinic.post(plans, {"title": "Follow up", "goals": "Walk daily"},
                       subject="doc2").status_code == 403


def test_after_the_hour_a_doctor_opens_a_fresh_access_with_a_reason_and_the_password(
        exchange_world):
    """GHE-06 AT-35 (DEV-678): the hour ran out before the doctor acted. Nothing carries over:
    they open a new access, again with a reason and their password, and it is a second use for the
    administrator to review. The answer says when each one ends."""
    clinic, first = emergency(exchange_world)
    assert first.status_code == 201, first.content
    assert body(first)["access"]["expires_at"]
    plans = f"clinician/patients/{clinic.person}/care-plans"
    with tenant_transaction(clinic.clinic.ctx):
        CareRelationship.objects.filter(actor__public_id=clinic.doc2).update(
            valid_from=utc_now() - dt.timedelta(hours=2),
            valid_until=utc_now() - dt.timedelta(minutes=1))
        EmergencyAccess.objects.filter(actor_ref=clinic.doc2).update(
            expires_at=utc_now() - dt.timedelta(minutes=1))
    assert clinic.get(plans, subject="doc2").status_code == 403
    ask = {"person": clinic.person, "reason": "unconscious", "note": "Still unresponsive"}
    assert clinic.post("clinician/emergency-access", ask, subject="doc2").status_code == 422
    again = clinic.post("clinician/emergency-access", {**ask, "password": PASSWORD},
                        subject="doc2")
    assert again.status_code == 201, again.content
    assert clinic.get(plans, subject="doc2").status_code == 200
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    uses = body(clinic.get("staff/emergency-access", subject="boss"))["uses"]
    assert len(uses) == 2 and sum(u["active"] for u in uses) == 1


# ------------------------------------------------------------------ the urgent contact
def test_the_dashboard_says_when_the_urgent_contact_is_missing_or_not_confirmed_lately(
        exchange_world):
    _, clinic, _ = exchange_world
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")

    def contact():
        return body(clinic.get("staff/dashboard", subject="ops"))["urgent_contact"]

    assert contact()["stale"] is True and contact()["contact"] == ""
    saved = clinic.post("staff/settings", {"urgent_contact": "Duty pager 4411"}, subject="boss")
    assert saved.status_code == 200, saved.content
    assert contact()["stale"] is False
    with tenant_transaction(clinic.clinic.ctx):
        Organization.objects.filter(public_id=clinic.clinic.org).update(
            urgent_contact_confirmed_at=utc_now() - dt.timedelta(days=31))
    assert contact()["stale"] is True and contact()["contact"] == "Duty pager 4411"


# ------------------------------------------------------------------ releasing a held critical one
@pytest.mark.parametrize("step_name", ["deliver", "correct"])
def test_releasing_a_held_critical_result_alerts_the_person_who_ordered_it(
        exchange_world, step_name):
    clinic, lab, request_id = known_patient(exchange_world)

    def unreached():                      # nobody here has a confirmed email, so an alert shows up
        return body(clinic.get("staff/dashboard", subject="ops"))["attention"]["urgent_unreached"]

    if step_name == "correct":
        step(lab, request_id, "deliver", result_ref="RES-0001", summary="Fine", flag="normal")
    step(lab, request_id, step_name, result_ref="RES-0001", summary="Potassium 6.8",
         flag="critical", order_ref="SOMETHING-ELSE")
    assert unreached() == 0                             # held: nobody is told
    (one,) = held(clinic)
    assert one["is_correction"] is (step_name == "correct")
    release(clinic, one["id"])
    assert unreached() == 1                             # released: the alert goes out
