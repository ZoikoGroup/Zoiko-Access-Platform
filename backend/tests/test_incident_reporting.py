"""GHE-06 AT37 (country time limits for reporting) and AT40 (notices a clinic must acknowledge),
DEV-452."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.trust import api as trust
from modules.trust import safety_reporting
from modules.trust.models import Incident, IncidentEvent
from tests.test_api import API
from tests.test_platform import Platform
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def platform():
    world = Platform()
    world.staff("sam", "R11")
    world.staff("tess", "R12")
    return world


def post(world, path, body, subject, tenant=None):
    return world.client.post(API + path, json.dumps(body), content_type="application/json",
                             **world.header(tenant or world.tenant_public_id, subject))


def get(world, path, subject, tenant=None):
    return world.client.get(API + path, **world.header(tenant or world.tenant_public_id, subject))


def made(world, **fields):
    body = {"title": "Lab results late", "severity": "sev1",
            "happened_on": utc_now().date().isoformat(), **fields}
    r = post(world, "platform/incidents", body, "sam")
    assert r.status_code == 201, r.content
    made_ = json.loads(r.content)["incident"]
    # G-10 (DEV-889): a serious incident names who it affects before it can close.
    post(world, f"platform/incidents/{made_['id']}/affected", {"affected": ["*"]}, "sam")
    return made_


def limit(world, country, severity, hours, subject="tess"):
    return post(world, "platform/reporting-limits",
                {"country": country, "severity": severity, "hours": hours}, subject)


def clinic_with_admin():
    clinic = World()
    with tenant_transaction(clinic.ctx):
        actor = trust.register_actor(actor_type=trust.ActorType.FACILITY_USER, issuer="idp",
                                     subject="ada")
        trust.assign_role(actor_public_id=actor.public_id, organization_public_id=clinic.org,
                          role_code="R13", by="system")
    return clinic


# ------------------------------------------------------------------ AT37
def test_a_country_limit_gives_an_incident_its_deadline_and_blocks_closing(platform):
    assert limit(platform, "gb", "sev1", 72).status_code == 200
    incident = made(platform, country="GB")
    created = dt.datetime.fromisoformat(incident["report_due_at"]) - dt.timedelta(hours=72)
    assert abs((created - utc_now()).total_seconds()) < 60
    other = made(platform, country="FR")                           # no limit set for France
    assert other["report_due_at"] is None
    r = post(platform, f"platform/incidents/{incident['id']}/resolve",
             {"resolution": "Fixed", "restoration_notice": "Clinics were told by email."}, "sam")
    assert r.status_code == 422 and b"report" in r.content
    r = post(platform, f"platform/incidents/{incident['id']}/reported",
             {"report_number": "MHRA-2026-0042"}, "tess")
    assert r.status_code == 200
    done = json.loads(r.content)["incident"]
    assert done["reported_at"] and done["report_number"] == "MHRA-2026-0042"
    assert post(platform, f"platform/incidents/{incident['id']}/reported",
                {"report_number": "again"}, "tess").status_code == 409
    r = post(platform, f"platform/incidents/{incident['id']}/resolve",
             {"resolution": "Fixed", "restoration_notice": "Clinics were told by email."}, "sam")
    assert r.status_code == 200, r.content


def test_limits_differ_by_country_and_severity_and_follow_a_change(platform):
    limit(platform, "GB", "sev1", 72)
    limit(platform, "IN", "sev1", 24)
    limit(platform, "IN", "sev2", 168)
    rows = json.loads(get(platform, "platform/reporting-limits", "sam").content)["limits"]
    assert [(r["country"], r["severity"], r["hours"]) for r in rows] == [
        ("GB", "sev1", 72), ("IN", "sev1", 24), ("IN", "sev2", 168)]
    incident = made(platform, country="IN")
    first = dt.datetime.fromisoformat(incident["report_due_at"])
    limit(platform, "IN", "sev1", 48)                               # changed: open ones follow
    with tenant_transaction(platform.ctx):
        row = Incident.objects.get(public_id=incident["id"])
    assert row.report_due_at is not None
    assert row.report_due_at - first == dt.timedelta(hours=24)
    limit(platform, "IN", "sev1", 0)                                # removed
    with tenant_transaction(platform.ctx):
        row.refresh_from_db()
    assert row.report_due_at is None


def test_an_unknown_severity_gets_its_deadline_once_assessed(platform):
    limit(platform, "GB", "sev0", 24)
    incident = made(platform, severity="unknown", country="GB")
    assert incident["report_due_at"] is None
    r = post(platform, f"platform/incidents/{incident['id']}/assess",
             {"severity": "sev0", "note": "Wrong result reached a patient"}, "tess")
    assert r.status_code == 200
    assert json.loads(r.content)["incident"]["report_due_at"]


def test_only_a_safety_officer_sets_limits_countries_and_reports(platform):
    incident = made(platform)
    assert limit(platform, "GB", "sev1", 72, subject="sam").status_code == 403
    assert post(platform, f"platform/incidents/{incident['id']}/country",
                {"country": "GB"}, "sam").status_code == 403
    assert post(platform, f"platform/incidents/{incident['id']}/country",
                {"country": "GB"}, "tess").status_code == 200
    for bad in ({"country": "GBR", "severity": "sev1", "hours": 1},
                {"country": "GB", "severity": "sev9", "hours": 1},
                {"country": "GB", "severity": "sev1", "hours": -1},
                {"country": "GB", "severity": "sev1", "hours": "72"}):
        assert post(platform, "platform/reporting-limits", bad, "tess").status_code == 422
    plain = made(platform)
    assert post(platform, f"platform/incidents/{plain['id']}/reported",
                {"report_number": "x"}, "tess").status_code == 422        # no country named


def test_a_missed_deadline_is_flagged_once(platform):
    limit(platform, "GB", "sev1", 1)
    incident = made(platform, country="GB")
    later = FixedClock(utc_now() + dt.timedelta(hours=2))
    with tenant_transaction(platform.ctx):
        assert safety_reporting.flag_overdue(clock=later) == 1
        assert safety_reporting.flag_overdue(clock=later) == 0
        row = Incident.objects.get(public_id=incident["id"])
        kinds = list(IncidentEvent.objects.filter(incident=row).values_list("kind", flat=True))
    assert "report_overdue" in kinds
    [listed] = [i for i in json.loads(get(platform, "platform/incidents", "sam").content)[
        "incidents"] if i["id"] == incident["id"]]
    assert listed["report_overdue"] is True


# ------------------------------------------------------------------ AT40
def test_a_clinic_must_acknowledge_a_notice_before_the_incident_closes(platform):
    clinic = clinic_with_admin()
    incident = made(platform)
    r = post(platform, f"platform/incidents/{incident['id']}/notices",
             {"clinic": clinic.tenant_public_id,
              "message": "Results sent on Monday may have arrived late."}, "sam")
    assert r.status_code == 201, r.content
    notice = json.loads(r.content)["notice"]
    assert post(platform, f"platform/incidents/{incident['id']}/notices",
                {"clinic": clinic.tenant_public_id, "message": "Second notice, same clinic"},
                "sam").status_code == 409                            # one waiting already
    seen = json.loads(get(platform, "staff/incident-notices", "ada",
                          clinic.tenant_public_id).content)["notices"]
    assert [(n["public_id"], n["acknowledged_at"]) for n in seen] == [(notice["public_id"], None)]
    r = post(platform, f"platform/incidents/{incident['id']}/resolve",
             {"resolution": "Fixed", "restoration_notice": "Clinics were told by email."}, "sam")
    assert r.status_code == 422 and b"notices" in r.content
    r = post(platform, f"staff/incident-notices/{notice['public_id']}/acknowledge",
             {"note": "Checked our Monday results"}, "ada", clinic.tenant_public_id)
    assert r.status_code == 200, r.content
    assert post(platform, f"staff/incident-notices/{notice['public_id']}/acknowledge",
                {}, "ada", clinic.tenant_public_id).status_code == 409
    [sent] = json.loads(get(platform, f"platform/incidents/{incident['id']}/notices",
                            "sam").content)["notices"]
    assert sent["acknowledged_at"] and sent["acknowledgment_note"] == "Checked our Monday results"
    r = post(platform, f"platform/incidents/{incident['id']}/resolve",
             {"resolution": "Fixed", "restoration_notice": "Clinics were told by email."}, "sam")
    assert r.status_code == 200, r.content


def test_notices_stay_with_their_clinic_and_only_its_administrator(platform):
    clinic, other = clinic_with_admin(), clinic_with_admin()
    incident = made(platform)
    notice = json.loads(post(platform, f"platform/incidents/{incident['id']}/notices",
                             {"clinic": clinic.tenant_public_id,
                              "message": "Results may have arrived late."}, "sam").content)
    ref = notice["notice"]["public_id"]
    assert json.loads(get(platform, "staff/incident-notices", "ada",
                          other.tenant_public_id).content)["notices"] == []
    assert post(platform, f"staff/incident-notices/{ref}/acknowledge", {}, "ada",
                other.tenant_public_id).status_code == 404
    assert post(platform, f"platform/incidents/{incident['id']}/notices",
                {"clinic": platform.tenant_public_id, "message": "Not a clinic at all"},
                "sam").status_code == 422
    assert post(platform, f"platform/incidents/{incident['id']}/notices",
                {"clinic": clinic.tenant_public_id, "message": "short"}, "sam").status_code == 422
    assert get(platform, "staff/incident-notices", "sam").status_code == 403   # platform staff
