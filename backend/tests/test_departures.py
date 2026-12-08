"""Work waiting on somebody who can no longer do it (GHE-16 TC11, DEV-588): when a person is
suspended or loses their role, nothing stays quietly in their name."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedEmail
from modules.comms import api as comms
from modules.comms import exchange_alerts
from modules.referral import api as referral
from modules.trust import api as trust
from modules.trust.models import RoleAssignment
from modules.workflow import api as workflow
from modules.workflow import departures
from tests.test_api import book
from tests.test_referral import Clinic2
from tests.test_work_queue import deliver, items

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    workflow.register_subscribers()


class Team(Clinic2):
    doc3: str
    desk2: str


@pytest.fixture
def c():
    clinic = Team()                       # doc2 is the named referral owner
    clinic.doc3 = clinic.login("doc3", trust.ActorType.CLINICIAN, "R03")
    clinic.desk2 = clinic.login("ops2", trust.ActorType.FACILITY_USER, "R04")
    return clinic


def suspend(c, actor):
    r = c.post(f"staff/members/{actor}/status", {"status": "suspended"}, subject="boss")
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def offer(c, to, fallback=""):
    r = c.post("clinician/handoffs", {"person": c.person, "to": to, "fallback": fallback,
                                      "note": "Please take over"}, subject="doc")
    assert r.status_code == 201, r.content
    return r.json()["handoff"]["id"]


def sent_handoff(c):
    (row,) = c.get("clinician/handoffs", subject="doc").json()["sent"]
    return row


def claimed_item(c):
    deliver()
    item = items(c)[0]["id"]
    assert c.post(f"staff/work/{item}/claim", subject="ops").status_code == 200
    return item


def staff_task(c, owner):
    plan = c.post(f"clinician/patients/{c.person}/care-plans",
                  {"title": "Recovery", "goals": ["Walk daily"]}, subject="doc")
    assert plan.status_code == 201, plan.content
    made = c.post(f"care-plans/{plan.json()['plan']['id']}/task",
                  {"title": "Call the patient", "owner_kind": "staff", "owner": owner},
                  subject="doc")
    assert made.status_code == 201, made.content
    return plan.json()["plan"]["id"]


def test_work_a_suspended_person_had_taken_can_be_taken_by_someone_else(c):
    from tests.test_messaging import started

    started(c)
    item = claimed_item(c)
    answer = suspend(c, c.desk)
    assert c.post(f"staff/work/{item}/claim", subject="ops2").status_code == 200
    assert answer["moved"]["work_items"] == 1


def test_a_handoff_waiting_on_them_goes_to_the_fallback_at_once(c):
    offer(c, c.doc2, c.doc3)
    answer = suspend(c, c.doc2)
    row = sent_handoff(c)
    assert (row["state"], row["holder"], row["decline_reason"]) == (
        "offered", c.doc3, "recipient_left")
    assert answer["moved"]["handoffs"] == 1


def test_with_no_fallback_it_goes_back_to_the_sender_and_says_why(c):
    offer(c, c.doc2)
    suspend(c, c.doc2)
    row = sent_handoff(c)
    assert (row["state"], row["holder"], row["decline_reason"]) == (
        "timed_out", c.doc, "recipient_left")


def test_a_suspended_referral_owner_is_taken_out_of_the_inbox(c):
    answer = suspend(c, c.doc2)
    with tenant_transaction(c.clinic.ctx):
        assert c.doc2 not in (referral.inbox_dict(c.clinic.org) or {}).values()
    assert answer["moved"]["referral_inboxes"] == 1


def test_a_care_task_they_owned_no_longer_has_their_name(c):
    staff_task(c, c.doc2)
    answer = suspend(c, c.doc2)
    (plan,) = c.get(f"clinician/patients/{c.person}/care-plans", subject="doc").json()["plans"]
    assert plan["tasks"][0]["owner"] == ""
    assert answer["moved"]["care_tasks"] == 1


def test_a_role_ended_by_any_route_is_picked_up_by_the_worker(c):
    offer(c, c.doc2, c.doc3)
    with tenant_transaction(c.clinic.ctx):
        held = RoleAssignment.objects.get(actor__public_id=c.doc2, role__role_code="R03")
        trust.end_assignment(held.public_id, reason="left_clinic", by="system")
    assert departures.release_all_tenants() >= 1
    assert sent_handoff(c)["holder"] == c.doc3


def test_a_critical_result_is_never_sent_to_a_doctor_who_has_left(c, monkeypatch):
    monkeypatch.setattr(exchange_alerts.trust, "verified_login_email_of_actor",
                        lambda ref: "gone@example.org")
    monkeypatch.setattr(exchange_alerts, "text_critical", lambda ref: pytest.fail("texted"))
    monkeypatch.setattr(exchange_alerts, "push_to_login", lambda *a, **k: pytest.fail("pushed"))
    suspend(c, c.doc2)
    with tenant_transaction(c.clinic.ctx):
        assert comms.alert_critical_result(c.doc2, request_ref="REQ0001") == 0
        assert not QueuedEmail.objects.filter(kind="critical_result").exists()
        (failure,) = comms.open_urgent_failures()
    assert failure["orderer"] == c.doc2


def test_nothing_moves_for_somebody_who_still_works_here(c):
    offer(c, c.doc2, c.doc3)
    staff_task(c, c.doc2)
    assert departures.release_all_tenants() == 0
    assert sent_handoff(c)["holder"] == c.doc2


def test_bringing_them_back_does_not_take_the_work_back(c):
    offer(c, c.doc2, c.doc3)
    suspend(c, c.doc2)
    again = c.post(f"staff/members/{c.doc2}/status", {"status": "active"}, subject="boss")
    assert again.status_code == 200
    assert sent_handoff(c)["holder"] == c.doc3


def test_what_still_needs_a_person_is_listed_without_naming_a_patient(c):
    c.add_times(c.doc2)
    booked_with = book(c, c.slot_of("doc2"), subject="pat")
    assert booked_with.status_code == 201, booked_with.content
    staff_task(c, c.doc2)
    suspend(c, c.doc2)
    got = c.get("staff/departed-work", subject="boss")
    assert got.status_code == 200, got.content
    found = got.json()
    assert [row["who"] for row in found["appointments"]] == ["doc2"]
    assert len(found["care_tasks"]) == 1 and found["results"] == []
    assert c.person not in got.content.decode() and "Call the patient" not in got.content.decode()
    assert c.get("staff/departed-work", subject="ops").status_code == 403


def test_a_task_with_nobody_named_can_be_given_to_a_colleague(c):
    plan = staff_task(c, c.doc2)
    suspend(c, c.doc2)
    url = f"clinician/patients/{c.person}/care-plans"
    task = c.get(url, subject="doc").json()["plans"][0]["tasks"][0]["id"]
    assert plan and c.post(f"care-tasks/{task}/owner", {"owner": c.doc2},
                           subject="doc").status_code == 422        # not to somebody who left
    given = c.post(f"care-tasks/{task}/owner", {"owner": c.doc3}, subject="doc")
    assert given.status_code == 200 and given.json()["task"]["owner"] == c.doc3, given.content
