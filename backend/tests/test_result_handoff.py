"""The clinical hand-off step after a partner result is reviewed (GHE-13 T-57, DEV-615).

A doctor who reviewed a result may hand its follow-up to a named colleague, who accepts it. The
clinic sees where it is; the patient sees "handoff accepted" only once someone has accepted it.
Unaccepted after 24 hours, fallback included, it goes to the clinic administrator's work queue,
which closes when a handoff for that result is accepted."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.trust import api as trust
from modules.workflow import api as workflow
from tests.test_exchange import body, deliver_all_the_way, made, mine, review_result, world
from tests.test_work_queue import items

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
__all__ = ["world"]                     # the fixture, used by every test here


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def reviewed(world):
    _, clinic, lab = world
    clinic.boss = clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    request_id = made(clinic, lab)
    deliver_all_the_way(lab, request_id)
    assert review_result(clinic, request_id).status_code == 200
    return clinic, request_id


def hand_on(clinic, request_id, to, subject="doc", **extra):
    return clinic.post(f"exchange/requests/{request_id}/handoff",
                       {"to": to, "note": "Please call the patient about the result", **extra},
                       subject=subject)


def offered(clinic, request_id, to, **extra):
    r = hand_on(clinic, request_id, to, **extra)
    assert r.status_code == 201, r.content
    return body(r)["handoff"]["id"]


def accept(clinic, handoff, subject):
    return clinic.post(f"clinician/handoffs/{handoff}/accept", {}, subject=subject)


def clinic_view(clinic, subject="ops"):
    return body(clinic.get("exchange/requests", subject=subject))["requests"][0]


def sweep(clinic, hours):
    clock = FixedClock(utc_now() + dt.timedelta(hours=hours))
    with tenant_transaction(clinic.clinic.ctx):
        return workflow.handoffs.sweep(clock)


# ------------------------------------------------------------------ handing it on
def test_only_a_reviewed_result_can_be_handed_on(world):
    _, clinic, lab = world
    request_id = made(clinic, lab)
    deliver_all_the_way(lab, request_id)                     # delivered, not reviewed
    r = hand_on(clinic, request_id, clinic.doc2)
    assert r.status_code == 409 and body(r)["fields"] == ["state"]


def test_the_doctor_hands_it_on_and_the_clinic_sees_it_waiting(reviewed):
    clinic, request_id = reviewed
    handoff = offered(clinic, request_id, clinic.doc2)
    shown = clinic_view(clinic)["handoff"]
    assert shown["id"] == handoff and shown["state"] == "offered"
    assert shown["holder_name"] and shown["escalated"] is False
    incoming = body(clinic.get("clinician/handoffs", subject="doc2"))["incoming"]
    assert [(h["id"], h["kind"], h["result"]) for h in incoming] == [
        (handoff, "result", request_id)]


def test_one_open_handoff_per_result(reviewed):
    clinic, request_id = reviewed
    offered(clinic, request_id, clinic.doc2)
    r = hand_on(clinic, request_id, clinic.doc2)
    assert r.status_code == 409 and body(r)["fields"] == ["handoff"]


def test_staff_and_patients_cannot_hand_it_on(reviewed):
    clinic, request_id = reviewed
    assert hand_on(clinic, request_id, clinic.doc2, subject="ops").status_code == 403
    assert hand_on(clinic, request_id, clinic.doc2, subject="pat").status_code == 403


def test_a_result_handoff_cannot_be_made_without_its_result(reviewed):
    clinic, _ = reviewed
    r = clinic.post("clinician/handoffs", {"person": clinic.person, "kind": "result",
                                           "to": clinic.doc2, "note": "Follow up"}, subject="doc")
    assert r.status_code == 422 and body(r)["fields"] == ["kind"]


# ------------------------------------------------------------------ what the patient is told
def test_the_patient_sees_handoff_accepted_only_once_it_is_accepted(reviewed):
    clinic, request_id = reviewed
    handoff = offered(clinic, request_id, clinic.doc2)
    assert mine(clinic)[0]["followup_by"] == ""             # offered: not shown
    assert accept(clinic, handoff, "doc2").status_code == 200
    shown = mine(clinic)[0]
    assert shown["state"] == "reviewed" and shown["followup_by"] and shown["followup_since"]
    detail = body(clinic.get(f"exchange/mine/{request_id}", subject="pat"))["result"]
    assert detail["followup_by"] == shown["followup_by"]
    assert clinic_view(clinic)["handoff"]["state"] == "accepted"


def test_a_declined_handoff_goes_back_to_the_doctor_and_the_patient_is_told_nothing(reviewed):
    clinic, request_id = reviewed
    handoff = offered(clinic, request_id, clinic.doc2)
    r = clinic.post(f"clinician/handoffs/{handoff}/decline", {"reason": "On leave"},
                    subject="doc2")
    assert r.status_code == 200
    assert clinic_view(clinic)["handoff"]["state"] == "declined"
    assert mine(clinic)[0]["followup_by"] == ""
    offered(clinic, request_id, clinic.doc2)               # it can be handed on again


# ------------------------------------------------------------------ nobody accepts in time
def test_unaccepted_after_a_day_it_goes_to_the_administrator(reviewed):
    clinic, request_id = reviewed
    offered(clinic, request_id, clinic.doc2)
    assert sweep(clinic, 23) == 0                          # not yet
    assert sweep(clinic, 25) == 1
    shown = clinic_view(clinic)["handoff"]
    assert shown["state"] == "timed_out" and shown["escalated"] is True
    (work,) = [i for i in items(clinic, subject="boss") if i["kind"] == "follow_up_result"]
    assert work["subject"] == request_id and work["assigned_to"] == clinic.boss


def test_the_fallback_does_not_restart_the_day(reviewed):
    clinic, request_id = reviewed
    doc3 = clinic.login("doc3", trust.ActorType.CLINICIAN, "R03")
    handoff = offered(clinic, request_id, clinic.doc2, fallback=doc3)
    clinic.post(f"clinician/handoffs/{handoff}/decline", {"reason": "On leave"}, subject="doc2")
    assert clinic_view(clinic)["handoff"]["holder_name"]          # now with doc3
    assert sweep(clinic, 25) == 1                                 # still the first deadline
    assert clinic_view(clinic)["handoff"]["state"] == "timed_out"


def test_the_administrator_finds_someone_and_the_work_closes_when_they_accept(reviewed):
    clinic, request_id = reviewed
    offered(clinic, request_id, clinic.doc2)
    sweep(clinic, 25)
    choices = body(clinic.get(f"exchange/requests/{request_id}/handoff", subject="boss"))
    assert clinic.doc2 in [c["id"] for c in choices["colleagues"]]
    again = offered(clinic, request_id, clinic.doc2, subject="boss")
    assert [i for i in items(clinic, subject="boss")                 # open until accepted
            if i["kind"] == "follow_up_result"]
    assert accept(clinic, again, "doc2").status_code == 200
    assert not [i for i in items(clinic, subject="boss") if i["kind"] == "follow_up_result"]
    assert mine(clinic)[0]["followup_by"]


def test_other_handoffs_keep_their_old_rules(reviewed):
    clinic, _ = reviewed
    r = clinic.post("clinician/handoffs", {"person": clinic.person, "to": clinic.doc2,
                                           "note": "Please take over"}, subject="doc")
    assert r.status_code == 201
    sweep(clinic, 25)
    assert not [i for i in items(clinic, subject="boss") if i["kind"] == "follow_up_result"]
    sent = json.loads(clinic.get("clinician/handoffs", subject="doc").content)["sent"]
    assert sent[0]["state"] == "timed_out" and sent[0]["escalated_at"] is None


# ------------------------------------------------------------ the decline's audit entry (TC31)
def test_a_decline_is_audited_by_the_person_who_declined(reviewed):
    from modules.evidence.models import AuditEvent

    clinic, request_id = reviewed
    doc3 = clinic.login("doc3", trust.ActorType.CLINICIAN, "R03")
    handoff = offered(clinic, request_id, clinic.doc2, fallback=doc3)
    clinic.post(f"clinician/handoffs/{handoff}/decline", {"reason": "On leave"}, subject="doc2")
    clinic.post(f"clinician/handoffs/{handoff}/decline", {"reason": "Full list"}, subject="doc3")
    with tenant_transaction(clinic.clinic.ctx):
        rows = list(AuditEvent.objects.filter(action="handoff.declined", object_ref=handoff)
                    .order_by("chain_seq").values_list("actor_ref", "reason_code"))
    # The first decline passed it to the fallback (still offered); the second sent it back.
    assert rows == [(clinic.doc2, "offered"), (doc3, "declined")]
