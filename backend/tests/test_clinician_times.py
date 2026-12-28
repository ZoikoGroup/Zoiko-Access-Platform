"""A doctor adds and withdraws their OWN free times (DEV-736)."""
import json

import pytest

from tests.test_api import book
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

MONDAY = "2027-09-06T09:00:00"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def p():
    return Practice()


def add(p, subject="doc", **extra):
    body = {"service": p.clinic.service, "location": p.clinic.location, "first_local": MONDAY,
            "count": 2, "days": 2, **extra}
    return p.post("clinician/times", body, subject=subject)


def times(p, subject="doc"):
    r = p.get("clinician/times", subject=subject)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def test_a_doctor_adds_times_and_sees_them_listed_with_what_they_may_offer(p):
    assert add(p).status_code == 201
    data = times(p)
    assert len(data["times"]) == 4 and {t["local_start"][:10] for t in data["times"]} == {
        "2027-09-06", "2027-09-07"}
    assert data["times"][0]["service"]["id"] == p.clinic.service
    assert data["times"][0]["location"]["name"]
    assert p.clinic.service in {s["id"] for s in data["services"]}
    assert p.clinic.location in {s["id"] for s in data["locations"]}


def test_the_times_belong_to_the_doctor_who_added_them_and_patients_see_that_doctor(p):
    add(p)
    mine = [s for s in p.open_slots() if s["provider"] and s["provider"]["id"] == p.doc]
    assert len(mine) == 4
    assert times(p, "doc2")["times"] == []                  # the other doctor sees none of them


def test_a_doctor_cannot_name_another_doctor(p):
    add(p, provider=p.doc2)                                   # an extra field is not honoured
    assert len(times(p)["times"]) == 4 and times(p, "doc2")["times"] == []


def test_a_doctor_may_withdraw_a_free_time_of_their_own_only(p):
    add(p)
    p.post("clinician/times", {"service": p.clinic.service, "location": p.clinic.location,
                                "first_local": "2027-09-08T09:00:00", "count": 1}, subject="doc2")
    mine = times(p)["times"]
    theirs = times(p, "doc2")["times"][0]["id"]
    assert p.post(f"clinician/times/{theirs}/withdraw", subject="doc").status_code == 404
    assert p.post(f"clinician/times/{mine[0]['id']}/withdraw", subject="doc").status_code == 200
    assert len(times(p)["times"]) == 3
    assert len(times(p, "doc2")["times"]) == 1


def test_a_time_with_a_booking_cannot_be_withdrawn_and_leaves_the_free_list(p):
    add(p, count=1, days=1)
    slot = p.slot_of("doc")
    book(p, slot, subject="pat")
    assert times(p)["times"] == []                           # it is a visit now, not a free time
    assert p.post(f"clinician/times/{slot}/withdraw", subject="doc").status_code == 409


def test_nobody_else_may_use_these_endpoints(p):
    for subject in ("pat", "ops"):
        assert p.get("clinician/times", subject=subject).status_code == 403, subject
        assert add(p, subject=subject).status_code == 403, subject


def test_a_bad_request_names_the_field(p):
    for body, field in (({"count": "2"}, "count"), ({"first_local": "tomorrow"}, "first_local"),
                        ({"days": True}, "days"), ({"weekdays_only": "yes"}, "weekdays_only")):
        r = add(p, **body)
        assert r.status_code == 422 and field in r.content.decode(), (body, r.content)
