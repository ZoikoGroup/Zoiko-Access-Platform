# ruff: noqa: F811  (a pytest fixture imported from another test file is named as an argument)
"""GHE-18 G-10 (DEV-889): when a serious incident closes, the customers and partners it affected
are told the service is restored.

Support names who an open SEV-0 or SEV-1 incident affects (customers and partners, or everyone); it
cannot close until that is set. Closing emails the administrators of every organization of each
affected customer and partner, in the same transaction, with approved fixed wording and dates
only: never what happened. How many organizations and addresses were told is kept on the incident.
"""
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedEmail
from foundation.timeutil import utc_now
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from modules.trust.models import Actor, Credential
from tests.test_incident_oncall import kinds
from tests.test_incidents import dev_login, post  # noqa: F401 - dev_login is a fixture
from tests.test_platform import Platform
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def platform():
    w = Platform()
    w.staff("sam", "R11")
    w.staff("iyer", "R12")
    return w


def customer(name, address, verified=True):
    """A customer with one administrator (R13) holding an email address."""
    c = World()
    with tenant_transaction(c.ctx):
        actor = trust.register_actor(actor_type=trust.ActorType.FACILITY_USER, issuer="idp",
                                     subject=name)
        trust.assign_role(actor_public_id=actor.public_id, organization_public_id=c.org,
                          role_code="R13", by="system")
        Credential.objects.create(
            actor=Actor.objects.get(public_id=actor.public_id), login=address,
            password_hash="x", email=address, email_verified_at=utc_now() if verified else None,
            cell_id=c.ctx.cell_id, tenant_id=c.ctx.tenant_id)
    return c


def made(world, severity="sev1"):
    r = post(world, "platform/incidents", {
        "title": "Results late everywhere", "severity": severity,
        "happened_on": utc_now().date().isoformat()}, "sam")
    assert r.status_code == 201, r.content
    return json.loads(r.content)["incident"]["id"]


def affected(world, ref, who, subject="sam"):
    return post(world, f"platform/incidents/{ref}/affected", {"affected": who}, subject)


def close(world, ref):
    return post(world, f"platform/incidents/{ref}/resolve",
                {"resolution": "Queue drained", "restoration_notice": "Clinics told by email."},
                "sam")


def emails(c):
    with tenant_transaction(c.ctx):
        return [(e.to_address, e.kind, e.body)              # the mail queue is not split by RLS
                for e in QueuedEmail.objects.filter(tenant_id=c.ctx.tenant_id)]


def row(world, ref):
    got = json.loads(world.client.get(
        "/api/v1/platform/incidents", **world.header(world.tenant_public_id, "sam")).content)
    return next(r for r in got["incidents"] if r["id"] == ref)


def test_a_serious_incident_cannot_close_until_who_it_affects_is_named(platform):
    ref = made(platform)
    refused = close(platform, ref)
    assert refused.status_code == 422 and json.loads(refused.content)["fields"] == ["affected"]
    assert affected(platform, ref, ["*"]).status_code == 200
    assert close(platform, ref).status_code == 200


def test_closing_tells_the_administrators_of_the_affected_customers_only(platform):
    a = customer("ada", "ada@alpha.example")
    b = customer("bob", "bob@beta.example")
    ref = made(platform)
    assert affected(platform, ref, [a.tenant_public_id]).status_code == 200
    assert close(platform, ref).status_code == 200
    [(to, kind, body)] = emails(a)
    assert to == "ada@alpha.example" and kind == "incident_restored"
    assert "Results late" not in body and "Queue drained" not in body        # dates only
    assert utc_now().date().isoformat() in body
    assert emails(b) == []
    got = row(platform, ref)
    assert got["restoration_organizations"] == 1 and got["restoration_addresses"] == 1
    assert got["restoration_sent_at"] and "restoration_sent" in kinds(platform, ref)
    with tenant_transaction(platform.ctx):
        assert AuditEvent.objects.filter(action="incident.restoration_sent").count() == 1


def test_everyone_means_every_customer_and_partner_with_a_verified_administrator(platform):
    a = customer("ada", "ada@alpha.example")
    b = customer("bob", "bob@beta.example")
    unverified = customer("cy", "cy@gamma.example", verified=False)
    ref = made(platform, severity="sev0")
    assert affected(platform, ref, ["*"]).status_code == 200
    assert close(platform, ref).status_code == 200
    assert [e[0] for e in emails(a)] == ["ada@alpha.example"]
    assert [e[0] for e in emails(b)] == ["bob@beta.example"]
    assert emails(unverified) == []                                         # never unproven
    assert row(platform, ref)["restoration_addresses"] == 2


def test_who_it_affects_is_checked_and_only_platform_staff_set_it(platform):
    a = customer("ada", "ada@alpha.example")
    ref = made(platform)
    for bad in ([], "everyone", ["no-such-customer"], [platform.tenant_public_id], [1]):
        r = affected(platform, ref, bad)
        assert r.status_code == 422 and json.loads(r.content)["fields"] == ["affected"], bad
    assert affected(platform, ref, [a.tenant_public_id], subject="iyer").status_code == 200
    assert row(platform, ref)["affected"] == [a.tenant_public_id]
    assert close(platform, ref).status_code == 200
    assert affected(platform, ref, ["*"]).status_code == 409                # closed: too late


def test_a_minor_incident_closes_without_it_and_tells_nobody(platform):
    a = customer("ada", "ada@alpha.example")
    ref = made(platform, severity="sev3")
    r = post(platform, f"platform/incidents/{ref}/resolve", {"resolution": "Fixed"}, "sam")
    assert r.status_code == 200
    assert emails(a) == [] and row(platform, ref)["restoration_sent_at"] is None
