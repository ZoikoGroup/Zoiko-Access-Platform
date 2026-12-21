"""Staff take a conversation out as evidence only with a stated reason (GHE-16 TC53, DEV-750)."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_messaging import SECRET, dev_login, reply, started  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def p():
    made = Practice()
    made.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return made


def evidence(p, thread, reason="complaint", subject="boss"):
    query = f"?reason={reason}" if reason is not None else ""
    return p.get(f"messages/threads/{thread}/evidence{query}", subject=subject)


def audited(p):
    with tenant_transaction(p.clinic.ctx):
        return list(AuditEvent.objects.filter(action__startswith="messages.evidence")
                    .order_by("id").values_list("action", "reason_code"))


def test_the_administrator_exports_a_conversation_with_its_reason_and_it_is_audited(p):
    thread = started(p)
    assert reply(p, thread).status_code == 200
    r = evidence(p, thread)
    assert r.status_code == 200, r.content
    assert r["Content-Disposition"].startswith("attachment;") and r["Cache-Control"] == "no-store"
    got = json.loads(r.content)
    assert got["reason"] == "complaint" and len(got["digest"]) == 64
    assert [m["side"] for m in got["messages"]] == ["patient", "staff"]
    assert got["messages"][0]["body"] == SECRET
    assert audited(p) == [("messages.evidence_exported", "complaint")]


@pytest.mark.parametrize("reason", [None, "", "curiosity", "COMPLAINT"])
def test_without_a_reason_from_the_list_it_is_refused_and_the_refusal_audited(p, reason):
    thread = started(p)
    r = evidence(p, thread, reason=reason)
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["reason"]
    assert audited(p) == [("messages.evidence_refused", "no_purpose")]


def test_a_receptionist_cannot_take_evidence_and_the_refusal_is_audited(p):
    thread = started(p)
    r = evidence(p, thread, subject="ops")
    assert r.status_code == 403 and json.loads(r.content)["fields"] == ["exporter"]
    assert audited(p) == [("messages.evidence_refused", "role")]


def test_the_patient_cannot_take_evidence_of_their_own_thread(p):
    thread = started(p)
    assert evidence(p, thread, subject="pat").status_code == 403
    assert audited(p) == []


def test_taking_evidence_marks_nothing_read(p):
    thread = started(p)
    assert evidence(p, thread).status_code == 200
    r = p.get("messages/threads", subject="ops")
    [listed] = json.loads(r.content)["threads"]
    assert listed["unread"] == 1


def test_the_same_conversation_gives_the_same_fingerprint(p):
    thread = started(p)
    first = json.loads(evidence(p, thread).content)["digest"]
    again = json.loads(evidence(p, thread, reason="legal_claim").content)["digest"]
    assert first == again
    reply(p, thread)
    assert json.loads(evidence(p, thread).content)["digest"] != first
