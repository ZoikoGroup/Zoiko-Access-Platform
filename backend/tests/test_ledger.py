"""The ledger behind the bills (DEV-572): every change to money posts one balanced entry, the
ledger can only be added to, and the checks find any bill or payment it disagrees with."""
import datetime as dt
import json

import pytest
from django.db import DatabaseError, connection, transaction

from foundation.cell_context import tenant_transaction
from modules.billing import payments
from modules.billing.models import LedgerEntry, LedgerLine
from modules.trust import api as trust
from tests.test_billing import act, credit, fee_in_place, invoice, issue, pay
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def p():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    with tenant_transaction(practice.clinic.ctx):
        trust.link_person_to_site(practice.person, practice.clinic.org, "booking")
    fee_in_place(practice, 5000)
    return practice


def ledger(p, who="ops"):
    r = p.get("staff/billing/ledger", subject=who)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def journal(p, inv=None):
    path = "staff/billing/ledger/journal" + (f"?invoice={inv['public_id']}" if inv else "")
    return json.loads(p.get(path, subject="ops").content)["entries"]


def accounts(p):
    (gbp,) = ledger(p)["trial_balance"]["currencies"]
    return {a["account"]: a["balance_minor"] for a in gbp["accounts"]}


def owed(p):
    return {b["person_ref"]: b for b in ledger(p)["balances"]}


# ------------------------------------------------------------------ posting
def test_a_draft_posts_nothing_and_issuing_it_posts_what_the_patient_owes(p):
    inv = invoice(p)
    assert journal(p) == []
    issue(p, inv)
    (entry,) = journal(p, inv)
    assert entry["kind"] == "issued" and entry["number"] == "LE-000001"
    assert sum(ln["debit_minor"] for ln in entry["lines"]) == sum(
        ln["credit_minor"] for ln in entry["lines"]) == 5000
    assert accounts(p) == {"receivable.patient": 5000, "revenue.services": -5000}
    assert owed(p)[p.person]["owed_minor"] == 5000
    assert ledger(p)["checks"]["ok"] is True


def test_a_credit_note_and_a_desk_payment_settle_the_bill(p):
    inv = issue(p, invoice(p))
    assert credit(p, inv, 1000).status_code == 200
    pay(p, inv, ref="receipt-0042")
    kinds = [e["kind"] for e in journal(p, inv)]
    assert sorted(kinds) == ["credit_note", "issued", "paid"]
    assert accounts(p) == {"receivable.patient": 0, "revenue.services": -5000,
                           "revenue.adjustments": 1000, "cash.desk": 4000}
    assert p.person not in owed(p)                          # nothing owed either way
    body = ledger(p)
    assert body["trial_balance"]["balanced"] is True and body["checks"]["ok"] is True


def test_cancelling_an_issued_bill_reverses_it_and_a_draft_posts_nothing(p):
    inv = issue(p, invoice(p))
    assert act(p, inv, "void", {"reason": "error"}, who="boss").status_code == 200
    assert sorted(e["kind"] for e in journal(p, inv)) == ["cancelled", "issued"]
    draft = invoice(p)
    assert act(p, draft, "void", {"reason": "error"}, who="boss").status_code == 200
    assert journal(p, draft) == []
    assert accounts(p)["receivable.patient"] == 0 and ledger(p)["checks"]["ok"] is True


def test_the_same_receipt_reference_on_two_bills_posts_both(p):
    a, b = issue(p, invoice(p)), issue(p, invoice(p))
    pay(p, a, ref="receipt-0001")
    pay(p, b, ref="receipt-0001")
    assert accounts(p)["cash.desk"] == 10000 and ledger(p)["checks"]["ok"] is True


