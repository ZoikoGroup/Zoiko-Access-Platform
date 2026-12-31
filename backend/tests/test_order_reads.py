# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""A partner reads the status of one order it was given, and nothing more (GHE-13 T-11, GHE-06
AT-24; DEV-778): the scope, the stated purpose, the relationship, an open order and the patient's
agreement are all needed, and every failure after the purpose check looks the same."""
import json
from typing import Any

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from tests.partner_support import issue
from tests.test_exchange import _fhir_partner, accepted, made, world  # noqa: F401 - a fixture
from tests.test_fhir_collisions import body

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
BASE = "/api/public/v1/orders/"
HEADERS = {"HTTP_ZOIKO_PURPOSE": "fulfil_order"}


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.ZOIKO_RATE_LIMITING = "enforce"
    settings.ZOIKO_PACK_GATING = "report"


def reader(world, speaks_for, scopes=("orders:read",), environment="live"):
    if not hasattr(world[0], "sam"):           # the Zoiko staff are made once per world
        _fhir_partner(world)
    _, clinic, _ = world
    r = clinic.post("staff/integrations/partners", {
        "label": "Lab reader", "allowed_types": ["partner.lab."], "scopes": list(scopes),
        "speaks_for": speaks_for, "environment": environment}, subject="boss")
    assert r.status_code == 201, r.content
    return issue(clinic, body(r)["client"])


def read(order, made_key, headers: dict[str, Any] = HEADERS):
    extra: dict[str, Any] = {
        "HTTP_AUTHORIZATION": f"Bearer {made_key['key_id']}:{made_key['secret']}", **headers}
    return Client().get(BASE + order, **extra)


def test_the_partner_given_the_order_reads_its_status_and_nothing_about_the_patient(world):
    _, clinic, lab = world
    order = accepted(clinic, lab)
    r = read(order, reader(world, lab.tenant_public_id))
    assert r.status_code == 200, r.content
    out = json.loads(r.content)
    assert out["id"] == order and out["state"] == "in_progress" and out["environment"] == "live"
    assert set(out) == {"id", "environment", "state", "kind", "preliminary"}
    assert clinic.person not in r.content.decode()
    with tenant_transaction(clinic.clinic.ctx):
        assert AuditEvent.objects.filter(action="integration.order_read",
                                         outcome="allowed").count() == 1


@pytest.mark.parametrize("headers", [{}, {"HTTP_ZOIKO_PURPOSE": "marketing"},
                                     {"HTTP_ZOIKO_PURPOSE": ""}])
def test_a_missing_or_other_purpose_is_refused_before_anything_is_looked_up(world, headers):
    _, clinic, lab = world
    order = accepted(clinic, lab)
    r = read(order, reader(world, lab.tenant_public_id), headers)
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["purpose"]
    with tenant_transaction(clinic.clinic.ctx):
        assert not AuditEvent.objects.filter(action__startswith="integration.order_read").exists()


def test_a_key_without_the_scope_is_refused(world):
    _, clinic, lab = world
    order = accepted(clinic, lab)
    r = read(order, reader(world, lab.tenant_public_id, scopes=("catalog:read",)))
    assert r.status_code == 403


def test_every_other_failure_is_the_same_404_and_audited(world):
    _, clinic, lab = world
    order = accepted(clinic, lab)
    stranger = reader(world, "ZZZZZZZZZZZZZZZZZZZZZZ")            # not the organisation it went to
    unlinked = reader(world, "")                                   # speaks for nobody
    right = reader(world, lab.tenant_public_id)
    answers = [read(order, stranger), read(order, unlinked), read("AAAAAAAAAAAAAAAAAAAAAA", right)]
    same = {(a.status_code, json.loads(a.content)["code"], json.loads(a.content)["detail"])
            for a in answers}
    assert same == {(404, "NOT_FOUND", "The requested resource was not found.")}
    with tenant_transaction(clinic.clinic.ctx):
        reasons = sorted(AuditEvent.objects.filter(action="integration.order_read_refused")
                         .values_list("reason_code", flat=True))
    assert reasons == ["no_relationship", "no_relationship", "not_this_clinics"]


def test_an_order_the_patient_has_not_agreed_to_share_is_not_found(world):
    _, clinic, lab = world
    order = made(clinic, lab, consent=False)
    r = read(order, reader(world, lab.tenant_public_id))
    assert r.status_code == 404


def test_a_closed_order_is_not_found(world):
    _, clinic, lab = world
    order = made(clinic, lab)                         # sent, not yet accepted
    assert read(order, reader(world, lab.tenant_public_id)).status_code == 404


def test_a_sandbox_key_only_sees_a_made_up_order(world):
    _, clinic, lab = world
    r = read("anything-at-1", reader(world, lab.tenant_public_id, environment="sandbox"))
    assert r.status_code == 200 and json.loads(r.content)["environment"] == "sandbox"
    assert clinic.person not in r.content.decode()


def test_the_published_contract_names_the_route(world):
    r = Client().get("/api/public/v1/openapi.json")
    assert "/orders/{id}" in json.loads(r.content)["paths"]
