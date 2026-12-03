"""Searching and filtering the clinic's bills and claims (DEV-574): on the server, so older ones
are found too, and a page cursor belongs to the filters it was made with."""
import datetime as dt
import json

import pytest

from tests import test_claims, test_ledger
from tests.test_billing import act, invoice, issue
from tests.test_claims import TODAY, made

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
DAY = dt.timedelta(days=1)
p = test_ledger.p            # a clinic with a price in place
world = test_claims.world    # a clinic, a payer and Zoiko


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def bills(p, query="", status=200):
    r = p.get("staff/billing/invoices" + query, subject="ops")
    assert r.status_code == status, r.content
    return json.loads(r.content)


def numbers(p, query):
    return sorted(i["number"] for i in bills(p, query)["invoices"])


def test_bills_are_found_by_number_status_patient_and_day(p):
    a, b = issue(p, invoice(p)), invoice(p)
    assert numbers(p, f"?q={a['number'][-3:]}") == [a["number"]]
    assert numbers(p, f"?q={a['number'].lower()}") == [a["number"]]
    assert numbers(p, "?status=draft") == [b["number"]]
    assert numbers(p, f"?person={p.person}") == sorted([a["number"], b["number"]])
    today = dt.datetime.now(dt.timezone.utc).date()
    assert len(numbers(p, f"?since={today - DAY}&until={today + DAY}")) == 2
    assert numbers(p, f"?since={today + 2 * DAY}") == []
    assert numbers(p, f"?until={today - 2 * DAY}") == []
    assert numbers(p, "?q=INV-999999") == []


@pytest.mark.parametrize("query", ["?since=yesterday", "?until=2026-13-01", "?status=lost",
                                   "?q=" + "9" * 21])
def test_a_bad_bill_filter_is_refused(p, query):
    bills(p, query, status=422)


def test_filtered_bills_are_read_a_page_at_a_time(p):
    first, second = invoice(p), invoice(p)
    act(p, issue(p, invoice(p)), "issue")                       # not a draft: filtered out
    page = bills(p, "?status=draft&limit=1")
    assert [i["number"] for i in page["invoices"]] == [second["number"]]
    rest = bills(p, f"?status=draft&limit=1&cursor={page['next_cursor']}")
    assert [i["number"] for i in rest["invoices"]] == [first["number"]]
    bills(p, f"?status=issued&limit=1&cursor={page['next_cursor']}", status=422)


def claims(clinic, query="", status=200):
    r = clinic.get("claims/sent" + query, subject="ops")
    assert r.status_code == status, r.content
    return json.loads(r.content)


def labels(clinic, query):
    return sorted(c["label"] for c in claims(clinic, query)["claims"])


def test_claims_are_found_by_words_number_state_payer_patient_and_service_date(world):
    _, clinic, payer = world
    scan = made(clinic, payer, label="Knee scan", category="imaging")
    gone = made(clinic, payer, label="Consultation", consent=False)
    assert clinic.post(f"claims/sent/{gone}/withdraw", {}, subject="ops").status_code == 200
    assert labels(clinic, "?q=knee") == ["Knee scan"]
    number = next(c["claim_no"] for c in claims(clinic)["claims"] if c["id"] == scan)
    assert labels(clinic, f"?q={number[-4:]}") == ["Knee scan"]
    assert labels(clinic, "?state=withdrawn") == ["Consultation"]
    assert labels(clinic, f"?payer={payer.tenant_public_id}") == ["Consultation", "Knee scan"]
    assert labels(clinic, "?payer=nobody") == []
    assert labels(clinic, f"?patient={clinic.person}") == ["Consultation", "Knee scan"]
    assert labels(clinic, f"?since={TODAY}&until={TODAY}") == ["Consultation", "Knee scan"]
    assert labels(clinic, f"?until={dt.date.today() - DAY}") == []
    page = claims(clinic, "?state=withdrawn&limit=1")
    assert page["next_cursor"] is None


@pytest.mark.parametrize("query", ["?state=lost", "?since=soon", "?q=" + "x" * 81])
def test_a_bad_claim_filter_is_refused(world, query):
    _, clinic, _ = world
    claims(clinic, query, status=422)