def test_an_online_payment_posts_to_online_and_one_for_a_changed_bill_is_kept_apart(p, settings):
    settings.BILLING_PAYMENT_PROVIDER = "pretend"
    payments.register(payments.pretend_provider)
    paid = issue(p, invoice(p))
    r = p.post(f"billing/invoices/{paid['public_id']}/payments",
               {"idempotency_key": "key-00000001"}, subject="pat")
    assert r.status_code in (200, 201), r.content
    assert accounts(p)["cash.online"] == 5000
    # a bill reduced after the patient started paying: the money is kept apart, never lost
    changed = issue(p, invoice(p))
    from modules.billing import services
    with tenant_transaction(p.clinic.ctx):
        attempt = services.PaymentAttempt.objects.create(
            invoice_id=services.Invoice.objects.get(public_id=changed["public_id"]).pk,
            provider="pretend", provider_ref="", amount_minor=9999, currency="GBP",
            status="pending", idempotency_key="key-00000002", started_by_ref="x",
            cell_id=p.clinic.ctx.cell_id, tenant_id=p.clinic.ctx.tenant_id)
    with tenant_transaction(p.clinic.ctx):
        services._apply_answer(attempt.public_id, "pretend-ok-abc",
                               payments.PaymentStatus.SUCCEEDED, "system", services.utc_now())
    mine = owed(p)[p.person]
    assert mine["unapplied_minor"] == 9999 and mine["owed_minor"] == 5000
    assert ledger(p)["checks"]["ok"] is True


# ------------------------------------------------------------------ append-only and checks
def test_the_ledger_can_only_be_added_to(p):
    issue(p, invoice(p))
    with tenant_transaction(p.clinic.ctx):
        for model in (LedgerEntry, LedgerLine):
            with pytest.raises(DatabaseError), transaction.atomic():
                model.objects.update(entity_version=2)


def test_a_bill_from_before_the_ledger_is_found_and_brought_in_once(p):
    inv = issue(p, invoice(p))
    pay(p, inv)
    for table in ("billing_ledgerline", "billing_ledgerentry"):  # as if there had been no ledger
        with transaction.atomic(), connection.cursor() as cur:    # one table per transaction
            cur.execute("SET CONSTRAINTS ALL IMMEDIATE")          # no checks left pending
            cur.execute(f"ALTER TABLE {table} DISABLE TRIGGER {table}_no_change")
            cur.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
            cur.execute(f"ALTER TABLE {table} ENABLE TRIGGER {table}_no_change")
    checks = ledger(p)["checks"]
    assert not checks["ok"] and checks["problems"][0]["kind"] == "not_in_ledger"
    assert p.post("staff/billing/ledger/history", {}, subject="ops").status_code == 403
    done = p.post("staff/billing/ledger/history", {}, subject="boss")
    assert done.status_code == 200 and json.loads(done.content)["entries_written"] == 2
    again = p.post("staff/billing/ledger/history", {}, subject="boss")
    assert json.loads(again.content)["entries_written"] == 0         # safe to repeat
    assert ledger(p)["checks"]["ok"] is True


def test_a_patient_and_another_clinic_see_nothing(p):
    issue(p, invoice(p))
    assert p.get("staff/billing/ledger", subject="pat").status_code == 403
    other = Practice()
    body = json.loads(other.get("staff/billing/ledger", subject="ops").content)
    assert body["balances"] == [] and body["trial_balance"]["currencies"] == []


# ------------------------------------------------------------------ finding things in the journal
def entries_of(p, query="", who="ops"):
    r = p.get("staff/billing/ledger/journal" + query, subject=who)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def test_the_journal_is_read_a_page_at_a_time_newest_first(p):
    a, b = issue(p, invoice(p)), issue(p, invoice(p))
    pay(p, a)                                                # three entries: LE-000001 to 3
    first = entries_of(p, "?limit=2")
    assert [e["number"] for e in first["entries"]] == ["LE-000003", "LE-000002"]
    assert first["next_before"] == "LE-000002"
    rest = entries_of(p, "?limit=2&before=LE-000002")
    assert [e["number"] for e in rest["entries"]] == ["LE-000001"]
    assert rest["next_before"] is None
    assert b["public_id"] and len(entries_of(p)["entries"]) == 3


def test_the_journal_can_be_filtered_by_kind_patient_and_day(p):
    a = issue(p, invoice(p))
    pay(p, a)
    assert [e["kind"] for e in entries_of(p, "?kind=paid")["entries"]] == ["paid"]
    assert len(entries_of(p, f"?person={p.person}")["entries"]) == 2
    today = dt.datetime.now(dt.timezone.utc).date()
    day = dt.timedelta(days=1)
    assert len(entries_of(p, f"?since={today - day}&until={today + day}")["entries"]) == 2
    assert entries_of(p, f"?until={today - 2 * day}")["entries"] == []
    assert entries_of(p, f"?since={today + 2 * day}")["entries"] == []
    line = next(ln for ln in entries_of(p)["entries"][0]["lines"] if ln["person_ref"] == p.person)
    assert "patient_name" in line                            # the screen shows names, not ids
    numbers = {e["invoice_number"] for e in entries_of(p)["entries"]}
    assert numbers == {a["number"]}                          # and bill numbers


