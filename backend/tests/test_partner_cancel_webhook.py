"""A partner is told by signed webhook when a workflow it acted on is cancelled (GHE-12 WF-T27,
DEV-827, decided 21 December 2026). The address is tied to the partner's key, and only news of
that key's own workflows, by reference, is ever sent there."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.integration import services
from modules.integration.models import WebhookDelivery
from tests import test_partner_workflow as flow
from tests.test_orchestration import move
from tests.test_partner_workflow import deliver, lab, ready, say
from tests.test_webhooks import Receiver

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
p, wired = flow.p, flow.wired                                    # the same fixtures


@pytest.fixture(autouse=True)
def subscribed(wired):
    services.register_subscribers()


@pytest.fixture
def receiver(monkeypatch):
    fake = Receiver()
    monkeypatch.setattr(services, "http_post", fake)
    return fake


def address(p, partner_client="", kind="partner", topics=("partner_workflow.",),
            url="https://partner.example.org/hooks"):
    body = {"label": "Partner hooks", "url": url, "topics": list(topics), "receiver_kind": kind}
    if partner_client:
        body["partner_client"] = partner_client
    return p.post("staff/integrations/webhooks", body, subject="boss")


def active_address(p, partner_client, **kw):
    r = address(p, partner_client, **kw)
    assert r.status_code == 201, r.content
    ep = json.loads(r.content)["endpoint"]
    assert ep["partner_client"] == partner_client
    v = p.post(f"staff/integrations/webhooks/{ep['public_id']}/verify", subject="boss")
    assert v.status_code == 200, v.content
    return ep


def sent_to(p, ep):
    with tenant_transaction(p.clinic.ctx):
        return [json.loads(d.body) for d in WebhookDelivery.objects.filter(
            endpoint__public_id=ep["public_id"], event_type__startswith="partner_workflow.")]


def cancel(p, inst):
    from tests.test_orchestration import current
    now = current(p, inst)
    r = move(p, now, "cancelled", note="The patient no longer needs it")
    assert r.status_code == 200, r.content


@pytest.mark.usefixtures("receiver")
def test_the_partner_that_acted_is_told_once_by_reference_and_no_other(p):
    inst = ready(p)
    acted, other = lab(p), lab(p, types=("partner.lab.", "partner.workflow."))
    mine, theirs = active_address(p, acted["public_id"]), active_address(p, other["public_id"])
    say(acted, workflow=inst["public_id"], state="accepted")
    deliver()
    cancel(p, inst)
    deliver()
    [news] = sent_to(p, mine)
    assert news["type"] == "partner_workflow.cancelled.v1"
    assert news["data"] == {"instance_ref": inst["public_id"],
                            "partner_client_ref": acted["public_id"], "state": "cancelled"}
    assert sent_to(p, theirs) == []                       # never another partner's workflows


@pytest.mark.usefixtures("receiver")
def test_a_workflow_no_partner_touched_tells_nobody(p):
    inst = ready(p)
    c = lab(p)
    ep = active_address(p, c["public_id"])
    cancel(p, inst)
    deliver()
    assert sent_to(p, ep) == []


@pytest.mark.parametrize(("kind", "client", "topics", "field"), [
    ("partner", "", ("partner_workflow.",), "partner_client"),          # names no key
    ("partner", "NOTAKEY0000000000000000", ("partner_workflow.",), "partner_client"),
    ("partner", "KEY", ("booking.",), "topics"),                         # no clinic family
    ("clinic_system", "", ("partner_workflow.",), "topics"),             # not for a clinic system
    ("clinic_system", "KEY", ("booking.",), "partner_client"),
])
def test_only_a_partner_address_tied_to_a_real_key_takes_partner_news(p, kind, client, topics,
                                                                       field):
    c = lab(p)
    r = address(p, c["public_id"] if client == "KEY" else client, kind=kind, topics=topics)
    assert r.status_code == 422 and json.loads(r.content)["fields"] == [field]
