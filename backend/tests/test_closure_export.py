"""GHE-12 WF-T34 (DEV-453): a closed workflow's export carries no clinical disclosure, and an
employer's programme administrator cannot ask for it at all."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_orchestration import CLINICAL_PATH, define, go, started, walk

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.WORKFLOW_CLINICAL_ENABLED = True


@pytest.fixture
def p():
    practice = Practice()
    practice.boss_id = practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    practice.login("boss2", trust.ActorType.FACILITY_USER, "R13")      # approves safety plans
    return practice


def export(p, inst, who="boss", download=False):
    path = f"staff/workflows/{inst['public_id']}/closure-export"
    if download:
        path += "?download=1"
    return p.get(path, subject=who)


def closed_clinical(p):
    define(p, key="lab-flow", path=CLINICAL_PATH)
    inst = walk(p, started(p, key="lab-flow"), CLINICAL_PATH, upto="output_available")
    inst = go(p, inst, "clinical_reviewed", note="Potassium high, phoned the patient")
    inst = go(p, inst, "handoff_acknowledged")
    return go(p, inst, "closed")


def test_the_export_has_states_times_and_digest_but_no_notes_or_clinical_evidence(p):
    inst = closed_clinical(p)
    r = export(p, inst)
    assert r.status_code == 200, r.content
    out = json.loads(r.content)
    assert out["closure_digest"] == inst["closure_digest"] and out["chain_ok"] is True
    assert [s["to_state"] for s in out["steps"]] == CLINICAL_PATH
    assert out["withheld"] == ["notes", "clinical_evidence"]
    for s in out["steps"]:
        assert "note" not in s
        if s["to_state"] in ("clinical_reviewed", "handoff_acknowledged"):
            assert s["clinical_step"] is True and s["evidence"] == []
        else:
            assert s["clinical_step"] is False and s["evidence"]
    assert b"Potassium" not in r.content
    with tenant_transaction(p.clinic.ctx):
        assert AuditEvent.objects.filter(action="workflow.closure_export",
                                         object_ref=inst["public_id"]).count() == 1


def test_only_a_closed_workflow_is_exported_and_a_download_is_named(p):
    define(p)
    inst = started(p)
    assert export(p, inst).status_code == 409
    inst = walk(p, inst)
    r = export(p, inst, download=True)
    assert r.status_code == 200
    assert r["Content-Disposition"] == f'attachment; filename="closure-{inst["public_id"]}.json"'


def test_an_employers_programme_administrator_cannot_ask_for_it(p):
    inst = closed_clinical(p)
    p.login("hr", trust.ActorType.EMPLOYER_USER, "R08")
    assert export(p, inst, who="hr").status_code == 403
