"""A partner app acts through an interactive authorization with PKCE (GHE-13 T-09, DEV-765).
Mostly what must be REFUSED: a redirect address that is not exactly registered, "plain" PKCE, a
wrong verifier, a code used twice or late, a token asking for more than the key holds."""
import base64
import datetime as dt
import hashlib
import json
from typing import Any

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.integration.models import OAuthGrant
from modules.trust import api as trust
from tests.partner_support import issue
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
BASE = "/api/public/v1/"
REDIRECT = "https://app.partner.org/callback"
VERIFIER = "v" * 50


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.ZOIKO_RATE_LIMITING = "enforce"
    settings.ZOIKO_PACK_GATING = "report"


@pytest.fixture
def p():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def challenge(verifier=VERIFIER):
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def app(p, scopes=("catalog:read",), redirects=(REDIRECT,)):
    r = p.post("staff/integrations/partners", {
        "label": "Booking app", "allowed_types": ["partner.lab."], "scopes": list(scopes)},
        subject="boss")
    made = issue(p, json.loads(r.content)["client"])
    if redirects:
        r = p.post(f"staff/integrations/partners/{made['public_id']}/redirects",
                   {"redirect_uris": list(redirects)}, subject="boss")
        assert r.status_code == 200, r.content
    return made


def approve(p, made, **over):
    body: dict[str, Any] = {"client_id": made["key_id"], "redirect_uri": REDIRECT,
                            "code_challenge": challenge(), "code_challenge_method": "S256",
                            "scope": "catalog:read", "state": "abc 123"}
    body.update(over)
    return p.post("staff/oauth/authorize", body, subject="boss")


def code_of(r) -> str:
    to = json.loads(r.content)["redirect_to"]
    return to.split("code=")[1].split("&")[0]


def swap(made, code, **over):
    body: dict[str, Any] = {"grant_type": "authorization_code", "code": code,
                            "code_verifier": VERIFIER, "redirect_uri": REDIRECT,
                            "client_id": made["key_id"]}
    body.update(over)
    return Client().post(BASE + "oauth/token", json.dumps(body), content_type="application/json")


def call(token, path="ping"):
    return Client().get(BASE + path, HTTP_AUTHORIZATION=f"Bearer {token}")


def test_the_whole_flow_gives_a_token_that_works_for_the_agreed_scope(p):
    made = app(p, scopes=("catalog:read", "events:send"))
    r = approve(p, made)
    assert r.status_code == 200
    to = json.loads(r.content)["redirect_to"]
    assert to.startswith(REDIRECT + "?code=zac.") and to.endswith("&state=abc%20123")
    t = swap(made, code_of(r))
    assert t.status_code == 200 and t["Cache-Control"] == "no-store"
    body = json.loads(t.content)
    assert body["token_type"] == "Bearer" and body["expires_in"] == 3600
    assert body["scope"] == "catalog:read"
    me = call(body["access_token"])
    assert me.status_code == 200 and json.loads(me.content)["scopes"] == ["catalog:read"]
    assert call(body["access_token"], "services").status_code == 200


def test_the_token_never_holds_more_than_was_agreed(p):
    made = app(p, scopes=("catalog:read", "events:send"))
    token = json.loads(swap(made, code_of(approve(p, made))).content)["access_token"]
    assert json.loads(call(token).content)["scopes"] == ["catalog:read"]
    r = approve(p, made, scope="catalog:read admin:all")
    assert r.status_code == 422


def test_only_an_exactly_registered_redirect_address_is_accepted(p):
    made = app(p)
    for bad in (REDIRECT + "/", REDIRECT + "?x=1", "https://app.partner.org/callback2",
                "https://evil.example.com/callback", "http://app.partner.org/callback"):
        assert approve(p, made, redirect_uri=bad).status_code == 422
    assert approve(p, app(p, redirects=()), redirect_uri=REDIRECT).status_code == 422


def test_what_cannot_be_registered_as_a_redirect_address(p):
    made = app(p, redirects=())
    for bad in (["http://app.partner.org/cb"], ["https://*.partner.org/cb"],
                ["https://app.partner.org/cb#frag"], ["https://user@app.partner.org/cb"],
                ["not a url"], [REDIRECT] * 6 + ["https://a.partner.org/x"], "x"):
        r = p.post(f"staff/integrations/partners/{made['public_id']}/redirects",
                   {"redirect_uris": bad}, subject="boss")
        assert r.status_code == 422, bad


