# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""Batch 9 and 10: held results, report status and version-bound review (DEV-377), credentials at
the moment of action (DEV-378), emergency access (DEV-379), handoffs (DEV-380, DEV-383), the urgent
route (DEV-381), prior authorization (DEV-384), prescriptions (DEV-385) and care plans (DEV-386)."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.claim import authorizations
from modules.comms import api as comms
from modules.trust import api as trust
from modules.trust.models import Actor, CareRelationship, Qualification
from modules.workflow import handoffs
from tests.test_exchange import Partner, agree, give_profile, made, step
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
PASSWORD = "Long-Enough-Pass-2026!"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def body(r):
    return json.loads(r.content)


def started(clinic, lab):
    request_id = made(clinic, lab)
    assert step(lab, request_id, "accept").status_code == 200
    assert step(lab, request_id, "start").status_code == 200
    return request_id


def sent_row(clinic, request_id, who="doc"):
    rows = body(clinic.get("exchange/requests", subject=who))["requests"]
    return next(r for r in rows if r["id"] == request_id)


def review(clinic, request_id, version=None, who="doc"):
    return clinic.post(f"exchange/requests/{request_id}/review",
                       {"version": version} if version else {}, subject=who)


# ------------------------------------------------------------------ DEV-377
def test_a_result_for_another_order_is_held_and_released_by_two_people(exchange_world):
    _, clinic, lab = exchange_world
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    request_id = started(clinic, lab)
    r = step(lab, request_id, "deliver", result_ref="RES-0001", order_ref="SOMETHING-ELSE")
    assert r.status_code == 200 and body(r)["request"]["held"] is True
    assert sent_row(clinic, request_id)["state"] == "in_progress"           # reached nobody
    (held,) = body(clinic.get("exchange/held", subject="ops"))["held"]
    assert held["reason"] == "order_mismatch"
    url = f"exchange/held/{held['id']}/"
    assert clinic.post(url + "propose", {}, subject="ops").status_code == 200
    assert clinic.post(url + "confirm", {}, subject="ops").status_code == 403   # a second person
    assert clinic.post(url + "confirm", {}, subject="boss").status_code == 200
    assert sent_row(clinic, request_id)["state"] == "result_available"


def test_a_matching_order_number_is_filed_at_once(exchange_world):
    _, clinic, lab = exchange_world
    request_id = started(clinic, lab)
    r = step(lab, request_id, "deliver", result_ref="RES-0001", order_ref="ORD-0001")
    assert r.status_code == 200 and not body(r)["request"].get("held")


def test_a_preliminary_report_cannot_be_reviewed_until_final(exchange_world):
    _, clinic, lab = exchange_world
    request_id = started(clinic, lab)
    assert step(lab, request_id, "deliver", result_ref="RES-0001",
                report_status="preliminary").status_code == 200
    refused = review(clinic, request_id)
    assert refused.status_code == 409 and "report_status" in body(refused).get("fields", [])
    assert step(lab, request_id, "correct", result_ref="RES-0001", summary="Final now",
                flag="normal", report_status="final").status_code == 200
    assert review(clinic, request_id, version=2).status_code == 200


def test_a_review_of_an_older_version_is_refused(exchange_world):
    _, clinic, lab = exchange_world
    request_id = started(clinic, lab)
    step(lab, request_id, "deliver", result_ref="RES-0001")
    step(lab, request_id, "correct", result_ref="RES-0001", summary="Changed", flag="normal")
    refused = review(clinic, request_id, version=1)
    assert refused.status_code == 409 and "version" in body(refused).get("fields", [])


def test_a_correction_after_review_asks_for_review_again(exchange_world):
    _, clinic, lab = exchange_world
    request_id = started(clinic, lab)
    step(lab, request_id, "deliver", result_ref="RES-0001")
    assert review(clinic, request_id).status_code == 200
    step(lab, request_id, "correct", result_ref="RES-0001", summary="Important", flag="abnormal")
    row = sent_row(clinic, request_id)
    assert row["state"] == "result_available" and row["needs_rereview"] is True


