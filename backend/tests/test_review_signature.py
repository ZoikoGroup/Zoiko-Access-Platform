"""An unsigned reviewer attestation is rejected (GHE-08 AT18, DEV-821).

Zoiko signs a clinical review's attestation for the signed-in reviewer with a key kept outside the
database. A caller cannot send a signature, and a review step without a valid one, even one
appended with a correctly recomputed history chain, freezes the workflow."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.orchestration import engine
from modules.orchestration.models import Transition, WorkflowInstance
from tests import test_workflow_integrity as integrity
from tests.test_orchestration import current, move
from tests.test_workflow_integrity import review, with_result

p, switched_on = integrity.p, integrity.switched_on          # the same fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
OUTPUT = {"kind": "output_reference", "ref": "result-0042", "version": 2}


def review_step(p, inst):
    with tenant_transaction(p.clinic.ctx):
        return (Transition.objects.select_related("instance")
                .get(instance__public_id=inst["public_id"], to_state="clinical_reviewed"))


def replayed(p, inst):
    with tenant_transaction(p.clinic.ctx):
        return engine.replay(WorkflowInstance.objects.get(public_id=inst["public_id"]))


def test_a_review_is_signed_for_its_reviewer_and_replays_clean(p):
    inst = with_result(p)
    assert review(p, inst, OUTPUT).status_code == 200
    step = review_step(p, inst)
    [attestation] = [e for e in step.evidence if e["kind"] == "review_attestation"]
    assert attestation["signer"] == step.actor_ref and ":" in attestation["signature"]
    assert engine.review_signed(step)
    assert replayed(p, inst)["ok"]


@pytest.mark.parametrize("extra", [{"signature": "k1:" + "0" * 64}, {"signer": "someone-else"}])
def test_a_caller_cannot_send_its_own_signature(p, extra):
    inst = with_result(p)
    r = move(p, inst, "clinical_reviewed", evidence=[
        {"kind": "review_attestation", "ref": "signed-review-0001", **extra}, OUTPUT])
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["evidence"]


@pytest.mark.parametrize("change", ["no_signature", "other_signer", "other_result", "moved_time"])
def test_a_signature_that_does_not_fit_its_step_is_not_valid(p, change):
    inst = with_result(p)
    review(p, inst, OUTPUT)
    step = review_step(p, inst)
    attestation = next(e for e in step.evidence if e["kind"] == "review_attestation")
    if change == "no_signature":
        attestation.pop("signature")
    elif change == "other_signer":
        step.actor_ref = attestation["signer"] = "someone-else-0001"
    elif change == "other_result":
        next(e for e in step.evidence if e["kind"] == "output_reference")["ref"] = "result-0099"
    else:
        step.occurred_at = step.occurred_at.replace(year=step.occurred_at.year + 1)
    assert not engine.review_signed(step)


def test_an_unsigned_review_appended_with_a_good_chain_freezes_the_workflow(p):
    """What someone who can write to the database could do: append a review step and recompute
    the history chain. Only the signature, made with a key outside the database, tells."""
    inst = with_result(p)
    with tenant_transaction(p.clinic.ctx):
        row = WorkflowInstance.objects.select_related("definition").get(
            public_id=inst["public_id"])
        row.state, row.entity_version = "clinical_reviewed", row.entity_version + 1
        row.save()
        engine._append(row, "transition", "output_available", actor=row.owner_ref,
                       evidence=[{"kind": "review_attestation", "ref": "forged-review-01"},
                                 OUTPUT], now=utc_now())
    assert replayed(p, inst)["problems"] == ["unsigned_review"]
    frozen = current(p, inst)
    r = move(p, frozen, "handoff_acknowledged", version=frozen["version"])
    assert r.status_code >= 400 and r.json()["code"] == "HOLD_ACTIVE"


def test_an_automatic_move_never_makes_a_review():
    assert engine.OWNER_ONLY_TARGETS == {"clinical_reviewed", "handoff_acknowledged"}
