"""A partner key cannot fetch patient resources (GHE-13 T-11). The public API holds no patient
data, and no scope opens any: the protection is that nothing exists to ask for. These tests fail
the day that changes, so a patient read cannot be added without a relationship and purpose check.
"""
import json

import pytest

from api.public_urls import urlpatterns
from modules.integration import inbound
from tests import test_public_api as base
from tests.test_public_api import get, key

p = base.p                       # the fixture of the public API tests, used as it is

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
PATIENTISH = ("patients", "patient", "orders", "results", "referrals", "records", "people",
              "persons", "appointments", "observations", "fhir")


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.ZOIKO_RATE_LIMITING = "enforce"
    settings.ZOIKO_PACK_GATING = "report"


def test_the_only_scopes_are_ones_that_open_no_patient_resource():
    # Add a scope that reads patient data and this fails: give it a relationship check (the key's
    # customer must be the party to that order) and a stated purpose first, then update this list.
    assert set(inbound.SCOPES) == {"events:send", "catalog:read"}


@pytest.mark.parametrize("scope", ["patients:read", "patient:read", "orders:read", "results:read",
                                   "fhir:read", "records:read", "*", "read"])
def test_a_scope_that_reads_patient_resources_cannot_be_requested(p, scope):
    r = p.post("staff/integrations/partners", {
        "label": "Lab partner", "allowed_types": ["partner.lab."], "scopes": [scope]},
        subject="boss")
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["scopes"]


def test_the_public_api_has_no_route_for_a_patient_resource():
    paths = [str(u.pattern) for u in urlpatterns]
    assert sorted(paths) == ["openapi.json", "ping", "services", "subprocessors"]
    assert not [x for x in paths if any(w in x for w in PATIENTISH)]


@pytest.mark.parametrize("path", [f"{w}{tail}" for w in PATIENTISH for tail in ("", "/x1")])
def test_a_key_holding_every_scope_fetches_nothing_about_a_patient(p, path):
    made = key(p, scopes=("catalog:read", "events:send"))
    r = get(path, made)
    assert r.status_code == 404
    assert p.person not in r.content.decode()


def test_the_published_contract_names_no_patient_resource(p):
    r = get("openapi.json")
    assert r.status_code == 200
    names = " ".join(json.loads(r.content)["paths"]).lower()
    assert not [w for w in PATIENTISH if w in names]
