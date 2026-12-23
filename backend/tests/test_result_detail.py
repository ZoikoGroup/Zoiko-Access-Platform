"""One result for the patient, with where it came from (URL architecture
/portal/patient/results/{id}, "authorized source-linked result detail"; DEV-441)."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from tests.test_exchange import (
    _reviewed_with_values,
    accepted,
    body,
    correct,
    made,
    step,
)
from tests.test_exchange import dev_login as dev_login  # noqa: F401  (the fixture)
from tests.test_exchange import world as world  # noqa: F401  (the fixture)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def detail(clinic, request_id, subject="pat"):
    return clinic.get(f"exchange/mine/{request_id}", subject=subject)


def test_a_reviewed_result_says_who_asked_who_sent_it_and_who_reviewed_it(world):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=30)
    r = detail(clinic, request_id)
    assert r.status_code == 200, r.content
    got = body(r)["result"]
    assert got["source"] == lab.tenant_name and got["ordered_by"]
    assert got["state"] == "reviewed" and got["reviewed_at"] and got["reviewed_by"]
    assert [v["version"] for v in got["versions"]] == [1] and got["versions"][0]["current"]
    assert got["values"][0]["name"] == "Haemoglobin"          # the first of test_exchange.VALUES
    for hidden in ("person", "summary", "result_ref", "subject_token", "reviewed_by_ref"):
        assert hidden not in got
    assert "Clinician-only" not in r.content.decode() and "RES-0042" not in r.content.decode()


def test_values_are_left_out_until_the_patient_may_see_them(world):
    _, clinic, lab = world
    early = _reviewed_with_values(clinic, lab, hours_ago=2)          # inside the day
    got = body(detail(clinic, early))["result"]
    assert got["values"] is None and got["values_ready"] is False
    waiting = made(clinic, lab)                                       # nothing back yet
    got = body(detail(clinic, waiting))["result"]
    assert got["versions"] == [] and got["values"] is None and got["state"] == "requested"


def test_a_correction_is_listed_and_waits_for_review_again(world):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=30)
    correct(lab, request_id, values=[{"name": "Haemoglobin", "value": 131}])
    got = body(detail(clinic, request_id))["result"]
    assert [v["version"] for v in got["versions"]] == [1, 2]
    assert got["versions"][-1]["current"] and got["versions"][-1]["correction"]
    assert got["values"] is None                                      # version 2 not reviewed


def test_nobody_else_sees_it(world):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=30)
    assert detail(clinic, request_id, subject="ops").status_code in (403, 404)
    assert detail(clinic, "NoSuchRequest00000000").status_code == 404
    assert lab.call("get", f"exchange/mine/{request_id}").status_code in (403, 404)


def test_reading_values_here_is_audited_like_the_values_page(world):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=30)
    detail(clinic, request_id)
    from modules.trust import api as trust_api

    platform = next(t for t in trust_api.list_tenants() if t["type"] == "platform")
    with tenant_transaction(trust_api.context_for(platform["public_id"])):
        assert AuditEvent.objects.filter(action="exchange.values_read_by_patient",
                                         object_ref=request_id).count() == 1


def test_a_result_still_in_progress_shows_how_far_it_has_got(world):
    _, clinic, lab = world
    request_id = accepted(clinic, lab)
    step(lab, request_id, "start")
    got = body(detail(clinic, request_id))["result"]
    assert got["state"] == "in_progress" and got["source"] == lab.tenant_name


def test_a_report_without_values_says_so_and_never_shows_the_report(world):
    """An X-ray or scan report has no measured values (DEV-806): the patient is told that, instead
    of being told to wait for values that will never come. The summary stays clinicians' only."""
    _, clinic, lab = world
    xray = accepted(clinic, lab)
    assert body(detail(clinic, xray))["result"]["has_values"] is False      # nothing back yet
    step(lab, xray, "deliver", result_ref="RES-XR01", flag="abnormal",
         summary="Clinician-only fracture wording.")
    r = detail(clinic, xray)
    got = body(r)["result"]
    assert got["has_values"] is False and got["values"] is None and got["result_at"]
    assert "fracture" not in r.content.decode()
    with_values = _reviewed_with_values(clinic, lab, hours_ago=2)
    assert body(detail(clinic, with_values))["result"]["has_values"] is True


