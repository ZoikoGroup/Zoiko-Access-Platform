# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""The CSO-approved escalation protocol for unanswered clinical handoffs (GHE-18 E-10, DEV-741).

Safety officers write how long a handoff may wait before the clinic administrator is told, a
second officer approves it, and the worker applies it by itself, whether or not the API is used."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from modules.workflow import api as workflow
from tests.test_exchange import body, world  # noqa: F401
from tests.test_packs import call
from tests.test_work_queue import items

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def staffed(world):
    platform, clinic, _ = world
    for subject, role in (("sam", "R11"), ("iyer", "R12"), ("noor", "R12")):
        platform.staff(subject, role)
    clinic.boss = clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return platform, clinic


def listed(w, who="sam"):
    r = call(w, "GET", "platform/escalation-protocols", who=who)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def propose(w, hours=4, who="iyer", basis="A doctor should answer within four hours by day"):
    return call(w, "POST", "platform/escalation-protocols",
                {"wait_hours": hours, "basis": basis}, who)


def in_force(w, hours=4):
    made = json.loads(propose(w, hours).content)["protocol"]
    r = call(w, "POST", f"platform/escalation-protocols/{made['id']}/approve", {}, "noor")
    assert r.status_code == 200, r.content
    return made


def offer(clinic):
    r = clinic.post("clinician/handoffs", {"person": clinic.person, "to": clinic.doc2,
                                           "note": "Please take over"}, subject="doc")
    assert r.status_code == 201, r.content
    return json.loads(r.content)["handoff"]["id"]


def run_worker(hours):
    clock = FixedClock(utc_now() + dt.timedelta(hours=hours))
    return workflow.handoffs.sweep_all_tenants(clock)


def waiting_work(clinic):
    return [i for i in items(clinic, subject="boss") if i["kind"] == "escalated_handoff"]


# ------------------------------------------------------------------ writing and approving it
def test_one_officer_proposes_and_another_approves_it(staffed):
    platform, _ = staffed
    made = json.loads(propose(platform, 4).content)["protocol"]
    assert made["status"] == "proposed" and made["revision"] == 1
    assert listed(platform)["wait_hours"] is None                   # not in force yet
    own = call(platform, "POST", f"platform/escalation-protocols/{made['id']}/approve", {}, "iyer")
    assert own.status_code == 403                                   # never your own
    done = call(platform, "POST", f"platform/escalation-protocols/{made['id']}/approve", {}, "noor")
    assert done.status_code == 200 and json.loads(done.content)["protocol"]["status"] == "approved"
    assert listed(platform)["wait_hours"] == 4


def test_support_can_read_it_but_not_write_or_decide(staffed):
    platform, _ = staffed
    made = json.loads(propose(platform, 4).content)["protocol"]
    assert listed(platform, "sam")["protocols"][0]["id"] == made["id"]
    assert propose(platform, 3, who="sam").status_code == 403
    assert call(platform, "POST", f"platform/escalation-protocols/{made['id']}/approve",
                {}, "sam").status_code == 403


@pytest.mark.parametrize("hours", [0, 25, -1, "4", 4.5, True, None])
def test_the_wait_must_be_whole_hours_from_one_to_twenty_four(staffed, hours):
    assert propose(staffed[0], hours).status_code == 422


def test_the_reason_is_required(staffed):
    assert propose(staffed[0], basis="short").status_code == 422
    assert propose(staffed[0], basis=None).status_code == 422


def test_only_one_proposal_waits_at_a_time_and_a_rejection_needs_a_reason(staffed):
    platform, _ = staffed
    first = json.loads(propose(platform, 4).content)["protocol"]
    assert propose(platform, 2).status_code == 409
    path = f"platform/escalation-protocols/{first['id']}/reject"
    assert call(platform, "POST", path, {}, "noor").status_code == 422
    r = call(platform, "POST", path, {"reason": "Too long for urgent results"}, "noor")
    assert r.status_code == 200 and json.loads(r.content)["protocol"]["status"] == "rejected"
    assert listed(platform)["wait_hours"] is None
    assert propose(platform, 2).status_code == 201                  # now a new one may be proposed


def test_a_newer_approval_replaces_the_one_in_force(staffed):
    platform, _ = staffed
    in_force(platform, 6)
    newer = json.loads(propose(platform, 2, who="noor").content)["protocol"]
    assert call(platform, "POST", f"platform/escalation-protocols/{newer['id']}/approve",
                {}, "iyer").status_code == 200
    got = listed(platform)
    assert got["wait_hours"] == 2
    assert [p["status"] for p in got["protocols"]] == ["approved", "superseded"]


def test_a_decided_protocol_cannot_be_decided_again(staffed):
    platform, _ = staffed
    made = in_force(platform, 4)
    assert call(platform, "POST", f"platform/escalation-protocols/{made['id']}/approve",
                {}, "iyer").status_code == 409


# ------------------------------------------------------------------ what the worker does
def test_with_no_approved_protocol_a_care_handoff_is_not_escalated(staffed):
    _, clinic = staffed
    offer(clinic)
    run_worker(5)
    assert waiting_work(clinic) == []


def test_an_unaccepted_handoff_goes_to_the_administrator_once_the_wait_is_up(staffed):
    platform, clinic = staffed
    in_force(platform, 4)
    handoff = offer(clinic)
    assert run_worker(3) == 0 and waiting_work(clinic) == []         # not yet
    assert run_worker(5) == 1
    (work,) = waiting_work(clinic)
    assert work["subject"] == handoff and work["assigned_to"] == clinic.boss
    assert run_worker(6) == 0 and len(waiting_work(clinic)) == 1     # only once
    sent = json.loads(clinic.get("clinician/handoffs", subject="doc").content)["sent"]
    assert sent[0]["state"] == "offered" and sent[0]["escalated_at"]  # still waiting for someone
    assert AuditEvent.objects.filter(action="handoff.escalated").count() == 1


def test_the_work_closes_when_the_handoff_is_accepted(staffed):
    platform, clinic = staffed
    in_force(platform, 4)
    handoff = offer(clinic)
    run_worker(5)
    accepted = clinic.post(f"clinician/handoffs/{handoff}/accept", {}, subject="doc2")
    assert accepted.status_code == 200
    assert waiting_work(clinic) == []


def test_the_work_closes_when_the_sender_withdraws_the_handoff(staffed):
    platform, clinic = staffed
    in_force(platform, 4)
    handoff = offer(clinic)
    run_worker(5)
    withdrawn = clinic.post(f"clinician/handoffs/{handoff}/cancel", {}, subject="doc")
    assert withdrawn.status_code == 200
    assert waiting_work(clinic) == []


def test_an_accepted_handoff_is_never_escalated(staffed):
    platform, clinic = staffed
    in_force(platform, 4)
    handoff = offer(clinic)
    clinic.post(f"clinician/handoffs/{handoff}/accept", {}, subject="doc2")
    run_worker(10)
    assert waiting_work(clinic) == []


def test_the_worker_needs_no_api_call(staffed):
    platform, clinic = staffed
    in_force(platform, 1)
    offer(clinic)
    with tenant_transaction(clinic.clinic.ctx):                     # straight to the sweep
        protocol_rows = workflow.handoffs.sweep(
            FixedClock(utc_now() + dt.timedelta(hours=2)), protocol=(1, 1))
    assert protocol_rows == 1