def test_a_withdrawn_report_needs_a_reason_and_is_flagged(exchange_world):
    _, clinic, lab = exchange_world
    request_id = started(clinic, lab)
    step(lab, request_id, "deliver", result_ref="RES-0001")
    assert step(lab, request_id, "withdraw", note="").status_code == 422
    assert step(lab, request_id, "withdraw", note="Sample mislabelled").status_code == 200
    row = sent_row(clinic, request_id)
    assert row["report_status"] == "withdrawn" and row["withdrawn_reason"] == "Sample mislabelled"
    assert review(clinic, request_id).status_code == 409


# ------------------------------------------------------------------ DEV-378
def test_where_credentials_are_enforced_a_doctor_needs_a_checked_registration(exchange_world):
    _, clinic, lab = exchange_world
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    request_id = started(clinic, lab)
    step(lab, request_id, "deliver", result_ref="RES-0001")
    enforced = clinic.post("staff/settings", {"privileges_enforced": True}, subject="boss")
    assert enforced.status_code == 200
    refused = review(clinic, request_id)
    assert refused.status_code == 403 and "credentials" in body(refused).get("fields", [])
    with tenant_transaction(clinic.clinic.ctx):
        Qualification.objects.create(
            actor=Actor.objects.get(public_id=clinic.doc), kind="registration", title="GMC",
            issuer="GMC", status="verified", added_by_ref="system",
            expires_on=dt.date.today() + dt.timedelta(days=10),
            cell_id=clinic.clinic.ctx.cell_id, tenant_id=clinic.clinic.ctx.tenant_id)
    assert review(clinic, request_id).status_code == 200
    mine = body(clinic.get("clinician/qualifications", subject="doc"))
    assert mine["registration_in_force"] is True and mine["registration_expires_soon"]


# ------------------------------------------------------------------ DEV-379
def test_emergency_access_needs_an_exact_match_a_reason_and_the_password(exchange_world):
    _, clinic, _ = exchange_world
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    give_profile(clinic)
    with tenant_transaction(clinic.clinic.ctx):
        trust.set_password(clinic.doc2, login="doc2@example.org", password=PASSWORD, by="system")
    near = clinic.post("clinician/emergency-access/search",
                       {"name": "Asha Rau", "birth_date": "1990-04-12"}, subject="doc2")
    assert body(near)["match"] is None
    found = body(clinic.post("clinician/emergency-access/search",
                             {"name": "asha  RAO", "birth_date": "1990-04-12"}, subject="doc2"))
    assert found["match"]["person"] == clinic.person and found["match"]["initials"] == "A. R."
    ask = {"person": clinic.person, "reason": "unconscious", "note": "Brought in unresponsive"}
    assert clinic.post("clinician/emergency-access", {**ask, "password": "wrong"},
                       subject="doc2").status_code == 422
    opened = clinic.post("clinician/emergency-access", {**ask, "password": PASSWORD},
                         subject="doc2")
    assert opened.status_code == 201, opened.content
    with tenant_transaction(clinic.clinic.ctx):
        link = CareRelationship.objects.get(actor__public_id=clinic.doc2, basis="emergency")
        assert link.valid_until <= utc_now() + dt.timedelta(minutes=61)
    (use,) = body(clinic.get("staff/emergency-access", subject="boss"))["uses"]
    assert clinic.post(f"staff/emergency-access/{use['id']}/review",
                       {"outcome": "appropriate"}, subject="boss").status_code == 200
    seen = body(clinic.get("my/emergency-access", subject="pat"))["uses"]
    assert seen and seen[0]["reviewed"] is True


def test_emergency_access_is_off_where_the_country_does_not_allow_it(exchange_world, settings):
    _, clinic, _ = exchange_world
    settings.PACKS_ENFORCED = True
    r = clinic.post("clinician/emergency-access/search",
                    {"name": "Asha Rao", "birth_date": "1990-04-12"}, subject="doc2")
    assert r.status_code == 403 and body(r)["code"] == "JURISDICTION_INACTIVE"


