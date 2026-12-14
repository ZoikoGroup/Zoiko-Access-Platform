import datetime as dt
import json
import uuid

import pytest

from foundation.cell_context import bind_context, tenant_transaction
from foundation.timeutil import UTC, FixedClock
from modules.connector import adapters
from modules.connector import api as connector
from modules.connector.models import ExternalOperation
from modules.connector.simulator import simulator
from modules.policy.api import decide
from modules.trust import api as trust
from tests.test_api import API, Web
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

PUBLIC = "/api/public/v1/"
PUBLIC_URL = "https://8.8.8.8/hook"
LONG_AGO = FixedClock(dt.datetime(2020, 1, 1, tzinfo=UTC))


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture(autouse=True)
def partner():
    adapters.clear()
    simulator.reset()
    adapters.register(simulator)
    yield simulator
    adapters.clear()


class Console:
    """A clinic with a receptionist (R04), an administrator (R13), a partner engineer (R10) and a
    patient; plus a second clinic of the same customer with its own administrator."""

    def __init__(self):
        self.web = Web()
        self.ctx = self.web.clinic.ctx
        self.org = self.web.clinic.org
        self.web.patient("pat")
        self.desk = self.web.staff("desk")
        self.boss = self.web.login("boss", "facility_user", "R13")
        self.eng = self.web.login("eng", "facility_user", "R10")
        with tenant_transaction(self.ctx):
            self.other_org = trust.create_organization(name="Other Clinic").public_id
            rival = trust.register_actor(
                actor_type=trust.ActorType.FACILITY_USER, issuer="idp", subject="rival")
            trust.assign_role(actor_public_id=rival.public_id,
                              organization_public_id=self.other_org, role_code="R13", by="system")
            self.rival = rival.public_id
            # The second clinic's own partner engineer: the one who asks for partner operations.
            # An administrator reads the exceptions page but holds no partner right (main's rules).
            rival_eng = trust.register_actor(
                actor_type=trust.ActorType.FACILITY_USER, issuer="idp", subject="rival-eng")
            trust.assign_role(actor_public_id=rival_eng.public_id,
                              organization_public_id=self.other_org, role_code="R10", by="system")
            self.rival_eng = rival_eng.public_id

    def get(self, path, subject):
        return self.web.get(path, subject=subject)

    def post(self, path, body=None, subject="boss"):
        return self.web.post(path, body or {}, subject=subject)

    def json(self, response):
        return json.loads(response.content)

    # -- partner operations
    def operation(self, sim, *, org=None, who=None, max_attempts=5, **extra):
        org = org or self.org
        who = who or (self.eng, "INTEGRATION")
        with tenant_transaction(self.ctx):
            decision = decide(actor_public_id=who[0], operation="write:partner",
                              purpose_code=who[1], organization_public_id=org)
        with tenant_transaction(self.ctx):
            return connector.request_operation(
                connector_key="simulator", operation_type="booking.confirm", subject_ref="BK1",
                organization_ref=org, idempotency_key=uuid.uuid4().hex,
                request={"sim": sim, **extra}, requested_by_ref=who[0], decision=decision,
                max_attempts=max_attempts)

    def work(self, hours=0):
        """One worker pass (the clock moved on by `hours`)."""
        clock = FixedClock(dt.datetime.now(UTC) + dt.timedelta(hours=hours, minutes=1))
        with bind_context(self.ctx):
            connector.send_due(clock=clock)
            connector.reconcile_due(clock=clock)

    def state(self, op):
        with tenant_transaction(self.ctx):
            return connector.get_operation(op["public_id"])["state"]


@pytest.fixture
def c():
    return Console()


# ------------------------------------------------------------------ exceptions: partner operations
def test_the_screen_separates_what_needs_a_person_from_what_is_in_flight(c):
    lost = c.operation("timeout")                    # the reply is lost: outcome unknown
    gave_up = c.operation("down", sim_fail=50, max_attempts=1)
    waiting = c.operation("silent")                  # received, never answered
    done = c.operation("confirm_now")
    c.work()
    assert [c.state(o) for o in (lost, gave_up, waiting, done)] == [
        "unknown", "dead", "accepted", "confirmed"]
    body = c.json(c.get("staff/exceptions", "desk"))
    assert body["can_act"] is True
    assert {o["public_id"] for o in body["connector"]["attention"]} == {
        lost["public_id"], gave_up["public_id"]}
    assert [o["public_id"] for o in body["connector"]["waiting"]] == [waiting["public_id"]]
    assert [o["public_id"] for o in body["connector"]["recent"]] == [done["public_id"]]
    shown = json.dumps(body)
    for private in ("idempotency_key", "request", "requested_by"):
        assert private not in shown                              # nothing but states and references


