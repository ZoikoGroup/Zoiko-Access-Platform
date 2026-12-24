"""GHE-18 AT-22 (DEV-878): work refused for another cell is audited here, in this cell. (A
refused webhook is audited too: test_egress.py.)"""
import json
import uuid

import pytest

from foundation import cell_context
from foundation.cell_context import CellContext, build_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence.models import AuditEvent
from modules.trust import cross_cell
from tests.test_platform import Platform


def refused_rows(world):
    with tenant_transaction(world.ctx):
        return list(AuditEvent.objects.filter(action=cross_cell.ACTION).values(
            "object_ref", "reason_code", "outcome", "details", "actor_ref"))


def refuse_elsewhere(cell="OTHER-99"):
    with pytest.raises(ZoikoError) as refused, tenant_transaction(
            CellContext(cell, uuid.uuid4())):
        pass
    assert refused.value.code == ErrorCode.POLICY_DENIED


# ------------------------------------------------------------------ counting (no database)
def test_each_refusal_is_counted_by_where_and_the_cell_claimed():
    refuse_elsewhere()
    refuse_elsewhere()
    with pytest.raises(ZoikoError):
        build_context(uuid.uuid4(), claimed_cell_id="OTHER-99")
    with pytest.raises(ZoikoError):
        build_context(uuid.uuid4(), claimed_cell_id="<script>")      # junk is never kept
    assert cell_context.pending_refused() == {
        ("transaction", "OTHER-99"): 2, ("token", "OTHER-99"): 1, ("token", "unreadable"): 1}


@pytest.mark.django_db
def test_work_for_this_cell_counts_nothing(ctx_a):
    with tenant_transaction(ctx_a):
        pass
    assert cell_context.pending_refused() == {}


def test_many_different_cells_are_summed_up_not_kept_one_by_one():
    for n in range(cell_context.MAX_KINDS + 5):
        with pytest.raises(ZoikoError):
            build_context(uuid.uuid4(), claimed_cell_id=f"CELL-{n}")
    counts = cell_context.pending_refused()
    assert len(counts) == cell_context.MAX_KINDS + 1 and counts[("token", "many")] == 5


def test_a_failing_reporter_keeps_the_refusals_for_next_time():
    def broken(counts):
        raise RuntimeError("database away")
    cell_context.set_refusal_reporter(broken)
    try:
        refuse_elsewhere()
        assert cell_context.report_refused() == 0                 # never raises
        assert cell_context.pending_refused() == {("transaction", "OTHER-99"): 1}
    finally:
        cell_context.set_refusal_reporter(cross_cell.report)


# ------------------------------------------------------------------ audited in this cell
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_refused_work_for_another_cell_is_audited_in_zoikos_own_record():
    platform = Platform()
    refuse_elsewhere()
    refuse_elsewhere()
    assert cross_cell.flush() == 2
    [row] = refused_rows(platform)
    assert row == {"object_ref": "OTHER-99", "reason_code": "transaction", "outcome": "denied",
                   "details": {"count": 2}, "actor_ref": "system"}
    assert cross_cell.flush() == 0 and len(refused_rows(platform)) == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_the_audit_survives_the_refused_work_being_rolled_back(ctx_a):
    platform = Platform()
    with pytest.raises(ZoikoError), tenant_transaction(ctx_a):
        refuse_elsewhere()                                       # inside work that fails
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    cross_cell.flush()
    assert len(refused_rows(platform)) == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_a_web_request_reports_its_own_refusals(client, settings):
    settings.DEBUG = True
    platform = Platform()
    refuse_elsewhere("OTHER-7")
    assert client.get("/healthz").status_code in (200, 503)
    [row] = refused_rows(platform)
    assert row["object_ref"] == "OTHER-7" and cell_context.pending_refused() == {}
    json.dumps(row)
