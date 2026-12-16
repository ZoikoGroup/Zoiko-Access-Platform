"""A doctor whose registration lapses keeps no clinical work (GHE-08 AT27, DEV-605)."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from modules.trust import api as trust
from modules.trust.models import Actor, Qualification
from modules.workflow import api as workflow
from modules.workflow import departures
from tests.test_departures import Team, c, offer, sent_handoff  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    workflow.register_subscribers()


def enforce(c):  # noqa: F811
    r = c.post("staff/settings", {"privileges_enforced": True}, subject="boss")
    assert r.status_code == 200, r.content


def register(c, actor, expires_on):  # noqa: F811
    with tenant_transaction(c.clinic.ctx):
        return Qualification.objects.create(
            actor=Actor.objects.get(public_id=actor), kind="registration", title="GMC",
            issuer="GMC", added_by_ref="system", status="verified", expires_on=expires_on,
            cell_id=c.clinic.ctx.cell_id, tenant_id=c.clinic.ctx.tenant_id)


def expire(c, row):  # noqa: F811
    with tenant_transaction(c.clinic.ctx):
        Qualification.objects.filter(pk=row.pk).update(
            expires_on=dt.date.today() - dt.timedelta(days=1))


def run(c):  # noqa: F811
    with tenant_transaction(c.clinic.ctx):
        return departures.release()


def test_a_waiting_handoff_moves_on_when_the_doctors_registration_runs_out(c):  # noqa: F811
    enforce(c)
    later = dt.date.today() + dt.timedelta(days=90)
    mine = register(c, c.doc2, later)
    register(c, c.doc3, later)
    offer(c, c.doc2, fallback=c.doc3)
    assert run(c)["handoffs"] == 0                    # still registered: nothing moves
    expire(c, mine)
    assert run(c)["handoffs"] == 1
    row = sent_handoff(c)
    assert row["holder"] == c.doc3 and row["decline_reason"] == "recipient_lapsed"
    left = c.get("staff/departed-work", subject="boss").json()
    assert len(left["referrals"]) == 1                # doc2 is the named referral owner


def test_without_enforcement_nothing_moves(c):  # noqa: F811
    mine = register(c, c.doc2, dt.date.today() + dt.timedelta(days=90))
    offer(c, c.doc2)
    expire(c, mine)
    assert run(c)["handoffs"] == 0
    assert c.get("staff/departed-work", subject="boss").json()["referrals"] == []
    with tenant_transaction(c.clinic.ctx):
        assert trust.registration_lapsed(c.doc2, c.clinic.org) is False
