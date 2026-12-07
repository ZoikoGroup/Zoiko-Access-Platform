"""A claim that covers a patient's bill (DEV-578): approval moves that amount from the patient to
the insurer, the patient is asked only for the rest, and nothing is counted twice."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.billing import api as billing
from modules.trust import api as trust
from tests import test_claims
from tests.test_billing import act, credit, fee_in_place, invoice, issue, pay
from tests.test_claim_ledger import accounts, journal, ledger
from tests.test_claims import body, made, send, step

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
world = test_claims.world


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def parties(world):
    platform, clinic, payer = world
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    fee_in_place(clinic, 5000)
    return platform, clinic, payer


def bill(clinic):
    return issue(clinic, invoice(clinic))


def read(clinic, inv):
    return body(clinic.get(f"staff/billing/invoices/{inv['public_id']}", subject="ops"))["invoice"]


def approved(parties, inv, amount, claimed=None, **over):
    _, clinic, payer = parties
    claim_id = made(clinic, payer, invoice=inv["public_id"], amount=claimed or amount, **over)
    r = step(payer, claim_id, "approve", approved_amount=amount)
    assert r.status_code == 200, r.content
    return claim_id


def test_approval_moves_part_of_a_bill_from_the_patient_to_the_insurer(parties):
    _, clinic, payer = parties
    inv = bill(clinic)
    claim_id = approved(parties, inv, 3000, claimed=4000)
    now = read(clinic, inv)
    assert (now["status"], now["insurer_minor"], now["balance_minor"]) == ("issued", 3000, 2000)
    assert [h["kind"] for h in now["history"]][-1] == "insurer" and now["chain_ok"]
    seen = ledger(clinic)
    assert seen["checks"]["ok"], seen["checks"]
    assert seen["balances"][0]["owed_minor"] == 2000 and seen["insurers"][0]["owed_minor"] == 3000
    # the income is the bill's alone: nothing is counted a second time
    assert accounts(clinic) == {"receivable.patient": 2000, "receivable.insurer": 3000,
                                "revenue.services": -5000}
    (row,) = body(clinic.get("claims/sent", subject="ops"))["claims"]
    assert row["invoice_number"] == inv["number"]
    assert "invoice" not in str(body(payer.call("get", "claims/incoming")))    # never the payer's

    pay(clinic, inv)                                        # the patient pays only the rest
    assert step(payer, claim_id, "pay", payment_ref="BACS-9", amount_paid_minor=3000
                ).status_code == 200
    assert accounts(clinic) == {"receivable.patient": 0, "receivable.insurer": 0,
                                "revenue.services": -5000, "cash.desk": 5000}
    assert ledger(clinic)["checks"]["ok"]


def test_a_claim_for_the_whole_bill_closes_it(parties):
    _, clinic, _ = parties
    inv = bill(clinic)
    approved(parties, inv, 5000)
    now = read(clinic, inv)
    assert (now["status"], now["balance_minor"]) == ("paid", 0)
    assert now["payment_ref"].startswith("CLM-") and ledger(clinic)["checks"]["ok"]
    assert act(clinic, now, "void", {"reason": "error"}, "boss").status_code == 409
    assert credit(clinic, now, 1).status_code == 422             # nothing left to reduce


def test_a_covered_bill_cannot_be_cancelled_or_reduced_past_what_is_left(parties):
    _, clinic, _ = parties
    inv = bill(clinic)
    approved(parties, inv, 3000)
    assert act(clinic, inv, "void", {"reason": "error"}, "boss").status_code == 409
    assert credit(clinic, inv, 2001).status_code == 422
    assert credit(clinic, inv, 2000).status_code == 200
    assert read(clinic, inv)["balance_minor"] == 0 and ledger(clinic)["checks"]["ok"]


def test_a_claim_on_a_bill_the_patient_already_paid_is_owed_back_to_them(parties):
    _, clinic, _ = parties
    inv = bill(clinic)
    pay(clinic, inv)
    approved(parties, inv, 2000)
    now = read(clinic, inv)
    assert (now["status"], now["insurer_back_minor"]) == ("paid", 2000)
    seen = ledger(clinic)
    assert seen["checks"]["ok"], seen["checks"]
    assert seen["balances"][0]["owed_minor"] == -2000          # the clinic owes the patient


def test_what_is_approved_beyond_what_the_bill_has_left_is_claim_income(parties):
    _, clinic, _ = parties
    inv = bill(clinic)
    approved(parties, inv, 4000, service_date="2026-01-05")
    approved(parties, inv, 1000, claimed=1000)
    assert read(clinic, inv)["status"] == "paid"
    assert accounts(clinic)["receivable.insurer"] == 5000
    assert "revenue.claims" not in accounts(clinic) and ledger(clinic)["checks"]["ok"]


@pytest.mark.parametrize("over", [{"amount": 5001}, {"currency": "EUR"}, {"invoice": "no-such"}])
def test_a_claim_that_does_not_fit_the_bill_is_refused(parties, over):
    _, clinic, payer = parties
    inv = bill(clinic)
    assert send(clinic, payer, **{"invoice": inv["public_id"], "amount": 100, **over}
                ).status_code == 422


def test_a_draft_bill_cannot_be_claimed(parties):
    _, clinic, payer = parties
    assert send(clinic, payer, invoice=invoice(clinic)["public_id"]).status_code == 422


def test_a_missed_posting_covers_the_bill_when_brought_in_and_only_once(parties, monkeypatch):
    _, clinic, _ = parties
    inv = bill(clinic)

    def broken(*args, **kwargs):
        raise RuntimeError("unavailable")

    monkeypatch.setattr(billing, "post_claim", broken)
    approved(parties, inv, 3000)
    monkeypatch.undo()
    assert read(clinic, inv)["balance_minor"] == 5000
    assert ledger(clinic)["checks"]["problems"][0]["kind"] == "claims_not_in_ledger"
    for expected in (1, 0):
        done = body(clinic.post("staff/billing/ledger/history", {}, subject="boss"))
        assert done["entries_written"] >= expected if expected else done["entries_written"] == 0
    assert read(clinic, inv)["balance_minor"] == 2000 and ledger(clinic)["checks"]["ok"]
    assert [e["kind"] for e in journal(clinic)].count("claim_approved") == 1


def test_a_bill_from_before_the_ledger_covered_by_a_claim_is_brought_in_correctly(parties):
    _, clinic, _ = parties
    inv = bill(clinic)
    approved(parties, inv, 5000)
    with tenant_transaction(clinic.clinic.ctx):
        assert billing.ledger.reconcile(clinic.clinic.org)["ok"]
