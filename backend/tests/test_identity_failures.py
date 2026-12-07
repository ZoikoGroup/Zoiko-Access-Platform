# ruff: noqa: F811  (pytest fixtures imported from test_sso are named as arguments)
"""When the things sign-in depends on fail (GHE-06 AT-25, AT-38): an outage at an outside sign-in
provider leaves the password working, and if a session cannot be checked for revocation, nothing is
answered."""
import pytest
from django.db import OperationalError
from django.test import Client

from modules.trust import sso
from tests.test_sso import (
    LOGIN,
    PASSWORD,
    idp,  # noqa: F401 - a fixture
    post,
    real_login_only,  # noqa: F401 - a fixture
    sign_up,
    site,  # noqa: F401 - a fixture
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def password_sign_in(site):
    r = post("auth/login", organization=site.tenant_name, login=LOGIN, password=PASSWORD)
    assert r.status_code == 200, r.content
    return r.json()["token"]


def who_am_i(token, **kw):
    return Client(**kw).get("/api/v1/me", HTTP_AUTHORIZATION=f"Bearer {token}")


def test_with_the_sign_in_provider_down_people_still_get_in_with_their_password(
        site, idp, monkeypatch):
    sign_up(site)

    def down(*_, **__):
        raise sso.SsoError("unreachable")

    monkeypatch.setattr(sso, "http_json", down)
    sso.reset_caches()
    assert who_am_i(password_sign_in(site)).status_code == 200


def test_if_revocation_cannot_be_checked_the_request_is_refused(site, monkeypatch):
    sign_up(site)
    token = password_sign_in(site)
    assert who_am_i(token).status_code == 200

    def store_down(*_, **__):
        raise OperationalError("the database is not answering")

    monkeypatch.setattr("modules.trust.auth.Credential.objects.select_related", store_down)
    r = who_am_i(token, raise_request_exception=False)
    assert r.status_code >= 500 and LOGIN not in r.content.decode()
