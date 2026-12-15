"""GHE-12 WF-T33, WF-T05, WF-T12 (DEV-497) and WF-T02 (DEV-498).

A tampered workflow raises a safety incident; a definition that running work uses cannot be
deleted; a provider whose registration expires between request and review cannot review; a
clinical template is not published without a fallback that chases each clinical step."""
import datetime as dt
import json

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.models import ProtectedError

from foundation.cell_context import tenant_transaction
from modules.orchestration import api as orchestration
from modules.orchestration.models import WorkflowDefinition, WorkflowInstance
from modules.trust.models import Incident
from tests.test_orchestration import (
    CLINICAL_FALLBACKS,
    CLINICAL_PATH,
    PATH,
    current,
    define,
    fetch,
    move,
    post,
    started,
    walk,
)
from tests.test_platform import Platform
from tests.test_revoked_attestation import enforce, refused_for_credentials, register

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
TITLE = orchestration.integrity.INCIDENT_TITLE


@pytest.fixture(autouse=True)
def switched_on(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.WORKFLOW_CLINICAL_ENABLED = True


@pytest.fixture
def p():
    from modules.trust import api as trust
    from tests.test_clinician import Practice
    made = Practice()
    made.boss_id = made.login("boss", trust.ActorType.FACILITY_USER, "R13")
    made.login("boss2", trust.ActorType.FACILITY_USER, "R13")
    made.ops2_id = made.login("ops2", trust.ActorType.FACILITY_USER, "R04")
    return made


def raised(platform):
    with tenant_transaction(platform.ctx):
        return list(Incident.objects.filter(title=TITLE).values("safety_impact", "details"))


# ------------------------------------------------------------------ WF-T33
def test_a_tampered_live_workflow_raises_one_safety_incident(p):
    platform = Platform()
    define(p)
    inst = walk(p, started(p), PATH, upto="validated")
    assert orchestration.integrity.check() == 0 and raised(platform) == []
    with tenant_transaction(p.clinic.ctx):
        WorkflowInstance.objects.filter(public_id=inst["public_id"]).update(overlay="exception")
    assert orchestration.integrity.check() == 1
    [row] = raised(platform)
    assert row["safety_impact"] is True and "overlay 1" in row["details"]
    assert "subject-0001" not in row["details"] and p.clinic.org not in row["details"]
    orchestration.integrity.check()                              # still broken: no second one
    assert len(raised(platform)) == 1


# ------------------------------------------------- GHE-18 C-09 (DEV-624): after a restore
def restored_wrong(p, upto="output_available"):
    """A live workflow whose restored row no longer matches its chained history."""
    define(p)
    inst = walk(p, started(p), PATH, upto=upto)
    with tenant_transaction(p.clinic.ctx):
        WorkflowInstance.objects.filter(public_id=inst["public_id"]).update(entity_version=99)
    return inst


def test_a_restored_workflow_that_disagrees_cannot_be_closed(p):
    inst = restored_wrong(p)
    frozen = current(p, inst)
    r = move(p, frozen, "closed", version=frozen["version"])
    assert r.status_code >= 400 and r.json()["code"] == "HOLD_ACTIVE"
    assert current(p, inst)["state"] == "output_available"


def test_the_restore_check_counts_disagreeing_workflows(p):
    from modules.readiness.api import restore_check
    define(p)
    inst = walk(p, started(p), PATH, upto="validated")
    with tenant_transaction(p.clinic.ctx):
        assert restore_check.workflows_disagreeing() == 0
        WorkflowInstance.objects.filter(public_id=inst["public_id"]).update(overlay="exception")
    with tenant_transaction(p.clinic.ctx):
        assert restore_check.workflows_disagreeing() == 1


def test_the_after_restore_command_flags_a_safety_event_at_once(p):
    from io import StringIO

    from django.core.management import CommandError, call_command
    platform = Platform()
    out = StringIO()
    call_command("check_workflow_history", stdout=out)
    assert out.getvalue().strip() == "workflows_disagreeing=0" and raised(platform) == []
    restored_wrong(p)
    with pytest.raises(CommandError, match="workflows_disagreeing=1"):
        call_command("check_workflow_history")
    [row] = raised(platform)
    assert row["safety_impact"] is True and p.clinic.org not in row["details"]


# ------------------------------------------------------------------ WF-T05
def test_a_definition_running_work_uses_cannot_be_deleted(p):
    made = define(p)
    started(p)
    with tenant_transaction(p.clinic.ctx):
        row = WorkflowDefinition.objects.get(public_id=made["public_id"])
        with pytest.raises(ProtectedError), transaction.atomic():     # the model refuses
            row.delete()
        with pytest.raises(DatabaseError), transaction.atomic():      # and so does the database
            with connection.cursor() as cursor:        # the key is checked at commit; now
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                cursor.execute("DELETE FROM orchestration_workflowdefinition WHERE id = %s",
                               [row.id])
        assert WorkflowDefinition.objects.filter(pk=row.pk).exists()


# ------------------------------------------------------------------ WF-T12
def test_a_registration_that_expires_between_request_and_review_stops_the_review(p):
    define(p, key="lab-flow", path=CLINICAL_PATH)
    row = register(p, p.desk)
    enforce(p)
    inst = walk(p, started(p, key="lab-flow"), CLINICAL_PATH, upto="output_available")
    with tenant_transaction(p.clinic.ctx):                        # it runs out meanwhile
        type(row).objects.filter(pk=row.pk).update(
            expires_on=dt.date.today() - dt.timedelta(days=1))
    assert refused_for_credentials(move(p, inst, "clinical_reviewed"))


# ------------------------------------------------------------------ WF-T02
@pytest.mark.parametrize("timers", [
    [],                                                       # nothing chases either step
    CLINICAL_FALLBACKS[:1],                                   # the handoff is not chased
    CLINICAL_FALLBACKS[1:],                                   # the review is not chased
    [{**CLINICAL_FALLBACKS[0], "kind": "partner_response_overdue"}, CLINICAL_FALLBACKS[1]],
])
def test_a_clinical_template_without_its_fallbacks_is_not_published(p, timers):
    made = define(p, key="lab-flow", path=CLINICAL_PATH, timers=timers or [], publish=False)
    r = post(p, f"staff/workflows/definitions/{made['public_id']}/publish", {})
    assert r.status_code == 403 and json.loads(r.content)["fields"] == ["timer_policies"]


def test_with_its_fallbacks_the_clinical_template_publishes_and_chases_the_review(p):
    define(p, key="lab-flow", path=CLINICAL_PATH, timers=CLINICAL_FALLBACKS)
    inst = walk(p, started(p, key="lab-flow"), CLINICAL_PATH, upto="output_available")
    assert [t["kind"] for t in fetch(p, inst)["instance"]["timers"]] == ["clinical_review_overdue"]


def test_an_ordinary_template_needs_no_clinical_fallback(p):
    assert define(p, timers=[])["status"] == "published"


# ------------------------------------------------------------------ WF-T26 (DEV-500)
def chased(p, owner):
    from tests.test_orchestration import escalations, tick
    define(p, key="chased-flow", timers=[
        {"state": "requested", "kind": "clinic_response_overdue", "after_minutes": 5}])
    started(p, key="chased-flow", owner=owner)
    return tick, escalations


def test_an_obligation_whose_owner_has_left_goes_to_the_administrator(p):
    from modules.trust import api as trust
    tick, escalations = chased(p, p.ops2_id)
    with tenant_transaction(p.clinic.ctx):
        trust.set_actor_status(p.ops2_id, trust.Status.SUSPENDED, by=p.boss_id)
    assert tick(p, 10)["fired"] == 1
    [esc] = escalations(p)
    assert esc["owner"] == p.boss_id                       # who published the journey
    from modules.evidence.models import AuditEvent
    with tenant_transaction(p.clinic.ctx):
        assert AuditEvent.objects.filter(action="orchestration.escalation_rerouted",
                                         object_ref=esc["public_id"]).exists()


def test_an_obligation_whose_owner_is_here_stays_with_them(p):
    tick, escalations = chased(p, p.ops2_id)
    tick(p, 10)
    assert [e["owner"] for e in escalations(p)] == [p.ops2_id]


# ------------------------------------------------------------------ WF-T21 (DEV-501)
def with_result(p, version=2):
    from tests.test_orchestration import go
    define(p, key="lab-flow", path=CLINICAL_PATH)
    inst = walk(p, started(p, key="lab-flow"), CLINICAL_PATH, upto="in_progress")
    return go(p, inst, "output_available",
              evidence=[{"kind": "output_reference", "ref": "result-0042", "version": version}])


def review(p, inst, *output):
    return move(p, inst, "clinical_reviewed", evidence=[
        {"kind": "review_attestation", "ref": "signed-review-0001"}, *output])


def refused_for_the_output(r):
    return r.status_code == 422 and json.loads(r.content)["fields"] == ["reviewed_output"]


@pytest.mark.parametrize("named", [
    (),                                                                     # names no result
    ({"kind": "output_reference", "ref": "result-0099", "version": 2},),    # another result
    ({"kind": "output_reference", "ref": "result-0042", "version": 1},),    # an older version
    ({"kind": "output_reference", "ref": "result-0042"},),                  # no version said
])
def test_a_review_of_anything_but_the_result_received_is_refused(p, named):
    inst = with_result(p)
    assert refused_for_the_output(review(p, inst, *named))
    assert fetch(p, inst)["instance"]["state"] == "output_available"


def test_a_review_of_the_result_received_at_its_version_is_recorded(p):
    inst = with_result(p)
    assert inst["output"] == {"ref": "result-0042", "version": 2}      # what the screen shows
    r = review(p, inst, {"kind": "output_reference", "ref": "result-0042", "version": 2})
    assert r.status_code == 200, r.content
    [step] = [s for s in fetch(p, inst)["steps"] if s["to_state"] == "clinical_reviewed"]
    assert {"kind": "output_reference", "ref": "result-0042", "version": 2} in step["evidence"]


@pytest.mark.parametrize("version", [0, -1, True, "2", 10**7])
def test_a_version_must_be_a_whole_positive_number(p, version):
    define(p)
    inst = walk(p, started(p), PATH, upto="in_progress")
    r = move(p, inst, "output_available",
             evidence=[{"kind": "output_reference", "ref": "result-0042", "version": version}])
    assert r.status_code == 422
