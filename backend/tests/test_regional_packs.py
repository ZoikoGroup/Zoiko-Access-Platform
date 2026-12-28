# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""GHE-04 AT-03 (DEV-740): a country pack may be for one UK nation. Where it is stricter than the
country's own, a site in that nation gets the stricter deadline; every other site is untouched,
and a regional pack never switches anything on or stands in for the country's pack."""
import json

import pytest

from tests.test_country_deadline import (  # noqa: F401 (fixtures)
    dev_login,
    file_request,
    hours_until,
    p,
    set_country,
    world,
)
from tests.test_packs import call, full, make, signed

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def regional(days, region="GB-SCT", **settings):
    return full(settings={"data_request_days": days, "region": region, **settings},
                capabilities={})


def in_nation(p, nation):
    r = p.post("staff/settings", {"nation": nation}, subject="boss")
    assert r.status_code == 200, r.content


def test_a_stricter_pack_for_the_clinics_own_nation_wins_there(world, p):
    signed(world, ref="gb-country", manifest=full(days=30))
    signed(world, ref="gb-scotland", service="scotland", manifest=regional(14))
    set_country(world, p, "GB")
    in_nation(p, "GB-SCT")
    made = file_request(p)
    assert 13 * 24 < hours_until(made["due_at"]) < 14 * 24 + 1
    assert made["due_basis"] == "gb-scotland@1"


def test_another_nations_pack_does_not_apply(world, p):
    signed(world, ref="gb-country", manifest=full(days=30))
    signed(world, ref="gb-scotland", service="scotland", manifest=regional(14))
    set_country(world, p, "GB")
    in_nation(p, "GB-ENG")
    made = file_request(p)
    assert made["due_basis"] == "gb-country@1"
    assert 29 * 24 < hours_until(made["due_at"]) < 30 * 24 + 1


def test_a_clinic_with_no_nation_set_gets_only_the_country_deadline(world, p):
    signed(world, ref="gb-country", manifest=full(days=30))
    signed(world, ref="gb-scotland", service="scotland", manifest=regional(14))
    set_country(world, p, "GB")
    assert file_request(p)["due_basis"] == "gb-country@1"


def test_a_looser_regional_pack_never_loosens_the_country(world, p):
    signed(world, ref="gb-country", manifest=full(days=14))
    signed(world, ref="gb-scotland", service="scotland", manifest=regional(30))
    set_country(world, p, "GB")
    in_nation(p, "GB-SCT")
    assert file_request(p)["due_basis"] == "gb-country@1"


def test_with_only_a_regional_pack_other_nations_get_no_deadline(world, p):
    signed(world, ref="gb-scotland", service="scotland", manifest=regional(14))
    set_country(world, p, "GB")
    in_nation(p, "GB-WLS")
    assert file_request(p)["due_at"] is None


def test_a_regional_pack_never_switches_on_or_replaces_the_countrys_services(world, p):
    from foundation.cell_context import tenant_transaction
    from modules.jurisdiction import api as jurisdiction
    signed(world, ref="gb-country", manifest=full(days=30))
    signed(world, ref="gb-same-service", manifest=regional(14))     # the same service name
    with tenant_transaction(world.ctx):
        assert {"booking", "provider_directory"} <= jurisdiction.enabled_capabilities("GB")


@pytest.mark.parametrize("given", [
    {"region": "GB-XXX", "data_request_days": 14},          # not one of the four nations
    {"region": "GB-SCT"},                                   # nothing to tighten
    {"region": "GB-SCT", "data_request_days": 14, "emergency_number": "999"},
    {"region": "GB-SCT", "data_request_days": 14, "min_group": 5},
])
def test_a_regional_pack_must_state_only_the_deadline(world, given):
    r = call(world, "POST", "platform/packs",
             {"pack_ref": "gb-bad", "country": "GB", "service": "x",
              "manifest": full(settings=given, capabilities={})}, "sam")
    assert r.status_code == 422, r.content


def test_a_regional_pack_cannot_switch_anything_on(world):
    r = call(world, "POST", "platform/packs",
             {"pack_ref": "gb-bad", "country": "GB", "service": "x",
              "manifest": full(settings={"data_request_days": 14, "region": "GB-SCT"})}, "sam")
    assert r.status_code == 422        # `full` switches booking on


def test_only_a_great_britain_pack_can_name_a_nation(world):
    r = call(world, "POST", "platform/packs",
             {"pack_ref": "de-bad", "country": "DE", "service": "x", "manifest": regional(14)},
             "sam")
    assert r.status_code == 422, r.content


def test_the_pack_list_shows_the_region(world):
    pack = make(world, ref="gb-scotland", service="scotland", manifest=regional(14))
    listed = json.loads(call(world, "GET", "platform/packs", who="sam").content)["packs"]
    mine = next(x for x in listed if x["id"] == pack["id"])
    assert mine["manifest"]["settings"]["region"] == "GB-SCT"