# ------------------------------------------------- the doctor's message for the patient (DEV-811)
MESSAGE = "Your X-ray shows a small crack in the shin bone.\nIt heals with rest and the cast."


def backdate_review(request_id, hours):
    from datetime import timedelta

    from modules.exchange.models import ExchangeRequest
    from modules.trust import api as trust_api

    platform = next(t for t in trust_api.list_tenants() if t["type"] == "platform")
    with tenant_transaction(trust_api.context_for(platform["public_id"])):
        row = ExchangeRequest.objects.get(public_id=request_id)
        assert row.reviewed_at is not None                 # only a reviewed request is moved back
        row.reviewed_at = row.reviewed_at - timedelta(hours=hours)
        row.save(update_fields=["reviewed_at"])


def reviewed_report(clinic, lab, **extra):
    xray = accepted(clinic, lab)
    assert step(lab, xray, "deliver", result_ref="RES-XR02", flag="abnormal",
                summary="Clinician-only wording.").status_code == 200
    r = clinic.post(f"exchange/requests/{xray}/review", {"version": 1, **extra}, subject="doc")
    return xray, r


def test_the_doctors_message_reaches_the_patient_a_day_after_review_even_without_values(world):
    _, clinic, lab = world
    xray, r = reviewed_report(clinic, lab, message=MESSAGE)
    assert r.status_code == 200, r.content
    seen = body(clinic.get(f"exchange/requests/{xray}/result", subject="doc"))["result"]
    assert seen["patient_message"] == MESSAGE                    # the doctor sees what they wrote
    assert body(detail(clinic, xray))["result"]["doctor_message"] is None   # not within the day
    backdate_review(xray, 25)
    got = body(detail(clinic, xray))["result"]
    assert got["doctor_message"] == MESSAGE and got["values"] is None
    assert "Clinician-only" not in str(got)


def test_no_message_is_none_and_a_correction_hides_the_old_one(world):
    _, clinic, lab = world
    xray, _ = reviewed_report(clinic, lab)
    backdate_review(xray, 25)
    assert body(detail(clinic, xray))["result"]["doctor_message"] is None
    told, _ = reviewed_report(clinic, lab, message=MESSAGE)
    backdate_review(told, 25)
    correct(lab, told, summary="A corrected report.")
    assert body(detail(clinic, told))["result"]["doctor_message"] is None   # about version 1


@pytest.mark.parametrize("bad", ["x" * 501, "bad\x00text", 42, ["a"]])
def test_a_bad_message_is_refused_and_nothing_is_reviewed(world, bad):
    _, clinic, lab = world
    xray, r = reviewed_report(clinic, lab, message=bad)
    assert r.status_code == 422 and "message" in r.content.decode()
    assert body(detail(clinic, xray))["result"]["state"] != "reviewed"


def test_the_message_is_stored_only_as_ciphertext(world):
    from django.db import connection

    _, clinic, lab = world
    reviewed_report(clinic, lab, message=MESSAGE)
    with connection.cursor() as cur:
        cur.execute("select patient_message_enc from exchange_exchangerequest")
        stored = " ".join(row[0] for row in cur.fetchall())
    assert stored and "crack" not in stored


# ------------------------------------------- one patient's requests, for the episode view (DEV-814)
def test_the_request_list_can_be_narrowed_to_one_patient(world):
    _, clinic, lab = world
    request_id = made(clinic, lab)
    for who in ("doc", "ops"):
        mine = body(clinic.get(f"exchange/requests?patient={clinic.person}", subject=who))
        assert [r["id"] for r in mine["requests"]] == [request_id], who
    other = body(clinic.get("exchange/requests?patient=NoSuchPerson0000000000", subject="doc"))
    assert other["requests"] == []                     # a doctor only ever sees their patients
