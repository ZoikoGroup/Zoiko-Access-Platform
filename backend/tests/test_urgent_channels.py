"""GHE-13 T-59 (DEV-730): the clinic's administrator chooses which channels count for an urgent
alert about a critical result, and only those are used. Email, text and push are all on until the
clinic narrows them; email or text must stay on, since a push is never confirmed as seen."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedText
from modules.comms.models import UrgentFailure
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from tests.test_alert_phone import (  # noqa: F401 - p is a fixture
    critical_for,
    dev_login,  # noqa: F401 - a fixture
    p,
    proved,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def boss(p):  # noqa: F811
    p.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return "boss"


def channels(p, subject="boss"):  # noqa: F811
    r = p.get("staff/business-hours", subject=subject)
    assert r.status_code == 200, r.content
    return json.loads(r.content)["urgent_channels"]


def choose(p, value, subject="boss"):  # noqa: F811
    return p.post("staff/business-hours", {"urgent_channels": value}, subject=subject)


def texting(p):  # noqa: F811
    proved(p)
    assert p.post("staff/alert-phone", {"critical_texts": True}, subject="doc").status_code == 200


def test_every_channel_is_approved_until_the_clinic_chooses(p, boss):  # noqa: F811
    assert channels(p) == ["email", "text", "push"]


def test_the_administrator_narrows_the_channels_and_it_is_audited(p, boss):  # noqa: F811
    r = choose(p, ["push", "email"])
    assert r.status_code == 200 and json.loads(r.content)["urgent_channels"] == ["email", "push"]
    assert channels(p, "ops") == ["email", "push"]                  # staff may read them
    assert choose(p, ["text", "email", "push"]).status_code == 200
    assert channels(p) == ["email", "text", "push"]                 # all three is the default again
    with tenant_transaction(p.clinic.ctx):
        assert AuditEvent.objects.filter(action="organization.set_urgent_channels").count() == 2


@pytest.mark.parametrize("bad", [
    [], ["push"], ["fax", "email"], "email", None, [1], ["email", "email", "x"]])
def test_a_bad_choice_is_refused_and_changes_nothing(p, boss, bad):  # noqa: F811
    choose(p, ["email", "text"])
    assert choose(p, bad).status_code == 422
    assert channels(p) == ["email", "text"]


def test_only_the_clinic_administrator_may_choose(p, boss):  # noqa: F811
    assert choose(p, ["email"], subject="ops").status_code == 403
    assert channels(p) == ["email", "text", "push"]


def test_a_text_is_sent_only_while_the_clinic_approves_texts(p, boss):  # noqa: F811
    texting(p)
    assert critical_for(p, p.doc) == 1                              # approved: the text goes
    assert QueuedText.objects.filter(kind="critical_result").count() == 1
    assert choose(p, ["email", "push"]).status_code == 200
    assert critical_for(p, p.doc) == 0                              # not approved: no text
    assert QueuedText.objects.filter(kind="critical_result").count() == 1


def test_when_no_approved_channel_can_reach_the_doctor_the_clinic_is_told(p, boss):  # noqa: F811
    texting(p)
    assert choose(p, ["email", "push"]).status_code == 200   # the doctor has no confirmed email
    before = UrgentFailure.objects.count()
    assert critical_for(p, p.doc) == 0
    assert UrgentFailure.objects.count() == before + 1
