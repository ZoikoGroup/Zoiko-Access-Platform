"""Staff ask a partner that worked on a workflow for an update; the partner's address is sent a
FHIR CommunicationRequest by reference only (GHE-16 TC57, DEV-769). Only the partner that acted is
asked, at most once an hour, and nothing about a person is in it."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.integration import services
from modules.integration.models import WebhookDelivery
from tests import test_partner_workflow as flow
from tests.test_orchestration import move
from tests.test_partner_cancel_webhook import active_address, receiver, subscribed  # noqa: F401
from tests.test_partner_workflow import deliver, lab, ready, say

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
p, wired = flow.p, flow.wired


def ask(p, inst, subject="boss"):
    return p.post(f"staff/workflows/{inst['public_id']}/ask-partner", {}, subject=subject)


def requests_to(p, ep):
    with tenant_transaction(p.clinic.ctx):
        return [json.loads(d.body) for d in WebhookDelivery.objects.filter(
            endpoint__public_id=ep["public_id"], event_type=services.UPDATE_REQUEST)]


@pytest.mark.usefixtures("receiver")
def test_the_partner_that_acted_gets_a_fhir_request_by_reference_and_no_other(p):
    inst = ready(p)
    acted, other = lab(p), lab(p)
    mine, theirs = active_address(p, acted["public_id"]), active_address(p, other["public_id"])
    say(acted, workflow=inst["public_id"], state="accepted")
    deliver()
    r = ask(p, inst)
    assert r.status_code == 200 and json.loads(r.content) == {"asked": 1, "already_asked": 0}
    deliver()
    [news] = requests_to(p, mine)
    assert news["type"] == services.UPDATE_REQUEST
    resource = news["data"]
    assert resource["resourceType"] == "CommunicationRequest" and resource["status"] == "active"
    assert resource["category"][0]["coding"][0]["code"] == "update-requested"
    assert resource["about"][0]["identifier"]["value"] == inst["public_id"]
    assert "subject" not in resource and "payload" not in resource      # nothing about a person
    assert requests_to(p, theirs) == []


@pytest.mark.usefixtures("receiver")
def test_the_same_partner_is_asked_once_an_hour(p):
    inst = ready(p)
    acted = lab(p)
    ep = active_address(p, acted["public_id"])
    say(acted, workflow=inst["public_id"], state="accepted")
    deliver()
    assert json.loads(ask(p, inst).content) == {"asked": 1, "already_asked": 0}
    assert json.loads(ask(p, inst).content) == {"asked": 0, "already_asked": 1}
    deliver()
    assert len(requests_to(p, ep)) == 1


@pytest.mark.usefixtures("receiver")
def test_a_workflow_no_partner_touched_asks_nobody(p):
    inst = ready(p)
    ep = active_address(p, lab(p)["public_id"])
    assert json.loads(ask(p, inst).content) == {"asked": 0, "already_asked": 0}
    deliver()
    assert requests_to(p, ep) == []


@pytest.mark.usefixtures("receiver")
def test_a_finished_workflow_cannot_be_asked_about(p):
    inst = ready(p)
    acted = lab(p)
    say(acted, workflow=inst["public_id"], state="accepted")
    deliver()
    from tests.test_orchestration import current
    assert move(p, current(p, inst), "cancelled",
                note="The patient no longer needs it").status_code == 200
    assert ask(p, inst).status_code == 409


def test_only_a_person_who_may_write_workflows_can_ask(p):
    inst = ready(p)
    assert ask(p, inst, subject="pat").status_code in (401, 403)
    assert p.post("staff/workflows/NOSUCHWORKFLOW0000000/ask-partner", {},
                  subject="boss").status_code == 404


def test_the_ask_is_recorded_in_the_audit_log(p):
    from modules.evidence.models import AuditEvent
    inst = ready(p)
    assert ask(p, inst).status_code == 200
    with tenant_transaction(p.clinic.ctx):
        actions = set(AuditEvent.objects.filter(object_ref=inst["public_id"])
                      .values_list("action", flat=True))
    assert "orchestration.partner_update_requested" in actions
