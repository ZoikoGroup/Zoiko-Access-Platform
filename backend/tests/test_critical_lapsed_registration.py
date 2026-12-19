"""A critical result is not sent to a doctor who may no longer review it (GHE-06 AT-37, DEV-690).

The review itself is refused once a registration has lapsed (test_safety_gaps.py). This covers the
alert: it must not go to that doctor as if they could act, and the clinic is told to reach someone
else, the same as for a doctor who has left (test_departures.py)."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from modules.comms import api as comms
from modules.comms import exchange_alerts
from modules.trust.models import Qualification
from tests.test_referral import Clinic2
from tests.test_safety_gaps import registration

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
GONE = {"expires_on": dt.date.today() - dt.timedelta(days=1)}


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def c(monkeypatch):
    clinic = Clinic2()
    monkeypatch.setattr(exchange_alerts.trust, "verified_login_email_of_actor",
                        lambda ref: "doc@example.org")
    monkeypatch.setattr(exchange_alerts, "text_critical", lambda ref: 0)
    return clinic


def enforce(c, on=True):
    r = c.post("staff/settings", {"privileges_enforced": on}, subject="boss")
    assert r.status_code == 200, r.content


def alert(c):
    with tenant_transaction(c.clinic.ctx):
        sent = comms.alert_critical_result(c.doc, request_ref="REQ0001")
        return sent, len(comms.open_urgent_failures())


def pushed(monkeypatch):
    out = []
    monkeypatch.setattr(exchange_alerts, "push_to_login", lambda *a, **k: out.append(a))
    return out


def test_a_doctor_whose_registration_is_in_force_is_alerted_as_before(c, monkeypatch):
    enforce(c)
    registration(c)
    sent_to = pushed(monkeypatch)
    assert alert(c) == (1, 0) and len(sent_to) == 1


@pytest.mark.parametrize("lapsed", [GONE, {"status": "withdrawn"}], ids=["expired", "withdrawn"])
def test_a_doctor_whose_registration_has_lapsed_is_not_alerted_and_the_clinic_is_told(
        c, monkeypatch, lapsed):
    enforce(c)
    mine = registration(c)
    with tenant_transaction(c.clinic.ctx):
        Qualification.objects.filter(pk=mine.pk).update(**lapsed)
    sent_to = pushed(monkeypatch)
    sent, open_failures = alert(c)
    assert sent == 0 and open_failures == 1 and sent_to == []
    with tenant_transaction(c.clinic.ctx):
        (failure,) = comms.open_urgent_failures()
    assert failure["orderer"] == c.doc


def test_a_clinic_that_does_not_check_registrations_alerts_as_before(c, monkeypatch):
    enforce(c, on=False)
    sent_to = pushed(monkeypatch)
    assert alert(c) == (1, 0) and len(sent_to) == 1


def test_someone_who_is_not_a_doctor_is_never_held_back(c, monkeypatch):
    enforce(c)
    sent_to = pushed(monkeypatch)
    with tenant_transaction(c.clinic.ctx):
        assert comms.alert_critical_result(c.desk, request_ref="REQ0002") == 1
    assert len(sent_to) == 1
