"""A read-only database: writes refused cleanly, reads marked (GHE-15 C-07, DEV-467)."""
import json

import pytest
from django.db import connection

from foundation import read_only
from tests.test_api import Web, book

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    read_only.forget()
    yield
    read_only.forget()


def test_while_switched_on_a_write_is_refused_before_anything_happens(settings):
    w = Web()
    w.patient()
    settings.ZOIKO_READ_ONLY = True
    r = book(w, w.slots[0]["public_id"])
    assert r.status_code == 503
    body = json.loads(r.content)
    assert body["code"] == "SERVICE_UNAVAILABLE" and body["fields"] == ["read_only"]
    assert r["Retry-After"] == "60" and r[read_only.HEADER] == "1"
    settings.ZOIKO_READ_ONLY = False
    assert book(w, w.slots[0]["public_id"]).status_code in (200, 201)


def test_reads_still_answer_and_say_they_are_read_only(settings):
    w = Web()
    w.patient()
    settings.ZOIKO_READ_ONLY = True
    r = w.get("bookings")
    assert r.status_code == 200 and r[read_only.HEADER] == "1"
    settings.ZOIKO_READ_ONLY = False
    assert read_only.HEADER not in w.get("bookings")


def test_the_database_saying_read_only_is_enough(monkeypatch):
    w = Web()
    w.patient()
    monkeypatch.setattr(read_only, "_database_says", lambda: True)
    assert book(w, w.slots[0]["public_id"]).status_code == 503


def test_a_write_that_reaches_a_read_only_database_is_a_503_not_a_500():
    w = Web()
    w.patient()
    with connection.cursor() as cursor:
        cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    try:
        read_only._cache["until"] = float("inf")      # the check has not noticed yet
        r = book(w, w.slots[0]["public_id"])
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE")
    assert r.status_code == 503 and json.loads(r.content)["fields"] == ["read_only"]


def test_the_error_is_recognised_through_the_wrapping_chain():
    class ReadOnlySqlTransaction(Exception):
        pass

    try:
        try:
            raise ReadOnlySqlTransaction()
        except ReadOnlySqlTransaction as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as outer:
        assert read_only.is_read_only_error(outer)
    assert not read_only.is_read_only_error(ValueError("other"))
