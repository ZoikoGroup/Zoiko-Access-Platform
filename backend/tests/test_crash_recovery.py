"""A crash at the worst moment loses nothing and does nothing twice (GHE-13 T-38, GHE-18 C-01).

The write and its event commit together; if the process dies before the event is sent, or after
it was sent but before that was recorded, the event still goes out, and a consumer that sees it
twice acts once."""
import pytest

from foundation.cell_context import tenant_transaction
from foundation.inbox import process_once
from foundation.models import InboxMessage, OutboxEvent, OutboxState
from foundation.outbox import relay_once
from tests.test_outbox import Crash, emit_in

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def test_a_crash_right_after_the_write_loses_nothing_and_the_effect_happens_once(ctx_a):
    emit_in(ctx_a, payload={"booking_ref": "bk_1"})          # the write and its event committed
    # The process dies before it relays anything: the event is still waiting.
    assert OutboxEvent.objects.get().state == OutboxState.PENDING

    effects: list[str] = []
    wire: list = []                                   # what reached the consumer over the wire

    def consume(event):
        """The consumer is another process: its own transaction, committed on its own."""
        with tenant_transaction(ctx_a):
            return process_once("projector", event.event_id,
                                lambda: effects.append(event.payload["booking_ref"]))

    # First relay: the event is sent, then the process dies before it is marked published.
    def send_then_die(event):
        wire.append(event)
        raise Crash

    with pytest.raises(Crash):
        relay_once(send_then_die)
    assert OutboxEvent.objects.get().state == OutboxState.PENDING
    assert consume(wire[0]) is True                   # the consumer did get it and acted

    # After the restart the same event is sent again: delivered, with no second effect.
    relay_once(wire.append)
    assert OutboxEvent.objects.get().state == OutboxState.PUBLISHED
    assert len(wire) == 2 and wire[0].event_id == wire[1].event_id
    assert consume(wire[1]) is False
    assert effects == ["bk_1"]
    with tenant_transaction(ctx_a):
        assert InboxMessage.objects.filter(consumer="projector").count() == 1


def test_an_event_that_was_never_relayed_is_delivered_after_the_restart(ctx_a):
    emit_in(ctx_a, ref="bk_1")
    emit_in(ctx_a, ref="bk_2")
    got = []
    relay_once(lambda event: got.append(event.aggregate_ref))
    assert sorted(got) == ["bk_1", "bk_2"]
    assert not OutboxEvent.objects.exclude(state=OutboxState.PUBLISHED).exists()
