"""GHE-12 WF-T29, WF-T44, WF-T45, WF-T47 (DEV-499): a partner's signed message moves a workflow.

Only a key the clinic allowed "partner.workflow." messages can do it; the same message delivered
again moves nothing twice; "outcome unknown" puts the workflow into reconciliation, which stops it
being closed; a message the engine cannot use is held for a person, never retried for ever."""
import json

import pytest

from foundation import dispatch
from foundation.cell_context import tenant_transaction
from foundation.outbox import relay_once
from modules.integration.models import InboundEvent
from modules.orchestration import subscribers
from tests.test_orchestration import PATH, current, define, fetch, move, started, walk
from tests.test_orchestration import p as p  # noqa: F401  (the fixture)
from tests.test_partner_events import body_of, partner, send

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
PROGRESS = "partner.workflow.progress.v1"
UNKNOWN = "partner.workflow.outcome_unknown.v1"


@pytest.fixture(autouse=True)
def wired(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.WORKFLOW_CLINICAL_ENABLED = False
    subscribers.register_subscribers()


def deliver():
    for _ in range(4):
        relay_once(dispatch.dispatch)


def lab(p, types=("partner.lab.", "partner.workflow.")):
    return partner(p, label="Imaging partner", types=types)


def say(c, kind=PROGRESS, delivery="delivery-0001", **data):
    r = send(c, body_of(kind, **data), delivery)
    return r.status_code, json.loads(r.content)


def held(p, message_id):
    with tenant_transaction(p.clinic.ctx):
        row = InboundEvent.objects.get(public_id=message_id)
    return row.state, row.reason


def ready(p):
    define(p)
    return walk(p, started(p), PATH, upto="validated")


# ------------------------------------------------------------------ moving forward
def test_an_approved_partner_moves_the_workflow_on_its_own_message(p):
    inst, c = ready(p), lab(p)
    status, answer = say(c, workflow=inst["public_id"], state="in_progress")
    assert status == 202
    deliver()
    assert current(p, inst)["state"] == "in_progress"
    steps = [s for s in fetch(p, inst)["steps"] if s["actor"] == c["public_id"]]
    assert [s["to_state"] for s in steps] == ["accepted", "in_progress"]      # one at a time
    assert {e["ref"] for s in steps for e in s["evidence"]} == {answer["id"]}
    assert held(p, answer["id"]) == ("received", "")


# ------------------------------------------------------------------ WF-T44: the same twice
def test_the_same_message_delivered_again_moves_nothing_twice(p):
    inst, c = ready(p), lab(p)
    say(c, workflow=inst["public_id"], state="accepted")
    status, again = say(c, workflow=inst["public_id"], state="accepted")
    assert status == 202 and again["duplicate"] is True
    deliver()
    deliver()
    say(c, delivery="delivery-0002", workflow=inst["public_id"], state="accepted")   # a resend
    deliver()
    moved = [s for s in fetch(p, inst)["steps"] if s["to_state"] == "accepted"]
    assert len(moved) == 1 and current(p, inst)["version"] == inst["version"] + 1


# ------------------------------------------------------------------ WF-T29: an unapproved key
def test_a_key_not_allowed_workflow_messages_cannot_move_one(p):
    inst = ready(p)
    other = lab(p, types=("partner.lab.",))
    status, answer = say(other, workflow=inst["public_id"], state="in_progress")
    assert status == 422 and answer["held"] is True
    deliver()
    assert current(p, inst)["state"] == "validated"


def test_a_suspended_key_is_refused_at_the_door(p):
    inst, c = ready(p), lab(p)
    r = p.post(f"staff/integrations/partners/{c['public_id']}/suspend", {}, subject="boss")
    assert r.status_code == 200, r.content
    status, _ = say(c, workflow=inst["public_id"], state="in_progress")
    assert status == 401
    deliver()
    assert current(p, inst)["state"] == "validated"


# ------------------------------------------------------------------ WF-T45: outcome unknown
def test_an_unknown_outcome_puts_the_workflow_into_reconciliation_and_stops_closing(p):
    define(p)
    inst = walk(p, started(p), PATH, upto="output_available")
    c = lab(p)
    say(c, UNKNOWN, workflow=inst["public_id"])
    deliver()
    now = current(p, inst)
    assert now["overlay"] == "reconciling" and now["state"] == "output_available"
    assert move(p, now, "closed").status_code != 200
    assert current(p, inst)["state"] == "output_available"


# ------------------------------------------------------------------ WF-T47: cannot be used
@pytest.mark.parametrize("data,reason", [
    ({"state": "clinical_reviewed"}, "workflow_state_refused"),       # a person's step
    ({"state": "closed"}, "workflow_state_refused"),
    ({"state": "in_progress", "extra": "x"}, "workflow_unreadable"),
    ({}, "workflow_unreadable"),                                       # no state
])
def test_a_message_the_engine_cannot_use_is_held_with_its_reason(p, data, reason):
    inst, c = ready(p), lab(p)
    _, answer = say(c, workflow=inst["public_id"], **data)
    deliver()
    deliver()
    assert held(p, answer["id"]) == ("quarantined", reason)
    assert current(p, inst)["state"] == "validated"


def test_a_message_for_an_unknown_or_finished_workflow_is_held(p):
    c = lab(p)
    _, answer = say(c, workflow="wfi-does-not-exist-0001", state="accepted")
    deliver()
    assert held(p, answer["id"]) == ("quarantined", "workflow_not_found")
    define(p)
    done = walk(p, started(p), PATH)
    _, late = say(c, delivery="delivery-0002", workflow=done["public_id"], state="accepted")
    deliver()
    assert held(p, late["id"]) == ("quarantined", "workflow_finished")


# ------------------------------------------------------------------ API T-58 (DEV-589)
def test_a_result_a_partner_delivers_cannot_close_the_pathway_without_a_person(p, settings):
    """A clinically consequential event from a partner (its result) needs a person's review,
    naming that very result, before the pathway can close; the partner can never close it."""
    from tests.test_orchestration import CLINICAL_PATH, go

    settings.WORKFLOW_CLINICAL_ENABLED = True
    define(p, key="lab-flow", path=CLINICAL_PATH)
    inst = walk(p, started(p, key="lab-flow"), CLINICAL_PATH, upto="in_progress")
    c = lab(p)
    _, delivered = say(c, workflow=inst["public_id"], state="output_available")
    deliver()
    now = current(p, inst)
    assert now["state"] == "output_available" and now["output"] == {"ref": delivered["id"]}
    _, closing = say(c, delivery="delivery-0002", workflow=inst["public_id"], state="closed")
    deliver()
    assert held(p, closing["id"]) == ("quarantined", "workflow_state_refused")
    assert move(p, now, "closed").status_code == 422                    # a person has not looked
    reviewed = go(p, now, "clinical_reviewed", evidence=[
        {"kind": "review_attestation", "ref": "signed-review-0001"},
        {"kind": "output_reference", "ref": delivered["id"]}])
    handed = go(p, reviewed, "handoff_acknowledged")
    assert go(p, handed, "closed")["state"] == "closed"


# ------------------------------------------------------- WF-T59: the partner's contract ends
def test_when_the_partner_is_stopped_its_patients_are_handed_to_the_owner_once(p):
    from modules.orchestration import api as orchestration
    from tests.test_orchestration import escalations
    from tests.test_overdue_alert import give_address, mail

    def sweep():
        with tenant_transaction(p.clinic.ctx):
            return orchestration.escalate_partner_stops()

    inst, c = ready(p), lab(p)
    other = ready_other(p)
    say(c, workflow=inst["public_id"], state="accepted")
    deliver()
    give_address(p, p.desk, "desk@clinic.example")
    assert sweep() == 0                                          # the partner is still live
    r = p.post(f"staff/integrations/partners/{c['public_id']}/suspend", {}, subject="boss")
    assert r.status_code == 200, r.content
    assert sweep() == 1                                          # only the one it was moving
    assert sweep() == 0                                          # never twice
    [esc] = escalations(p)
    assert esc["status"] == "open" and esc["alerted_at"]
    assert current(p, inst)["overlay"] == "at_risk"
    assert current(p, other)["overlay"] == "clear"
    [(to, kind, body)] = mail(p)
    assert (to, kind) == ("desk@clinic.example", "workflow_partner_stopped")
    assert "subject-0001" not in body


def ready_other(p):
    return walk(p, started(p, subject="subject-0002"), PATH, upto="validated")


# ------------------------------------------------------- DEV-709: live for lab and home care only
@pytest.mark.parametrize(("types", "ok"), [
    (("partner.lab.", "partner.workflow."), True),
    (("partner.homecare.", "partner.workflow."), True),
    (("partner.workflow.",), False),
    (("partner.pharmacy.", "partner.workflow."), False),
])
def test_live_workflow_updates_only_on_a_lab_or_home_care_key(p, types, ok):
    from tests.partner_support import record_all_checks
    from tests.test_partner_events import add
    r = add(p, label="Live partner", types=types)
    assert r.status_code == 201, r.content
    made = json.loads(r.content)["client"]
    record_all_checks(p, made["public_id"])
    issued = p.post(f"staff/integrations/partners/{made['public_id']}/issue-secret", {},
                    subject="boss")
    if ok:
        assert issued.status_code == 200, issued.content
    else:
        assert issued.status_code == 403
        assert json.loads(issued.content)["fields"] == ["partner_kind"]
