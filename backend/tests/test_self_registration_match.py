"""GHE-06 AT-09: a patient with no matching record registers successfully. A self-registered
patient (DEV-669: finished from the email link) gets their own new record. Their details are
compared with the customer's records (identity_match, DEV-180): with no match nothing is opened
and they simply have their own unverified record; with a match a case is held for staff and
nothing is linked or merged. Either way the patient sees the same answers, and never learns that
another record exists (GHE-06 W03)."""
import datetime as dt
import json
from typing import Any

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from modules.trust import api as trust
from modules.trust import profile
from modules.trust.models import MatchCase, Person
from tests.signup import signed_up
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
PASSWORD = "Correct-Horse-9"


@pytest.fixture(autouse=True)
def real_login_only(settings):
    settings.DEBUG = False
    settings.DEV_AUTH_STUB = False


@pytest.fixture
def site():
    world = World()
    with tenant_transaction(world.ctx):
        trust.set_self_registration(True, by="system")
    return world


def existing_patient(site, name="Asha Rao", birth="1990-03-12"):
    """A patient the clinic already holds, with details."""
    with tenant_transaction(site.ctx):
        person = trust.create_person()
        profile.store_profile(person, legal_name=name, birth_date=birth, phone="", by="system",
                              today=dt.date(2026, 12, 16))
        return person.public_id


def register(site, login, name, birth):
    token = signed_up(site.tenant_name, login, PASSWORD).json()["token"]
    auth: dict[str, Any] = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
    me = json.loads(Client().get("/api/v1/me", **auth).content)
    (person,) = me["persons"]
    saved = Client().post(f"/api/v1/people/{person}/profile",
                          json.dumps({"name": name, "birth_date": birth}),
                          content_type="application/json", **auth)
    identity = Client().get(f"/api/v1/people/{person}/identity", **auth)
    return person, saved, identity


def cases(site):
    with tenant_transaction(site.ctx):
        return list(MatchCase.objects.all())


def test_a_patient_who_matches_nobody_gets_their_own_record_and_nothing_is_opened(site):
    existing_patient(site)
    person, saved, identity = register(site, "new.one@example.org", "Priya Menon", "1985-07-30")
    assert saved.status_code == 200 and identity.status_code == 200
    assert cases(site) == []
    with tenant_transaction(site.ctx):
        mine = Person.objects.get(public_id=person)
        assert mine.identity_status == "unverified" and mine.merged_into_id is None
    got = json.loads(identity.content)["identity"]
    assert got["status"] == "unverified" and "under_review" not in got


def test_a_patient_who_matches_someone_is_held_for_staff_and_told_nothing(site):
    theirs = existing_patient(site)
    person, saved, identity = register(site, "asha.r@example.org", "Asha Rao", "1990-03-12")
    assert saved.status_code == 200 and identity.status_code == 200
    (case,) = cases(site)
    assert {case.person_a.public_id, case.person_b.public_id} == {person, theirs}
    assert case.state == "possible_match" and case.critical is True      # DEV-675
    with tenant_transaction(site.ctx):
        assert Person.objects.get(public_id=person).merged_into_id is None   # nothing linked
    got = json.loads(identity.content)["identity"]
    assert "under_review" not in got and got["status"] == "unverified"


def test_both_answers_look_the_same_to_the_patient(site):
    existing_patient(site)
    _, saved_a, id_a = register(site, "one@example.org", "Priya Menon", "1985-07-30")
    _, saved_b, id_b = register(site, "two@example.org", "Asha Rao", "1990-03-12")
    assert set(json.loads(saved_a.content)) == set(json.loads(saved_b.content))
    shown_a, shown_b = (json.loads(r.content)["identity"] for r in (id_a, id_b))
    assert shown_a == shown_b


# ------------------------------------------------------------------ DEV-676
def test_a_stranger_signing_up_as_a_real_patient_holds_only_their_own_record(site):
    """Someone signs up with a real patient's name and birth date. The case waits for staff, but
    only the newcomer's record is held: the real patient's results and notes stay visible."""
    theirs = existing_patient(site)
    person, _, _ = register(site, "not.asha@example.org", "Asha Rao", "1990-03-12")
    with tenant_transaction(site.ctx):
        assert Person.objects.get(public_id=person).self_registered is True
        assert trust.held_people([theirs, person]) == {person}
        assert trust.open_case_people([theirs, person]) == {theirs, person}   # staff still see it


def test_records_the_clinic_entered_still_hold_both(site):
    first = existing_patient(site)
    second = existing_patient(site)
    with tenant_transaction(site.ctx):
        assert trust.held_people([first, second]) == {first, second}
