# ruff: noqa: F811  (pytest fixtures imported from test_connector_certification are named)
"""AT54 (DEV-866): a requalification starts the required post-market follow-up.

A partner that was live before and is recertified and put live again is a requalification,
recorded by itself. A safety officer may also record one by hand: a partner or a country pack
qualified again after a change or an incident. A passed one starts the same follow-up as a closed
safety incident (DEV-484): due in 30 days, recorded once by a safety officer, audited, and a late
one holds every release at "no go". A failed one starts nothing, clears nothing, and holds releases
until the same thing passes a later requalification.
"""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.readiness.services import _incident_state
from modules.trust import api as trust
from modules.trust.incidents import FOLLOW_UP_DAYS
from modules.trust.models import Requalification
from tests.test_connector_certification import (
    dev_login,  # noqa: F401 - a fixture
    partner,  # noqa: F401 - a fixture
    step,
    take_live,
    world,  # noqa: F401 - a fixture
)
from tests.test_incidents import made, today
from tests.test_packs import signed
from tests.test_platform import API

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

NOTE = "Re-ran the booking checks with synthetic data after the fix: all passed"
CHECKED = "Thirty days of live bookings since: no repeat, hazard H03 unchanged"


def _post(world, path, body, who):
    return world.client.post(API + path, json.dumps(body), content_type="application/json",
                             **world.header(world.tenant_public_id, who))


def requalify(world, who="iyer", **fields):
    body = {"subject_kind": "connector", "subject": "acme-booking", "outcome": "passed",
            "trigger": "change", "note": NOTE, **fields}
    return _post(world, "platform/requalifications", body, who)


def listed(world, who="sam"):
    r = world.client.get(API + "platform/requalifications",
                         **world.header(world.tenant_public_id, who))
    assert r.status_code == 200, r.content
    return json.loads(r.content)["requalifications"]


def followup(world, ref, who="iyer", note=CHECKED):
    return _post(world, f"platform/requalifications/{ref}/followup", {"note": note}, who)


def make_late(world, ref):
    with tenant_transaction(world.ctx):
        Requalification.objects.filter(public_id=ref).update(
            followup_due_on=today() - dt.timedelta(1))


def gate(world):
    with tenant_transaction(world.ctx):
        return _incident_state()


def test_a_partner_recertified_and_put_live_again_starts_a_follow_up(world, partner):
    partner.profile_version, partner.auth_scheme = "1.0", "hmac_sha256"
    take_live(world)
    assert listed(world) == []                          # a first go-live is not a requalification
    partner.auth_scheme = "oauth2_client_credentials"   # a change: the whole path again
    take_live(world)
    [row] = listed(world)
    assert (row["subject_kind"], row["subject"], row["outcome"], row["trigger"]) == (
        "connector", "acme-booking", "passed", "change")
    assert row["subject_version"] == "1.0 oauth2_client_credentials"
    assert "after version 1.0 (hmac_sha256)" in row["note"] and "change risk high" in row["note"]
    assert row["followup_due_on"] == (today() + dt.timedelta(days=FOLLOW_UP_DAYS)).isoformat()
    assert row["followup_overdue"] is False and row["followup_at"] is None
    with tenant_transaction(world.ctx):
        assert trust.followup_summary() == {"waiting": 1, "overdue": 0}
        assert trust.still_owed()["followups_waiting"] == 1


def test_a_carried_over_version_is_a_requalification_too(world, partner):
    partner.profile_version, partner.auth_scheme = "1.0", "hmac_sha256"
    take_live(world)
    partner.profile_version = "1.1"
    assert step(world, "carry_over", "iyer").status_code == 200
    assert step(world, "live", "tess").status_code == 200
    [row] = listed(world)
    assert "carried over from version 1.0" in row["note"] and row["followup_due_on"]


def test_only_a_safety_officer_records_one_and_says_what_was_checked(world, partner):
    assert requalify(world, who="sam").status_code == 403              # support cannot
    assert requalify(world, note="ok").status_code == 422
    assert requalify(world, subject="no-such-partner").status_code == 422
    assert requalify(world, subject="simulator").status_code == 422    # needs no certificate
    assert requalify(world, outcome="maybe").status_code == 422
    assert requalify(world, trigger="incident").status_code == 422     # which incident?
    assert requalify(world, trigger="incident", incident="nope").status_code == 422
    assert requalify(world, subject_kind="country_pack", subject="nope").status_code == 422
    r = requalify(world)
    assert r.status_code == 201, r.content
    got = json.loads(r.content)["requalification"]
    assert got["recorded_by"] and got["subject_version"] == "1"
    with tenant_transaction(world.ctx):
        assert "requalification.record" in set(
            AuditEvent.objects.values_list("action", flat=True))


def test_after_an_incident_it_names_the_incident(world, partner):
    incident = made(world)
    r = requalify(world, trigger="incident", incident=incident)
    assert r.status_code == 201, r.content
    assert listed(world)[0]["incident"] == incident


def test_a_country_pack_can_be_requalified(world, partner):
    pack = signed(world)
    r = requalify(world, subject_kind="country_pack", subject=pack["id"])
    assert r.status_code == 201, r.content
    row = json.loads(r.content)["requalification"]
    assert row["subject_version"].startswith("revision ") and "/" in row["subject"]
    assert row["followup_due_on"]


def test_the_follow_up_is_recorded_once_by_a_safety_officer_and_audited(world, partner):
    ref = json.loads(requalify(world).content)["requalification"]["id"]
    assert followup(world, ref, who="sam").status_code == 403
    assert followup(world, ref, note="ok").status_code == 422
    assert followup(world, "no-such-one").status_code == 404
    assert followup(world, ref).status_code == 200
    assert followup(world, ref).status_code == 409                       # only once
    [row] = listed(world)
    assert row["followup_note"] == CHECKED and row["followup_by"] and row["followup_at"]
    with tenant_transaction(world.ctx):
        assert "requalification.followup" in set(
            AuditEvent.objects.values_list("action", flat=True))
        assert trust.followup_summary() == {"waiting": 0, "overdue": 0}


def test_a_late_follow_up_holds_releases_back_until_it_is_recorded(world, partner):
    ref = json.loads(requalify(world).content)["requalification"]["id"]
    assert gate(world)["status"] == "signed"                             # due, not yet late
    make_late(world, ref)
    assert listed(world)[0]["followup_overdue"] is True
    state = gate(world)
    assert state["status"] == "missing"
    assert state["reference"] == "1 post-market follow-up(s) overdue"
    assert followup(world, ref).status_code == 200                       # late, still accepted
    assert gate(world)["status"] == "signed"


def test_a_failed_one_starts_nothing_clears_nothing_and_holds_releases(world, partner):
    passed = json.loads(requalify(world).content)["requalification"]["id"]
    r = requalify(world, outcome="failed", note="Booking checks failed: double confirmations")
    assert r.status_code == 201, r.content
    failed = json.loads(r.content)["requalification"]
    assert failed["followup_due_on"] is None and failed["standing_failure"] is True
    assert followup(world, failed["id"]).status_code == 409             # nothing to follow up
    with tenant_transaction(world.ctx):
        assert trust.followup_summary()["waiting"] == 1                  # the earlier one stays
    state = gate(world)
    assert state["status"] == "missing"
    assert state["reference"] == "1 failed requalification(s) not yet passed"
    assert requalify(world).status_code == 201                           # it passes later
    assert gate(world)["status"] == "signed"
    rows = {r["id"]: r for r in listed(world)}
    assert rows[failed["id"]]["standing_failure"] is False
    assert rows[passed]["followup_at"] is None                           # still owed
