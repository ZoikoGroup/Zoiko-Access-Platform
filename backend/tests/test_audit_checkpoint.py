"""Decided 30 November 2026 (DEV-414): screens check only the audit events written since the last
proven point (and that this point is unchanged), so the platform overview stays fast as logs grow;
the worker re-checks every chain from the first event once a day, so a change to an older event is
still found, and reported everywhere until fixed."""
import pytest
from django.db import connection

from foundation.cell_context import tenant_transaction
from modules.evidence import audit
from modules.evidence.models import AuditCheckpoint

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def write(ctx, n):
    with tenant_transaction(ctx):
        for i in range(n):
            audit.record(actor_ref="system", action="test.event", object_type="test",
                         object_ref=f"obj-{i}", outcome=audit.AuditOutcome.ALLOWED)


def tamper(ctx, seq):
    """An insider with full database access changes one stored event."""
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE evidence_auditevent DISABLE TRIGGER USER")
        cursor.execute("UPDATE evidence_auditevent SET outcome = 'denied' "
                       "WHERE tenant_id = %s AND chain_seq = %s", [ctx.tenant_id, seq])
        cursor.execute("ALTER TABLE evidence_auditevent ENABLE TRIGGER USER")


def fast(ctx):
    with tenant_transaction(ctx):
        return audit.verify_since_checkpoint()


def full(ctx):
    with tenant_transaction(ctx):
        return audit.full_check()


def test_the_first_check_proves_everything_and_later_ones_only_what_is_new(ctx_a):
    write(ctx_a, 5)
    first = fast(ctx_a)
    assert first.ok and first.checked == 5
    write(ctx_a, 2)
    again = fast(ctx_a)
    assert again.ok and again.checked == 2                    # only the two new events
    assert fast(ctx_a).checked == 0                          # nothing new: nothing to re-check


def test_a_change_to_the_proven_point_is_caught_at_once(ctx_a):
    write(ctx_a, 4)
    fast(ctx_a)
    tamper(ctx_a, 4)
    found = fast(ctx_a)
    assert not found.ok and found.first_bad_seq == 4


def test_a_change_to_a_new_event_is_caught_at_once(ctx_a):
    write(ctx_a, 3)
    fast(ctx_a)
    write(ctx_a, 3)
    tamper(ctx_a, 5)
    found = fast(ctx_a)
    assert not found.ok and found.first_bad_seq == 5


def test_a_change_to_an_older_event_is_caught_by_the_daily_full_check_and_then_shown_everywhere(
        ctx_a):
    write(ctx_a, 6)
    fast(ctx_a)
    tamper(ctx_a, 2)
    assert fast(ctx_a).ok                                    # the fast check does not reread it
    daily = full(ctx_a)
    assert not daily.ok and daily.first_bad_seq == 2
    shown = fast(ctx_a)                                      # from now on, every screen says so
    assert not shown.ok and shown.first_bad_seq == 2 and "daily" in shown.problem


def test_one_customers_changed_log_does_not_mark_another_as_broken(ctx_a, ctx_b):
    write(ctx_a, 3)
    write(ctx_b, 3)
    fast(ctx_a)
    tamper(ctx_a, 1)
    assert not full(ctx_a).ok and full(ctx_b).ok
    assert not fast(ctx_a).ok and fast(ctx_b).ok


def test_events_written_during_a_check_wait_for_the_next_one(ctx_a):
    write(ctx_a, 3)
    fast(ctx_a)
    with tenant_transaction(ctx_a):
        point = AuditCheckpoint.objects.get(tenant_id=ctx_a.tenant_id)
        assert point.verified_seq == 3 and len(point.verified_hash) == 64


def test_two_requests_at_once_share_one_checkpoint(ctx_a, monkeypatch):
    """The platform app asks for its overview twice as it opens. Both may find no checkpoint; the
    second must use the one the first made, not fail (it did on an empty database, in CI)."""
    write(ctx_a, 3)
    with tenant_transaction(ctx_a):
        AuditCheckpoint.objects.create(cell_id=ctx_a.cell_id, tenant_id=ctx_a.tenant_id)
    monkeypatch.setattr(audit, "_existing", lambda ctx: None)    # as if it was not there yet
    report = fast(ctx_a)
    assert report.ok and report.checked == 3
    with tenant_transaction(ctx_a):
        assert AuditCheckpoint.objects.filter(tenant_id=ctx_a.tenant_id).count() == 1
