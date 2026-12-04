"""The clinic's inbox filtered on the server (DEV-577): by patient, open or closed, and the day of
the newest message; a page cursor belongs to the filters it was made with."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.trust import api as trust
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
DAY = dt.timedelta(days=1)


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def p():
    practice = Practice()
    with tenant_transaction(practice.clinic.ctx):
        trust.link_person_to_site(practice.person, practice.clinic.org, "booking")
    return practice


def write(p, subject):
    r = p.post("messages/threads", {"subject": subject, "body": "Hello"}, subject="pat")
    assert r.status_code == 201, r.content
    return json.loads(r.content)["thread"]["id"]


def inbox(p, query="", status=200):
    r = p.get("messages/threads" + query, subject="ops")
    assert r.status_code == status, r.content
    return json.loads(r.content)


def ids(p, query):
    return {t["id"] for t in inbox(p, query)["threads"]}


def test_conversations_are_found_by_state_patient_and_day(p):
    first, second = write(p, "One"), write(p, "Two")
    assert p.post(f"messages/threads/{first}/close", {}, subject="ops").status_code == 200
    assert ids(p, "?status=closed") == {first}
    assert ids(p, "?status=open") == {second}
    assert ids(p, f"?person={p.person}") == {first, second}
    today = dt.datetime.now(dt.timezone.utc).date()
    assert ids(p, f"?since={today - DAY}&until={today + DAY}") == {first, second}
    assert ids(p, f"?since={today + 2 * DAY}") == set()
    assert ids(p, f"?until={today - 2 * DAY}") == set()
    assert all(t["created_at"] for t in inbox(p)["threads"])


@pytest.mark.parametrize("query", ["?status=lost", "?since=yesterday", "?until=2026-13-01"])
def test_a_bad_filter_is_refused(p, query):
    inbox(p, query, status=422)


def test_a_patient_nobody_may_read_is_refused(p):
    inbox(p, "?person=someone-else", status=403)


def test_filtered_conversations_are_read_a_page_at_a_time(p):
    one, two = write(p, "One"), write(p, "Two")
    page = inbox(p, "?status=open&limit=1")
    rest = inbox(p, f"?status=open&limit=1&cursor={page['next_cursor']}")
    assert [t["id"] for t in page["threads"] + rest["threads"]] == [two, one]
    inbox(p, f"?status=closed&limit=1&cursor={page['next_cursor']}", status=422)
