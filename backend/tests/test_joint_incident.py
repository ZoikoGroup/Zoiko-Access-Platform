"""A security incident that also touches patient safety: both owners engaged, the clinical veto
independent (GHE-18 G-06, DEV-470)."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from foundation.timeutil import utc_now
from modules.trust import api as trust
from modules.trust.models import Incident
from tests.test_incident_oncall import assign, dev_login, kinds  # noqa: F401
from tests.test_incident_oncall import world as world  # noqa: F401  (the fixture)
from tests.test_incidents import handoff, incidents, made, resolve

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def ack(world, ref, who):
    with tenant_transaction(world.ctx):
        return trust.acknowledge_incident(incident_ref=ref, actor_ref=who)


def checked(world, ref):
    """A second person has confirmed the hand-off is in place (DEV-590): needed before it closes."""
    with tenant_transaction(world.ctx):
        Incident.objects.filter(public_id=ref).update(handoff_checked_at=utc_now())


def joint(world, **fields):
    return made(world, severity="sev1", safety_impact=True, security=True, **fields)


def test_a_joint_incident_needs_a_security_owner_and_a_safety_officer(world):
    ref = joint(world)
    with pytest.raises(ZoikoError) as two_security:
        assign(world, ref, world.sam, world.tess)                  # both R11
    assert list(two_security.value.fields) == ["security_and_clinical_owner"]
    assign(world, ref, world.tess, world.iyer)                     # R11 + R12
    row = next(i for i in incidents(world) if i["id"] == ref)
    assert row["joint"] is True and row["security"] is True


def test_both_must_say_they_have_it_before_it_can_close(world):
    ref = joint(world)
    assign(world, ref, world.tess, world.iyer)
    ack(world, ref, world.tess)
    assert handoff(world, ref).status_code == 200                  # the safety officer's hand-off
    notice = {"restoration_notice": "Customers were told service is back."}
    refused = resolve(world, ref, **notice)
    assert refused.status_code == 422
    assert json.loads(refused.content)["fields"] == ["both_owners"]
    with pytest.raises(ZoikoError):
        ack(world, ref, world.tess)                                # the same person twice: no
    ack(world, ref, world.iyer)                                    # the safety officer too
    assert "co_acknowledged" in kinds(world, ref)
    checked(world, ref)
    assert resolve(world, ref, **notice).status_code == 200


def test_whoever_recorded_the_clinical_hand_off_cannot_close_it(world):
    """Holding both roles is already refused by policy; this guard stands behind that."""
    ref = joint(world)
    assign(world, ref, world.tess, world.iyer)
    ack(world, ref, world.tess)
    ack(world, ref, world.iyer)
    assert handoff(world, ref).status_code == 200
    with tenant_transaction(world.ctx):                            # as if tess had recorded it
        Incident.objects.filter(public_id=ref).update(handoff_by_ref=world.tess)
    notice = {"restoration_notice": "Customers were told service is back."}
    vetoed = resolve(world, ref, subject="tess", **notice)
    assert vetoed.status_code == 403
    assert json.loads(vetoed.content)["fields"] == ["clinical_veto"]
    checked(world, ref)
    assert resolve(world, ref, subject="sam", **notice).status_code == 200


def test_a_security_incident_without_a_safety_impact_works_as_before(world):
    ref = made(world, severity="sev2", security=True)
    assign(world, ref, world.sam, world.tess)                      # two security people is fine
    ack(world, ref, world.sam)
    assert resolve(world, ref).status_code == 200
