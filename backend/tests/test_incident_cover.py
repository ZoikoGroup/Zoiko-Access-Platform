"""The on-call rota, what happens when nobody answers, and the checked hand-off before a safety
incident closes (GHE-18 G-01, G-08; DEV-590)."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.trust import api as trust
from modules.trust import oncall
from modules.trust.models import Incident, RoleAssignment
from tests.test_incident_oncall import assign, get, kinds
from tests.test_incidents import made, post, resolve
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def world():
    w = Platform()
    w.sam = w.staff("sam", "R11")
    w.tess = w.staff("tess", "R11")
    w.iyer = w.staff("iyer", "R12")
    return w


@pytest.fixture
def pages(monkeypatch):
    sent: list[str] = []
    from foundation import paging

    def page(key, *args, **kwargs):
        sent.append(key)
        return True

    monkeypatch.setattr(paging, "trigger", page)
    return sent


def later(minutes):
    return FixedClock(utc_now() + dt.timedelta(minutes=minutes))


def shift(world, owner, deputy, subject="sam", hours=8, **extra):
    body = {"owner": owner, "deputy": deputy,
            "ends_at": (utc_now() + dt.timedelta(hours=hours)).isoformat(), **extra}
    return post(world, "platform/on-call", body, subject)


def row(world, ref):
    return next(r for r in json.loads(get(world, "platform/incidents").content)["incidents"]
                if r["id"] == ref)


def system_incident(world):
    with tenant_transaction(world.ctx):
        return trust.record_system_incident(title="Wrong-patient result confirmed")["public_id"]


def escalate(world, minutes):
    with tenant_transaction(world.ctx):
        return oncall.escalate_due(later(minutes))


def handoff(world, ref, subject="iyer", note="Clinic phones the patients",
            evidence="Support ticket 1182", control=None):
    from tests.handoff_controls import verified_control

    return post(world, f"platform/incidents/{ref}/handoff",
                {"note": note, "evidence": evidence,
                 "control": verified_control(world) if control is None else control}, subject)


def check(world, ref, subject="sam", in_place=True, note="Rang the clinic: they are calling"):
    return post(world, f"platform/incidents/{ref}/handoff-check",
                {"in_place": in_place, "note": note}, subject)


# ------------------------------------------------------------------ the rota
def test_an_incident_the_system_opens_goes_to_whoever_is_on_call(world):
    assert shift(world, world.tess, world.iyer).status_code == 201
    ref = system_incident(world)
    got = row(world, ref)
    assert (got["owner_ref"], got["deputy_ref"]) == (world.tess, world.iyer)
    assert kinds(world, ref) == ["recorded", "assigned"]


def test_so_does_a_serious_one_logged_by_hand_but_not_a_minor_one(world):
    shift(world, world.tess, world.iyer)
    assert row(world, made(world, severity="sev1"))["owner_ref"] == world.tess
    assert row(world, made(world, severity="sev3", safety_impact=True))["owner_ref"] == world.tess
    assert row(world, made(world, severity="sev3"))["owner_ref"] == ""


def test_a_shift_added_afterwards_takes_the_incidents_nobody_had(world):
    ref = system_incident(world)
    assert shift(world, world.tess, world.iyer).status_code == 201
    assert row(world, ref)["owner_ref"] == world.tess


def test_a_future_shift_takes_nothing_yet_and_shows_as_no_cover_now(world):
    start = (utc_now() + dt.timedelta(hours=2)).isoformat()
    assert shift(world, world.tess, world.iyer, starts_at=start).status_code == 201
    assert row(world, system_incident(world))["owner_ref"] == ""
    seen = json.loads(get(world, "platform/on-call").content)
    assert seen["covered_now"] is False and len(seen["shifts"]) == 1


def test_a_shift_needs_two_different_staff_a_sensible_time_and_no_overlap(world):
    assert shift(world, world.tess, world.tess).status_code == 422
    assert shift(world, "x" * 22, world.iyer).status_code == 422
    assert shift(world, world.tess, world.iyer, hours=-1).status_code == 422
    assert shift(world, world.tess, world.iyer, hours=24 * 40).status_code == 422
    assert shift(world, world.tess, world.iyer, subject="iyer").status_code == 403
    assert shift(world, world.tess, world.iyer).status_code == 201
    assert shift(world, world.sam, world.iyer).status_code == 409


def test_a_shift_can_be_ended_early(world):
    made_shift = json.loads(shift(world, world.tess, world.iyer).content)["shift"]
    ended = post(world, f"platform/on-call/{made_shift['id']}/end", {})
    assert ended.status_code == 200, ended.content
    assert json.loads(get(world, "platform/on-call").content)["covered_now"] is False
    assert shift(world, world.sam, world.iyer).status_code == 201


def test_a_person_who_has_left_is_not_put_on_an_incident_by_the_rota(world):
    shift(world, world.tess, world.iyer)
    with tenant_transaction(world.ctx):
        held = RoleAssignment.objects.get(actor__public_id=world.tess, role__role_code="R11")
        trust.end_assignment(held.public_id, reason="left", by="system")
    got = row(world, system_incident(world))
    assert (got["owner_ref"], got["deputy_ref"]) == (world.iyer, "")


# ------------------------------------------------------------------ nobody answers
def test_a_serious_incident_with_nobody_on_it_is_raised_to_everyone(world, pages):
    ref = system_incident(world)
    assert escalate(world, 5) == 0
    assert escalate(world, 16) == 1
    assert escalate(world, 16) == 0
    assert kinds(world, ref)[-1] == "escalated_all" and len(pages) == 1
    assert row(world, ref)["all_paged_at"]


def test_when_the_deputy_does_not_answer_either_it_is_raised_to_everyone(world, pages):
    ref = made(world, severity="sev0")
    assign(world, ref, world.tess, world.iyer)
    assert escalate(world, 16) == 1                      # to the deputy
    assert escalate(world, 20) == 0
    assert escalate(world, 32) == 1                      # to everyone
    assert escalate(world, 90) == 0
    assert kinds(world, ref)[-2:] == ["escalated", "escalated_all"]
    assert len(set(pages)) == 2


def test_an_acknowledged_one_is_not_raised_further(world, pages):
    ref = made(world, severity="sev0")
    assign(world, ref, world.tess, world.iyer)
    escalate(world, 16)
    with tenant_transaction(world.ctx):
        trust.acknowledge_incident(incident_ref=ref, actor_ref=world.iyer)
    assert escalate(world, 90) == 0


# ------------------------------------------------------------------ safety, then closing
def test_an_incident_can_be_marked_as_touching_safety_after_it_was_logged(world):
    shift(world, world.tess, world.iyer)
    ref = made(world, severity="sev3")
    assert post(world, f"platform/incidents/{ref}/safety", {}, "iyer").status_code == 200
    got = row(world, ref)
    assert got["safety_impact"] is True and got["owner_ref"] == world.tess
    assert "safety_flagged" in kinds(world, ref)
    assert resolve(world, ref).status_code == 422
    assert post(world, f"platform/incidents/{ref}/safety", {}, "iyer").status_code == 409


def test_a_hand_off_needs_evidence(world):
    ref = made(world, severity="sev3", safety_impact=True)
    assert handoff(world, ref, evidence="").status_code == 422
    assert handoff(world, ref).status_code == 200
    assert row(world, ref)["handoff_evidence"] == "Support ticket 1182"


def test_it_closes_only_after_a_second_person_has_checked_the_hand_off(world):
    ref = made(world, severity="sev3", safety_impact=True)
    assert handoff(world, ref).status_code == 200
    refused = resolve(world, ref)
    assert refused.status_code == 422
    assert "handoff_check" in json.loads(refused.content)["fields"]
    assert check(world, ref, subject="iyer").status_code == 403       # not the one who wrote it
    assert check(world, ref, note="").status_code == 422
    assert check(world, ref).status_code == 200
    assert check(world, ref).status_code == 409                       # once
    assert resolve(world, ref).status_code == 200
    steps = [k for k in kinds(world, ref) if k not in ("affected_set", "restoration_sent")]
    assert steps[-3:] == ["handoff", "handoff_checked", "resolved"]


def test_a_hand_off_found_not_to_be_in_place_must_be_recorded_again(world):
    ref = made(world, severity="sev3", safety_impact=True)
    handoff(world, ref)
    assert check(world, ref, in_place=False, note="The clinic never got it").status_code == 200
    assert row(world, ref)["handoff_note"] == ""
    assert resolve(world, ref).status_code == 422
    assert "handoff_refused" in kinds(world, ref)
    assert handoff(world, ref, note="Rang the clinic ourselves").status_code == 200
    assert check(world, ref).status_code == 200
    assert resolve(world, ref).status_code == 200


def test_a_hand_off_recorded_before_controls_were_asked_for_is_recorded_again(world):
    ref = made(world, severity="sev3", safety_impact=True)
    with tenant_transaction(world.ctx):
        Incident.objects.filter(public_id=ref).update(handoff_note="Phone line",
                                                      handoff_by_ref=world.iyer)
    assert resolve(world, ref).status_code == 422
    assert check(world, ref).status_code == 200
    refused = resolve(world, ref)                            # DEV-888: it rests on no control
    assert refused.status_code == 422 and json.loads(refused.content)["fields"] == [
        "handoff_control"]
    assert handoff(world, ref).status_code == 200            # recorded again, so checked again
    assert row(world, ref)["handoff_checked_at"] is None
    assert check(world, ref).status_code == 200
    assert resolve(world, ref).status_code == 200


# --------------------------------------------- G-08: the hand-off rests on a control (DEV-888)
def test_the_hand_off_must_name_a_verified_risk_control(world):
    from modules.safety.models import ControlState
    from tests.handoff_controls import verified_control

    ref = made(world, severity="sev3", safety_impact=True)
    for bad in ("", "no-such-control", verified_control(world, ControlState.PROPOSED),
                verified_control(world, ControlState.WITHDRAWN)):
        r = handoff(world, ref, control=bad)
        assert r.status_code == 422 and json.loads(r.content)["fields"] == ["control"], bad
    assert handoff(world, ref).status_code == 200
    assert row(world, ref)["handoff_control"] == verified_control(world)
    assert handoff(world, ref).status_code == 409            # once, while its control stands


def test_a_control_withdrawn_after_the_check_stops_the_close_until_handed_off_again(world):
    from modules.safety.models import HazardControl
    from tests.handoff_controls import verified_control

    ref = made(world, severity="sev3", safety_impact=True)
    assert handoff(world, ref).status_code == 200 and check(world, ref).status_code == 200
    with tenant_transaction(world.ctx):
        HazardControl.objects.filter(public_id=verified_control(world)).update(state="withdrawn")
    refused = resolve(world, ref)
    assert refused.status_code == 422 and json.loads(refused.content)["fields"] == [
        "handoff_control"]
    with tenant_transaction(world.ctx):
        old = HazardControl.objects.get(public_id=verified_control(world))
        other = HazardControl.objects.create(
            hazard_ref=old.hazard_ref, control_no="C-NEW1", kind="fallback",
            description="A second clinic line", implementation="procedure",
            test_ref=old.test_ref, proposed_by_ref="system", state="verified",
            cell_id=world.ctx.cell_id, tenant_id=world.ctx.tenant_id)
    assert handoff(world, ref, control=other.public_id).status_code == 200
    assert "handoff_replaced" in kinds(world, ref)
    assert resolve(world, ref).status_code == 422            # the new one is checked too
    assert check(world, ref).status_code == 200
    assert resolve(world, ref).status_code == 200


def test_the_incident_list_offers_the_verified_controls(world):
    from tests.handoff_controls import verified_control

    control = verified_control(world)
    got = json.loads(get(world, "platform/incidents", "iyer").content)
    assert [c["id"] for c in got["controls"]] == [control]
    assert got["controls"][0]["hazard_title"] == "Results reach the wrong clinic"