# ------------------------------------------------------------------ DEV-380, DEV-383
def test_a_declined_handoff_goes_to_the_fallback_who_accepts(exchange_world):
    _, clinic, _ = exchange_world
    doc3 = clinic.login("doc3", trust.ActorType.CLINICIAN, "R03")
    offer = {"person": clinic.person, "to": clinic.doc2, "fallback": doc3,
             "note": "Needs follow-up next week"}
    made_ = clinic.post("clinician/handoffs", offer, subject="doc")
    assert made_.status_code == 201, made_.content
    handoff_id = body(made_)["handoff"]["id"]
    url = f"clinician/handoffs/{handoff_id}/"
    assert clinic.post(url + "decline", {"reason": ""}, subject="doc2").status_code == 422
    assert clinic.post(url + "decline", {"reason": "On leave"}, subject="doc2").status_code == 200
    assert clinic.post(url + "accept", {}, subject="doc2").status_code == 409     # not theirs now
    assert clinic.post(url + "accept", {}, subject="doc3").status_code == 200
    with tenant_transaction(clinic.clinic.ctx):
        assert CareRelationship.objects.filter(actor__public_id=doc3).exists()
    (sent,) = body(clinic.get("clinician/handoffs", subject="doc"))["sent"]
    assert sent["state"] == "accepted" and sent["holder"] == doc3
    assert body(clinic.get("my/care-handoffs", subject="pat"))["handoffs"]


def test_nobody_answering_brings_it_back_to_the_sender(exchange_world):
    _, clinic, _ = exchange_world
    made_ = body(clinic.post("clinician/handoffs", {"person": clinic.person, "to": clinic.doc2,
                                                    "note": "Please take over"}, subject="doc"))
    later = FixedClock(utc_now() + dt.timedelta(hours=handoffs.ANSWER_HOURS + 1))
    with tenant_transaction(clinic.clinic.ctx):
        assert handoffs.sweep(clock=later) == 1
    (sent,) = body(clinic.get("clinician/handoffs", subject="doc"))["sent"]
    assert sent["id"] == made_["handoff"]["id"] and sent["state"] == "timed_out"


def test_a_discharge_needs_a_start_day_and_a_safeguarding_contact(exchange_world):
    _, clinic, _ = exchange_world
    offer = {"person": clinic.person, "to": clinic.doc2, "kind": "discharge",
             "note": "Discharged home"}
    assert clinic.post("clinician/handoffs", offer, subject="doc").status_code == 422
    full = {**offer, "start_date": dt.date.today().isoformat(),
            "safeguarding_contact": "Jo Smith 07700 900123"}
    assert clinic.post("clinician/handoffs", full, subject="doc").status_code == 201


# ------------------------------------------------------------------ DEV-381
def test_a_critical_result_that_reaches_nobody_is_on_the_dashboard(exchange_world):
    _, clinic, _ = exchange_world
    with tenant_transaction(clinic.clinic.ctx):
        assert comms.alert_critical_result(clinic.doc2, request_ref="REQ0001") == 0
    dash = body(clinic.get("staff/dashboard", subject="ops"))
    assert dash["attention"]["urgent_unreached"] == 1
    (item,) = dash["urgent"]
    assert clinic.post(f"staff/urgent-failures/{item['id']}/resolve",
                       {"note": "Phoned on the ward"}, subject="ops").status_code == 200
    assert body(clinic.get("staff/dashboard", subject="ops"))["attention"]["urgent_unreached"] == 0


# ------------------------------------------------------------------ DEV-384
def test_an_authorization_is_decided_by_the_payer_and_backs_a_claim_until_it_expires():
    platform = World(tenant_type=trust.TenantType.PLATFORM)
    with tenant_transaction(platform.ctx):
        a = authorizations.request(from_tenant_ref="clinicA", from_name="Clinic A",
                                   to_tenant_ref="payerB", to_name="Payer B",
                                   person_ref="person0001", member_id="MEM-1001",
                                   category="physio", label="Six physio sessions",
                                   actor_ref="ops")
        assert authorizations.payer_decide(auth_ref=a["id"], tenant_ref="payerB", step="ask",
                                           actor_ref="pay1", info_needed="treatment_plan"
                                           )["state"] == "info_needed"
        assert authorizations.clinic_answer(auth_ref=a["id"], tenant_ref="clinicA",
                                            actor_ref="ops")["state"] == "requested"
        until = (dt.date.today() + dt.timedelta(days=30)).isoformat()
        done = authorizations.payer_decide(auth_ref=a["id"], tenant_ref="payerB", step="approve",
                                           actor_ref="pay1", payer_ref="PA-77", valid_until=until)
        assert done["state"] == "approved" and done["payer_ref"] == "PA-77"
        assert authorizations.usable(auth_ref=a["id"], tenant_ref="clinicA",
                                     to_tenant_ref="payerB", category="physio",
                                     on=dt.date.today()) == ""
        assert authorizations.usable(auth_ref=a["id"], tenant_ref="clinicA",
                                     to_tenant_ref="payerB", category="physio",
                                     on=dt.date.today() + dt.timedelta(days=60)) == "expired"
        assert authorizations.usable(auth_ref=a["id"], tenant_ref="clinicA",
                                     to_tenant_ref="payerB", category="dental",
                                     on=dt.date.today()) == "not_found"