@pytest.mark.parametrize("query", ["?since=not-a-date", "?until=2026-13-40", "?kind=refund",
                                   "?before=zzz"])
def test_a_bad_filter_is_refused(p, query):
    issue(p, invoice(p))
    assert p.get("staff/billing/ledger/journal" + query, subject="ops").status_code == 422


# ------------------------------------------------------------------ held money (part 2)
def hold(p, settings, amount, key):
    """Put `amount` of the patient's money on hold: an online payment for a bill that changed
    after the patient started paying it."""
    settings.BILLING_PAYMENT_PROVIDER = "pretend"
    payments.register(payments.pretend_provider)
    from modules.billing import services
    changed = issue(p, invoice(p))
    with tenant_transaction(p.clinic.ctx):
        attempt = services.PaymentAttempt.objects.create(
            invoice_id=services.Invoice.objects.get(public_id=changed["public_id"]).pk,
            provider="pretend", provider_ref="", amount_minor=amount, currency="GBP",
            status="pending", idempotency_key=key, started_by_ref="x",
            cell_id=p.clinic.ctx.cell_id, tenant_id=p.clinic.ctx.tenant_id)
    with tenant_transaction(p.clinic.ctx):
        services._apply_answer(attempt.public_id, f"pretend-ok-{key}",
                               payments.PaymentStatus.SUCCEEDED, "system", services.utc_now())
    return changed


def apply_held(p, inv, who="ops"):
    return p.post("staff/billing/ledger/apply", {"invoice": inv["public_id"]}, subject=who)


def refund(p, amount, ref="refund-0001", who="boss"):
    return p.post("staff/billing/ledger/refund", {
        "person": p.person, "currency": "GBP", "amount_minor": amount, "reference": ref},
        subject=who)


def test_held_money_settles_a_bill_of_the_same_patient(p, settings):
    bill = hold(p, settings, 9999, "key-held-001")
    assert owed(p)[p.person]["unapplied_minor"] == 9999
    done = apply_held(p, bill)
    assert done.status_code == 200, done.content
    assert json.loads(done.content)["invoice"]["status"] == "paid"
    assert "applied" in [e["kind"] for e in journal(p, bill)]
    mine = owed(p)[p.person]
    assert mine["owed_minor"] == 0 and mine["unapplied_minor"] == 4999
    assert ledger(p)["checks"]["ok"] is True
    again = apply_held(p, bill)                                  # a repeat changes nothing
    assert again.status_code == 200 and owed(p)[p.person]["unapplied_minor"] == 4999


def test_held_money_that_does_not_cover_the_bill_is_not_used(p, settings):
    bill = hold(p, settings, 3000, "key-held-002")
    assert apply_held(p, bill).status_code == 409
    assert owed(p)[p.person]["unapplied_minor"] == 3000
    assert json.loads(p.get(f"staff/billing/invoices/{bill['public_id']}", subject="ops").content
                      )["invoice"]["status"] == "issued"


def test_the_administrator_records_a_refund_of_held_money(p, settings):
    hold(p, settings, 9999, "key-held-003")
    assert refund(p, 1000, who="ops").status_code == 403         # only the administrator
    assert refund(p, 20000).status_code == 422                   # never more than is held
    done = refund(p, 4000)
    assert done.status_code == 200 and json.loads(done.content)["held_minor"] == 5999
    again = refund(p, 4000)                                      # the same reference: one refund
    assert json.loads(again.content)["refunded"] is False
    assert owed(p)[p.person]["unapplied_minor"] == 5999
    assert accounts(p)["cash.online"] == 9999 - 4000
    assert ledger(p)["checks"]["ok"] is True
    assert [e["kind"] for e in entries_of(p, "?kind=refunded")["entries"]] == ["refunded"]


@pytest.mark.parametrize("body", [{"person": "x", "currency": "gbp", "amount_minor": 1,
                                   "reference": "refund-0001"},
                                  {"person": "x", "currency": "GBP", "amount_minor": 0,
                                   "reference": "refund-0001"},
                                  {"person": "x", "currency": "GBP", "amount_minor": 1,
                                   "reference": "no"}])
def test_a_bad_refund_is_refused(p, body):
    r = p.post("staff/billing/ledger/refund", {**body, "person": p.person}, subject="boss")
    assert r.status_code == 422
