"""Professional registrations, recorded and expiring (DEV-414, LEAD DECISION 30 Nov 2026). An
administrator records a doctor's register, number and check-again date; without a current one the
doctor cannot sign notes, review results or prescribe (enforce mode)."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.trust import api as trust
from tests.test_clinical_notes import body, draft, step, treat
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def on(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.CLINICAL_NOTES_ENABLED = True


@pytest.fixture
def clinic():
    c = Practice()
    c.boss = c.login("boss", trust.ActorType.FACILITY_USER, "R13")
    treat(c, c.doc)
    return c


def later(days):
    return (utc_now().date() + dt.timedelta(days=days)).isoformat()


def record(c, who=None, subject="boss", **over):
    fields = {"register": "gmc", "number": "7123456", "check_again_by": later(365),
              "note": "Checked on the GMC register", **over}
    return c.post(f"staff/providers/{who or c.doc}/registration", fields, subject=subject)


def test_an_administrator_records_a_registration_and_the_doctor_sees_it(clinic):
    r = record(clinic)
    assert r.status_code == 200, r.content
    got = body(r)["registration"]
    assert got["state"] == "current" and got["register_name"] == "General Medical Council"
    listed = {p["id"]: p for p in body(clinic.get("staff/providers", subject="ops"))["providers"]}
    assert listed[clinic.doc]["registration"]["state"] == "current"
    assert listed[clinic.doc2]["registration"] == {"state": "none"}
    mine = body(clinic.get("me", subject="doc"))["registration"]
    assert mine["state"] == "current" and "number" not in mine


def test_the_rules_for_recording(clinic):
    assert record(clinic, number="123").status_code == 422              # not a GMC number
    assert record(clinic, register="nmc", number="7123456").status_code == 422
    assert record(clinic, register="nmc", number="12a3456e").status_code == 200   # NMC PIN
    assert record(clinic, register="xyz").status_code == 422
    assert record(clinic, check_again_by=later(-1)).status_code == 422  # already past
    assert record(clinic, check_again_by=later(6 * 365)).status_code == 422   # too far ahead
    assert record(clinic, subject="ops").status_code == 403             # only an administrator
    assert record(clinic, who=clinic.boss).status_code == 403           # never for yourself
    assert record(clinic, who=clinic.desk).status_code == 404           # not a doctor here


def test_states_follow_the_date_and_a_withdrawal(clinic):
    assert record(clinic, check_again_by=later(20)).status_code == 200
    with tenant_transaction(clinic.clinic.ctx):
        assert trust.registration_states()[clinic.doc]["state"] == "expiring"
        future = FixedClock(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=21))
        assert trust.registration_states(clock=future)[clinic.doc]["state"] == "expired"
    r = clinic.post(f"staff/providers/{clinic.doc}/registration/withdraw",
                    {"reason": "Suspended by the GMC"}, subject="boss")
    assert body(r)["registration"]["state"] == "withdrawn"


def test_without_a_current_registration_a_note_cannot_be_signed(clinic, settings):
    settings.ZOIKO_REGISTRATION_CHECK = "enforce"
    note = draft(clinic)                        # writing a draft is not refused
    refused = step(clinic, note, "sign")
    assert refused.status_code == 403 and b"registration" in refused.content
    assert record(clinic).status_code == 200
    assert step(clinic, note, "sign").status_code == 200


def test_an_expired_registration_refuses_and_report_mode_only_logs(clinic, settings, caplog):
    with tenant_transaction(clinic.clinic.ctx):
        trust.record_registration(clinic.doc, by_ref=clinic.boss,
                                  organization_ref=clinic.clinic.org,
                                  register="gmc", number="7123456", check_again_by=later(10))
        past_it = FixedClock(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=11))
        settings.ZOIKO_REGISTRATION_CHECK = "enforce"
        trust.require_current_registration(clinic.doc, "prescription")          # current
        with pytest.raises(Exception) as refused:
            trust.require_current_registration(clinic.doc, "prescription", clock=past_it)
        assert "registration" in str(refused.value.fields)  # type: ignore[attr-defined]
        settings.ZOIKO_REGISTRATION_CHECK = "report"
        trust.require_current_registration(clinic.doc2, "result_review")        # allowed, logged
    assert "would_refuse act=result_review" in caplog.text
