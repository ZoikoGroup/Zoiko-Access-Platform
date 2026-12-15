# ruff: noqa: F811  (pytest fixtures imported from test_connector_certification are named)
"""T-48 (DEV-612): a material change to a partner's interface or authentication needs an
automated compatibility check and recertification matched to its risk.

A certification belongs to one interface version AND one way of authenticating: when the adapter
reports either changed, the partner is no longer live. The compatibility check compares the
adapter with the last live certification: another way of authenticating, another major version or
no longer honouring our key is HIGH risk and starts again in the sandbox; a minor version with
neither is LOW risk and a safety officer may carry the live certification over, after which a
different support officer puts it live. A check with problems blocks certification.
"""
import json

import pytest

from modules.connector import api as connector
from tests.test_connector_certification import (
    dev_login,  # noqa: F401 - a fixture
    partner,  # noqa: F401 - a fixture
    step,
    take_live,
    world,  # noqa: F401 - a fixture
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def _json(r):
    return json.loads(r.content)


def _check(world):
    r = world.client.get("/api/v1/platform/connectors/acme-booking/compatibility",
                         **world.header(world.tenant_public_id, "sam"))
    assert r.status_code == 200, r.content
    return _json(r)["compatibility"]


def _live_first(world, partner):
    partner.profile_version, partner.auth_scheme = "1.0", "hmac_sha256"
    take_live(world)
    assert connector.is_live("acme-booking") is True


def test_a_change_of_authentication_is_not_live_until_recertified_from_the_sandbox(world, partner):
    _live_first(world, partner)
    partner.auth_scheme = "oauth2_client_credentials"          # same version, new way in
    assert connector.is_live("acme-booking") is False
    got = _check(world)
    assert (got["ok"], got["risk"], got["reasons"]) == (True, "high", ["auth_changed"])
    assert step(world, "carry_over", "iyer").status_code == 409  # high risk: not carried over
    take_live(world)                                           # the whole path again
    assert connector.is_live("acme-booking") is True
    partner.auth_scheme = "hmac_sha256"                        # the old one is still on record
    assert connector.is_live("acme-booking") is True


def test_a_minor_version_may_be_carried_over_by_a_safety_officer(world, partner):
    _live_first(world, partner)
    partner.profile_version = "1.1"
    assert connector.is_live("acme-booking") is False
    assert _check(world)["risk"] == "low"
    assert step(world, "carry_over", "sam").status_code == 403   # support cannot certify
    r = step(world, "carry_over", "iyer")
    assert r.status_code == 200, r.content
    cert = _json(r)["certification"]
    assert cert["stage"] == "certified" and cert["carried_from_version"] == "1.0"
    assert (cert["regions"], cert["use_cases"]) == (["GB"], ["booking", "lab_order"])
    assert step(world, "live", "iyer").status_code == 403        # certified it
    assert step(world, "live", "tess").status_code == 200
    assert connector.is_live("acme-booking", region="GB", use_case="booking") is True


@pytest.mark.parametrize("change, reason", [
    ({"profile_version": "2.0"}, "major_version_changed"),
    ({"profile_version": "1.2", "idempotent": False}, "idempotence_lost"),
])
def test_a_major_version_or_lost_idempotence_is_high_risk(world, partner, change, reason):
    _live_first(world, partner)
    for name, value in change.items():
        setattr(partner, name, value)
    got = _check(world)
    assert got["risk"] == "high" and reason in got["reasons"]
    assert step(world, "carry_over", "iyer").status_code == 409


def test_a_failed_compatibility_check_blocks_certification(world, partner):
    partner.auth_scheme = "carrier_pigeon"
    assert step(world, "enrol", "sam").status_code == 201
    got = _check(world)
    assert got["ok"] is False and "unknown_auth_scheme" in got["problems"]
    r = step(world, "certify", "iyer")
    assert r.status_code == 422 and _json(r)["fields"] == ["compatibility"]


def test_the_overview_says_what_a_change_means_before_anyone_enrols(world, partner):
    _live_first(world, partner)
    partner.profile_version = "1.1"
    r = world.client.get("/api/v1/platform/connectors",
                         **world.header(world.tenant_public_id, "sam"))
    (row,) = [c for c in _json(r)["connectors"] if c["connector_key"] == "acme-booking"]
    assert row["certification"] is None and row["change"]["risk"] == "low"
    assert row["change"]["against"] == {"profile_version": "1.0", "auth_scheme": "hmac_sha256"}
