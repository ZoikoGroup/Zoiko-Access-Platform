# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""A held message from a lab's system is never applied once its order has moved on (DEV-585): not
by the hourly retry, not when a code mapping is approved and not when staff try it again."""
import json

import pytest

from modules.integration.jobs_retry import retry_all_tenants
from tests.test_exchange import (
    _approve_mapping,
    _fhir_partner,
    _report,
    accepted,
    body,
    result,
    step,
    world,  # noqa: F401 - a fixture
)
from tests.test_fhir_api import send_fhir

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def local(report: bytes) -> bytes:
    """The same report in the lab's own code: held until somebody approves a mapping."""
    data = json.loads(report)
    data["code"] = {"coding": [{"system": "http://loinc.org", "code": "57021-8",
                                "display": "CBC W Auto Differential panel"}]}
    return json.dumps(data).encode()


def setup(world):
    platform, clinic, lab = world
    sender = _fhir_partner(world)
    return platform, clinic, lab, sender, accepted(clinic, lab)


def send(sender, report, delivery, held):
    r = send_fhir(sender, report, delivery)
    assert r.status_code == 202 and r.json()["quarantined"] is held, r.content
    return r.json().get("id")


def approve(platform):
    _approve_mapping(platform, "http://loinc.org", "57021-8", "26604007")


def filed(clinic, request_id):
    got = body(result(clinic, request_id))["result"]
    return got["version"], got["summary"]


def row(clinic, held_id):
    items = clinic.get("staff/fhir/quarantine", subject="boss").json()["items"]
    return next(i for i in items if i["public_id"] == held_id)


def older_correction_held_then_a_newer_one_filed(world):
    platform, clinic, lab, sender, request_id = setup(world)
    send(sender, _report(request_id, text="First."), "ood-0001", held=False)
    old = send(sender, local(_report(request_id, "rep-902", "corrected", text="Older.")),
               "ood-0002", held=True)
    send(sender, _report(request_id, "rep-903", "corrected", text="Newest."), "ood-0003",
         held=False)
    return platform, clinic, request_id, old


def test_the_automatic_retry_never_puts_an_older_correction_over_a_newer_one(world):
    platform, clinic, request_id, old = older_correction_held_then_a_newer_one_filed(world)
    approve(platform)
    assert retry_all_tenants() == 0
    assert filed(clinic, request_id) == (2, "Newest.")
    assert (row(clinic, old)["state"], row(clinic, old)["decision_note"]) == (
        "superseded", "newer_result")


def test_staff_trying_it_again_cannot_either(world):
    _, clinic, request_id, old = older_correction_held_then_a_newer_one_filed(world)
    done = clinic.post(f"staff/fhir/quarantine/{old}/retry", {}, subject="boss")
    assert done.status_code == 200 and done.json()["item"]["state"] == "superseded", done.content
    assert filed(clinic, request_id) == (2, "Newest.")
    assert clinic.post(f"staff/fhir/quarantine/{old}/retry", {},
                       subject="boss").status_code == 409


def test_a_result_delivered_in_the_partner_app_also_counts_as_newer(world):
    platform, clinic, lab, sender, request_id = setup(world)
    old = send(sender, local(_report(request_id, text="Older.")), "ood-0011", held=True)
    assert step(lab, request_id, "deliver", result_ref="RES-0001", summary="Newest.",
                flag="normal").status_code == 200
    approve(platform)
    assert retry_all_tenants() == 0
    assert filed(clinic, request_id) == (1, "Newest.")
    assert row(clinic, old)["state"] == "superseded"


def test_a_held_correction_never_brings_back_a_withdrawn_report(world):
    platform, clinic, lab, sender, request_id = setup(world)
    send(sender, _report(request_id, text="First."), "ood-0021", held=False)
    old = send(sender, local(_report(request_id, "rep-902", "corrected", text="Older.")),
               "ood-0022", held=True)
    assert step(lab, request_id, "withdraw", note="Sample was mixed up").status_code == 200
    approve(platform)
    assert retry_all_tenants() == 0
    assert (row(clinic, old)["state"], row(clinic, old)["decision_note"]) == (
        "superseded", "withdrawn")
    rows = body(clinic.get("exchange/requests", subject="doc"))["requests"]
    assert next(r for r in rows if r["id"] == request_id)["withdrawn"] is True


def test_two_held_messages_are_still_taken_in_in_the_order_they_arrived(world):
    platform, clinic, _, sender, request_id = setup(world)
    send(sender, local(_report(request_id, text="First.")), "ood-0031", held=True)
    send(sender, local(_report(request_id, "rep-902", "corrected", text="Second.")),
         "ood-0032", held=True)
    approve(platform)
    assert retry_all_tenants() == 2
    assert filed(clinic, request_id) == (2, "Second.")


def test_the_hourly_job_also_closes_out_of_date_messages_held_for_another_reason(world):
    _, clinic, _, sender, request_id = setup(world)
    unknown = json.loads(_report(request_id, text="Older."))
    unknown["status"] = "unknown"                       # a person would have to decide
    old = send(sender, json.dumps(unknown).encode(), "ood-0041", held=True)
    send(sender, _report(request_id, "rep-903", text="Newest."), "ood-0042", held=False)
    assert retry_all_tenants() == 0
    assert row(clinic, old)["state"] == "superseded"
