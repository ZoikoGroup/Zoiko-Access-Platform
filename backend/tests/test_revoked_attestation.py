"""GHE-08 AT11 (DEV-487): a professional whose registration is revoked, withdrawn or expired cannot
review or attest. Where a clinic enforces credentials, signing a consultation note, attesting a
record in the clinic's own system and moving a workflow to "clinical reviewed" each need the
person's checked registration in force; a clinic that does not enforce works as before. So do
referring, prescribing, ordering, care plan goals and deciding a disputed result (DEV-607)."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.trust.models import Actor, Qualification
from tests import test_clinical_notes as notes
from tests import test_clinical_references as refs
from tests import test_orchestration as orch
from tests.test_clinical_notes import clinic  # noqa: F401 - a fixture
from tests.test_clinical_references import p  # noqa: F401 - a fixture
from tests.test_clinician import Practice
from tests.test_exchange import give_profile, send
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture
from tests.test_result_holds import _reviewed_with_values, decide, dispute

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def switched_on(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.CLINICAL_NOTES_ENABLED = True
    settings.CLINICAL_REFERENCES_ENABLED = True
    settings.WORKFLOW_CLINICAL_ENABLED = True


def enforce(world):
    from modules.trust import api as trust
    with tenant_transaction(world.clinic.ctx):
        trust.set_privileges_enforced(world.clinic.org, True, by_ref="system")


def body(r):
    return json.loads(r.content)


def register(world, who, status="verified", expires_in=365):
    with tenant_transaction(world.clinic.ctx):
        return Qualification.objects.create(
            actor=Actor.objects.get(public_id=who), kind="registration", title="GMC",
            issuer="GMC", status=status, added_by_ref="system",
            expires_on=dt.date.today() + dt.timedelta(days=expires_in),
            cell_id=world.clinic.ctx.cell_id, tenant_id=world.clinic.ctx.tenant_id)


def revoke(world, row):
    with tenant_transaction(world.clinic.ctx):
        Qualification.objects.filter(pk=row.pk).update(status="withdrawn")


def refused_for_credentials(r):
    return r.status_code == 403 and "credentials" in json.loads(r.content).get("fields", [])


# ------------------------------------------------------------------ consultation notes
def test_a_doctor_without_a_registration_in_force_cannot_sign_a_note(clinic):  # noqa: F811
    note = notes.draft(clinic)
    enforce(clinic)
    assert refused_for_credentials(notes.step(clinic, note, "sign"))
    got = clinic.get(f"clinician/notes/{note}", subject="doc")
    assert json.loads(got.content)["note"]["state"] == "draft"           # it stays a draft
    row = register(clinic, clinic.doc)
    assert notes.step(clinic, note, "sign").status_code == 200
    second = notes.draft(clinic, notes.TEXT2)
    revoke(clinic, row)                                                   # revoked afterwards
    assert refused_for_credentials(notes.step(clinic, second, "sign"))


def test_an_expired_registration_cannot_sign(clinic):  # noqa: F811
    enforce(clinic)
    register(clinic, clinic.doc, expires_in=-1)
    assert refused_for_credentials(notes.step(clinic, notes.draft(clinic), "sign"))


def test_a_clinic_that_does_not_enforce_signs_as_before(clinic):  # noqa: F811
    assert notes.step(clinic, notes.draft(clinic), "sign").status_code == 200


# ------------------------------------------------------------------ clinical references
def test_a_revoked_doctor_cannot_attest_a_record_in_the_clinics_system(p):  # noqa: F811
    enforce(p)
    assert refused_for_credentials(refs.add(p))
    row = register(p, p.doc)
    assert refs.add(p).status_code == 201
    revoke(p, row)
    other = {**refs.GOOD, "external_id": "CN-2026-00418"}
    assert refused_for_credentials(refs.add(p, other))


# ------------------------------------------------------------------ the clinical review step
@pytest.fixture
def practice():
    from modules.trust import api as trust
    made = Practice()
    made.login("boss", trust.ActorType.FACILITY_USER, "R13")
    made.login("boss2", trust.ActorType.FACILITY_USER, "R13")        # approves safety plans
    return made


def test_a_clinical_review_needs_the_reviewers_registration_in_force(practice):
    orch.define(practice, key="lab-flow", path=orch.CLINICAL_PATH)
    inst = orch.walk(practice, orch.started(practice, key="lab-flow"), orch.CLINICAL_PATH,
                     upto="output_available")
    enforce(practice)
    assert refused_for_credentials(orch.move(practice, inst, "clinical_reviewed"))
    register(practice, practice.desk)
    assert orch.go(practice, inst, "clinical_reviewed")["state"] == "clinical_reviewed"


# ------------------------------------------------ the other clinical acts (DEV-607)
def test_a_doctor_without_one_cannot_refer_prescribe_order_or_plan(exchange_world):  # noqa: F811
    _, ward, lab = exchange_world
    give_profile(ward)
    plans = f"clinician/patients/{ward.person}/care-plans"
    medicines = f"clinician/patients/{ward.person}/prescriptions"
    medicine = {"medicine": "Amoxicillin 500mg capsules", "dose": "One three times a day",
                "quantity": "21 capsules", "source_ref": "EMIS-RX-1"}
    row = register(ward, ward.doc)
    plan = body(ward.post(plans, {"title": "Diabetes", "goals": ["Walk daily"]},
                            subject="doc"))["plan"]["id"]
    rx = body(ward.post(medicines, medicine, subject="doc"))["prescription"]["id"]
    enforce(ward)
    revoke(ward, row)
    goals = {"goals": ["Walk twice daily"], "version": 1}
    for r in (
        ward.post(medicines, medicine, subject="doc"),
        ward.post(f"clinician/prescriptions/{rx}/send", {"partner": lab.tenant_public_id},
                    subject="doc"),
        ward.post(plans, {"title": "Asthma", "goals": ["Inhaler daily"]}, subject="doc"),
        ward.post(f"care-plans/{plan}/goals", goals, subject="doc"),
        ward.post("clinician/referrals", {"patient": ward.person, "service": "x",
                                            "reason": "Chest pain"}, subject="doc"),
        send(ward, lab, subject="doc"),
    ):
        assert refused_for_credentials(r), r.content
    assert send(ward, lab).status_code == 201                  # clinic staff are not doctors
    stopped = ward.post(f"clinician/prescriptions/{rx}/cancel", {}, subject="doc")
    assert stopped.status_code == 200, stopped.content           # stopping is always allowed
    mine = body(ward.get("clinician/qualifications", subject="doc"))
    assert mine["blocked"] is True
    register(ward, ward.doc)
    assert body(ward.get("clinician/qualifications", subject="doc"))["blocked"] is False
    assert ward.post(f"care-plans/{plan}/goals", goals, subject="doc").status_code == 200


def test_a_doctor_without_one_cannot_decide_a_disputed_result(exchange_world):  # noqa: F811
    _, ward, lab = exchange_world
    request_id = _reviewed_with_values(ward, lab, hours_ago=25)
    assert dispute(ward, request_id).status_code == 201
    enforce(ward)
    assert refused_for_credentials(decide(ward, request_id, "confirmed"))
    register(ward, ward.doc)
    assert decide(ward, request_id, "confirmed").status_code == 200
