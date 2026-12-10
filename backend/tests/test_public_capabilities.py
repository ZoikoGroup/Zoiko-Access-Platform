# ruff: noqa: F811  (a pytest fixture imported from test_packs is named as an argument)
"""GHE-14 AT-34 (DEV-456): the public website may claim only what signed, current country packs
switch on."""
import pytest
from django.test import Client

from tests.test_api import API
from tests.test_packs import (
    full,
    signed,
    step,
    to_review,
    world,  # noqa: F401 - a fixture
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def claims():
    r = Client().get(API + "public/capabilities")                 # no sign-in
    assert r.status_code == 200 and r["Cache-Control"] == "public, max-age=300"
    return r.json()


def test_nothing_may_be_claimed_without_a_signed_pack(world):
    assert claims() == {"approved": [], "markets": []}
    to_review(world)                                               # submitted, not signed
    assert claims()["approved"] == []


def test_a_signed_pack_allows_exactly_its_capabilities_by_country(world):
    signed(world)
    signed(world, ref="in-care-navigation", country="IN",
           manifest=full(capabilities={"booking": True, "messaging": True}))
    out = claims()
    assert out["markets"] == [
        {"country": "GB", "capabilities": ["booking", "provider_directory"]},
        {"country": "IN", "capabilities": ["booking", "messaging"]}]
    assert out["approved"] == ["booking", "messaging", "provider_directory"]
    assert "diagnostics" not in out["approved"] and "clinical_ai" not in out["approved"]


def test_a_suspended_pack_withdraws_the_claim(world):
    pack = signed(world)
    assert claims()["approved"] == ["booking", "provider_directory"]
    assert step(world, pack, "suspend", "iyer", note="Regulator query").status_code == 200
    assert claims() == {"approved": [], "markets": []}
