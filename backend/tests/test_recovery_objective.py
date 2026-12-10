"""A clinical capability with no approved recovery-time objective vetoes a release (GHE-15 H-09,
DEV-471)."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.safety.models import IntendedPurpose
from tests.test_packs import call
from tests.test_purposes import made, step
from tests.test_readiness import dev_login, release  # noqa: F401
from tests.test_readiness import world as world  # noqa: F401  (the fixture)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
BLOCK = "g4.recovery_objective:missing"


def blockers(w, rel):
    r = call(w, "GET", f"platform/readiness/{rel['public_id']}", who="sam")
    return json.loads(r.content)["release"]["blockers"]


def make_clinical(w, capability="diagnostics", rto=None):
    with tenant_transaction(w.ctx):
        IntendedPurpose.objects.filter(capability=capability).update(
            classification="clinical_support", rto_minutes=rto)


def test_an_administrative_capability_needs_no_objective(world):
    assert BLOCK not in blockers(world, release(world, caps=("booking",)))


def test_a_clinical_capability_without_one_vetoes_the_release(world):
    make_clinical(world)
    rel = release(world, caps=("booking", "diagnostics"))
    assert BLOCK in blockers(world, rel)
    make_clinical(world, rto=240)
    assert BLOCK not in blockers(world, rel)


def test_the_objective_is_proposed_with_the_statement_and_checked(world):
    for bad in (0, -5, 10_081, "240", True):
        r = call(world, "POST", "platform/purposes", {
            "capability": "diagnostics", "classification": "clinical_support",
            "statement": "Shows lab results to the treating doctor, decides nothing.",
            "intended_users": "Treating doctors", "rto_minutes": bad})
        assert r.status_code == 422, bad
    purpose = made(world, capability="diagnostics", classification="clinical_support",
                   rto_minutes=240, who="sam")
    assert purpose["rto_minutes"] == 240
    assert step(world, purpose, "approve").status_code == 200
