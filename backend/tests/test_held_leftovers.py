# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""Held results never pile up or linger (DEV-584): a resend adds nothing, a changed one replaces
the older entry, and once the request moves on, what was held for it can no longer be released."""
import pytest

from tests.test_batch9_batch10 import body, review, sent_row
from tests.test_exchange import agree, step
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture
from tests.test_safety_gaps import held, known_patient, release

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
WRONG = {"order_ref": "SOMETHING-ELSE"}


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def closed(clinic):
    return body(clinic.get("exchange/held", subject="ops"))["closed"]


def deliver(lab, request_id, ref="RES-0001", **extra):
    r = step(lab, request_id, "deliver", result_ref=ref, **extra)
    assert r.status_code == 200, r.content
    return body(r)["request"]


def correct(lab, request_id, summary, **extra):
    r = step(lab, request_id, "correct", result_ref="RES-0001", summary=summary,
             flag="normal", **extra)
    assert r.status_code == 200, r.content
    return body(r)["request"]


def cannot_release(clinic, held_id):
    for name, who in (("propose", "ops"), ("confirm", "boss")):
        r = clinic.post(f"exchange/held/{held_id}/{name}", {}, subject=who)
        assert r.status_code == 409, r.content


def test_the_same_held_result_sent_again_adds_nothing(exchange_world):
    clinic, lab, request_id = known_patient(exchange_world)
    assert deliver(lab, request_id, **WRONG)["held"] is True
    (first,) = held(clinic)
    assert deliver(lab, request_id, **WRONG)["held"] is True
    (one,) = held(clinic)
    assert one["id"] == first["id"] and one["replaces"] == 0 and closed(clinic) == []


def test_a_changed_held_result_replaces_the_older_one(exchange_world):
    clinic, lab, request_id = known_patient(exchange_world)
    deliver(lab, request_id, **WRONG)
    (old,) = held(clinic)
    assert clinic.post(f"exchange/held/{old['id']}/propose", {}, subject="ops").status_code == 200
    deliver(lab, request_id, ref="RES-0002", **WRONG)
    (new,) = held(clinic)
    assert new["id"] != old["id"] and new["status"] == "held" and new["replaces"] == 1
    cannot_release(clinic, old["id"])          # the proposal was about something else
    assert sent_row(clinic, request_id)["state"] == "in_progress"
    assert closed(clinic) == []                # replaced ones are counted, not listed


def test_a_matching_result_closes_what_was_held(exchange_world):
    clinic, lab, request_id = known_patient(exchange_world)
    deliver(lab, request_id, **WRONG)
    (old,) = held(clinic)
    done = deliver(lab, request_id, ref="RES-0002")
    assert done["state"] == "result_available" and done["last_held"] is None
    assert held(clinic) == []
    (gone,) = closed(clinic)
    assert gone["id"] == old["id"] and gone["why"] == "delivered"
    cannot_release(clinic, old["id"])


def test_an_older_held_correction_cannot_overwrite_a_newer_one(exchange_world):
    clinic, lab, request_id = known_patient(exchange_world)
    deliver(lab, request_id, summary="First", flag="normal")
    correct(lab, request_id, "Wrong patient", **WRONG)
    (old,) = held(clinic)
    correct(lab, request_id, "The right correction")
    assert held(clinic) == [] and closed(clinic)[0]["why"] == "delivered"
    cannot_release(clinic, old["id"])
    assert sent_row(clinic, request_id)["result_version"] == 2


def test_releasing_one_closes_nothing_it_should_not_and_counts_as_released(exchange_world):
    clinic, lab, request_id = known_patient(exchange_world)
    deliver(lab, request_id, **WRONG)
    (one,) = held(clinic)
    release(clinic, one["id"])
    assert held(clinic) == [] and closed(clinic) == []
    assert sent_row(clinic, request_id)["state"] == "result_available"


def test_withdrawing_the_report_closes_a_held_correction(exchange_world):
    clinic, lab, request_id = known_patient(exchange_world)
    deliver(lab, request_id, summary="First", flag="normal")
    assert review(clinic, request_id).status_code == 200
    correct(lab, request_id, "Wrong patient", **WRONG)
    (old,) = held(clinic)
    assert step(lab, request_id, "withdraw", note="Sample was mixed up").status_code == 200
    assert held(clinic) == [] and closed(clinic)[0]["why"] == "withdrawn"
    cannot_release(clinic, old["id"])


@pytest.mark.parametrize("how", ["clinic", "patient"])
def test_cancelling_the_request_closes_what_was_held(exchange_world, how):
    clinic, lab, request_id = known_patient(exchange_world)
    deliver(lab, request_id, **WRONG)
    (old,) = held(clinic)
    if how == "clinic":
        r = clinic.post(f"exchange/requests/{request_id}/cancel", {}, subject="ops")
    else:
        r = agree(clinic, request_id, "withdraw")
    assert r.status_code == 200, r.content
    assert held(clinic) == [] and closed(clinic)[0]["why"] == "cancelled"
    cannot_release(clinic, old["id"])


def test_a_late_copy_of_a_replaced_correction_waits_for_a_person(exchange_world):
    """GHE-13 T-37: it does not undo the newer correction by arriving after it."""
    clinic, lab, request_id = known_patient(exchange_world)
    deliver(lab, request_id, summary="First", flag="normal")
    correct(lab, request_id, "Second")
    correct(lab, request_id, "Third")
    late = correct(lab, request_id, "Second")
    assert late["held"] is True and late["result_version"] == 3
    (one,) = held(clinic)
    assert one["reason"] == "older_version" and one["is_correction"] is True
    release(clinic, one["id"])                      # two people say it really is the newest
    assert sent_row(clinic, request_id)["result_version"] == 4
