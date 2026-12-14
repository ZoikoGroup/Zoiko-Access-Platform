# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""Cases from the specification's test lists that the code already covered and no test stated:
GHE-06 AT-28 and AT-36, and GHE-16 TC47."""
import time
from unittest.mock import patch

import pytest
from django.db import DatabaseError
from django.test import Client

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.integration.models import InboundEvent, PartnerClient
from modules.trust import auth
from modules.trust.models import Tenant
from tests.test_partner_events import add, events, p, partner, send  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


# ------------------------------------------------------------------ GHE-06 AT-36
def test_when_the_audit_cannot_be_written_the_change_does_not_happen(p):
    with patch.object(AuditEvent.objects, "bulk_create", side_effect=DatabaseError("disk")):
        assert add(p).status_code == 500
    with tenant_transaction(p.clinic.ctx):
        assert not PartnerClient.objects.exists()
    assert add(p).status_code == 201


# ------------------------------------------------------------------ GHE-06 AT-28
@pytest.mark.parametrize("organisation, login", [
    ("No Such Clinic", "boss"), (None, "nobody@example.org")])
def test_a_login_that_does_not_exist_costs_the_same_password_check(p, organisation, login):
    """An unknown organisation or login does the slow password hashing too, so the time taken
    does not say who has an account, and the answer is the one a wrong password gets."""
    name = organisation or Tenant.objects.get(public_id=p.clinic.tenant_public_id).name
    with patch.object(auth, "verify_password", wraps=auth.verify_password) as hashed:
        r = Client().post("/api/v1/auth/login", {
            "organization": name, "login": login, "password": "Wrong-password-1"},
            content_type="application/json")
    assert r.status_code == 401
    assert hashed.call_count == 1


# ------------------------------------------------------------------ GHE-16 TC47
def test_old_partner_messages_replayed_after_a_recovery_change_nothing(p):
    c = partner(p)
    assert send(c).status_code == 202
    yesterday = time.time() - 86_400
    assert send(c, delivery="delivery-0002", at=yesterday).status_code == 401   # too old
    assert send(c).status_code in (200, 202)                # signed again: the same one delivery
    assert len(events(p)) == 1
    with tenant_transaction(p.clinic.ctx):
        assert InboundEvent.objects.count() == 1
