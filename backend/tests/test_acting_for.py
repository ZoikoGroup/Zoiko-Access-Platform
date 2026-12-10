"""Whose account a family member is acting in (URL architecture /portal/caregiver, "caregiver
context selection"; DEV-443): the X-Zoiko-Acting-For header narrows everything to one person the
login may already act for, and never grants anything."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.trust import api as trust
from tests.test_api import Web, book, new_key

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
GUARDIAN = "guardian@example.org"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def family():
    """A guardian with an approved grant for each of two children."""
    web = Web()
    guardian = web.login(GUARDIAN, trust.ActorType.PROXY, "R02")
    approver = web.staff("ops")
    web.patient("pat")
    kids = []
    with tenant_transaction(web.clinic.ctx):
        for _ in range(2):
            child = trust.create_person().public_id
            grant = trust.propose_proxy_grant(
                delegate_public_id=guardian, person_public_id=child,
                relationship_type="parent", by="system")
            trust.approve_proxy_grant(grant.public_id, approver)
            kids.append(child)
    return web, kids


def acting(person):
    return {"HTTP_X_ZOIKO_ACTING_FOR": person}


def bookings(web, person=None):
    r = web.get("bookings", subject=GUARDIAN, **(acting(person) if person else {}))
    assert r.status_code == 200, r.content
    return json.loads(r.content)["bookings"]


def booked(web, slot, person):
    r = book(web, web.slots[slot]["public_id"], subject=GUARDIAN, person=person)
    assert r.status_code == 201, r.content


def test_choosing_one_child_shows_only_that_childs_things(family):
    web, (first, second) = family
    booked(web, 0, first)
    booked(web, 1, second)
    assert len(bookings(web)) == 2                                   # everyone: both
    one, two = bookings(web, first), bookings(web, second)
    assert len(one) == 1 and len(two) == 1 and one[0]["id"] != two[0]["id"]


def test_who_you_may_act_for_is_listed_in_full_and_the_profile_page_follows_the_choice(family):
    web, (first, second) = family
    me = json.loads(web.get("me", subject=GUARDIAN, **acting(first)).content)
    assert set(me["persons"]) == {first, second}                      # the choices: never narrowed
    everyone = json.loads(web.get("profile", subject=GUARDIAN).content)["profiles"]
    assert {x["person"] for x in everyone} == {first, second}
    narrowed = json.loads(web.get("profile", subject=GUARDIAN, **acting(first)).content)
    assert [x["person"] for x in narrowed["profiles"]] == [first]


def test_naming_someone_you_do_not_act_for_shows_nothing(family):
    web, (first, _) = family
    booked(web, 0, first)
    stranger = json.loads(web.get("me", subject="pat").content)["persons"][0]
    assert bookings(web, stranger) == []                             # never widens access
    assert len(bookings(web, "not a person id!")) == 1               # a bad header is ignored


def test_a_booking_without_a_person_goes_to_the_chosen_one(family):
    web, (first, second) = family
    unnamed = web.post("bookings", {"slot": web.slots[0]["public_id"]}, subject=GUARDIAN,
                       key=new_key())
    assert unnamed.status_code == 422                                # two children: which one?
    assert "person" in json.loads(unnamed.content)["fields"]
    made = web.post("bookings", {"slot": web.slots[0]["public_id"]}, subject=GUARDIAN,
                    key=new_key(), **acting(second))
    assert made.status_code == 201, made.content
    assert len(bookings(web, second)) == 1 and bookings(web, first) == []


def test_while_acting_for_one_child_you_cannot_book_for_the_other(family):
    web, (first, second) = family
    r = web.post("bookings", {"slot": web.slots[0]["public_id"], "person": first},
                 subject=GUARDIAN, key=new_key(), **acting(second))
    assert r.status_code in (403, 404, 422)
    assert bookings(web) == []
