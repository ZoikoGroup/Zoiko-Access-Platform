"""GHE-06 AT-36 (DEV-670, decided 16 December 2026): when a customer's audit trail fails its daily
full check, identity decisions are refused until a full check passes again (confirming or
splitting matches, merging and unmerging records, exporting match evidence, approving guardians),
because they could not be proven later. Emergency access and normal care keep working. Zoiko's
team gets one security incident while it stays open."""
import json
from contextlib import contextmanager

import pytest
from django.db import connection

from foundation.cell_context import tenant_transaction
from modules.evidence import audit
from modules.evidence.models import AuditEvent
from modules.trust.models import Incident
from tests.test_family import decide as family_decide
from tests.test_family import requested
from tests.test_identity import Reg
from tests.test_identity_merge import linked_pair, merge
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def _set_outcome(ctx, seq, value):
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE evidence_auditevent DISABLE TRIGGER USER")
        cursor.execute("UPDATE evidence_auditevent SET outcome = %s "
                       "WHERE tenant_id = %s AND chain_seq = %s", [value, ctx.tenant_id, seq])
        cursor.execute("ALTER TABLE evidence_auditevent ENABLE TRIGGER USER")


@contextmanager
def broken_trail(ctx):
    """An insider changes the customer's first stored audit event; the daily check finds it. On
    leaving, the event is put back and the next daily check passes."""
    with tenant_transaction(ctx):
        first = AuditEvent.objects.order_by("chain_seq").first()
        assert first is not None
        seq, original = first.chain_seq, first.outcome
    _set_outcome(ctx, seq, "denied" if original != "denied" else "allowed")
    assert audit.full_check_all_tenants() >= 1
    try:
        yield
    finally:
        _set_outcome(ctx, seq, original)
        assert audit.full_check_all_tenants() == 0


def refused(r):
    return r.status_code == 403 and json.loads(r.content)["fields"] == ["audit_integrity"]


def test_identity_decisions_are_refused_until_a_full_check_passes_again():
    reg = Reg()
    reg.pair()
    with broken_trail(reg.ctx):
        assert refused(reg.decide("confirm_same"))
        assert refused(reg.decide("mark_not_same"))
        assert refused(reg.web.get(f"staff/matches/{reg.case()['public_id']}/export",
                                   subject="boss"))
        assert reg.state() == "possible_match"                      # nothing changed
    assert reg.decide("confirm_same").status_code == 200           # lifted after a good check


def test_merging_and_unmerging_are_refused_while_the_trail_is_broken():
    reg = Reg()
    case = linked_pair(reg)
    with broken_trail(reg.ctx):
        assert refused(merge(reg, case))
    assert merge(reg, case).status_code == 200
    with broken_trail(reg.ctx):
        assert refused(reg.web.post(f"staff/matches/{case}/unmerge", {}, subject="desk"))


def test_guardian_approval_is_refused_but_the_request_waits():
    from tests.test_clinician import Practice

    p = Practice()
    made = requested(p)
    with broken_trail(p.clinic.ctx):
        assert refused(family_decide(p, made["id"], "approve", verified=True))
    assert family_decide(p, made["id"], "approve", verified=True).status_code == 200


def test_normal_care_keeps_working_while_identity_decisions_wait():
    reg = Reg()
    reg.pair()
    with broken_trail(reg.ctx):
        assert reg.board()["cases"]                                  # staff still see the work
        assert reg.web.get("me", subject="pat1").status_code == 200  # patients still use the app


def test_zoikos_team_gets_one_security_incident_without_any_patient_detail():
    Platform()
    reg = Reg()
    reg.pair(("Asha Rao", "1990-03-12", ""), ("Asha Rao", "1990-03-12", ""))
    with broken_trail(reg.ctx):
        audit.full_check_all_tenants()                             # still broken the next day
        (incident,) = Incident.objects.all()
        assert incident.security is True
        assert "audit trail failed its integrity check" in incident.title.lower()
        assert "Identity decisions" in incident.details
        assert "Asha" not in incident.details and "1990" not in incident.details