def test_plain_pkce_and_a_malformed_challenge_are_refused(p):
    made = app(p)
    assert approve(p, made, code_challenge_method="plain").status_code == 422
    assert approve(p, made, code_challenge_method=None).status_code == 422
    assert approve(p, made, code_challenge="short").status_code == 422


def test_a_wrong_verifier_or_redirect_or_client_fails_and_spends_the_code(p):
    made = app(p)
    for over in ({"code_verifier": "w" * 50}, {"redirect_uri": "https://x.partner.org/cb"},
                 {"client_id": "pc.other123.deadbeef"}):
        code = code_of(approve(p, made))
        assert swap(made, code, **over).status_code == 401
        assert swap(made, code).status_code == 401           # now spent: even the right one fails


def test_a_code_used_twice_ends_the_token_it_made(p):
    made = app(p)
    code = code_of(approve(p, made))
    token = json.loads(swap(made, code).content)["access_token"]
    assert call(token).status_code == 200
    assert swap(made, code).status_code == 401
    assert call(token).status_code == 401


def test_a_late_code_or_an_old_token_is_refused(p):
    made = app(p)
    code = code_of(approve(p, made))
    with tenant_transaction(p.clinic.ctx):
        OAuthGrant.objects.update(code_expires_at=utc_now() - dt.timedelta(seconds=1))
    assert swap(made, code).status_code == 401
    code = code_of(approve(p, made))
    token = json.loads(swap(made, code).content)["access_token"]
    with tenant_transaction(p.clinic.ctx):
        OAuthGrant.objects.update(token_expires_at=utc_now() - dt.timedelta(seconds=1))
    assert call(token).status_code == 401


def test_suspending_the_key_stops_its_tokens(p):
    made = app(p)
    token = json.loads(swap(made, code_of(approve(p, made))).content)["access_token"]
    assert call(token).status_code == 200
    r = p.post(f"staff/integrations/partners/{made['public_id']}/suspend", {}, subject="boss")
    assert r.status_code == 200
    assert call(token).status_code == 401


def test_garbage_codes_and_tokens_get_the_same_answer(p):
    made = app(p)
    for code in ("", "zac.x.y", "zac.unknown12." + "a" * 40, None, 5):
        assert swap(made, code).status_code == 401
    for tok in ("zat.unknown12." + "a" * 40, "zat.x", "zat."):
        assert call(tok).status_code == 401
    assert swap(made, "x", grant_type="password").status_code == 422
    assert Client().get(BASE + "oauth/token").status_code == 405


def test_only_a_person_who_manages_partners_may_approve_and_the_screen_data_is_read_only(p):
    made = app(p)
    assert approve(p, made).status_code == 200
    p.login("desk", trust.ActorType.FACILITY_USER, "R04")
    r = p.post("staff/oauth/authorize", {"client_id": made["key_id"]}, subject="desk")
    assert r.status_code == 403
    shown = p.get(f"staff/oauth/authorize?client_id={made['key_id']}&scope=catalog:read",
                  subject="boss")
    assert shown.status_code == 200 and json.loads(shown.content)["app"]["label"] == "Booking app"
    with tenant_transaction(p.clinic.ctx):
        before = OAuthGrant.objects.count()
    p.get(f"staff/oauth/authorize?client_id={made['key_id']}", subject="boss")
    with tenant_transaction(p.clinic.ctx):
        assert OAuthGrant.objects.count() == before             # a GET grants nothing


def test_the_code_and_token_are_kept_only_as_hashes(p):
    made = app(p)
    code = code_of(approve(p, made))
    token = json.loads(swap(made, code).content)["access_token"]
    with tenant_transaction(p.clinic.ctx):
        g = OAuthGrant.objects.get()
        assert code not in (g.code_hash, g.token_hash) and token not in (g.code_hash, g.token_hash)
        assert len(g.code_hash) == 64 and len(g.token_hash) == 64
