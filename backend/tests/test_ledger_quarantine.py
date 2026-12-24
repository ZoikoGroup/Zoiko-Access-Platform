# ruff: noqa: F811  (the shared fixture p is passed by name)
"""An entry in a wrong or unknown currency is held apart (DEV-739, H-04): never in a total,
always in the checks, and the ledger refuses to write one."""
import datetime as dt
import json

import pytest
from django.utils import timezone

from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from modules.billing import ledger as billing_ledger
from modules.billing.models import LedgerAccount, LedgerEntry, LedgerLine
from modules.trust import api as trust
from tests.test_api import Web
from tests.test_billing import invoice, issue
from tests.test_ledger import ledger, p  # noqa: F401  (p is the shared fixture)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def plant(p, *, number, currency, invoice_ref="", kind="refunded"):    # noqa: N803
    """Write one balanced entry straight to the table, as a bad import or an old bug would."""
    ctx = p.clinic.ctx
    with tenant_transaction(ctx):
        entry = LedgerEntry.objects.create(
            organization_ref=p.clinic.org, number=number, kind=kind, invoice_ref=invoice_ref,
            document_ref=f"plant-{number}", currency=currency, posted_at=timezone.now(),
            actor_ref="test", cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
        for account, dr, cr in ((LedgerAccount.CASH_DESK, 700, 0), (LedgerAccount.REVENUE, 0, 700)):
            LedgerLine.objects.create(entry=entry, account=account, person_ref="", debit_minor=dr,
                                      credit_minor=cr, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)


def test_a_clean_ledger_has_nothing_held_apart(p):                      # noqa: F811
    issue(p, invoice(p))
    checks = ledger(p)["checks"]
    held = [x for x in checks["problems"] if x["kind"] == "quarantined"]
    assert checks["ok"] is True and not held


def test_an_entry_with_an_unknown_currency_is_left_out_of_the_totals_and_reported(p):   # noqa: F811
    issue(p, invoice(p))
    before = ledger(p)["trial_balance"]
    plant(p, number="LE-900001", currency="gbp")
    after = ledger(p)
    assert after["trial_balance"] == before                    # nothing leaked into a total
    assert [c["currency"] for c in after["trial_balance"]["currencies"]] == ["GBP"]
    (held,) = [x for x in after["checks"]["problems"] if x["kind"] == "quarantined"]
    assert (held["number"], held["reason"], held["currency"]) == ("LE-900001", "unknown", "gbp")
    assert after["checks"]["ok"] is False


def test_an_entry_in_another_currency_than_its_bill_is_held_apart(p):   # noqa: F811
    inv = issue(p, invoice(p))
    before = ledger(p)["trial_balance"]
    plant(p, number="LE-900002", currency="USD", invoice_ref=inv["public_id"])
    after = ledger(p)
    assert after["trial_balance"] == before and len(after["trial_balance"]["currencies"]) == 1
    (held,) = [x for x in after["checks"]["problems"] if x["kind"] == "quarantined"]
    assert (held["reason"], held["bill_currency"], held["currency"]) == ("differs", "GBP", "USD")


def test_another_clinic_does_not_see_the_entry(p):                      # noqa: F811
    plant(p, number="LE-900003", currency="xx")
    outsider = Web()
    outsider.login("admin2", trust.ActorType.FACILITY_USER, "R13")
    r = json.loads(outsider.get("staff/billing/ledger", subject="admin2").content)
    assert not [x for x in r["checks"]["problems"] if x["kind"] == "quarantined"]


def test_the_ledger_refuses_to_write_an_entry_in_a_bad_currency(p):     # noqa: F811
    with tenant_transaction(p.clinic.ctx), pytest.raises(ZoikoError) as refused:
        billing_ledger._post(
            kind="refunded", inv=None, document_ref="x", organization_ref=p.clinic.org,
            currency="gbp", actor="test", when=dt.datetime.now(dt.timezone.utc),
            lines=[(LedgerAccount.CASH_DESK, "", 100, 0), (LedgerAccount.REVENUE, "", 0, 100)])
    assert "currency" in str(refused.value.fields)
    with tenant_transaction(p.clinic.ctx):
        assert not LedgerEntry.objects.filter(document_ref="x").exists()
