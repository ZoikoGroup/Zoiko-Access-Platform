"""DEV-632: a provider can be set to require that the person used a second factor there. A sign-in
it says used only a password (or says nothing) is refused with the one sign-in failure, and the
reason goes to the audit trail. Doctors are staff logins, so DEV-614's "staff must use outside
sign-in" rule already covers them; this adds that the outside sign-in itself was multi-factor."""
import json

import pytest

from modules.trust import sso
from tests import sso_support as s
from tests.test_sso import (  # noqa: F401 - fixtures and helpers
    audit,
    begin,
    finish,
    idp,
    sign_up,
    site,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def provider_config(**extra):
    return json.dumps([{
        "key": "acme", "name": "Acme ID", "issuer": s.ISSUER, "client_id": s.CLIENT_ID,
        "client_secret": s.SECRET, "authorization_endpoint": f"{s.ISSUER}/authorize",
        "token_endpoint": f"{s.ISSUER}/token", "jwks_uri": f"{s.ISSUER}/keys", **extra}])


@pytest.fixture(autouse=True)
def real_login_only(settings):
    settings.DEBUG = False
    settings.DEV_AUTH_STUB = False
    settings.GOOGLE_CLIENT_ID = settings.GOOGLE_CLIENT_SECRET = ""
    settings.SSO_REDIRECT_URIS = s.REDIRECT
    settings.SSO_PROVIDERS = provider_config(require_mfa=True, acr_values="mfa")


@pytest.mark.parametrize("amr,ok", [
    (["pwd", "mfa"], True), (["otp"], True), (["hwk", "pwd"], True), ("mfa", True),
    (["fpt"], True), (["pwd"], False), ([], False), (None, False), ("pwd", False),
    ([1, 2], False),
])
def test_what_counts_as_a_second_factor(amr, ok):
    claims = {} if amr is None else {"amr": amr}
    assert sso.used_second_factor(claims) is ok


def test_the_provider_is_asked_for_mfa(site):  # noqa: F811
    _, query = begin(site)
    assert query["acr_values"] == "mfa"


def test_a_multi_factor_sign_in_goes_through(site, idp):  # noqa: F811
    sign_up(site)
    _, query = begin(site)
    assert finish(site, idp, query, amr=["pwd", "mfa"]).status_code == 200


@pytest.mark.parametrize("amr", [["pwd"], None])
def test_a_password_only_or_silent_sign_in_is_refused_and_audited(site, idp, amr):  # noqa: F811
    sign_up(site)
    _, query = begin(site)
    r = finish(site, idp, query, amr=amr)
    assert r.status_code == 401 and r.json()["code"] == "UNAUTHENTICATED"
    assert ("DENIED", "acme:no_mfa") in [(o.upper(), c) for o, c in audit(site, "auth.sso_login")]


def test_without_the_setting_nothing_changes(site, idp, settings):  # noqa: F811
    settings.SSO_PROVIDERS = provider_config()
    sso.reset_caches()
    sign_up(site)
    _, query = begin(site)
    assert "acr_values" not in query
    assert finish(site, idp, query, amr=["pwd"]).status_code == 200
