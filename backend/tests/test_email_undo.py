# ruff: noqa: F811  (fixtures imported from test_set_email are named as arguments)
"""A changed login email can be undone from the link sent to the old address
(GHE-06 AT-02, DEV-647)."""
import datetime as dt
import json
import re

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.evidence.models import AuditEvent
from modules.trust.models import AuthToken, Credential
from tests.test_set_email import (
    LOGIN,
    PASSWORD,
    clear_mail,
    credential,
    mails,
    post,
    set_email,
    sign_up,
    verify_now,
)
from tests.test_set_email import real_login_only as real_login_only  # noqa: F401 - autouse fixture
from tests.test_set_email import site as site  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def undo(link):
    """The link's token goes in the body; this route needs no sign-in."""
    return Client().post("/api/v1/auth/email/undo", json.dumps({"token": link}),
                         content_type="application/json")


def undo_token():
    (mail,) = mails("email_changed")
    found = re.search(r"action=undo&token=(\S+)", mail.body)
    assert found, mail.body
    return found.group(1)


def changed(site):
    """A person whose first address is verified changes it; returns their session token."""
    token = sign_up(site)
    clear_mail(site)
    assert set_email(token, "old@example.org").status_code == 200
    verify_now(site)
    clear_mail(site)
    assert set_email(token, "new@example.org").status_code == 200
    return token


def test_the_old_address_is_told_and_given_a_link_to_undo_it(site):
    changed(site)
    (mail,) = mails("email_changed")
    assert mail.to_address == "old@example.org"
    assert "new@example.org" not in mail.body and "n***@example.org" in mail.body
    assert "within 7 days" in mail.body
    cred = credential(site)
    assert cred.email == "new@example.org" and cred.previous_email == "old@example.org"
    assert cred.previous_email_until is not None
    assert cred.previous_email_until > utc_now() + dt.timedelta(days=6)


def test_an_unverified_first_address_has_nobody_to_tell_and_nothing_to_undo(site):
    token = sign_up(site)
    clear_mail(site)
    assert set_email(token, "old@example.org").status_code == 200
    clear_mail(site)
    assert set_email(token, "new@example.org").status_code == 200
    assert not mails("email_changed")
    assert credential(site).previous_email == ""


def test_undoing_puts_the_old_address_back_and_locks_the_password(site):
    token = changed(site)
    link = undo_token()
    done = undo(link)
    assert done.status_code == 200 and done.json() == {"undone": True}
    assert done["Cache-Control"] == "no-store"
    cred = credential(site)
    assert cred.email == "old@example.org" and cred.email_verified_at is not None
    assert cred.previous_email == "" and cred.previous_email_until is None
    # whoever changed it knew the password: it no longer works, and the session is gone
    assert post("auth/login", organization=site.tenant_name, login=LOGIN,
                password=PASSWORD).status_code in (401, 422)
    assert post("auth/email", token, email="x@example.org",
                current_password=PASSWORD).status_code == 401
    (reset,) = mails("reset_password")
    assert reset.to_address == "old@example.org" and "action=reset&token=" in reset.body
    with tenant_transaction(site.ctx):
        assert AuditEvent.objects.filter(action="auth.email_change_undone").exists()


def test_the_link_works_once(site):
    changed(site)
    link = undo_token()
    assert undo(link).status_code == 200
    assert undo(link).status_code == 422


def test_a_bad_or_expired_link_gets_the_same_plain_refusal(site):
    changed(site)
    link = undo_token()
    assert undo("nonsense").status_code == 422
    assert undo(link.split(".")[0] + ".wrong").status_code == 422
    with tenant_transaction(site.ctx):
        Credential.objects.filter(login=LOGIN).update(
            previous_email_until=utc_now() - dt.timedelta(minutes=1))
    assert undo(link).status_code == 422
    assert credential(site).email == "new@example.org"


def test_a_second_change_cancels_the_first_link(site):
    token = changed(site)
    first = undo_token()
    verify_now(site)
    clear_mail(site)
    assert set_email(token, "third@example.org").status_code == 200
    assert undo(first).status_code == 422
    assert undo(undo_token()).status_code == 200
    assert credential(site).email == "new@example.org"
    with tenant_transaction(site.ctx):
        assert AuthToken.objects.filter(purpose="undo_email", used_at__isnull=True).count() == 0
