"""G-03 (DEV-728): a payment whose answer never came is asked again by the worker with the same key,
never charged twice, and goes to finance when it stays unclear for a day."""
# ruff: noqa: F811
from __future__ import annotations

import datetime as dt
import json

import pytest

from foundation import periodic
from foundation.cell_context import bind_context, tenant_transaction
from foundation.timeutil import FixedClock
from modules.billing import api as billing
from modules.billing import payments
from tests.test_billing import act, mine
from tests.test_payments import dev_login, open_bill, p, pay_online, registry  # noqa: F401 - fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


class Unclear:
    """A provider whose first answer is lost, and which then says `later` when asked again."""

    key = "unclear"
    pretend = False

    def __init__(self, later=payments.PaymentStatus.UNKNOWN):
        self.starts: list[str] = []
        self.later = later

    def start_payment(self, invoice_ref, amount_minor, currency, idempotency_key):
        self.starts.append(idempotency_key)
        if len(self.starts) == 1:
            raise TimeoutError
        return "unclear-ref-0001", self.later

    def payment_status(self, provider_ref):
        return self.later


@pytest.fixture
def unclear(settings):
    def make(later=payments.PaymentStatus.UNKNOWN):
        provider = Unclear(later)
        payments.register(provider)
        settings.BILLING_PAYMENT_PROVIDER = "unclear"
        return provider
    return make


def later(hours=0, minutes=0):
    return FixedClock(dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=hours, minutes=minutes))


def recheck(p, clock):
    with bind_context(p.clinic.ctx):
        return billing.recheck_open_payments(clock)


def bill(p, inv):
    return next(i for i in mine(p) if i["public_id"] == inv["public_id"])


def test_the_worker_asks_again_with_the_same_key_and_the_bill_is_paid_once(p, unclear):
    provider = unclear(payments.PaymentStatus.SUCCEEDED)
    inv = open_bill(p)
    made = json.loads(pay_online(p, inv).content)["payment"]
    assert made["status"] == "unknown" and bill(p, inv)["status"] == "issued"
    assert recheck(p, later(minutes=5)) == 0                 # too soon: left alone
    assert recheck(p, later(minutes=20)) == 1
    assert provider.starts == ["key-00000001", "key-00000001"]
    paid = bill(p, inv)
    assert paid["status"] == "paid" and paid["payment_ref"] == "unclear-ref-0001"
    assert recheck(p, later(minutes=40)) == 0                # settled: never asked again


def test_one_still_unclear_after_a_day_goes_to_finance_and_the_bill_stays_open(p, unclear):
    provider = unclear()
    inv = open_bill(p)
    made = json.loads(pay_online(p, inv).content)["payment"]
    for minutes in (20, 40, 60):
        recheck(p, later(minutes=minutes))
    assert set(provider.starts) == {"key-00000001"}          # one key: never a second charge
    assert bill(p, inv)["status"] == "issued"
    rows = json.loads(p.get("staff/billing/payments-to-reconcile", subject="ops").content)
    assert rows["payments"] == [] and rows["after_hours"] == 24   # not a day old yet
    with tenant_transaction(p.clinic.ctx):
        due = billing.payments_to_reconcile(p.clinic.org, later(hours=25))
    assert [a["public_id"] for a in due] == [made["public_id"]]
    assert due[0]["status"] in ("unknown", "pending")
    assert p.get("staff/billing/payments-to-reconcile", subject="pat").status_code == 403
    assert p.get("staff/billing/payments-to-reconcile", subject="doc").status_code == 403


def test_money_that_arrives_after_the_bill_was_paid_by_hand_is_held_not_taken_twice(p, unclear):
    provider = unclear()
    inv = open_bill(p)
    json.loads(pay_online(p, inv).content)
    # Finance settled it another way while the provider's answer was unclear.
    assert act(p, inv, "pay", {"payment_ref": "receipt-0001"}).status_code == 200
    provider.later = payments.PaymentStatus.SUCCEEDED
    recheck(p, later(minutes=20))
    done = bill(p, inv)
    assert done["status"] == "paid" and done["payment_ref"] == "receipt-0001"
    with tenant_transaction(p.clinic.ctx):
        held = billing.ledger.held(p.clinic.org, done["person_ref"], done["currency"])
    assert held == 5000                                      # kept apart for the clinic to refund


def test_the_recheck_runs_on_the_worker():
    assert "billing.recheck_payments" in periodic.registered()
