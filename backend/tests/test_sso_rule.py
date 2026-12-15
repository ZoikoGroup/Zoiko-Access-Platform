"""The customer's rule that every staff login signs in with an outside provider (DEV-614).

Mostly what must be refused: a staff password once the rule is on, an administrator turning it on
who would lock themselves out, unlinking the last way in. And what must keep working: patients'
passwords, and everybody's passwords when the server offers no provider at all."""
import json
from typing import Any

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from modules.trust.models import Actor, ExternalIdentity
from tests import sso_support as s
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

PASSWORD = "Correct-Horse-9"
ACME = [{"key": "acme", "name": "Acme ID", "issuer": s.ISSUER, "client_id": s.CLIENT_ID,
         "client_secret": s.SECRET, "authorization_endpoint": f"{s.ISSUER}/authorize",
         "token_endpoint": f"{s.ISSUER}/token", "jwks_uri": f"{s.ISSUER}/keys"}]


@pytest.fixture(autouse=True)
def real_login_only(settings):
    settings.DEBUG = False
    settings.DEV_AUTH_STUB = False
    settings.GOOGLE_CLIENT_ID = settings.GOOGLE_CLIENT_SECRET = ""
    settings.SSO_REDIRECT_URIS = s.REDIRECT
    settings.SSO_PROVIDERS = json.dumps(ACME)


class Site(World):
    def __init__(self) -> None:
        super().__init__()
        self.boss = self.login("boss", "R13")          # the clinic administrator
        self.ops = self.login("ops", "R04")
        with tenant_transaction(self.ctx):
            trust.set_self_registration(True, by="system")

    def login(self, login: str, *roles: str) -> str:
        actor = self.person(*roles)
        with tenant_transaction(self.ctx):
            trust.set_password(actor, login=login, password=PASSWORD, by="system")
        return actor

    def link(self, actor_ref: str, subject: str, provider: str = "acme") -> str:
        with tenant_transaction(self.ctx):
            actor = Actor.objects.get(public_id=actor_ref)
            row = ExternalIdentity.objects.create(
                actor=actor, provider=provider, subject=subject, email=f"{subject}@example.org",
                cell_id=self.ctx.cell_id, tenant_id=self.ctx.tenant_id)
            return row.public_id


@pytest.fixture
def site():
    return Site()


def call(method: str, path: str, token: str | None = None, **body: Any):
    extra: dict[str, Any] = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
    if method == "GET":
        return Client().get(f"/api/v1/{path}", **extra)
    return Client().post(f"/api/v1/{path}", json.dumps(body), content_type="application/json",
                         **extra)


def sign_in(site: Site, login: str, password: str = PASSWORD):
    return call("POST", "auth/login", organization=site.tenant_name, login=login,
                password=password)


def token_of(site: Site, login: str) -> str:
    r = sign_in(site, login)
    assert r.status_code == 200, r.content
    return r.json()["token"]


def require(site: Site) -> str:
    """The administrator links an outside sign-in and turns the rule on; returns their session."""
    site.link(site.boss, "boss-sub")
    token = token_of(site, "boss")
    r = call("POST", "staff/sso-rule", token, required=True)
    assert r.status_code == 200 and r.json()["required"] is True, r.content
    return token


# ------------------------------------------------------------------ turning it on
def test_the_administrator_must_have_an_outside_sign_in_first(site):
    token = token_of(site, "boss")
    r = call("POST", "staff/sso-rule", token, required=True)
    assert r.status_code == 409 and r.json()["fields"] == ["sso"]
    assert call("GET", "staff/sso-rule", token).json()["required"] is False


def test_an_unlinked_sign_in_does_not_count(site):
    ref = site.link(site.boss, "boss-sub")
    token = token_of(site, "boss")
    assert call("POST", f"auth/identities/{ref}/unlink", token,
                password=PASSWORD).status_code == 200
    assert call("POST", "staff/sso-rule", token, required=True).status_code == 409


