"""GHE-16 TC32 (DEV-438): a safety-critical journey (one with a clinical review or handoff step)
cannot be published, started or moved on without a written safety plan approved by a second
administrator; withdrawing or rewriting the plan stops new work at once."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from tests.test_orchestration import (
    CLINICAL_FALLBACKS,
    CLINICAL_PATH,
    PLAN,
    begin,
    define,
    move,
    plan_approved,
    post,
    started,
)
from tests.test_orchestration import p as p  # noqa: F401  (the fixture)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def clinical_on(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.WORKFLOW_CLINICAL_ENABLED = True


def draft(p, key="lab-flow"):
    r = post(p, "staff/workflows/definitions", {
        "key": key, "journey": "lab", "path": CLINICAL_PATH,
        "timer_policies": CLINICAL_FALLBACKS})                     # WF-T02 (DEV-498)
    assert r.status_code == 201, r.content
    return json.loads(r.content)["definition"]


def step(p, d, name, body=None, who="boss"):
    return post(p, f"staff/workflows/definitions/{d['public_id']}/{name}", body or {}, who)


def code(r):
    return json.loads(r.content).get("code")


# ------------------------------------------------------------------ publishing
def test_a_safety_critical_journey_without_a_plan_cannot_be_published(p):
    d = draft(p)
    assert d["safety_plan_status"] == "absent"
    r = step(p, d, "publish")
    assert r.status_code == 403 and "safety_plan" in r.content.decode()


def test_an_unapproved_plan_is_not_enough(p):
    d = draft(p)
    written = json.loads(step(p, d, "plan", {"plan": PLAN}).content)["definition"]
    assert written["safety_plan_status"] == "unapproved"
    assert step(p, d, "publish").status_code == 403


def test_with_an_approved_plan_it_publishes(p):
    d = plan_approved(p, draft(p))
    assert d["safety_plan_status"] == "approved" and d["safety_plan_approved_at"]
    assert step(p, d, "publish").status_code == 200


def test_an_ordinary_journey_needs_no_plan(p):
    d = define(p, key="visit-flow")                     # no clinical step
    assert d["status"] == "published" and d["safety_plan_status"] == "absent"


# ------------------------------------------------------------------ who may approve
def test_the_writer_cannot_approve_their_own_plan(p):
    d = draft(p)
    step(p, d, "plan", {"plan": PLAN})
    r = step(p, d, "approve-plan")
    assert r.status_code == 403 and "second_person" in r.content.decode()
    assert step(p, d, "approve-plan", who="boss2").status_code == 200


def test_a_plan_must_say_enough_and_only_an_administrator_writes_it(p):
    d = draft(p)
    assert step(p, d, "plan", {"plan": "Call someone"}).status_code == 422
    assert step(p, d, "plan", {"plan": "x" * 2001}).status_code == 422
    assert step(p, d, "plan", {"plan": PLAN}, who="ops").status_code == 403
    assert step(p, d, "approve-plan", who="boss2").status_code == 409   # nothing to approve yet


# ------------------------------------------------------------------ after publishing
def test_withdrawing_the_plan_stops_new_work_but_running_work_can_be_wound_up(p):
    d = define(p, key="lab-flow", path=CLINICAL_PATH)
    running = started(p, key="lab-flow", subject="subject-0001")
    assert step(p, d, "withdraw-plan", {"reason": ""}).status_code == 422
    r = step(p, d, "withdraw-plan", {"reason": "The on-call rota changed"})
    assert r.status_code == 200, r.content
    assert json.loads(r.content)["definition"]["safety_plan_status"] == "unapproved"
    assert begin(p, key="lab-flow", subject="subject-0002").status_code == 403
    assert move(p, running, "validated").status_code == 403           # no forward step
    cancelled = move(p, running, "cancelled", note="No safety plan, closing it down")
    assert cancelled.status_code == 200, cancelled.content


def test_rewriting_the_plan_needs_approving_again(p):
    d = define(p, key="lab-flow", path=CLINICAL_PATH)
    step(p, d, "plan", {"plan": PLAN + " Out of hours: the duty manager."})
    assert begin(p, key="lab-flow").status_code == 403
    assert step(p, d, "approve-plan", who="boss2").status_code == 200
    assert begin(p, key="lab-flow").status_code == 201


def test_a_new_version_keeps_the_text_but_needs_approving_again(p):
    d = define(p, key="lab-flow", path=CLINICAL_PATH)
    v2 = json.loads(step(p, d, "version").content)["definition"]
    assert v2["safety_plan"] == PLAN and v2["safety_plan_status"] == "unapproved"
    assert step(p, v2, "publish").status_code == 403


def test_every_plan_step_is_audited(p):
    d = define(p, key="lab-flow", path=CLINICAL_PATH)
    step(p, d, "withdraw-plan", {"reason": "The on-call rota changed"})
    with tenant_transaction(p.clinic.ctx):
        actions = set(AuditEvent.objects.values_list("action", flat=True))
    assert {"orchestration.safety_plan_written", "orchestration.safety_plan_approved",
            "orchestration.safety_plan_withdrawn"} <= actions
