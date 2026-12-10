"""A clinic's own legal hold on a patient's records (GHE-16 TC54, DEV-437): placed by the clinic's
administrator with a reason and no data request needed; while it stands no retention batch touches
the patient's records and no erasure request of theirs can be completed; lifted with a reason."""
import json

import pytest

from foundation import retention as registry
from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.scheduling.models import Booking
from tests.test_api import book
from tests.test_retention import _approved
from tests.test_retention import p as p  # noqa: F401  (the fixture)
from tests.test_retention_batches import approve, prepare
from tests.test_rights import filed, step

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def booked(p, count=1):
    """A clinic holds only its own patients' records: the patient books first."""
    for slot in p.slots[:count]:
        assert book(p, slot["public_id"]).status_code in (200, 201)


def hold(p, reason="A claim has been made; keep everything", who="boss"):
    return p.post(f"people/{p.person}/legal-hold", {"reason": reason}, subject=who)


def lift(p, note="The claim was settled on 1 March", who="boss"):
    return p.post(f"people/{p.person}/legal-hold/lift", {"note": note}, subject=who)


def holds(p, who="boss"):
    r = p.get(f"people/{p.person}/legal-hold", subject=who)
    assert r.status_code == 200, r.content
    return json.loads(r.content)["holds"]


# ------------------------------------------------------------------ placing and lifting
def test_the_administrator_places_a_hold_with_a_reason(p):
    booked(p)
    r = hold(p)
    assert r.status_code == 201, r.content
    made = json.loads(r.content)["hold"]
    assert made["ended_at"] is None and made["reason"].startswith("A claim")
    assert [h["id"] for h in holds(p)] == [made["id"]]


def test_a_hold_needs_a_reason_and_only_one_stands_at_a_time(p):
    booked(p)
    assert hold(p, reason="").status_code == 422
    assert hold(p, reason="x" * 301).status_code == 422
    assert hold(p).status_code == 201
    assert hold(p, reason="A second reason entirely").status_code == 409


def test_only_the_clinic_administrator_places_or_lifts_a_hold(p):
    booked(p)
    assert hold(p, who="ops").status_code == 403
    assert hold(p, who="pat").status_code in (403, 404)
    assert hold(p).status_code == 201
    assert lift(p, who="ops").status_code == 403


def test_a_hold_on_someone_who_does_not_exist_is_not_found(p):
    r = p.post("people/NoSuchPerson00000000/legal-hold", {"reason": "A claim was made"},
               subject="boss")
    assert r.status_code in (403, 404)


def test_lifting_needs_a_note_and_a_standing_hold_and_the_row_stays(p):
    booked(p)
    assert lift(p).status_code == 409                                # nothing standing
    hold(p)
    assert lift(p, note="").status_code == 422
    r = lift(p)
    assert r.status_code == 200, r.content
    ended = json.loads(r.content)["hold"]
    assert ended["ended_at"] and ended["end_note"].startswith("The claim was settled")
    assert len(holds(p)) == 1                                        # kept, not deleted
    assert hold(p, reason="A new claim arrived").status_code == 201  # a new one may follow


def test_placing_and_lifting_are_audited(p):
    booked(p)
    hold(p)
    lift(p)
    with tenant_transaction(p.clinic.ctx):
        actions = set(AuditEvent.objects.values_list("action", flat=True))
    assert {"rights.legal_hold_placed", "rights.legal_hold_lifted"} <= actions


# ------------------------------------------------------------------ what a hold stops
def test_an_erasure_cannot_be_completed_while_a_clinic_hold_stands(p):
    made = filed(p, type_="erasure")
    step(p, made["id"], "verify")
    hold(p)
    assert step(p, made["id"], "complete", "boss", "Deleted").status_code == 422
    lift(p)
    assert step(p, made["id"], "complete", "boss", "Deleted").status_code == 200


def test_a_retention_batch_leaves_a_held_patients_records_alone(p):
    booked(p, 2)
    _approved(p)
    batch = prepare(p)
    hold(p)
    assert approve(p, batch)["done_count"] == 0                      # held since it was prepared
    with tenant_transaction(p.clinic.ctx):
        assert Booking.objects.filter(person_ref=registry.ERASED).count() == 0


def test_after_the_hold_is_lifted_the_records_follow_the_rules_again(p):
    booked(p, 2)
    _approved(p)
    hold(p)
    lift(p)
    assert approve(p, prepare(p))["done_count"] == 2
