# ruff: noqa: F811  (pytest fixtures imported from other test modules are named as arguments)
"""When a doctor breaks the glass, the clinic's queue gets a job to review it within a day, and the
job closes when the administrator has reviewed it (DEV-797). The job and its event never name the
patient or the reason."""
import datetime as dt
import json

import pytest

from foundation import dispatch
from foundation.cell_context import tenant_transaction
from foundation.outbox import relay_once
from foundation.timeutil import UTC
from modules.workflow import api as workflow
from modules.workflow.models import Kind, Status, WorkItem
from tests.test_emergency_limits import open_access, ready  # noqa: F401 - fixtures and helper
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    workflow.register_subscribers()


def deliver():
    for _ in range(4):
        relay_once(dispatch.dispatch)


def items(clinic):
    with tenant_transaction(clinic.clinic.ctx):
        return list(WorkItem.objects.filter(kind=Kind.REVIEW_EMERGENCY))


def test_breaking_the_glass_opens_a_review_job_due_within_a_day(ready):
    opened = open_access(ready)
    assert opened.status_code == 201
    use = json.loads(opened.content)["access"]["id"]
    deliver()
    (job,) = items(ready)
    assert job.subject_ref == use and job.status == Status.OPEN
    assert job.organization_ref == ready.clinic.org
    hours = (job.due_at - dt.datetime.now(UTC)).total_seconds() / 3600
    assert 23 <= hours <= 24.1
    shown = json.loads(ready.get("staff/work", subject="boss").content)["items"]
    mine = [i for i in shown if i["kind"] == "review_emergency"]
    assert len(mine) == 1 and mine[0]["label"] == "Review an emergency access"
    text = json.dumps(mine)
    assert ready.person not in text and "unconscious" not in text and "Brought in" not in text


def test_the_job_closes_when_the_administrator_reviews_the_use(ready):
    use = json.loads(open_access(ready).content)["access"]["id"]
    deliver()
    r = ready.post(f"staff/emergency-access/{use}/review",
                   {"outcome": "appropriate", "note": ""}, subject="boss")
    assert r.status_code == 200
    deliver()
    (job,) = items(ready)
    assert job.status == Status.DONE
    shown = json.loads(ready.get("staff/work", subject="boss").content)["items"]
    assert [i for i in shown if i["kind"] == "review_emergency"] == []
