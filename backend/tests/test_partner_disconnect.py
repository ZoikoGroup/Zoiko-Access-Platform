# ruff: noqa: F811  (pytest fixtures imported from test_exchange are named as arguments)
"""T-39 (DEV-610): a clinic ending one partner connection leaves nothing pending unowned.

Every request still open between the clinic and that partner is put on hold and assigned to the
person who sent it, who decides (cancel, or wait); after three days the administrator is asked.
New requests to that partner are refused. Reconnecting lets the held ones carry on, but not while
the partner itself is suspended. Only a clinic administrator may do it.
"""
from datetime import timedelta

import pytest

from foundation.cell_context import tenant_transaction
from modules.exchange import jobs
from modules.exchange.models import ExchangeRequest
from modules.trust import api as trust
from tests.test_exchange import (
    _suspend,
    body,
    dev_login,  # noqa: F401 - a fixture
    made,
    send,
    step,
    world,  # noqa: F401 - a fixture
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

REASON = {"reason": "Contract ended; moving to another lab"}


def _admin(clinic):
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")


def _go(clinic, lab, what, data=None, subject="boss"):
    return clinic.post(f"exchange/partners/{lab.tenant_public_id}/{what}", data or {},
                       subject=subject)


def _rows(clinic, subject="ops"):
    return {r["id"]: r for r in body(clinic.get("exchange/requests", subject=subject))["requests"]}


def test_disconnecting_holds_open_requests_for_their_sender_and_refuses_new_ones(world):
    _, clinic, lab = world
    _admin(clinic)
    open_one = made(clinic, lab)
    r = _go(clinic, lab, "disconnect", REASON)
    assert r.status_code == 200, r.content
    assert body(r)["connection"]["held"] == 1 and body(r)["connection"]["disconnected"] is True
    row = _rows(clinic)[open_one]
    assert row["on_hold"] is True and row["hold_mine"] is True      # the sender decides
    hist = body(clinic.get(f"exchange/requests/{open_one}/history", subject="ops"))["history"]
    assert hist[-1]["what"] == "on_hold"
    assert step(lab, open_one, "accept").status_code != 200          # the lab cannot move it
    assert send(clinic, lab, token="ORD-0060").status_code == 403    # nothing new to it
    listed = body(clinic.get("exchange/partners", subject="ops"))["partners"]
    assert [p["disconnected"] for p in listed if p["id"] == lab.tenant_public_id] == [True]
    assert clinic.post(f"exchange/requests/{open_one}/cancel", {}, subject="ops").status_code \
        == 200                                                       # the sender may cancel


def test_after_three_days_the_administrator_is_asked(world):
    platform, clinic, lab = world
    _admin(clinic)
    open_one = made(clinic, lab)
    assert _go(clinic, lab, "disconnect", REASON).status_code == 200
    with tenant_transaction(platform.ctx):
        row = ExchangeRequest.objects.get(public_id=open_one)
        assert row.on_hold_at is not None
        row.on_hold_at = row.on_hold_at - timedelta(days=3, minutes=1)
        row.save(update_fields=["on_hold_at"])
    assert jobs.escalate_holds_all() == 1
    attention = body(clinic.get("staff/dashboard", subject="boss"))["attention"]
    assert attention["partner_hold_escalated"] == 1


def test_reconnecting_lets_them_carry_on(world):
    _, clinic, lab = world
    _admin(clinic)
    open_one = made(clinic, lab)
    assert _go(clinic, lab, "disconnect", REASON).status_code == 200
    again = _go(clinic, lab, "disconnect", REASON)
    assert body(again)["connection"]["held"] == 0                    # a repeat changes nothing
    r = _go(clinic, lab, "reconnect")
    assert r.status_code == 200 and body(r)["connection"]["released"] == 1
    assert _rows(clinic)[open_one]["on_hold"] is False
    assert step(lab, open_one, "accept").status_code == 200
    assert send(clinic, lab, token="ORD-0061").status_code == 201


def test_a_reinstated_partner_does_not_undo_a_disconnection_nor_a_reconnection_a_suspension(world):
    platform, clinic, lab = world
    _admin(clinic)
    open_one = made(clinic, lab)
    assert _go(clinic, lab, "disconnect", REASON).status_code == 200
    _suspend(platform, lab)
    _suspend(platform, lab, "reinstate")
    assert _rows(clinic)[open_one]["on_hold"] is True                # still disconnected
    _suspend(platform, lab)
    assert body(_go(clinic, lab, "reconnect"))["connection"]["released"] == 0
    assert _rows(clinic)[open_one]["on_hold"] is True                # the lab is suspended
    _suspend(platform, lab, "reinstate")
    assert _rows(clinic)[open_one]["on_hold"] is False


def test_only_a_clinic_administrator_with_a_reason_may_disconnect(world):
    _, clinic, lab = world
    _admin(clinic)
    assert _go(clinic, lab, "disconnect", REASON, subject="ops").status_code == 403
    assert _go(clinic, lab, "disconnect", {"reason": "no"}).status_code == 422
    assert _go(clinic, lab, "disconnect",
               {"reason": "Patient 943 476 5919 complained"}).status_code == 422
    assert clinic.post("exchange/partners/nosuchpartner00000000/disconnect", REASON,
                       subject="boss").status_code == 404
    assert lab.call("post", f"exchange/partners/{lab.tenant_public_id}/disconnect",
                    REASON).status_code in (403, 404)
