# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""Batch 6 and 7: files on partner results (DEV-372), cover checks that read a payer's own plans
(DEV-371), certification applications (DEV-373), roles that fit the kind of customer (DEV-374),
dashboard forecasts (DEV-375) and what each customer still has to set up (DEV-376)."""
import base64
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.coverage import insurers
from modules.sponsor.models import CoveragePlan, PlanMember
from modules.sponsor.services import seal_member
from modules.trust import api as trust
from modules.trust.staff_admin import ROLES_BY_CUSTOMER_TYPE, roles_allowed_here
from tests.test_api import API, book
from tests.test_clinician import Practice
from tests.test_exchange import Partner, made, step
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture
from tests.test_platform import Platform
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
PDF = base64.b64encode(b"%PDF-1.4\n% a tiny test document\n").decode()


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def body(r):
    return json.loads(r.content)


# ------------------------------------------------------------------ DEV-372: files on results
def delivered_with(lab, clinic, files):
    request_id = made(clinic, lab)
    assert step(lab, request_id, "accept").status_code == 200
    assert step(lab, request_id, "start").status_code == 200
    r = step(lab, request_id, "deliver", result_ref="RES-0001", summary="Looks fine",
             flag="normal", files=files)
    return request_id, r


def test_a_lab_attaches_a_file_and_only_the_treating_doctor_downloads_it(exchange_world):
    _, clinic, lab = exchange_world
    request_id, r = delivered_with(lab, clinic, [{"name": "report.pdf", "data": PDF}])
    assert r.status_code == 200, r.content
    result = body(clinic.get(f"exchange/requests/{request_id}/result", subject="doc"))["result"]
    (only,) = result["files"]
    assert only["name"] == "report.pdf" and only["content_type"] == "application/pdf"
    url = f"exchange/requests/{request_id}/files/{only['id']}"
    got = clinic.get(url, subject="doc")
    assert got.status_code == 200 and got.content.startswith(b"%PDF-")
    assert got["Content-Disposition"].startswith("attachment")
    assert got["Cache-Control"] == "no-store"
    assert clinic.get(url, subject="ops").status_code in (403, 404)       # not a doctor
    mine = f"exchange/mine/{request_id}/files/{only['id']}"
    assert clinic.get(mine, subject="pat").status_code == 404             # not reviewed yet


def test_a_file_that_is_not_an_allowed_kind_refuses_the_whole_result(exchange_world):
    _, clinic, lab = exchange_world
    bad = base64.b64encode(b"MZ\x90\x00 not a document").decode()
    _, r = delivered_with(lab, clinic, [{"name": "report.exe", "data": bad}])
    assert r.status_code == 422


def test_the_partner_portal_no_longer_lists_files_as_missing():
    lab = Partner("R05", "lab9")
    overview = body(lab.call("get", "portal/overview"))
    assert not any("Attaching files" in w for w in overview["waiting"])


# ------------------------------------------------------------------ DEV-371: a payer's plans
@pytest.fixture
def payer():
    p = World(tenant_type=trust.TenantType.PAYER)
    with tenant_transaction(p.ctx):
        plan = CoveragePlan.objects.create(
            organization_ref=p.org, code="GOLD", name="Gold",
            covered_categories=["general_physician"], created_by_ref="system",
            cell_id=p.ctx.cell_id, tenant_id=p.ctx.tenant_id)
        member = PlanMember(organization_ref=p.org, plan=plan, added_by_ref="system",
                            cell_id=p.ctx.cell_id, tenant_id=p.ctx.tenant_id)
        seal_member(member, "MEM-1001")
        member.save()
    return p


def ask(payer, member="MEM-1001", category="general_physician", name=None):
    adapter = insurers.adapter_for(name or f"  {payer.tenant_name.upper()} ")
    assert adapter is not None and adapter.name == insurers.ZOIKO_PAYER
    return adapter.check(member_id=member, category=category, on=dt.date.today())


def test_a_cover_check_asks_a_payer_on_zoiko_by_its_name(payer):
    clinic = Practice()
    with tenant_transaction(clinic.clinic.ctx):
        yes = ask(payer)
        other = ask(payer, category="dentistry")
        nobody = ask(payer, member="MEM-9999")
        assert trust.tenant_public_id(clinic.clinic.ctx.tenant_id)     # still the clinic's space
    assert (yes.result, yes.reason, yes.source_ref) == ("eligible", "in_force", "plan:GOLD")
    assert (other.result, other.reason) == ("not_eligible", "not_covered")
    assert (nobody.result, nobody.reason) == ("not_eligible", "member_not_found")


def test_an_insurer_that_is_no_payer_here_still_cannot_be_asked(payer):
    assert insurers.adapter_for("Some Insurer Nobody Knows") is None


# ------------------------------------------------------------------ DEV-373: certification
@pytest.fixture
def support():
    p = Platform()
    p.staff("sam", "R11")
    return p


def apply(dev, **over):
    return dev.call("post", "portal/certification",
                    {"connector_key": "acme-lab", "profile_version": "1", "note": "First go",
                     **over})


def test_a_developer_applies_once_and_follows_it(support):
    dev = Partner("R10", "dev1")
    r = apply(dev)
    assert r.status_code == 201, r.content
    assert apply(dev).status_code == 409                                  # one open at a time
    assert apply(dev, connector_key="Bad Name").status_code == 422
    (mine,) = body(dev.call("get", "portal/certification"))["applications"]
    assert mine["status"] == "submitted" and mine["known_here"] is False
    lab = Partner("R05", "lab2")
    assert lab.call("get", "portal/certification").status_code == 403    # not a developer


def test_support_declines_with_a_reason_the_developer_sees(support):
    dev = Partner("R10", "dev2")
    app_id = body(apply(dev))["application"]["id"]
    url = API + f"platform/certification-applications/{app_id}/"
    head = support.header(support.tenant_public_id, "sam")
    assert support.client.post(url + "accept", "{}", content_type="application/json",
                               **head).status_code == 422             # no such connector here
    assert support.client.post(url + "decline", json.dumps({"note": ""}),
                               content_type="application/json", **head).status_code == 422
    done = support.client.post(url + "decline", json.dumps({"note": "Send us the spec first"}),
                               content_type="application/json", **head)
    assert done.status_code == 200, done.content
    (mine,) = body(dev.call("get", "portal/certification"))["applications"]
    assert mine["status"] == "declined" and mine["decision_note"] == "Send us the spec first"
    listed = body(support.client.get(API + "platform/connectors", **head))["applications"]
    assert any(a["id"] == app_id for a in listed)


# ------------------------------------------------------------------ DEV-374: roles fit the kind
def test_each_kind_of_customer_gives_only_its_own_roles(payer):
    clinic = Practice()
    with tenant_transaction(payer.ctx):
        assert roles_allowed_here() == ROLES_BY_CUSTOMER_TYPE["payer"]
        assert "R03" not in roles_allowed_here()
    with tenant_transaction(clinic.clinic.ctx):
        assert {"R03", "R04", "R13"} <= roles_allowed_here()
        assert "R07" not in roles_allowed_here()


# ------------------------------------------------------------------ DEV-375, DEV-376
def test_the_dashboard_forecast_counts_what_is_booked_in_the_next_weeks():
    p = Practice()
    soon = (dt.date.today() + dt.timedelta(days=8)).isoformat() + "T09:00:00"
    assert p.add_times(p.doc, first=soon, count=1).status_code == 201
    slot = next(s["id"] for s in p.open_slots() if s["starts_at"].startswith(soon[:10]))
    assert book(p, slot).status_code == 201
    got = body(p.get("staff/forecast", subject="ops"))
    assert len(got["ahead"]) == 4 and sum(w["booked"] for w in got["ahead"]) == 1
    assert all(w["expected"] >= w["booked"] for w in got["ahead"])
    assert len(got["missed"]) == 8 and "waiting_now" in got["waitlist"]
    assert p.get("staff/forecast", subject="pat").status_code == 403


def test_the_platform_sees_what_each_customer_still_has_to_set_up(support):
    Practice()
    head = support.header(support.tenant_public_id, "sam")
    got = body(support.client.get(API + "platform/completeness", **head))
    clinic = next(c for c in got["customers"] if c["type"] == "provider_org")
    assert "country" in clinic["missing"] and clinic["sites"] >= 1
    assert support.client.get(API + "platform/forecast", **head).status_code == 200
