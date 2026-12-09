# ruff: noqa: F811  (pytest fixtures imported from test_partner_events are named as arguments)
"""GHE-16 TC56 (DEV-459): a partner changes a subprocessor without approval. Its key is held (no
events in, the public API answers only who it is and this list) until the clinic approves, or
the partner puts the approved list back."""
import json

import pytest
from django.test import Client

from tests.test_partner_events import body_of, clients, dev_login, p, partner, send  # noqa: F401 - fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
BASE = "/api/public/v1/"
MAIL = {"name": "Mailer Ltd", "country": "IE", "purpose": "Sends result notices"}
NEW = {"name": "Cheap SMS Co", "country": "US", "purpose": "Sends text reminders"}


def call(c, method, path, payload=None):
    auth = f"Bearer {c['key_id']}:{c['secret']}"
    if method == "PUT":
        return Client().put(BASE + path, json.dumps(payload), content_type="application/json",
                            HTTP_AUTHORIZATION=auth)
    return Client().get(BASE + path, HTTP_AUTHORIZATION=auth)


def declare(c, items):
    r = call(c, "PUT", "subprocessors", {"subprocessors": items})
    assert r.status_code == 200, r.content
    return r.json()


def approve(p, c):
    return p.post(f"staff/integrations/partners/{c['public_id']}/approve-subprocessors", {},
                  subject="boss")


def test_a_change_holds_the_key_until_the_clinic_approves(p):
    c = partner(p)
    assert send(c).status_code == 202
    out = declare(c, [MAIL])
    assert out["held"] is True and out["approved"] == [] and out["proposed"] == [MAIL]
    r = send(c, body_of(), "delivery-0002")
    assert r.status_code == 403 and "subprocessor_change" in r.content.decode()
    assert call(c, "GET", "ping").status_code == 200                 # it may still ask who it is
    assert call(c, "GET", "subprocessors").json()["held"] is True
    [row] = clients(p)
    assert row["held"] is True and row["proposed_subprocessors"] == [MAIL]
    assert approve(p, c).status_code == 200
    assert send(c, body_of(), "delivery-0003").status_code == 202
    assert call(c, "GET", "subprocessors").json() == {
        "approved": [MAIL], "proposed": None, "held": False, "proposed_at": None}
    assert approve(p, c).status_code == 409                           # nothing waiting


def test_putting_the_approved_list_back_lifts_the_hold(p):
    c = partner(p)
    declare(c, [MAIL])
    approve(p, c)
    assert declare(c, [MAIL, NEW])["held"] is True
    assert send(c, body_of(), "delivery-0004").status_code == 403
    assert declare(c, [MAIL])["held"] is False
    assert send(c, body_of(), "delivery-0005").status_code == 202


@pytest.mark.parametrize("bad", [
    "not a list", [{"name": "X"}], [{**MAIL, "country": "Ireland"}], [MAIL, MAIL],
    [{**MAIL, "extra": "1"}], [MAIL] * 21])
def test_a_bad_list_is_refused_and_changes_nothing(p, bad):
    c = partner(p)
    r = call(c, "PUT", "subprocessors", {"subprocessors": bad})
    assert r.status_code == 422
    assert call(c, "GET", "subprocessors").json()["held"] is False
