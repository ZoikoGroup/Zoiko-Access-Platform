"""Where am I signed in (URL architecture /account/security, "security and sessions"; DEV-440):
every sign-in is a session with a device label; a person sees their own and ends one without
signing out everywhere."""
from typing import Any

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from foundation.request_context import device_label
from modules.evidence.models import AuditEvent
from modules.trust.models import SignInSession
from tests.test_change_password import LOGIN, PASSWORD, change, me, post, sign_up
from tests.test_change_password import real_login_only as real_login_only  # noqa: F401
from tests.test_change_password import site as site  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

CHROME_WINDOWS = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like "
                  "Gecko) Chrome/131.0 Safari/537.36")
SAFARI_IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
                 "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1")


def sign_in_on(site, agent):
    r = Client(HTTP_USER_AGENT=agent).post(
        "/api/v1/auth/login", {"organization": site.tenant_name, "login": LOGIN,
                               "password": PASSWORD}, content_type="application/json")
    assert r.status_code == 200, r.content
    return r.json()["token"]


def sessions(token) -> list[dict[str, Any]]:
    r = Client().get("/api/v1/auth/sessions", HTTP_AUTHORIZATION=f"Bearer {token}")
    assert r.status_code == 200, r.content
    return r.json()["sessions"]


def end(token, session_id):
    return post(f"auth/sessions/{session_id}/end", token)


# ------------------------------------------------------------------ the device label
def test_only_the_browser_and_system_are_kept():
    assert device_label(CHROME_WINDOWS) == "Chrome on Windows"
    assert device_label(SAFARI_IPHONE) == "Safari on iPhone"
    assert device_label("curl/8.4.0") == "App or script"
    assert device_label(None) == ""


# ------------------------------------------------------------------ the list
def test_each_sign_in_is_listed_with_its_device_and_which_one_is_this(site):
    sign_up(site)
    laptop = sign_in_on(site, CHROME_WINDOWS)
    sign_in_on(site, SAFARI_IPHONE)
    mine = sessions(laptop)
    assert len(mine) == 3                                         # sign-up, laptop, phone
    devices = {s["device"] for s in mine}
    assert {"Chrome on Windows", "Safari on iPhone"} <= devices
    current = [s for s in mine if s["current"]]
    assert len(current) == 1 and current[0]["device"] == "Chrome on Windows"
    assert all(s["started_at"] and s["last_seen_at"] and s["expires_at"] for s in mine)


def test_a_person_sees_only_their_own_sessions(site):
    sign_up(site)
    token = sign_in_on(site, CHROME_WINDOWS)
    with tenant_transaction(site.ctx):
        assert SignInSession.objects.count() == 2
    assert len(sessions(token)) == 2
    assert Client().get("/api/v1/auth/sessions").status_code == 401


# ------------------------------------------------------------------ ending one
def test_ending_one_session_signs_out_only_that_device(site):
    sign_up(site)
    laptop = sign_in_on(site, CHROME_WINDOWS)
    phone = sign_in_on(site, SAFARI_IPHONE)
    lost = next(s for s in sessions(laptop) if s["device"] == "Safari on iPhone")
    r = end(laptop, lost["id"])
    assert r.status_code == 200 and r.json()["was_this_device"] is False
    assert me(phone) == 401                                       # the lost phone is out
    assert me(laptop) == 200                                      # this one goes on
    assert lost["id"] not in {s["id"] for s in sessions(laptop)}
    assert end(laptop, lost["id"]).status_code == 404             # already ended


def test_ending_this_session_signs_this_device_out(site):
    sign_up(site)
    laptop = sign_in_on(site, CHROME_WINDOWS)
    here = next(s for s in sessions(laptop) if s["current"])
    assert end(laptop, here["id"]).json()["was_this_device"] is True
    assert me(laptop) == 401


def test_nobody_ends_someone_elses_session(site):
    sign_up(site)
    laptop = sign_in_on(site, CHROME_WINDOWS)
    theirs = sessions(laptop)[0]["id"]
    other = post("auth/register", organization=site.tenant_name, login="other@example.org",
                 password=PASSWORD).json()["token"]
    assert end(other, theirs).status_code == 404
    assert me(laptop) == 200


def test_ending_a_session_is_audited(site):
    sign_up(site)
    laptop = sign_in_on(site, CHROME_WINDOWS)
    end(laptop, sessions(laptop)[-1]["id"])
    with tenant_transaction(site.ctx):
        assert AuditEvent.objects.filter(action="auth.session_ended").count() == 1


# ------------------------------------------------------------------ with the other sign-out rules
def test_signing_out_everywhere_empties_the_list(site):
    token = sign_up(site)
    sign_in_on(site, SAFARI_IPHONE)
    assert post("auth/logout", token).status_code == 200
    fresh = sign_in_on(site, CHROME_WINDOWS)
    assert [s["device"] for s in sessions(fresh)] == ["Chrome on Windows"]


def test_a_new_password_keeps_this_session_and_ends_the_others(site):
    token = sign_up(site)
    sign_in_on(site, SAFARI_IPHONE)
    before = next(s for s in sessions(token) if s["current"])["id"]
    fresh = change(token).json()["token"]
    after = sessions(fresh)
    assert [s["id"] for s in after] == [before] and after[0]["current"] is True
