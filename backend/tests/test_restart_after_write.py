"""GHE-18 C-01 (DEV-637): the process dies after the write and before the response. The retry,
with the same key, gets the saved answer: exactly one downstream effect and a lasting receipt.

The crash is a BaseException, which nothing in Django or Zoiko catches, the nearest thing in a
test to the process being killed. A new client stands in for the restarted server."""
import json

import pytest
from django.test import Client

from api import views
from foundation.cell_context import tenant_transaction
from foundation.models import IdempotencyKey
from modules.scheduling.models import Booking
from tests.test_api import API, Web, new_key

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


class Killed(BaseException):
    """The worker was killed: no handler sees this."""


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def bookings_in(web):
    with tenant_transaction(web.clinic.ctx):
        return Booking.objects.count()


def receipts(web):
    with tenant_transaction(web.clinic.ctx):
        return list(IdempotencyKey.objects.filter(scope__endswith="POST /bookings").values(
            "completed_at", "result"))


def test_a_restart_between_write_and_response_leaves_one_booking(monkeypatch):
    web = Web()
    web.patient("pat")
    real = views.JsonResponse
    calls = {"n": 0}

    def dies_once(data, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 1 and "booking" in data:
            raise Killed()                         # the write has committed; no answer leaves
        return real(data, *a, **kw)

    monkeypatch.setattr(views, "JsonResponse", dies_once)
    key = new_key()
    body = json.dumps({"slot": web.slots[0]["public_id"]})
    with pytest.raises(Killed):
        web.client.post(API + "bookings", body, content_type="application/json",
                        HTTP_IDEMPOTENCY_KEY=key, **web.header("pat"))
    assert bookings_in(web) == 1                                  # the write happened
    [receipt] = receipts(web)
    assert receipt["completed_at"] is not None and receipt["result"]["booking"]

    restarted = Client()                                          # a new process, same database
    again = restarted.post(API + "bookings", body, content_type="application/json",
                           HTTP_IDEMPOTENCY_KEY=key, **web.header("pat"))
    assert again.status_code == 200 and again["Idempotent-Replayed"] == "true"
    assert again.json()["booking"]["id"] == receipt["result"]["booking"]
    assert bookings_in(web) == 1 and len(receipts(web)) == 1      # exactly one effect


def test_a_crash_before_the_write_commits_leaves_nothing_and_the_retry_books_once(monkeypatch):
    web = Web()
    web.patient("pat")
    from modules.scheduling import api as scheduling
    real_book = scheduling.book

    def killed_mid_write(**kw):
        real_book(**kw)                       # the row is written in the open transaction...
        raise Killed()                        # ...and the process dies before it commits

    monkeypatch.setattr(views.scheduling, "book", killed_mid_write)
    key = new_key()
    body = json.dumps({"slot": web.slots[0]["public_id"]})
    with pytest.raises(Killed):
        web.client.post(API + "bookings", body, content_type="application/json",
                        HTTP_IDEMPOTENCY_KEY=key, **web.header("pat"))
    assert bookings_in(web) == 0 and receipts(web) == []          # rolled back together
    monkeypatch.setattr(views.scheduling, "book", real_book)
    again = Client().post(API + "bookings", body, content_type="application/json",
                          HTTP_IDEMPOTENCY_KEY=key, **web.header("pat"))
    assert again.status_code == 201 and again["Idempotent-Replayed"] == "false"
    assert bookings_in(web) == 1 and len(receipts(web)) == 1
