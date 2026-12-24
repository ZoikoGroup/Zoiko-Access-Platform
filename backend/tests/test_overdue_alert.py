# ruff: noqa: F811  (pytest fixtures imported from another test file are named as arguments)
"""GHE-18 C-04 (DEV-890): when a workflow step runs over its time, the person named as its owner
is emailed straight away, by an approved message that names the clinic and the date and nothing
about the patient. The email never closes the escalation: only a person saying a human was reached
does (WF-08). Without a confirmed address the staff app alone shows it, and the audit says so."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedEmail
from foundation.timeutil import utc_now
from modules.evidence.models import AuditEvent
from modules.orchestration.models import Escalation
from modules.trust.models import Actor, Credential
from tests.test_orchestration import accepted, dev_login, escalations, p, post, tick  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def give_address(p, actor_ref, address, verified=True):
    with tenant_transaction(p.clinic.ctx):
        actor = Actor.objects.get(public_id=actor_ref)
        Credential.objects.filter(actor=actor).delete()
        Credential.objects.create(
            actor=actor, login=address, password_hash="x", email=address,
            email_verified_at=utc_now() if verified else None,
            cell_id=p.clinic.ctx.cell_id, tenant_id=p.clinic.ctx.tenant_id)


def mail(p):
    with tenant_transaction(p.clinic.ctx):
        return [(e.to_address, e.kind, e.body) for e in QueuedEmail.objects.order_by("created_at")]


def actions(p):
    with tenant_transaction(p.clinic.ctx):
        return list(AuditEvent.objects.filter(action__startswith="orchestration.escalation_")
                    .values_list("action", flat=True))


def test_the_named_owner_is_emailed_when_the_escalation_opens(p):
    give_address(p, p.desk, "desk@clinic.example")
    accepted(p, subject="subject-0042")
    assert tick(p, 120)["fired"] == 1
    [(to, kind, body)] = mail(p)
    assert (to, kind) == ("desk@clinic.example", "workflow_overdue")
    assert "subject-0042" not in body and "partner_response" not in body   # no patient, no step
    [esc] = escalations(p)
    assert esc["status"] == "open" and esc["alerted_at"]                  # told, not closed
    assert "orchestration.escalation_alerted" in actions(p)


def test_without_a_confirmed_address_nothing_is_sent_and_the_audit_says_so(p):
    give_address(p, p.desk, "desk@clinic.example", verified=False)
    accepted(p)
    tick(p, 120)
    assert mail(p) == []
    [esc] = escalations(p)
    assert esc["status"] == "open" and esc["alerted_at"] is None
    assert "orchestration.escalation_not_alerted" in actions(p)


def test_the_fallback_person_is_told_once_when_the_owner_is_not_reached(p):
    give_address(p, p.desk, "desk@clinic.example")
    give_address(p, p.ops2_id, "ops2@clinic.example")
    accepted(p)
    tick(p, 120)
    [esc] = escalations(p)
    url = f"staff/workflows/escalations/{esc['public_id']}/record"
    for who in ("ops", "ops2"):              # the second try is by the fallback person
        assert post(p, url, {"reached": False, "note": "No answer from the lab",
                             "fallback_owner": p.ops2_id}, who).status_code == 200
    assert [m[0] for m in mail(p)] == ["desk@clinic.example", "ops2@clinic.example"]


def test_a_timer_fires_once_so_the_owner_is_emailed_once(p):
    give_address(p, p.desk, "desk@clinic.example")
    accepted(p)
    tick(p, 120)
    assert tick(p, 240)["fired"] == 0
    assert len(mail(p)) == 1
    with tenant_transaction(p.clinic.ctx):
        assert Escalation.objects.get().alerted_ref == p.desk


def test_the_email_wording_is_the_approved_template(p):
    give_address(p, p.desk, "desk@clinic.example")
    accepted(p)
    tick(p, 120)
    [(_, _, body)] = mail(p)
    assert "overdue since" in body and json.dumps(body)               # fixed wording, plain text


# ------------------------------------------------------------------ WF-T42 (DEV-891)
def reroute(p):
    from modules.orchestration import api as orchestration
    with tenant_transaction(p.clinic.ctx):
        return orchestration.reroute_orphaned_escalations()


def suspend(p, who):
    from modules.trust import api as trust
    with tenant_transaction(p.clinic.ctx):
        trust.set_actor_status(who, trust.Status.SUSPENDED, by=p.boss_id)


def test_an_open_escalation_moves_on_when_its_owner_is_suspended_and_they_are_told(p):
    """The safety queue never waits on someone who has gone: it moves to the administrator who
    published the journey, who is emailed. The workflow keeps its accountable owner."""
    give_address(p, p.desk, "desk@clinic.example")
    give_address(p, p.boss_id, "boss@clinic.example")
    inst = accepted(p)
    tick(p, 120)
    assert reroute(p) == 0                                  # everyone present: nothing moves
    suspend(p, p.desk)
    assert reroute(p) == 1
    [esc] = escalations(p)
    assert esc["owner"] == p.boss_id and esc["status"] == "open"
    assert [m[0] for m in mail(p)] == ["desk@clinic.example", "boss@clinic.example"]
    assert "orchestration.escalation_rerouted" in actions(p)
    listed = json.loads(p.get("staff/workflows", subject="boss").content)["instances"]
    assert [i["owner"] for i in listed if i["public_id"] == inst["public_id"]] == [p.desk]
    assert reroute(p) == 0                                  # moved once


def test_with_nobody_present_it_stays_and_is_not_lost(p):
    accepted(p)
    tick(p, 120)
    suspend(p, p.desk)
    suspend(p, p.boss_id)
    assert reroute(p) == 0
    with tenant_transaction(p.clinic.ctx):
        assert Escalation.objects.get().owner_ref == p.desk    # the untaken check raises it


# ------------------------------------------------------------------ TC29 (DEV-662)
def two_failed_tries(p, url):
    for who in ("ops", "ops2"):
        assert post(p, url, {"reached": False, "note": "No answer from the lab",
                             "fallback_owner": p.ops2_id}, who).status_code == 200


def test_when_the_backup_is_unreachable_too_the_administrators_are_told_once(p):
    give_address(p, p.boss_id, "boss@clinic.example")
    accepted(p, subject="subject-0042")
    tick(p, 120)
    [esc] = escalations(p)
    url = f"staff/workflows/escalations/{esc['public_id']}/record"
    assert post(p, url, {"reached": False, "note": "No answer from the lab",
                         "fallback_owner": p.ops2_id}, "ops").status_code == 200
    assert mail(p) == [] and escalations(p)[0]["raised_at"] is None       # one try is not enough
    assert post(p, url, {"reached": False, "note": "Backup did not answer",
                         "fallback_owner": ""}, "ops2").status_code == 200
    [(to, kind, body)] = mail(p)
    assert (to, kind) == ("boss@clinic.example", "workflow_unreachable")
    assert "subject-0042" not in body
    [esc] = escalations(p)
    assert esc["status"] == "open" and esc["raised_at"]                   # told, not closed
    assert post(p, url, {"reached": False, "note": "Still no answer",
                         "fallback_owner": ""}, "ops2").status_code == 200
    assert len(mail(p)) == 1                                              # once
    assert "orchestration.escalation_raised" in actions(p)


def test_with_no_confirmed_administrator_address_the_audit_says_so(p):
    accepted(p)
    tick(p, 120)
    [esc] = escalations(p)
    two_failed_tries(p, f"staff/workflows/escalations/{esc['public_id']}/record")
    assert mail(p) == [] and escalations(p)[0]["raised_at"] is None
    assert "orchestration.escalation_not_raised" in actions(p)


# ------------------------------------------------------------------ GHE-08 AT27 (DEV-681)
def test_a_clinical_task_is_taken_back_when_its_doctors_registration_lapses(p):
    """An overdue review or handoff must not stay with a doctor who may no longer act on it: once
    their registration lapses (where the clinic enforces credentials) it goes to the administrator
    who published the journey. A non-clinical one stays with them."""
    import datetime as dt

    from modules.orchestration.models import WorkflowTimer
    from modules.trust.models import Qualification
    assert post(p, "staff/settings", {"privileges_enforced": True}).status_code == 200
    from tests.test_orchestration import PATH, started, walk
    accepted(p, subject="subject-0051")
    walk(p, started(p, subject="subject-0052"), PATH, upto="accepted")
    tick(p, 120)
    with tenant_transaction(p.clinic.ctx):
        reg = Qualification.objects.create(
            actor=Actor.objects.get(public_id=p.doc), kind="registration", title="GMC",
            issuer="GMC", added_by_ref="system", status="verified",
            expires_on=dt.date.today() + dt.timedelta(days=90),
            cell_id=p.clinic.ctx.cell_id, tenant_id=p.clinic.ctx.tenant_id)
        clinical, plain = Escalation.objects.order_by("created_at")
        WorkflowTimer.objects.filter(pk=clinical.timer_id).update(kind="clinical_review_overdue")
        Escalation.objects.update(owner_ref=p.doc)
    assert reroute(p) == 0                                  # registration in force: it stays
    with tenant_transaction(p.clinic.ctx):
        Qualification.objects.filter(pk=reg.pk).update(
            expires_on=dt.date.today() - dt.timedelta(days=1))
    assert reroute(p) == 1
    with tenant_transaction(p.clinic.ctx):
        assert Escalation.objects.get(pk=clinical.pk).owner_ref == p.boss_id
        assert Escalation.objects.get(pk=plain.pk).owner_ref == p.doc
        moved = AuditEvent.objects.get(action="orchestration.escalation_rerouted")
    assert moved.details["reason"] == "registration_lapsed"
    assert reroute(p) == 0                                  # moved once
