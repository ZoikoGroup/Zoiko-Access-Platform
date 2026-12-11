# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""A lab report that fails its pinned UK Core profile is held and creates no clinical state
(GHE-13 T-25, DEV-602): through the real FHIR door, for an order that is really waiting for it.
No result appears, the order does not move, nobody is alerted and no event is published; the held
row names the profile package it failed. The same report, put right, is then filed."""
import json

import pytest

from foundation import fhir
from foundation.models import OutboxEvent
from tests.test_exchange import (
    _fhir_partner,
    _report,
    accepted,
    body,
    give_email,
    mails,
    result,
    world,  # noqa: F401 - a fixture
)
from tests.test_fhir_api import quarantined, send_fhir

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def broken(raw: bytes, change) -> bytes:
    data = json.loads(raw)
    change(data)
    return json.dumps(data).encode()


BREAKS = {
    "no-category": lambda d: d.pop("category"),
    "no-status": lambda d: d.pop("status"),
    "no-code": lambda d: d.pop("code"),
    "bad-status": lambda d: d.update(status="done"),
    "bad-flag": lambda d: d["conclusionCode"][0]["coding"][0].update(code="CRIT"),
}


def state_of(clinic, request_id):
    rows = body(clinic.get("exchange/requests", subject="doc"))["requests"]
    return next(r for r in rows if r["id"] == request_id)


def test_a_report_failing_its_profile_is_held_and_changes_nothing(world):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    give_email(clinic, clinic.desk, "desk@clinic.test")
    order = accepted(clinic, lab)
    before = state_of(clinic, order)
    events = OutboxEvent.objects.count()
    for n, (name, change) in enumerate(BREAKS.items()):
        raw = broken(_report(order, flag="AA", text="Potassium 6.8 mmol/L."), change)
        r = send_fhir(sender, raw, f"fhir-profile-{n:04d}")
        assert r.status_code == 202 and r.json()["quarantined"] is True, (name, r.content)
        assert r.json()["profile"] == fhir.UK_CORE_PACKAGE, name
    assert not body(result(clinic, order)).get("result")          # no result
    assert state_of(clinic, order) == before                      # the order did not move
    assert mails("critical_result") == []                         # nobody alerted
    assert OutboxEvent.objects.count() == events                  # nothing published
    held = quarantined(clinic)
    assert len(held) == len(BREAKS)
    assert {h["profile"] for h in held} == {fhir.UK_CORE_PACKAGE}

    # The same report, put right, is filed: the hold was the profile, nothing else.
    r = send_fhir(sender, _report(order), "fhir-profile-good")
    assert r.status_code == 202 and r.json()["quarantined"] is False, r.content
    assert body(result(clinic, order))["result"]
