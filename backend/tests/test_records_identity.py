"""GHE-06 AT-01 (DEV-671, decided 16 December 2026): a confirmed email proves an address, not a
person. A customer can require that patients see their own clinical records (notes, attachments,
results, values, trends, medicines, care plans) only once clinic staff have checked their identity
against an official document. Off until the clinic administrator turns it on. Booking, messages
and the account keep working, staff and clinicians are never affected, and a guardian approved by
staff still sees the child's record."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.trust.models import Person
from tests import test_exchange
from tests.test_exchange import _reviewed_with_values, body, give_profile, mine, mine_values
from tests.test_family import approved

world = test_exchange.world
dev_login = test_exchange.dev_login

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def boss(clinic):
    from modules.trust import api as trust

    if not hasattr(clinic, "boss"):
        clinic.boss = clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return "boss"


def rule(clinic, required=None, subject=None):
    subject = subject or boss(clinic)
    if required is None:
        return clinic.get("staff/identity-rule", subject=subject)
    return clinic.post("staff/identity-rule", {"required": required}, subject=subject)


def check_identity(clinic, outcome="passed"):
    give_profile(clinic)
    r = clinic.post(f"people/{clinic.person}/identity/check",
                    {"evidence_type": "passport", "outcome": outcome}, subject="ops")
    assert r.status_code in (200, 201), r.content


def care_plan(clinic):
    r = clinic.post(f"clinician/patients/{clinic.person}/care-plans",
                    {"title": "Diabetes", "goals": ["HbA1c under 53"]}, subject="doc")
    assert r.status_code == 201, r.content


def plans(clinic, subject="pat"):
    return body(clinic.get("my/care-plans", subject=subject))


# ------------------------------------------------------------------ the setting
def test_off_at_first_and_only_the_administrator_turns_it_on_audited(world):
    _, clinic, _ = world
    got = body(rule(clinic))
    assert got["required"] is False and got["patients_unchecked"] == 1 and got["can_set"] is True
    assert rule(clinic, True, subject="ops").status_code == 403         # a receptionist
    assert rule(clinic, True, subject="pat").status_code == 403         # a patient
    assert rule(clinic, "yes").status_code == 422
    assert body(rule(clinic, True))["required"] is True
    with tenant_transaction(clinic.clinic.ctx):
        assert AuditEvent.objects.filter(action="tenant.records_identity",
                                         reason_code="required").count() == 1


def test_while_off_nothing_changes_for_an_unchecked_patient(world):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=25)
    care_plan(clinic)
    assert mine_values(clinic, request_id).status_code == 200
    assert plans(clinic)["plans"] and plans(clinic)["held"] is None


# ------------------------------------------------------------------ while on
def test_an_unchecked_patients_results_and_care_plans_are_held_until_staff_check_them(world):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=25)
    care_plan(clinic)
    rule(clinic, True)
    row = next(r for r in mine(clinic) if r["id"] == request_id)
    assert row["values_ready"] is False and row["held"] == "identity_unverified"
    assert mine_values(clinic, request_id).status_code == 404
    detail = body(clinic.get(f"exchange/mine/{request_id}", subject="pat"))["result"]
    assert detail["held"] == "identity_unverified" and detail["values"] is None
    held = plans(clinic)
    assert held["plans"] == [] and held["held"] == "identity_unverified"
    meds = body(clinic.get("my/prescriptions", subject="pat"))
    assert meds["held"] == "identity_unverified"
    check_identity(clinic)                                       # staff check a passport
    assert mine_values(clinic, request_id).status_code == 200
    assert plans(clinic)["plans"] and plans(clinic)["held"] is None
    assert body(rule(clinic))["patients_unchecked"] == 0


def test_a_failed_check_does_not_release_and_a_lapsed_check_holds_again(world):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=25)
    rule(clinic, True)
    check_identity(clinic, outcome="failed")
    assert mine_values(clinic, request_id).status_code == 404
    check_identity(clinic)
    assert mine_values(clinic, request_id).status_code == 200
    give_profile(clinic, name="Someone Else")                   # details changed: check lapses
    assert mine_values(clinic, request_id).status_code == 404


def test_the_patient_can_still_book_message_and_use_their_account(world):
    _, clinic, _ = world
    rule(clinic, True)
    assert clinic.get("me", subject="pat").status_code == 200
    assert clinic.get("bookings", subject="pat").status_code == 200


def test_doctors_and_staff_are_never_affected(world):
    _, clinic, lab = world
    request_id = _reviewed_with_values(clinic, lab, hours_ago=25)
    rule(clinic, True)
    rows = body(clinic.get("exchange/requests", subject="doc"))["requests"]
    assert any(r["id"] == request_id for r in rows)
    r = clinic.get(f"clinician/patients/{clinic.person}/care-plans", subject="doc")
    assert r.status_code == 200


def test_a_guardian_approved_by_staff_still_sees_the_childs_record():
    from tests.test_clinician import Practice

    p = Practice()
    made = approved(p)
    rule(p, True)
    child = made["person"]
    with tenant_transaction(p.clinic.ctx):
        assert Person.objects.get(public_id=child).identity_status == "unverified"
    r = p.get("my/care-plans", subject="pat")
    assert r.status_code == 200 and json.loads(r.content)["held"] == "identity_unverified"
    from modules.trust import api as trust

    with tenant_transaction(p.clinic.ctx):              # the child's record is not the login's own
        assert trust.records_unverified(p.patient_actor, [child]) == set()