def test_another_clinic_sees_none_of_it_and_a_patient_may_not_open_the_screen(c):
    c.operation("timeout")
    c.work()
    rival = c.json(c.get("staff/exceptions", "rival"))
    assert rival["connector"] == {"attention": [], "waiting": [], "recent": []}
    assert c.get("staff/exceptions", "pat").status_code == 403
    assert c.web.client.get(API + "staff/exceptions").status_code == 401


def test_a_person_can_put_a_given_up_operation_back_in_the_queue(c):
    dead = c.operation("down", sim_fail=50, max_attempts=1)
    c.work()
    assert c.state(dead) == "dead"
    again = c.post(f"staff/connector/{dead['public_id']}/redrive", subject="desk")
    assert again.status_code == 200
    assert c.json(again)["operation"]["state"] == "pending"
    assert c.post(f"staff/connector/{dead['public_id']}/redrive", subject="desk"
                  ).status_code == 409                           # only a dead one


def test_settling_by_hand_is_recorded_and_never_counts_as_the_partners_word(c):
    lost = c.operation("timeout")
    c.work()
    bad = c.post(f"staff/connector/{lost['public_id']}/resolve", {"outcome": "maybe"})
    assert bad.status_code == 422
    done = c.post(f"staff/connector/{lost['public_id']}/resolve",
                  {"outcome": "confirmed", "note": "Phoned the partner desk"}, subject="desk")
    operation = c.json(done)["operation"]
    assert (operation["state"], operation["source_confirmed"]) == ("confirmed", False)
    history = c.json(c.get(f"staff/connector/{lost['public_id']}/history", "desk"))["history"]
    assert history["chain_ok"] is True
    last = history["events"][-1]
    assert (last["event_type"], last["code"]) == ("resolved", "confirmed")
    assert last["by"] not in ("", "System") and "actor_ref" not in last   # a name, not an id


def test_the_history_names_the_system_for_what_nobody_did(c):
    op = c.operation("confirm_now")
    c.work()
    page = c.json(c.get(f"staff/connector/{op['public_id']}/history", "desk"))
    events = page["history"]["events"]
    assert [e["event_type"] for e in events] == ["requested", "sent", "confirmed"]
    assert {e["by"] for e in events if e["event_type"] in ("sent", "confirmed")} == {"System"}


def test_another_clinic_cannot_see_or_change_these_operations(c):
    lost = c.operation("timeout")
    c.work()
    for method, path, body in (
            ("get", f"staff/connector/{lost['public_id']}/history", None),
            ("post", f"staff/connector/{lost['public_id']}/redrive", {}),
            ("post", f"staff/connector/{lost['public_id']}/resolve",
             {"outcome": "confirmed", "note": "Phoned the partner desk"})):
        response = (c.get(path, "rival") if method == "get" else c.post(path, body, "rival"))
        assert response.status_code == 404, path
    assert c.state(lost) == "unknown"                              # untouched


def test_a_patient_cannot_act_on_operations(c):
    lost = c.operation("timeout")
    c.work()
    refused = c.post(f"staff/connector/{lost['public_id']}/resolve",
                     {"outcome": "rejected", "note": "Phoned the partner desk"}, subject="pat")
    assert refused.status_code == 403


# ------------------------------------------------------------------ exceptions: journeys


# ------------------------------------------------------------------ integrations
CLIENT = {"name": "Acme Labs", "environment": "production",
          "scopes": ["catalog:read", "webhooks:manage", "events:read"]}


# ------------------------------------------------------------------ platform staff
@pytest.fixture
def platform():
    p = Platform()
    p.support = p.staff("sam", "R11")
    p.safety = p.staff("tess", "R12")
    return p


def test_operations_of_another_clinic_stay_untouched_by_all_of_this(c):
    rival_op = c.operation("timeout", org=c.other_org, who=(c.rival_eng, "INTEGRATION"))
    c.work()
    with tenant_transaction(c.ctx):
        assert ExternalOperation.objects.filter(public_id=rival_op["public_id"]).exists()
    assert c.json(c.get("staff/exceptions", "desk"))["connector"]["attention"] == []
    theirs = c.json(c.get("staff/exceptions", "rival"))["connector"]["attention"]
    assert [o["public_id"] for o in theirs] == [rival_op["public_id"]]


# ------------------------------------------------------------------ platform: keys and sign-in


