# ruff: noqa: F811  (pytest fixtures imported from test_connector_certification are named)
"""T-44 (DEV-611): a partner's certification binds the partner, the interface version, the
countries, the use cases and the approved contract.

Support says what it covers while it is in the sandbox; the safety officer certifies exactly that;
nothing is certified or put live without all three, and the scope cannot change afterwards. A
partner certified for lab orders in GB is not live for bookings, nor in another country.
"""
import json

import pytest

from modules.connector import api as connector
from tests.test_bookingflow import Flow
from tests.test_connector_certification import (
    SCOPE,
    dev_login,  # noqa: F401 - a fixture
    partner,  # noqa: F401 - a fixture
    step,
    world,  # noqa: F401 - a fixture
)
from tests.test_emergency_number import set_country
from tests.test_packs import signed
from tests.test_partner_pack_gate import choose, code, with_partner_booking

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def _fields(r):
    return json.loads(r.content).get("fields")


def test_nothing_is_certified_or_put_live_without_its_scope(world, partner):
    assert step(world, "enrol", "sam", note="no scope yet").status_code == 201
    r = step(world, "certify", "iyer")
    assert r.status_code == 422 and _fields(r) == ["scope"]
    assert step(world, "scope", "sam", **SCOPE).status_code == 200
    assert step(world, "certify", "iyer").status_code == 200
    assert step(world, "live", "tess").status_code == 200
    got = json.loads(step(world, "live", "tess").content)          # a repeat answers 409
    assert got.get("code") == "CONFLICT_VERSION"


def test_the_scope_is_checked_and_frozen_once_certified(world, partner):
    assert step(world, "enrol", "sam").status_code == 201
    for bad, field in (({**SCOPE, "regions": ["gb"]}, "regions"),
                       ({**SCOPE, "regions": []}, "regions"),
                       ({**SCOPE, "use_cases": ["anything"]}, "use_cases"),
                       ({**SCOPE, "contract_ref": "x"}, "contract_ref")):
        r = step(world, "scope", "sam", **bad)
        assert r.status_code == 422 and _fields(r) == [field], bad
    assert step(world, "scope", "iyer", **SCOPE).status_code == 403   # support sets it
    assert step(world, "certify", "iyer").status_code == 200
    assert step(world, "scope", "sam", **{**SCOPE, "regions": ["GB", "IE"]}).status_code == 409


def test_live_only_where_and_for_what_it_was_certified(world, partner):
    assert step(world, "enrol", "sam",
                **{**SCOPE, "regions": ["GB"], "use_cases": ["lab_order"]}).status_code == 201
    assert step(world, "certify", "iyer").status_code == 200
    assert step(world, "live", "tess").status_code == 200
    assert connector.is_live("acme-booking") is True
    assert connector.is_live("acme-booking", region="GB", use_case="lab_order") is True
    assert connector.is_live("acme-booking", region="IE", use_case="lab_order") is False
    assert connector.is_live("acme-booking", region="", use_case="lab_order") is False
    assert connector.is_live("acme-booking", region="GB", use_case="booking") is False


def test_a_clinic_cannot_book_through_a_partner_not_certified_for_bookings(world, partner):
    flow = Flow(system="")
    set_country(world, flow.web, "GB")
    signed(world, manifest=with_partner_booking())
    assert step(world, "enrol", "sam", **{**SCOPE, "use_cases": ["lab_order"]}).status_code == 201
    assert step(world, "certify", "iyer").status_code == 200
    assert step(world, "live", "tess").status_code == 200
    r = choose(flow, "acme-booking")
    assert r.status_code == 403 and code(r) == "JURISDICTION_INACTIVE"


def test_the_overview_shows_what_each_certification_covers(world, partner):
    assert step(world, "enrol", "sam").status_code == 201
    r = world.client.get("/api/v1/platform/connectors",
                         **world.header(world.tenant_public_id, "sam"))
    (cert,) = [c["certification"] for c in json.loads(r.content)["connectors"]
               if c["connector_key"] == "acme-booking"]
    assert (cert["regions"], cert["use_cases"], cert["contract_ref"], cert["scoped"]) == (
        ["GB"], ["booking", "lab_order"], "MSA-2026-001", True)
