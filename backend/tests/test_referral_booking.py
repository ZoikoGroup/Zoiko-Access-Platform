# ruff: noqa: F811
"""An accepted referral puts the patient on the receiving clinic's waiting list (DEV-750)."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.referral.models import Referral
from modules.waitlist.models import WaitEntry
from tests.test_referral import c as c  # noqa: F401
from tests.test_referral import issued

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def entries(c):
    with tenant_transaction(c.clinic.ctx):
        return list(WaitEntry.objects.filter(service_ref=c.cardiology))


def staff_list(c):
    r = c.get("staff/waitlist", subject="ops")
    assert r.status_code == 200, r.content
    return json.loads(r.content)["entries"]


def test_accepting_a_referral_puts_the_patient_on_the_waiting_list(c):
    made = issued(c)
    assert entries(c) == []                                    # nothing until it is accepted
    assert c.decide(made["id"], "accepted").status_code == 200
    [entry] = entries(c)
    assert entry.person_ref == c.person and entry.state == "waiting"
    assert entry.priority == 0 and entry.referral_ref == made["id"]
    with tenant_transaction(c.clinic.ctx):
        assert Referral.objects.get(public_id=made["id"]).waitlist_ref == entry.public_id
    [row] = staff_list(c)                                      # reception sees them, and why
    assert row["patient"] == c.person and row["from_referral"] is True


def test_an_urgent_referral_goes_in_as_urgent(c):
    made = issued(c, urgency="urgent")
    c.decide(made["id"], "accepted")
    [entry] = entries(c)
    assert entry.priority == 2 and entry.priority_reason == "clinical_urgency"
    assert staff_list(c)[0]["priority"] == 2


def test_declining_or_asking_for_more_adds_nobody(c):
    first = issued(c)
    assert c.decide(first["id"], "needs_info", "Please send the ECG").status_code == 200
    assert entries(c) == []
    assert c.decide(first["id"], "declined", "Not this clinic").status_code == 200
    assert entries(c) == []


def test_a_patient_already_waiting_keeps_the_one_entry_and_an_urgent_referral_raises_it(c):
    assert c.post("waitlist", {"service": c.cardiology}, subject="pat").status_code == 201
    made = issued(c, urgency="urgent")
    c.decide(made["id"], "accepted")
    [entry] = entries(c)                                       # not a second one
    assert entry.priority == 2 and entry.referral_ref == made["id"]


def test_the_waiting_list_entry_is_a_clinic_only_marker_the_patient_does_not_see(c):
    made = issued(c, urgency="urgent")
    c.decide(made["id"], "accepted")
    mine = json.loads(c.get("waitlist", subject="pat").content)["entries"]
    assert len(mine) == 1 and "priority" not in mine[0] and "from_referral" not in mine[0]
