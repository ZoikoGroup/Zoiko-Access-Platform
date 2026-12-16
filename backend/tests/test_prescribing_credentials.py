# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""GHE-06 AT-04 (DEV-672): a doctor who signs in successfully (with a password or their
organization's sign-in) but whose professional registration is not in force cannot prescribe
where the clinic enforces credentials: recording a prescription and sending it to a pharmacy are
refused, as signing notes, reviewing results, referrals and handoffs already were (DEV-378,
DEV-487). Nothing reaches the pharmacy. Cancelling an unsent prescription stays allowed."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.medication.models import Prescription
from modules.trust import api as trust
from modules.trust.models import Actor, Qualification
from tests.test_exchange import Partner, give_profile
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def body(r):
    return json.loads(r.content)


def record(clinic):
    return clinic.post(f"clinician/patients/{clinic.person}/prescriptions",
                       {"medicine": "Amoxicillin 500mg capsules", "dose": "One three times a day",
                        "quantity": "21 capsules", "source_ref": "EMIS-RX-1"}, subject="doc")


def send(clinic, rx, pharmacy):
    return clinic.post(f"clinician/prescriptions/{rx}/send",
                       {"partner": pharmacy.tenant_public_id}, subject="doc")


def enforce(clinic):
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    r = clinic.post("staff/settings", {"privileges_enforced": True}, subject="boss")
    assert r.status_code == 200, r.content


def registration(clinic, expires_in=365):
    with tenant_transaction(clinic.clinic.ctx):
        Qualification.objects.create(
            actor=Actor.objects.get(public_id=clinic.doc), kind="registration", title="GMC",
            issuer="GMC", status="verified", added_by_ref="system",
            expires_on=dt.date.today() + dt.timedelta(days=expires_in),
            cell_id=clinic.clinic.ctx.cell_id, tenant_id=clinic.clinic.ctx.tenant_id)


def refused(r):
    return r.status_code == 403 and body(r)["fields"] == ["credentials"]


def pharmacy_requests(clinic):
    rows = body(clinic.get("exchange/requests", subject="doc"))["requests"]
    return [r for r in rows if r.get("kind") == "pharmacy_request"]


def test_without_a_registration_in_force_a_prescription_is_not_recorded(exchange_world):
    _, clinic, _ = exchange_world
    give_profile(clinic)
    enforce(clinic)
    assert refused(record(clinic))
    registration(clinic, expires_in=-1)                      # expired yesterday
    assert refused(record(clinic))
    with tenant_transaction(clinic.clinic.ctx):
        assert Prescription.objects.count() == 0
    registration(clinic)
    assert record(clinic).status_code == 201


def test_one_recorded_earlier_is_not_sent_and_nothing_reaches_the_pharmacy(exchange_world):
    _, clinic, _ = exchange_world
    pharmacy = Partner("R06", "pharm1")
    give_profile(clinic)
    rx = body(record(clinic))["prescription"]["id"]          # before the clinic enforced
    enforce(clinic)
    assert refused(send(clinic, rx, pharmacy))
    assert pharmacy_requests(clinic) == []
    with tenant_transaction(clinic.clinic.ctx):
        assert Prescription.objects.get(public_id=rx).state == "recorded"
    cancelled = clinic.post(f"clinician/prescriptions/{rx}/cancel", {}, subject="doc")
    assert cancelled.status_code == 200                      # cancelling is still allowed


def test_with_a_registration_in_force_it_is_sent(exchange_world):
    _, clinic, _ = exchange_world
    pharmacy = Partner("R06", "pharm1")
    give_profile(clinic)
    enforce(clinic)
    registration(clinic)
    rx = body(record(clinic))["prescription"]["id"]
    assert send(clinic, rx, pharmacy).status_code == 200
    assert len(pharmacy_requests(clinic)) == 1


def test_a_clinic_that_does_not_enforce_works_as_before(exchange_world):
    _, clinic, _ = exchange_world
    give_profile(clinic)
    assert record(clinic).status_code == 201