def test_it_cannot_be_turned_on_when_no_provider_is_offered(site, settings):
    site.link(site.boss, "boss-sub")
    token = token_of(site, "boss")
    settings.SSO_PROVIDERS = ""
    r = call("POST", "staff/sso-rule", token, required=True)
    assert r.status_code == 409 and r.json()["fields"] == ["provider"]


def test_only_the_administrator_sets_it(site):
    token = token_of(site, "ops")
    assert call("GET", "staff/sso-rule", token).json()["can_set"] is False
    assert call("POST", "staff/sso-rule", token, required=True).status_code == 403


def test_the_administrator_sees_who_has_no_outside_sign_in(site):
    token = require(site)
    body = call("GET", "staff/sso-rule", token).json()
    assert body["enforced"] is True and body["mine_linked"] is True
    assert body["providers_offered"] == 1
    assert body["staff_without_sso"] == 1                         # "ops"
    site.link(site.ops, "ops-sub")
    assert call("GET", "staff/sso-rule", token).json()["staff_without_sso"] == 0


def test_a_change_is_audited(site):
    token = require(site)
    call("POST", "staff/sso-rule", token, required=False)
    with tenant_transaction(site.ctx):
        reasons = list(AuditEvent.objects.filter(action="tenant.staff_sso")
                       .order_by("chain_seq").values_list("reason_code", flat=True))
    assert reasons == ["required", "not_required"]


# ------------------------------------------------------------------ while it is on
def test_a_staff_password_is_refused_and_told_to_use_the_provider(site):
    require(site)
    r = sign_in(site, "ops")
    assert r.status_code == 403 and r.json()["fields"] == ["sso_required"]
    with tenant_transaction(site.ctx):
        assert AuditEvent.objects.filter(
            action="auth.login", actor_ref=site.ops, reason_code="sso_required").exists()


def test_a_wrong_password_learns_nothing_about_the_rule(site):
    require(site)
    r = sign_in(site, "ops", "Wrong-Horse-9")
    assert r.status_code == 401 and "sso_required" not in r.content.decode()


def test_the_refusal_does_not_count_towards_the_lockout(site):
    from modules.trust.models import Tenant

    require(site)
    for _ in range(8):
        assert sign_in(site, "ops").status_code == 403
    Tenant.objects.filter(id=site.ctx.tenant_id).update(staff_sso_required=False)
    assert sign_in(site, "ops").status_code == 200              # not locked out


def test_patients_keep_their_passwords(site):
    require(site)
    r = call("POST", "auth/register", organization=site.tenant_name,
             login="pat@example.org", password=PASSWORD)
    assert r.status_code == 201
    assert sign_in(site, "pat@example.org").status_code == 200


def test_no_provider_offered_means_passwords_work_again(site, settings):
    token = require(site)
    settings.SSO_PROVIDERS = ""
    assert sign_in(site, "ops").status_code == 200
    body = call("GET", "staff/sso-rule", token).json()
    assert body["required"] is True and body["enforced"] is False


def test_the_last_outside_sign_in_cannot_be_unlinked(site):
    token = require(site)
    with tenant_transaction(site.ctx):
        ref = ExternalIdentity.objects.get(subject="boss-sub").public_id
    r = call("POST", f"auth/identities/{ref}/unlink", token, password=PASSWORD)
    assert r.status_code == 409 and r.json()["fields"] == ["sso_required"]
    second = site.link(site.boss, "boss-sub-2")
    assert call("POST", f"auth/identities/{ref}/unlink", token,
                password=PASSWORD).status_code == 200
    r = call("POST", f"auth/identities/{second}/unlink", token, password=PASSWORD)
    assert r.status_code == 409


def test_turning_it_off_lets_passwords_in_again(site):
    token = require(site)
    assert call("POST", "staff/sso-rule", token, required=False).json()["required"] is False
    assert sign_in(site, "ops").status_code == 200


def test_the_rule_must_be_a_yes_or_no(site):
    site.link(site.boss, "boss-sub")
    token = token_of(site, "boss")
    r = call("POST", "staff/sso-rule", token, required="yes")
    assert r.status_code == 422 and r.json()["fields"] == ["required"]
