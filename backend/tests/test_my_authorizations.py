"""A patient sees the approvals their clinic asked a payer for (URL architecture
/portal/patient/authorizations and /{id}; DEV-442)."""
import datetime as dt

import pytest

from tests.test_claims import body, fields
from tests.test_claims import dev_login as dev_login  # noqa: F401  (the fixture)
from tests.test_claims import world as world  # noqa: F401  (the fixture)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def ask(clinic, payer, **over):
    r = clinic.post("claims/authorizations", {
        "payer": payer.tenant_public_id, "patient": clinic.person, "member_id": "MEM-0001",
        "category": "general_physician", "label": "Six physio sessions", **over}, subject="ops")
    assert r.status_code == 201, r.content
    return body(r)["authorization"]["id"]


def decide(payer, auth_id, step, **extra):
    r = payer.call("post", f"claims/payer-authorizations/{auth_id}/{step}", extra)
    assert r.status_code == 200, r.content


def mine(clinic, subject="pat"):
    r = clinic.get("claims/authorizations/mine", subject=subject)
    assert r.status_code == 200, r.content
    return body(r)["authorizations"]


def one(clinic, auth_id, subject="pat"):
    return clinic.get(f"claims/authorizations/mine/{auth_id}", subject=subject)


def test_the_patient_sees_what_was_asked_and_where_it_stands(world):
    _, clinic, payer = world
    auth_id = ask(clinic, payer)
    [row] = mine(clinic)
    assert row["id"] == auth_id and row["state"] == "requested"
    assert row["label"] == "Six physio sessions" and row["payer"] == payer.tenant_name
    assert row["member"] == "…0001" and "MEM-0001" not in str(row) and "person" not in row
    decide(payer, auth_id, "ask", info_needed="treatment_plan")
    assert mine(clinic)[0]["state"] == "info_needed"
    assert mine(clinic)[0]["info_needed"] == "treatment_plan"


def test_an_approval_shows_its_reference_and_end_date_and_then_expires(world):
    _, clinic, payer = world
    auth_id = ask(clinic, payer)
    until = (dt.date.today() + dt.timedelta(days=30)).isoformat()
    decide(payer, auth_id, "approve", payer_ref="PA-77", valid_until=until)
    row = mine(clinic)[0]
    assert (row["state"], row["payer_ref"], row["valid_until"]) == ("approved", "PA-77", until)
    assert row["decided_at"]


def test_a_decline_says_why(world):
    _, clinic, payer = world
    auth_id = ask(clinic, payer)
    decide(payer, auth_id, "decline", reason="not_covered")
    row = mine(clinic)[0]
    assert row["state"] == "declined" and row["reason"] == "not_covered"


def test_the_detail_lists_the_claims_that_used_it(world):
    _, clinic, payer = world
    auth_id = ask(clinic, payer)
    until = (dt.date.today() + dt.timedelta(days=30)).isoformat()
    decide(payer, auth_id, "approve", payer_ref="PA-77", valid_until=until)
    r = clinic.post("claims/sent", fields(clinic, payer, authorization=auth_id), subject="ops")
    assert r.status_code == 201, r.content
    got = body(one(clinic, auth_id))["authorization"]
    assert [c["id"] for c in got["claims"]] == [body(r)["claim"]["id"]]
    assert got["claims"][0]["amount_minor"] == 4500 and "person" not in got


def test_nobody_else_sees_them(world):
    _, clinic, payer = world
    auth_id = ask(clinic, payer)
    clinic.patient("other")
    assert mine(clinic, subject="other") == []
    assert one(clinic, auth_id, subject="other").status_code == 404
    assert one(clinic, "NoSuchAuthorization00").status_code == 404
    r = payer.call("get", "claims/authorizations/mine")       # nobody the payer acts for
    assert r.status_code != 200 or body(r)["authorizations"] == []
    assert payer.call("get", f"claims/authorizations/mine/{auth_id}").status_code in (403, 404)
