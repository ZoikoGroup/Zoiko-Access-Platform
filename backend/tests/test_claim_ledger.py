"""Insurer claims in the clinic's ledger (DEV-577): owed by the insurer once approved, cleared when
paid, never posted twice, and anything missing is found by the checks and can be brought in."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.billing import api as billing
from modules.claim.models import Claim
from modules.trust import api as trust
from tests import test_claims
from tests.test_claims import body, made, step

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
world = test_claims.world    # a platform, a clinic and a payer


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def parties(world):
    platform, clinic, payer = world
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return platform, clinic, payer


def ledger(clinic):
    r = clinic.get("staff/billing/ledger", subject="ops")
    assert r.status_code == 200, r.content
    return body(r)


def journal(clinic, query=""):
    return body(clinic.get("staff/billing/ledger/journal" + query, subject="ops"))["entries"]


def accounts(clinic):
    (gbp,) = ledger(clinic)["trial_balance"]["currencies"]
    assert gbp["balanced"]
    return {a["account"]: a["balance_minor"] for a in gbp["accounts"]}


def test_a_sent_claim_posts_nothing_and_a_declined_one_never_does(parties):
    _, clinic, payer = parties
    claim_id = made(clinic, payer)
    assert journal(clinic) == []
    assert step(payer, claim_id, "decline", reason="not_covered").status_code == 200
    seen = ledger(clinic)
    assert journal(clinic) == [] and seen["insurers"] == [] and seen["checks"]["ok"]


def test_approval_is_owed_by_the_insurer_and_payment_clears_it(parties):
    _, clinic, payer = parties
    claim_id = made(clinic, payer)                                      # 45.00 claimed
    assert step(payer, claim_id, "approve", approved_amount=4000).status_code == 200
    seen = ledger(clinic)
    (owing,) = seen["insurers"]
    assert (owing["owed_minor"], owing["currency"]) == (4000, "GBP")
    assert owing["claim_no"].startswith("CLM-") and seen["checks"]["ok"]
    assert seen["balances"] == []                     # nothing is added to what the patient owes
    assert accounts(clinic) == {"receivable.insurer": 4000, "revenue.claims": -4000}
    (entry,) = journal(clinic)
    assert (entry["kind"], entry["claim_number"], entry["by"]) == (
        "claim_approved", owing["claim_no"], "System")

    assert step(payer, claim_id, "pay", payment_ref="BACS-1", amount_paid_minor=4000
                ).status_code == 200
    assert step(payer, claim_id, "pay", payment_ref="BACS-1").status_code == 200     # a repeat
    after = ledger(clinic)
    assert after["insurers"] == [] and after["checks"]["ok"]
    assert accounts(clinic) == {"receivable.insurer": 0, "revenue.claims": -4000,
                                "cash.desk": 4000}
    assert [e["kind"] for e in journal(clinic)] == ["claim_paid", "claim_approved"]
    assert [e["kind"] for e in journal(clinic, "?kind=claim_paid")] == ["claim_paid"]


@pytest.mark.parametrize("paid", [0, 3000, 4500])
def test_paying_less_or_more_than_approved_changes_the_claim_income(parties, paid):
    _, clinic, payer = parties
    claim_id = made(clinic, payer)
    step(payer, claim_id, "approve", approved_amount=4000)
    assert step(payer, claim_id, "pay", payment_ref="BACS-2", amount_paid_minor=paid
                ).status_code == 200
    got = accounts(clinic)
    assert got.get("cash.desk", 0) == paid and got["receivable.insurer"] == 0
    assert got["revenue.claims"] == -paid
    assert ledger(clinic)["checks"]["ok"]


def test_a_claim_that_could_not_be_posted_is_reported_and_brought_in_once(parties, monkeypatch):
    _, clinic, payer = parties
    claim_id = made(clinic, payer)

    def broken(*args, **kwargs):
        raise RuntimeError("the ledger is unavailable")

    monkeypatch.setattr(billing.ledger, "sync_claim", broken)
    assert step(payer, claim_id, "approve").status_code == 200       # the insurer's step stands
    monkeypatch.undo()
    problems = ledger(clinic)["checks"]["problems"]
    assert [(p["kind"], p["count"]) for p in problems] == [("claims_not_in_ledger", 1)]
    done = body(clinic.post("staff/billing/ledger/history", {}, subject="boss"))
    assert done["entries_written"] == 1
    assert body(clinic.post("staff/billing/ledger/history", {}, subject="boss")
                )["entries_written"] == 0
    assert ledger(clinic)["checks"]["ok"]
    assert ledger(clinic)["insurers"][0]["owed_minor"] == 4500


def test_a_claim_sent_before_sites_were_recorded_is_brought_in_by_the_administrator(
        parties):
    platform, clinic, payer = parties
    claim_id = made(clinic, payer)
    with tenant_transaction(platform.ctx):
        Claim.objects.filter(public_id=claim_id).update(organization_ref="")
    step(payer, claim_id, "approve")
    assert journal(clinic) == []
    assert ledger(clinic)["checks"]["problems"][0]["kind"] == "claims_not_in_ledger"
    clinic.post("staff/billing/ledger/history", {}, subject="boss")
    assert ledger(clinic)["checks"]["ok"] and len(journal(clinic)) == 1
