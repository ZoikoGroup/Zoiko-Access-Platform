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
