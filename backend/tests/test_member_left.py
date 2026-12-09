"""A team member leaves while work is waiting for them (GHE-16 TC11, DEV-436): suspending them
hands their open work back to the clinic's queue and moves care offered to them on, in the same
step, so nothing waits on someone who will never act on it."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from modules.workflow import api as workflow
from tests.test_clinician import Practice
from tests.test_messaging import started
from tests.test_work_queue import deliver, items

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    workflow.register_subscribers()


@pytest.fixture
def p():
    practice = Practice()
    practice.name_referral_owner()                       # adds "boss", the administrator
    with tenant_transaction(practice.clinic.ctx):
        trust.ensure_care_relationship(
            actor_public_id=practice.doc, person_public_id=practice.person,
            basis=trust.CareBasis.CARE_TEAM, organization_ref=practice.clinic.org, by="system")
    return practice


def suspend(p, member, status="suspended"):
    r = p.post(f"staff/members/{member}/status", {"status": status}, subject="boss")
    assert r.status_code == 200, r.content
    return json.loads(r.content)["member"]


def offer(p, to, fallback=""):
    body = {"person": p.person, "to": to, "note": "Please take over next week"}
    if fallback:
        body["fallback"] = fallback
    r = p.post("clinician/handoffs", body, subject="doc")
    assert r.status_code == 201, r.content
    return json.loads(r.content)["handoff"]["id"]


def sent(p):
    return {h["id"]: h for h in
            json.loads(p.get("clinician/handoffs", subject="doc").content)["sent"]}


def test_work_held_by_someone_who_left_goes_back_to_the_clinics_queue(p):
    started(p)
    deliver()
    item = items(p, subject="boss")[0]["id"]
    assert p.post(f"staff/work/{item}/claim", subject="ops").status_code == 200
    done = suspend(p, p.desk)
    assert done["released"] == 1
    (row,) = items(p, subject="boss")
    assert row["id"] == item and row["assigned_to"] in ("", None)
    p.staff("ops2")                                      # a colleague can now take it
    assert p.post(f"staff/work/{item}/claim", subject="ops2").status_code == 200
    with tenant_transaction(p.clinic.ctx):
        event = AuditEvent.objects.get(action="workitem.release")
        assert event.reason_code == "member_left" and event.object_ref == item


def test_other_peoples_work_is_not_touched(p):
    started(p)
    deliver()
    item = items(p, subject="boss")[0]["id"]
    p.staff("ops2")
    p.post(f"staff/work/{item}/claim", subject="ops2")
    assert suspend(p, p.desk)["released"] == 0
    assert items(p, subject="boss")[0]["assigned_to"] != ""


def test_care_offered_to_someone_who_left_goes_to_the_fallback(p):
    doc3 = p.login("doc3", trust.ActorType.CLINICIAN, "R03")
    handoff = offer(p, p.doc2, fallback=doc3)
    assert suspend(p, p.doc2)["rerouted"] == 1
    moved = sent(p)[handoff]
    assert moved["holder"] == doc3 and moved["state"] == "offered"
    url = f"clinician/handoffs/{handoff}/accept"
    assert p.post(url, {}, subject="doc3").status_code == 200


def test_with_no_fallback_it_comes_back_to_the_sender_who_sees_it(p):
    handoff = offer(p, p.doc2)
    suspend(p, p.doc2)
    back = sent(p)[handoff]
    assert back["holder"] == p.doc and back["state"] == "declined"


def test_a_fallback_who_already_left_is_never_offered_it(p):
    doc3 = p.login("doc3", trust.ActorType.CLINICIAN, "R03")
    handoff = offer(p, p.doc2, fallback=doc3)
    suspend(p, doc3)                                     # the fallback leaves first
    suspend(p, p.doc2)
    assert sent(p)[handoff]["holder"] == p.doc


def test_restoring_someone_gives_nothing_back_automatically(p):
    started(p)
    deliver()
    item = items(p, subject="boss")[0]["id"]
    p.post(f"staff/work/{item}/claim", subject="ops")
    suspend(p, p.desk)
    restored = suspend(p, p.desk, status="active")
    assert "released" not in restored
    assert items(p, subject="boss")[0]["assigned_to"] in ("", None)
