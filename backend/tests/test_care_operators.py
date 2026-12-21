# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""The register of care operators a capability may need (GHE-08 AT06, DEV-707)."""
import json

import pytest

from tests.test_purposes import call, dev_login, made, propose, step, world  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
PATH = "platform/care-operators"


def listed(w, who="sam"):
    r = call(w, "GET", PATH, who=who)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def add(w, name="North Clinic Group", who="iyer"):
    r = call(w, "POST", PATH, {"name": name}, who)
    assert r.status_code == 201, r.content
    return json.loads(r.content)["care_operator"]


def needing(w, capability="booking", name="North Clinic Group", **over):
    return made(w, capability=capability, care_operator_required=True, care_operator=name, **over)


def test_a_safety_officer_adds_a_name_and_support_can_read_but_not_add(world):
    one = add(world)
    assert one["name"] == "North Clinic Group" and one["status"] == "active"
    got = listed(world, "sam")
    assert [o["name"] for o in got["care_operators"]] == ["North Clinic Group"]
    assert got["can_decide"] is False and listed(world, "iyer")["can_decide"] is True
    assert call(world, "POST", PATH, {"name": "Other Group"}, "sam").status_code == 403


def test_the_same_name_is_not_added_twice_whatever_its_case_or_spacing(world):
    add(world)
    r = call(world, "POST", PATH, {"name": "  north  CLINIC group "}, "iyer")
    assert r.status_code == 409


@pytest.mark.parametrize("name", [None, "", "x", "a" * 121, "bad\x07name", 7])
def test_a_bad_name_is_refused(world, name):
    assert call(world, "POST", PATH, {"name": name}, "iyer").status_code == 422
    assert listed(world)["care_operators"] == []


def test_a_statement_that_needs_an_operator_must_name_one(world):
    r = propose(world, care_operator_required=True, care_operator="")
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["care_operator"]
    assert propose(world, care_operator_required="yes").status_code == 422
    assert propose(world, care_operator_required=False).status_code == 201      # not needed: fine


def test_a_name_sent_without_the_tick_is_not_kept(world):
    row = made(world, care_operator_required=False, care_operator="North Clinic Group")
    assert row["care_operator_required"] is False and row["care_operator"] == ""


def test_a_statement_that_needs_an_operator_is_approved_only_once_it_is_registered(world):
    row = needing(world)
    assert row["care_operator_required"] is True and row["care_operator"] == "North Clinic Group"
    refused = step(world, row, "approve")
    assert refused.status_code == 422 and json.loads(refused.content)["fields"] == ["care_operator"]
    add(world, "north clinic group")                       # case does not matter
    assert step(world, row, "approve").status_code == 200


def test_a_statement_that_does_not_need_an_operator_is_not_held_by_the_register(world):
    row = made(world, capability="messaging")
    assert row["care_operator_required"] is False
    assert step(world, row, "approve").status_code == 200


def test_taking_a_name_off_stops_new_approvals_and_keeps_the_ones_made(world):
    one = add(world)
    first = needing(world, "booking")
    assert step(world, first, "approve").status_code == 200
    assert call(world, "POST", f"{PATH}/{one['public_id']}/retire", {}, "iyer").status_code == 200
    second = needing(world, "messaging")
    assert step(world, second, "approve").status_code == 422
    rows = json.loads(call(world, "GET", "platform/purposes").content)["purposes"]
    assert [p["status"] for p in rows if p["capability"] == "booking"] == ["approved"]


def test_retiring_needs_a_safety_officer_works_once_and_keeps_the_row(world):
    one = add(world)
    path = f"{PATH}/{one['public_id']}/retire"
    assert call(world, "POST", path, {}, "sam").status_code == 403
    assert call(world, "POST", path, {}, "iyer").status_code == 200
    assert call(world, "POST", path, {}, "iyer").status_code == 409
    assert listed(world)["care_operators"][0]["status"] == "retired"
    assert add(world)["status"] == "active"                 # a name can be put back as a new entry


def test_the_register_and_its_changes_are_audited(world):
    from foundation.cell_context import tenant_transaction
    from modules.evidence.models import AuditEvent

    one = add(world)
    call(world, "POST", f"{PATH}/{one['public_id']}/retire", {}, "iyer")
    with tenant_transaction(world.ctx):
        actions = set(AuditEvent.objects.values_list("action", flat=True))
    assert {"safety.care_operator_added", "safety.care_operator_retired"} <= actions
