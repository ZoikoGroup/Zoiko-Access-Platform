# ruff: noqa: F811
"""A regional restore keeps a running timer, an open escalation and care handed on but not yet
accepted (GHE-12 WF-T58, DEV-748): they are counted at backup, compared after the restore, and an
overdue timer still fires exactly once afterwards."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.orchestration.models import WorkflowTimer
from modules.readiness.api import restore_check
from modules.workflow.models import Handoff, HandoffState
from tests.test_orchestration import accepted, dev_login, tick  # noqa: F401
from tests.test_orchestration import p as p  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def state(p):
    with tenant_transaction(p.clinic.ctx):
        return restore_check.queue_state()


def test_a_running_timer_and_an_open_escalation_are_counted(p):
    accepted(p)
    assert state(p)["timers_running"] == 1 and state(p)["escalations_open"] == 0
    assert tick(p, 120) == {"fired": 1, "stale": 0}
    assert state(p)["timers_running"] == 0 and state(p)["escalations_open"] == 1


def test_a_restore_that_lost_the_timer_or_the_escalation_is_named(p):
    accepted(p)
    at_backup = state(p)
    assert restore_check.queue_differences(at_backup, state(p)) == []
    with tenant_transaction(p.clinic.ctx):
        WorkflowTimer.objects.update(status="stale")            # a restore that lost it
    lost = restore_check.queue_differences(at_backup, state(p))
    assert "timers_running: 1 at backup, 0 restored" in lost


def test_an_overdue_timer_in_the_restored_copy_still_fires_once(p):
    inst = accepted(p)
    with tenant_transaction(p.clinic.ctx):                     # restored hours after it fell due
        WorkflowTimer.objects.update(due_at=utc_now() - dt.timedelta(hours=6))
    assert tick(p, 0) == {"fired": 1, "stale": 0}
    assert tick(p, 0) == {"fired": 0, "stale": 0}              # not a second time
    assert state(p)["escalations_open"] == 1 and inst["state"] == "accepted"


def test_care_handed_on_and_not_yet_accepted_is_counted_until_answered(p):
    ctx = p.clinic.ctx
    with tenant_transaction(ctx):
        row = Handoff.objects.create(
            person_ref="person-0001", organization_ref=p.clinic.org, kind="discharge",
            from_ref="from-0001", to_ref="to-0001", holder_ref="to-0001",
            note="Hand over the patient", offered_at=utc_now(),
            due_at=utc_now() + dt.timedelta(hours=4), cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
    assert state(p)["handoffs_waiting"] == 1
    with tenant_transaction(ctx):
        Handoff.objects.filter(pk=row.pk).update(state=HandoffState.ACCEPTED)
    assert state(p)["handoffs_waiting"] == 0
