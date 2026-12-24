"""DEV-900: what the public review site promises, matched in the product.

* "Delivery is not acceptance": an order the partner's own list has shown is "received" (the clinic
  sees when), and it is still not accepted.
* An appointment whose service is suspended for safety and not yet cleared is "held" for the
  patient, never with the reason.
"""
# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)

import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.catalog.models import Service
from tests.test_exchange import body, dev_login, made, send, step, world  # noqa: F401
from tests.test_running_late import appointment

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def sent_row(clinic, request_id):
    rows = body(clinic.get("exchange/requests", subject="ops"))["requests"]
    return {r["id"]: r for r in rows}[request_id]


# ---- received
def test_an_order_is_received_when_the_partners_list_first_shows_it(world):
    _, clinic, lab = world
    request_id = made(clinic, lab)
    assert sent_row(clinic, request_id)["received_at"] is None           # sent, not yet seen
    theirs = body(lab.call("get", "exchange/incoming"))["requests"]
    assert [r["id"] for r in theirs] == [request_id]
    first = sent_row(clinic, request_id)
    assert first["received_at"] and first["state"] == "requested"        # received is not accepted
    lab.call("get", "exchange/incoming")                                  # seeing it again
    assert sent_row(clinic, request_id)["received_at"] == first["received_at"]   # once only
    assert "received_at" not in json.dumps(theirs)                        # the clinic's fact


def test_receiving_does_not_accept_and_accepting_keeps_the_time(world):
    _, clinic, lab = world
    request_id = made(clinic, lab)
    lab.call("get", "exchange/incoming")
    received = sent_row(clinic, request_id)["received_at"]
    assert step(lab, request_id, "accept").status_code == 200
    row = sent_row(clinic, request_id)
    assert row["state"] == "accepted" and row["received_at"] == received


def test_a_request_the_partner_never_listed_stays_only_sent(world):
    _, clinic, lab = world
    r = send(clinic, lab)
    assert r.status_code == 201
    assert body(r)["request"].get("received_at") is None


# ---- held
@pytest.fixture
def web():
    from tests.test_api import Web
    from tests.test_running_late import dev_login as _  # noqa: F401

    w = Web()
    w.patient("pat")
    w.staff("desk")
    return w


def seen(web, booking):
    rows = json.loads(web.get("bookings", subject="pat").content)["bookings"]
    return {b["id"]: b for b in rows}[booking]


def hold(web, booking, cleared=False):
    service = seen(web, booking)["service"]["id"]
    with tenant_transaction(web.clinic.ctx):
        Service.objects.filter(public_id=service).update(
            listing_state="suspended", safety_hold_at=utc_now(), safety_hold_reason="device recall",
            safety_cleared_at=utc_now() if cleared else None)


def test_an_appointment_is_held_while_its_service_is_suspended_for_safety(web, settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    booking = appointment(web, starts_in=dt.timedelta(days=3))
    assert seen(web, booking)["held"] is False
    hold(web, booking)
    row = seen(web, booking)
    assert row["held"] is True and row["status"] == "confirmed"          # held, not cancelled
    assert "device recall" not in json.dumps(row)                         # never the reason


def test_a_cleared_hold_is_no_longer_held(web, settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    booking = appointment(web, starts_in=dt.timedelta(days=3))
    hold(web, booking, cleared=True)
    assert seen(web, booking)["held"] is False
