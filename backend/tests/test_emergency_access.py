"""Break-glass emergency access (DEV-415, LEAD DECISION 30 Nov 2026: yes, with safeguards):
doctors only, two-step proved again, the patient identified exactly, a listed reason, read-only,
60 minutes, the patient told, and every use reviewed by an administrator."""
import datetime as dt

import pytest

from foundation.cell_context import bind_context, tenant_transaction
from foundation.errors import ZoikoError
from modules.comms import api as comms
from modules.policy import api as policy
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_exchange import body, give_profile
from tests.test_platform import Platform
from tests.test_waitlist import deliver

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def on(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    comms.register_subscribers()


@pytest.fixture
def clinic():
    Platform()
    c = Practice()
    c.boss = c.login("boss", trust.ActorType.FACILITY_USER, "R13")
    give_profile(c, name="Asha Rao", birth="1990-04-12")
    return c


def allowed(c, actor, operation, purpose):
    with bind_context(c.clinic.ctx):
        try:
            policy.authorize(actor_public_id=actor, operation=operation, purpose_code=purpose,
                             subject_ref=c.person, announce=False)
            return True
        except ZoikoError:
            return False


def open_session(c, doctor=None, reason="unconscious"):
    with tenant_transaction(c.clinic.ctx):
        person = trust.emergency.find_exactly("rao asha", "1990-04-12")     # any word order
        return trust.emergency.start(actor_ref=doctor or c.doc2, organization_ref=c.clinic.org,
                                     person_ref=person, reason=reason)


def test_without_two_step_sign_in_a_doctor_cannot_start_one(clinic):
    r = clinic.post("clinician/emergency-access",
                    {"name": "Asha Rao", "birth_date": "1990-04-12", "reason": "unconscious"},
                    subject="doc2")
    assert r.status_code == 403 and b"two_step_required" in r.content
    assert clinic.post("clinician/emergency-access", {}, subject="ops").status_code == 403


def test_the_patient_must_be_identified_exactly(clinic):
    with tenant_transaction(clinic.clinic.ctx):
        assert trust.emergency.find_exactly("Asha Rao", "1990-04-12") == clinic.person
        for name, born in (("Asha Ra", "1990-04-12"), ("Asha Rao", "1990-12-04"),
                           ("Asha Rao", "not a date"), ("A", "1990-04-12")):
            with pytest.raises(ZoikoError):
                trust.emergency.find_exactly(name, born)


def test_a_session_opens_read_access_only_for_its_doctor_and_only_while_open(clinic):
    doc2 = clinic.doc2                                       # does not treat the patient
    assert not allowed(clinic, doc2, "read:person", "DIRECT_CARE")
    assert not allowed(clinic, doc2, "read:note", "EMERGENCY_ACCESS")   # no session yet
    made = open_session(clinic)
    assert made["open"] and made["reason"] == "unconscious"
    assert allowed(clinic, doc2, "read:person", "EMERGENCY_ACCESS")
    assert allowed(clinic, doc2, "read:note", "EMERGENCY_ACCESS")
    assert not allowed(clinic, doc2, "write:note", "EMERGENCY_ACCESS")   # read only
    assert not allowed(clinic, doc2, "read:person", "DIRECT_CARE")      # only under that purpose
    assert not allowed(clinic, clinic.doc, "read:note", "EMERGENCY_ACCESS")  # not his session
    with tenant_transaction(clinic.clinic.ctx):
        later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=61)
        assert trust.emergency.is_open(doc2, clinic.person)
        assert not trust.emergency.is_open(doc2, clinic.person, at=later)       # 60 minutes
        trust.emergency.end(access_ref=made["id"], actor_ref=doc2)
    assert not allowed(clinic, doc2, "read:note", "EMERGENCY_ACCESS")


def test_the_patient_is_told(clinic):
    open_session(clinic)
    deliver()
    notices = body(clinic.get("notifications", subject="pat"))["notifications"]
    assert any(n["kind"] == "emergency_access" for n in notices)


def test_every_use_is_reviewed_by_an_administrator_and_an_unjustified_one_is_an_incident(clinic):
    made = open_session(clinic)
    listed = body(clinic.get("staff/emergency-access", subject="boss"))
    assert [s["id"] for s in listed["sessions"]] == [made["id"]] and listed["overdue"] == 0
    assert clinic.get("staff/emergency-access", subject="ops").status_code == 403
    path = f"staff/emergency-access/{made['id']}/review"
    assert clinic.post(path, {"outcome": "not_justified", "note": ""},
                       subject="boss").status_code == 422             # say why
    done = clinic.post(path, {"outcome": "not_justified", "note": "No emergency recorded"},
                       subject="boss")
    assert done.status_code == 200 and body(done)["session"]["review"] == "not_justified"
    again = clinic.post(path, {"outcome": "justified", "note": ""}, subject="boss")
    assert again.status_code == 409                                   # once only
    with tenant_transaction(clinic.clinic.ctx):
        late = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=73)
        trust.emergency.end(access_ref=made["id"], actor_ref=clinic.doc2)
        second = trust.emergency.start(actor_ref=clinic.doc2, organization_ref=clinic.clinic.org,
                                       person_ref=clinic.person, reason="urgent_treatment")
        assert trust.emergency.overdue_count(clinic.clinic.org) == 0
        from foundation.timeutil import FixedClock

        assert trust.emergency.overdue_count(clinic.clinic.org, clock=FixedClock(late)) == 1
        with pytest.raises(ZoikoError):                               # never your own
            trust.emergency.review(access_ref=second["id"], organization_ref=clinic.clinic.org,
                                   reviewer_ref=clinic.doc2, outcome="justified", note="")
