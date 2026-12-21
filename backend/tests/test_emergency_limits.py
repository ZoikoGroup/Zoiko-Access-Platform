# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""Emergency (break-glass) access has limits (GHE-06 AT-33, AT-34, AT-35, DEV-379, DEV-646):
it needs a reason, a note and the password again, a doctor whose registration is in force where
the clinic enforces credentials, and it stops at the hour or when the doctor, or the clinic's
administrator judging it wrong, ends it."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.trust import api as trust
from modules.trust.models import Actor, CareRelationship, EmergencyAccess, Qualification
from tests.test_exchange import give_profile
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
PASSWORD = "Long-Enough-Pass-2026!"
ASK = {"reason": "unconscious", "note": "Brought in unresponsive"}


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def body(r):
    return json.loads(r.content)


@pytest.fixture
def ready(exchange_world):
    _, clinic, _ = exchange_world
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    give_profile(clinic)
    with tenant_transaction(clinic.clinic.ctx):
        trust.set_password(clinic.doc2, login="doc2@example.org", password=PASSWORD, by="system")
    return clinic


def open_access(clinic, **over):
    return clinic.post("clinician/emergency-access",
                       {"person": clinic.person, "password": PASSWORD, **ASK, **over},
                       subject="doc2")


def reads(clinic):
    """Whether doc2 can read this patient's care plans, which only a care link allows."""
    return clinic.get(f"clinician/patients/{clinic.person}/care-plans", subject="doc2").status_code


def test_a_request_without_a_valid_reason_or_note_is_refused(ready):
    for over in ({"reason": ""}, {"reason": "curious"}, {"note": ""}, {"note": "hi"}):
        r = open_access(ready, **over)
        assert r.status_code == 422, over
    assert open_access(ready, password="").status_code == 422
    assert open_access(ready, password="wrong").status_code == 422
    with tenant_transaction(ready.clinic.ctx):
        assert not EmergencyAccess.objects.exists()
    assert reads(ready) != 200


def test_only_a_doctor_can_break_glass(ready):
    r = ready.post("clinician/emergency-access",
                   {"person": ready.person, "password": PASSWORD, **ASK}, subject="boss")
    assert r.status_code == 403
    assert ready.post("clinician/emergency-access", {"person": ready.person, **ASK},
                      subject="pat").status_code == 403


def test_a_lapsed_registration_cannot_break_glass_where_the_clinic_checks(ready):
    assert ready.post("staff/settings", {"privileges_enforced": True},
                      subject="boss").status_code == 200
    search = {"name": "Asha Rao", "birth_date": "1990-04-12"}
    refused = open_access(ready)
    assert refused.status_code == 403 and "credentials" in body(refused).get("fields", [])
    assert ready.post("clinician/emergency-access/search", search,
                      subject="doc2").status_code == 403
    with tenant_transaction(ready.clinic.ctx):
        Qualification.objects.create(
            actor=Actor.objects.get(public_id=ready.doc2), kind="registration", title="GMC",
            issuer="GMC", status="verified", added_by_ref="system",
            expires_on=dt.date.today() + dt.timedelta(days=10),
            cell_id=ready.clinic.ctx.cell_id, tenant_id=ready.clinic.ctx.tenant_id)
    assert ready.post("clinician/emergency-access/search", search,
                      subject="doc2").status_code == 200
    assert open_access(ready).status_code == 201


def test_the_access_is_a_care_link_that_ends_at_the_hour(ready):
    assert reads(ready) != 200
    made = open_access(ready)
    assert made.status_code == 201
    assert reads(ready) == 200
    with tenant_transaction(ready.clinic.ctx):
        link = CareRelationship.objects.get(actor__public_id=ready.doc2, basis="emergency")
        # an hour and a minute on, the same link no longer lets the doctor in
        later = FixedClock(utc_now() + dt.timedelta(minutes=61))
        assert link.valid_until is not None and link.valid_until <= later.now()
        CareRelationship.objects.filter(pk=link.pk).update(
            valid_until=utc_now() - dt.timedelta(minutes=1))
    assert reads(ready) != 200


def test_the_doctor_can_end_it_early_and_only_their_own(ready):
    access = body(open_access(ready))["access"]
    assert reads(ready) == 200
    other = ready.post(f"clinician/emergency-access/{access['id']}/end", {}, subject="doc")
    assert other.status_code == 404 and reads(ready) == 200
    ended = ready.post(f"clinician/emergency-access/{access['id']}/end", {}, subject="doc2")
    assert ended.status_code == 200 and body(ended)["access"]["active"] is False
    assert reads(ready) != 200
    again = ready.post(f"clinician/emergency-access/{access['id']}/end", {}, subject="doc2")
    assert again.status_code == 200
    (use,) = body(ready.get("staff/emergency-access", subject="boss"))["uses"]
    assert use["active"] is False         # the administrator still sees it, to review


def test_a_use_judged_wrong_stops_at_once(ready):
    access = body(open_access(ready))["access"]
    assert reads(ready) == 200
    r = ready.post(f"staff/emergency-access/{access['id']}/review",
                   {"outcome": "not_appropriate", "note": "No clinical reason"}, subject="boss")
    assert r.status_code == 200 and body(r)["use"]["active"] is False
    assert reads(ready) != 200


def test_ending_works_even_where_the_country_has_switched_it_off(ready, settings):
    access = body(open_access(ready))["access"]
    settings.ZOIKO_PACK_GATING = "enforce"
    assert open_access(ready).status_code == 403
    assert ready.post(f"clinician/emergency-access/{access['id']}/end", {},
                      subject="doc2").status_code == 200
