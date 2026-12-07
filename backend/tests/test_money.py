"""The money overview and the monthly statement (DEV-579): totals and statements agree with the
ledger, what has waited is grouped by age, and only people who may read billing see them."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from modules.billing.models import Invoice
from modules.claim.models import Claim
from tests import test_claim_bill
from tests.test_billing import invoice, pay
from tests.test_claim_bill import approved, bill
from tests.test_claims import body, step

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
world, parties = test_claim_bill.world, test_claim_bill.parties
NOW = dt.datetime.now(dt.timezone.utc)
MONTH = f"{NOW:%Y-%m}"
NEXT = f"{NOW.year + NOW.month // 12}-{NOW.month % 12 + 1:02d}"
LAST = f"{(NOW.replace(day=1) - dt.timedelta(days=1)):%Y-%m}"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def money(clinic, path="", status=200, who="ops"):
    r = clinic.get("staff/billing/money" + path, subject=who)
    assert r.status_code == status, r.content
    return body(r) if status == 200 else {}


def month(clinic, which=MONTH):
    found = money(clinic, f"/statement?month={which}")
    return found, (found["currencies"] or [None])[0]


def ages(group):
    return {a["age"]: (a["count"], a["amount_minor"]) for a in group[0]["ages"] if a["count"]}


def test_nothing_billed_shows_nothing(parties):
    _, clinic, _ = parties
    seen = money(clinic)
    assert seen["totals"] == [] and seen["late_bills"] == [] and seen["checks_to_look_at"] == 0
    assert month(clinic)[0]["currencies"] == []


def test_totals_and_statement_follow_bills_payments_and_claims(parties):
    _, clinic, payer = parties
    first, second = bill(clinic), bill(clinic)                      # 50.00 each
    pay(clinic, first)
    claim_id = approved(parties, second, 3000)                      # insurer covers 30.00
    (gbp,) = money(clinic)["totals"]
    assert gbp == {"currency": "GBP", "patients_owe_minor": 2000, "to_give_back_minor": 0,
                   "insurers_owe_minor": 3000, "held_minor": 0, "received_month_minor": 5000}
    _, s = month(clinic)
    assert s["patients"] == {"opening_minor": 0, "closing_minor": 2000, "changes": [
        {"kind": "issued", "amount_minor": 10000}, {"kind": "paid", "amount_minor": -5000},
        {"kind": "claim_approved", "amount_minor": -3000}]}
    assert s["insurers"]["closing_minor"] == 3000
    assert s["income"] == {"billed": 10000, "reduced": 0, "claims": 0, "total": 10000}
    assert s["received"] == {"desk": 5000, "online": 0, "insurers": 0, "given_back": 0,
                             "total": 5000}

    step(payer, claim_id, "pay", payment_ref="BACS-3", amount_paid_minor=2500)
    _, s = month(clinic)
    assert s["insurers"]["closing_minor"] == 0
    assert s["received"]["insurers"] == 2500 and s["received"]["total"] == 7500
    assert s["income"]["claims"] == -500 and s["income"]["total"] == 9500
    # what next month starts with is what this month ends with; last month saw none of it
    _, later = month(clinic, NEXT)
    assert later["patients"] == {"opening_minor": 2000, "closing_minor": 2000, "changes": []}
    assert month(clinic, LAST)[0]["currencies"] == []


def test_one_patients_money_to_give_back_is_shown_apart(parties):
    _, clinic, _ = parties
    inv = bill(clinic)
    pay(clinic, inv)
    approved(parties, inv, 2000)
    (gbp,) = money(clinic)["totals"]
    assert (gbp["patients_owe_minor"], gbp["to_give_back_minor"]) == (0, 2000)


def test_unpaid_bills_and_claims_are_grouped_by_how_long_they_have_waited(parties):
    platform, clinic, _ = parties
    old, new = bill(clinic), bill(clinic)
    invoice(clinic)                                                  # a draft is not owed
    today = NOW.date()
    with tenant_transaction(clinic.clinic.ctx):
        Invoice.objects.filter(public_id=old["public_id"]).update(
            due_on=today - dt.timedelta(days=45))
    claim_id = approved(parties, new, 1000)
    with tenant_transaction(platform.ctx):
        Claim.objects.filter(public_id=claim_id).update(decided_at=NOW - dt.timedelta(days=100))
    seen = money(clinic)
    assert ages(seen["bill_ages"]) == {"not_due": (1, 4000), "31_60": (1, 5000)}
    (worst,) = seen["late_bills"]
    assert (worst["number"], worst["days"], worst["amount_minor"]) == (old["number"], 45, 5000)
    assert ages(seen["claim_ages"]) == {"over_90": (1, 1000)}
    assert seen["waiting_claims"][0]["days"] >= 99 and seen["waiting_claims_total"] == 1


@pytest.mark.parametrize("which", ["", "2026", "2026-13", "1999-01", "next"])
def test_a_bad_month_is_refused(parties, which):
    money(parties[1], f"/statement?month={which}", status=422)


@pytest.mark.parametrize("path", ["", f"/statement?month={MONTH}"])
def test_a_patient_may_not_see_the_clinics_money(parties, path):
    money(parties[1], path, status=403, who="pat")
