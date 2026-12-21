# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""The register of legal manufacturers a regulated capability may name (GHE-08 AT05, DEV-703)."""
import json

import pytest

from tests.test_purposes import call, dev_login, made, register, step, world  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def listed(w, who="sam"):
    r = call(w, "GET", "platform/manufacturers", who=who)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def test_a_safety_officer_adds_a_name_and_support_can_read_but_not_add(world):
    one = register(world)
    assert one["name"] == "Example Devices Ltd" and one["status"] == "active"
    got = listed(world, "sam")
    assert [m["name"] for m in got["manufacturers"]] == ["Example Devices Ltd"]
    assert got["can_decide"] is False and listed(world, "iyer")["can_decide"] is True
    assert call(world, "POST", "platform/manufacturers", {"name": "Other Ltd"},
                "sam").status_code == 403


def test_the_same_name_is_not_added_twice_whatever_its_case_or_spacing(world):
    register(world)
    r = call(world, "POST", "platform/manufacturers", {"name": "  example  DEVICES ltd "}, "iyer")
    assert r.status_code == 409


@pytest.mark.parametrize("name", [None, "", "x", "a" * 121, "bad\x07name", 7])
def test_a_bad_name_is_refused(world, name):
    r = call(world, "POST", "platform/manufacturers", {"name": name}, "iyer")
    assert r.status_code == 422
    assert listed(world)["manufacturers"] == []


def test_a_regulated_statement_needs_an_active_name_on_the_register_whatever_its_case(world):
    one = register(world)
    named = made(world, capability="booking", classification="regulated",
                 legal_manufacturer="example devices LTD")
    assert step(world, named, "approve").status_code == 200
    call(world, "POST", f"platform/manufacturers/{one['public_id']}/retire", {}, "iyer")
    again = made(world, capability="messaging", classification="regulated",
                 legal_manufacturer="Example Devices Ltd")
    assert step(world, again, "approve").status_code == 422        # retired: no new approval
    approved = [p for p in json.loads(call(world, "GET", "platform/purposes").content)["purposes"]
                if p["capability"] == "booking"]
    assert approved[0]["status"] == "approved"                      # the earlier one stays


def test_retiring_needs_a_safety_officer_works_once_and_keeps_the_row(world):
    one = register(world)
    path = f"platform/manufacturers/{one['public_id']}/retire"
    assert call(world, "POST", path, {}, "sam").status_code == 403
    assert call(world, "POST", path, {}, "iyer").status_code == 200
    assert call(world, "POST", path, {}, "iyer").status_code == 409
    assert call(world, "POST", "platform/manufacturers/NOPE/retire", {}, "iyer").status_code == 404
    assert [m["status"] for m in listed(world)["manufacturers"]] == ["retired"]
    register(world)                                  # the same name can be added again, as new
    assert sorted(m["status"] for m in listed(world)["manufacturers"]) == ["active", "retired"]
