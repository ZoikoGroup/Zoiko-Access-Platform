"""Reception chooses or changes the doctor of a booking, and it moves to that doctor's schedule
(DEV-688)."""
# ruff: noqa: F811
import pytest

from foundation.cell_context import tenant_transaction
from modules.trust.models import CareRelationship
from tests.test_api import book
from tests.test_clinician import Practice, dev_login  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def practice():
    return Practice()


def choose(practice, booking, doctor, subject="ops"):
    return practice.post(f"bookings/{booking['id']}/doctor", {"doctor": doctor}, subject=subject)


def history(practice, booking):
    r = practice.get(f"bookings/{booking['id']}/history", subject="ops")
    assert r.status_code == 200, r.content
    return [e["event"] for e in r.json()["events"]]


def test_a_booking_without_a_doctor_reaches_the_doctor_reception_chooses(practice):
    plain = book(practice, practice.open_slots()[0]["id"], subject="pat").json()["booking"]
    assert plain["provider"] is None
    assert practice.post(f"bookings/{plain['id']}/confirm", subject="ops").status_code == 200
    assert practice.schedule() == []                          # nobody's yet
    done = choose(practice, plain, practice.doc)
    assert done.status_code == 200, done.content
    assert done.json()["booking"]["provider"]["id"] == practice.doc
    assert [a["id"] for a in practice.schedule()] == [plain["id"]]
    assert [p["id"] for p in practice.my_patients()] == [practice.person]   # care link given
    assert history(practice, plain)[-1] == "doctor_assigned"


def test_changing_the_doctor_moves_the_booking_to_the_new_doctors_schedule(practice):
    practice.add_times(practice.doc)
    booking = book(practice, practice.slot_of("doc"), subject="pat").json()["booking"]
    practice.post(f"bookings/{booking['id']}/confirm", subject="ops")
    assert choose(practice, booking, practice.doc2).status_code == 200
    assert practice.schedule("doc") == []
    assert [a["id"] for a in practice.schedule("doc2")] == [booking["id"]]
    assert choose(practice, booking, practice.doc2).status_code == 200    # repeating is harmless
    assert history(practice, booking).count("doctor_assigned") == 1


def test_a_requested_booking_gets_its_doctor_and_no_care_link_until_confirmed(practice):
    plain = book(practice, practice.open_slots()[0]["id"], subject="pat").json()["booking"]
    assert choose(practice, plain, practice.doc).status_code == 200
    with tenant_transaction(practice.clinic.ctx):
        assert CareRelationship.objects.count() == 0
    assert practice.schedule() == []                          # still waiting for the clinic
    practice.post(f"bookings/{plain['id']}/confirm", subject="ops")
    assert [a["id"] for a in practice.schedule()] == [plain["id"]]


def test_a_doctor_already_booked_at_that_time_is_refused(practice):
    practice.add_times(practice.doc, count=1)
    practice.add_times(practice.doc2, count=1)
    first = book(practice, practice.slot_of("doc"), subject="pat").json()["booking"]
    practice.patient("pat2")
    second = book(practice, practice.slot_of("doc2"), subject="pat2").json()["booking"]
    assert first["starts_at"] == second["starts_at"]
    assert choose(practice, second, practice.doc).status_code == 409
    assert [a["id"] for a in practice.schedule("doc")] == []
    assert choose(practice, second, practice.doc2).json()["booking"]["provider"]["id"] \
        == practice.doc2


def test_only_a_doctor_of_this_clinic_and_only_reception_or_the_administrator(practice):
    plain = book(practice, practice.open_slots()[0]["id"], subject="pat").json()["booking"]
    assert choose(practice, plain, practice.desk).status_code == 422     # not a doctor
    assert choose(practice, plain, "").status_code == 422
    assert choose(practice, plain, practice.doc, subject="doc").status_code == 403
    assert choose(practice, plain, practice.doc, subject="pat").status_code == 403


def test_a_cancelled_booking_cannot_be_given_a_doctor(practice):
    plain = book(practice, practice.open_slots()[0]["id"], subject="pat").json()["booking"]
    assert practice.post(f"bookings/{plain['id']}/cancel", {}, subject="ops").status_code == 200
    assert choose(practice, plain, practice.doc).status_code == 409


# ------------------------------------------------------------------ the list shows what is current
def test_a_long_list_shows_current_bookings_before_old_ones(practice):
    """DEV-689: the list was the oldest bookings first, so after 100 old ones a clinic could no
    longer see today's requests to confirm them."""
    import datetime as dt

    from foundation.timeutil import FixedClock
    from modules.scheduling import api as scheduling

    practice.add_times(practice.doc, count=3)
    ids = []
    for who in ("pat", "pat2", "pat3"):
        if who != "pat":
            practice.patient(who)
        ids.append(book(practice, practice.slot_of("doc"), subject=who).json()["booking"]["id"])
    with tenant_transaction(practice.clinic.ctx):
        rows = scheduling.list_bookings(organization_ref=practice.clinic.org)
        starts = {b["public_id"]: dt.datetime.fromisoformat(b["slot"]["starts_at"]) for b in rows}
        # "now" is a day after the second one's start, less a minute: the first is past
        clock = FixedClock(starts[ids[1]] + dt.timedelta(days=1, minutes=-1))
        one = scheduling.list_bookings(organization_ref=practice.clinic.org, limit=1, clock=clock)
        every = scheduling.list_bookings(organization_ref=practice.clinic.org, limit=3,
                                         clock=clock)
    assert [b["public_id"] for b in one] == [ids[1]]          # not the old first one
    assert [b["public_id"] for b in every] == ids             # still oldest first on screen
