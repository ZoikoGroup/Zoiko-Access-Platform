"""TC45 (DEV-629): a clinic's on-call rota, and saying so when it has gone stale."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.trust import api as trust
from modules.trust.models import Actor, OnCallShift, Status
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def p():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def view(p, subject="ops"):
    r = p.get("staff/on-call", subject=subject)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def gap(p) -> int:
    r = p.get("staff/dashboard", subject="ops")
    return int(json.loads(r.content)["attention"]["on_call_gap"])


def add(p, owner, hours=8, subject="boss", start=""):
    end = (utc_now() + dt.timedelta(hours=hours)).isoformat()
    return p.post("staff/on-call", {"owner": owner, "starts_at": start, "ends_at": end},
                  subject=subject)


def test_no_rota_is_not_a_warning_and_a_running_shift_covers(p):
    assert view(p)["stale"] is False and gap(p) == 0
    assert add(p, p.doc).status_code == 201
    shown = view(p)
    assert shown["covered_now"] and shown["covered_until"] and not shown["stale"] and gap(p) == 0


def test_a_rota_that_has_run_out_is_flagged(p):
    assert add(p, p.doc).status_code == 201
    with tenant_transaction(p.clinic.ctx):
        OnCallShift.objects.update(starts_at=utc_now() - dt.timedelta(days=2),
                                   ends_at=utc_now() - dt.timedelta(days=1))
    assert view(p)["stale"] is True and gap(p) == 1


def test_a_person_who_can_no_longer_act_leaves_the_clinic_uncovered(p):
    assert add(p, p.doc).status_code == 201
    with tenant_transaction(p.clinic.ctx):
        Actor.objects.filter(public_id=p.doc).update(status=Status.ENDED)
    shown = view(p)
    assert shown["stale"] and shown["shifts"][0]["can_act"] is False and gap(p) == 1


def test_shifts_do_not_overlap_and_only_the_administrator_edits(p):
    assert add(p, p.doc, subject="ops").status_code == 403
    assert add(p, p.patient_actor).status_code == 422
    first = add(p, p.doc)
    assert first.status_code == 201 and add(p, p.doc2, hours=2).status_code == 409
    shift = json.loads(first.content)["shift"]["public_id"]
    assert p.post(f"staff/on-call/{shift}/end", subject="ops").status_code == 403
    assert p.post(f"staff/on-call/{shift}/end", subject="boss").status_code == 200
    assert view(p)["shifts"] == [] and view(p)["stale"] is True
