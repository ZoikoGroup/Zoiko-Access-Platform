"""GHE-05 AT-25 (DEV-454): when the revocation store (the database) cannot be reached, a signed
token is refused as temporarily unavailable, never accepted on its signature alone."""
import pytest
from django.db import OperationalError
from django.test import Client

from foundation.errors import ErrorCode, ZoikoError
from modules.trust import auth
from tests.test_auth import PASSWORD, Site, bearer, post_login

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def real_login_only(settings):
    settings.DEBUG = False
    settings.DEV_AUTH_STUB = False


def signed_token(site):
    site.user("ops", "R04")
    r = post_login(Client(), organization=site.tenant_name, login="ops", password=PASSWORD)
    assert r.status_code == 200
    return r.json()["token"]


def test_a_token_is_refused_while_the_revocation_store_is_unreachable(monkeypatch):
    site = Site()
    token = signed_token(site)
    client = Client()
    assert client.get("/api/v1/me", **bearer(token)).status_code == 200

    def unreachable(*args, **kwargs):
        raise OperationalError("could not connect to server")

    monkeypatch.setattr(auth, "_session_in_use", unreachable)
    r = client.get("/api/v1/me", **bearer(token))
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_UNAVAILABLE"
    assert r.json()["retryable"] is True
    with pytest.raises(ZoikoError) as caught:
        auth.authenticate_token(token)
    assert caught.value.code == ErrorCode.SERVICE_UNAVAILABLE

    monkeypatch.undo()                                       # back: the same token works again
    assert client.get("/api/v1/me", **bearer(token)).status_code == 200


def test_a_bad_signature_is_still_refused_before_the_store_is_asked(monkeypatch):
    site = Site()
    token = signed_token(site)

    def must_not_be_asked(*args, **kwargs):
        raise AssertionError("the store was asked about a forged token")

    monkeypatch.setattr(auth, "_checked", must_not_be_asked)
    forged = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    assert Client().get("/api/v1/me", **bearer(forged)).status_code == 401