# ------------------------------------------------------------------ DEV-385
def test_a_prescription_goes_to_a_pharmacy_which_says_what_it_dispensed(exchange_world):
    _, clinic, _ = exchange_world
    pharmacy = Partner("R06", "pharm1")
    give_profile(clinic)
    rec = clinic.post(f"clinician/patients/{clinic.person}/prescriptions",
                      {"medicine": "Amoxicillin 500mg capsules", "dose": "One three times a day",
                       "quantity": "21 capsules", "source_ref": "EMIS-RX-1"}, subject="doc")
    assert rec.status_code == 201, rec.content
    rx = body(rec)["prescription"]["id"]
    sent = clinic.post(f"clinician/prescriptions/{rx}/send",
                       {"partner": pharmacy.tenant_public_id}, subject="doc")
    assert sent.status_code == 200, sent.content
    request_id = body(sent)["prescription"]["request_ref"]
    assert agree(clinic, request_id).status_code == 200
    assert step(pharmacy, request_id, "accept").status_code == 200
    assert step(pharmacy, request_id, "start").status_code == 200
    assert step(pharmacy, request_id, "deliver", result_ref="DISP-1").status_code == 422
    assert step(pharmacy, request_id, "deliver", result_ref="DISP-1",
                fulfilment="partly_dispensed").status_code == 200
    (row,) = body(clinic.get(f"clinician/patients/{clinic.person}/prescriptions",
                             subject="doc"))["prescriptions"]
    assert row["fulfilment"] == "partly_dispensed" and row["dose"] == "One three times a day"
    (mine,) = body(clinic.get("my/prescriptions", subject="pat"))["prescriptions"]
    assert mine["fulfilment"] == "partly_dispensed" and "dose" not in mine


# ------------------------------------------------------------------ DEV-386
def test_a_care_plan_keeps_versions_and_the_patient_ticks_off_their_own_tasks(exchange_world):
    _, clinic, _ = exchange_world
    url = f"clinician/patients/{clinic.person}/care-plans"
    plan = body(clinic.post(url, {"title": "Diabetes", "goals": ["HbA1c under 53"]},
                            subject="doc"))["plan"]
    assert clinic.post(f"care-plans/{plan['id']}/goals", {"goals": ["x y z"], "version": 9},
                       subject="doc").status_code == 409
    changed = clinic.post(f"care-plans/{plan['id']}/goals",
                          {"goals": ["HbA1c under 48", "Walk daily"], "version": 1}, subject="doc")
    assert changed.status_code == 200 and body(changed)["plan"]["earlier"][0]["version"] == 1
    mine = body(clinic.post(f"care-plans/{plan['id']}/task",
                            {"title": "Book a blood test", "owner_kind": "patient"},
                            subject="doc"))["task"]
    staff = body(clinic.post(f"care-plans/{plan['id']}/task",
                             {"title": "Review results", "owner_kind": "staff",
                              "owner": clinic.doc, "due_on": "2020-01-01"}, subject="doc"))["task"]
    assert clinic.post(f"care-tasks/{staff['id']}/done", {}, subject="pat").status_code == 403
    assert clinic.post(f"care-tasks/{mine['id']}/done", {}, subject="pat").status_code == 200
    seen = body(clinic.get("my/care-plans", subject="pat"))["plans"][0]
    assert seen["goals"] == ["HbA1c under 48", "Walk daily"]
    attention = body(clinic.get("staff/dashboard", subject="ops"))["attention"]
    assert attention["care_tasks_overdue"] == 1
