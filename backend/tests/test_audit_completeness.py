# ruff: noqa: F811  (a pytest fixture imported from test_readiness is named as an argument)
"""GHE-18 E-06 (DEV-460): a privileged disclosure on record without who did it or which request
it was blocks release sign-off."""
import pytest

from foundation.cell_context import tenant_transaction
from foundation.request_context import reset_request_id, set_request_id
from modules.evidence.api import AuditOutcome, privileged_gaps, record
from tests.test_policy import World
from tests.test_readiness import dev_login, release, show, world  # noqa: F401 - fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def audit_state(rel):
    return next(q for q in rel["requirements"] if q["requirement"] == "audit_complete")


def export(clinic, actor, request_id=None):
    with tenant_transaction(clinic.ctx):
        if request_id is None:
            record(actor_ref=actor, action="data.export", object_type="person",
                   object_ref="person-0001", outcome=AuditOutcome.ALLOWED)
        else:
            token = set_request_id(request_id)
            try:
                record(actor_ref=actor, action="data.export", object_type="person",
                       object_ref="person-0001", outcome=AuditOutcome.ALLOWED)
            finally:
                reset_request_id(token)


def test_complete_entries_leave_sign_off_clear(world):
    clinic = World()
    export(clinic, "a" * 22, request_id="req-0000-0001")
    rel = release(world)
    assert audit_state(show(world, rel))["status"] == "signed"


@pytest.mark.parametrize("actor, request_id", [
    ("a" * 22, None),           # no request id: cannot be tied to the logs
    ("system", "req-0000-0002"),  # a privileged disclosure "by the system"
])
def test_an_entry_without_who_or_which_request_blocks_sign_off(world, actor, request_id):
    clinic = World()
    export(clinic, actor, request_id)
    with tenant_transaction(clinic.ctx):
        assert privileged_gaps()["events"] == 1
    rel = show(world, release(world))
    state = audit_state(rel)
    assert state["status"] == "missing" and "1 privileged audit entry" in state["reference"]
    assert "g3.audit_complete:missing" in rel["blockers"] and rel["decision"] == "no_go"
    assert "person-0001" not in state["reference"]
