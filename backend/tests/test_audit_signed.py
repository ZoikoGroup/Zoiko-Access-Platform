"""TC64 (DEV-623): the audit chain is signed, and still checks out after things are cancelled."""
import pytest
from django.db import connection

from foundation.cell_context import tenant_transaction
from modules.evidence import audit
from modules.evidence.models import AuditCheckpoint, AuditEvent
from tests.test_audit_checkpoint import fast, full, write
from tests.test_exchange import made, world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def point(ctx) -> AuditCheckpoint:
    with tenant_transaction(ctx):
        return AuditCheckpoint.objects.get()


def rewrite_from(ctx, seq):
    """An insider with full database access changes an event and recomputes every hash after it,
    the checkpoint's too: the chain looks whole again. They do not have our key."""
    with tenant_transaction(ctx):
        rows = list(AuditEvent.objects.order_by("chain_seq"))
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE evidence_auditevent DISABLE TRIGGER USER")
            prev = rows[seq - 2].event_hash
            for row in rows[seq - 1:]:
                if row.chain_seq == seq:
                    row.outcome = "denied"
                row.prev_hash = prev
                prev = audit.compute_hash(row)
                cursor.execute(
                    "UPDATE evidence_auditevent SET outcome = %s, prev_hash = %s, "
                    "event_hash = %s WHERE id = %s",
                    [row.outcome, row.prev_hash, prev, row.pk])
            cursor.execute("ALTER TABLE evidence_auditevent ENABLE TRIGGER USER")
            cursor.execute("UPDATE evidence_auditcheckpoint SET verified_hash = %s "
                           "WHERE tenant_id = %s", [prev, ctx.tenant_id])


def test_the_proven_point_is_signed(ctx_a):
    write(ctx_a, 3)
    assert fast(ctx_a).ok
    kept = point(ctx_a)
    assert kept.signature == audit.signature_of(ctx_a.tenant_id, 3, kept.verified_hash)


@pytest.mark.parametrize("check", [fast, full])
def test_a_chain_rewritten_to_look_whole_is_still_caught(ctx_a, check):
    write(ctx_a, 5)
    assert fast(ctx_a).ok
    rewrite_from(ctx_a, 2)
    with tenant_transaction(ctx_a):
        assert audit.verify_chain().ok                  # the hashes alone would not notice
    assert not check(ctx_a).ok


def test_the_signed_chain_checks_out_after_an_order_is_cancelled(world):  # noqa: F811
    _, clinic, lab = world
    order = made(clinic, lab)
    ctx = clinic.clinic.ctx
    assert fast(ctx).ok
    cancelled = clinic.post(f"exchange/requests/{order}/cancel", subject="ops")
    assert cancelled.status_code == 200, cancelled.content
    assert full(ctx).ok and fast(ctx).ok
    with tenant_transaction(ctx):
        actions = list(AuditEvent.objects.filter(object_ref=order)
                       .order_by("chain_seq").values_list("action", flat=True))
    assert "exchange.send" in actions and "exchange.cancel" in actions   # both are kept
