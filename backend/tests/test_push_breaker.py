"""The circuit breaker for the push service (GHE-08 AT26, DEV-780): when the push service cannot be
reached, sending pauses and the pushes wait with their tries intact; a service that turns one device
away is answering, not down; the state is counts only."""
import datetime as dt

import pytest

from foundation import breaker, push
from foundation.cell_context import tenant_transaction
from foundation.models import MailState, QueuedPush
from foundation.timeutil import FixedClock, utc_now
from tests.test_clinician import Practice
from tests.test_push import Device, dev_login  # noqa: F401 - an autouse fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def queue(n):
    p = Practice()
    device = Device()
    target = push.Target(device.endpoint, push.b64u(device.raw), push.b64u(device.auth))
    with tenant_transaction(p.clinic.ctx):
        for i in range(n):
            push.queue_push(kind="test", subscription_ref=f"sub{i}", target=target)


def down(*_):
    raise push.PushError("status 503")


def turned_away(*_):
    raise push.PushError("status 403")


def test_five_unreachable_failures_pause_pushing_and_the_rest_wait_untouched():
    queue(8)
    assert push.send_due_pushes(send=down) == 0
    state = push.circuit_state()
    assert state["breaker"] == "open" and state["failures_in_a_row"] == breaker.BREAK_AFTER
    assert QueuedPush.objects.filter(attempts=1).count() == breaker.BREAK_AFTER
    assert QueuedPush.objects.filter(attempts=0, state=MailState.QUEUED).count() == 3


def test_while_open_nothing_is_sent_and_one_good_send_after_the_pause_closes_it():
    queue(6)
    push.send_due_pushes(send=down)
    seen = []
    assert push.send_due_pushes(send=lambda *a: seen.append(a)) == 0 and seen == []
    later = FixedClock(utc_now() + breaker.BREAK_FOR + dt.timedelta(minutes=1))
    assert push.send_due_pushes(send=lambda *a: seen.append(a), clock=later) >= 1
    state = push.circuit_state(clock=later)
    assert state["breaker"] == "closed" and state["failures_in_a_row"] == 0
    assert state["times_opened"] == 1


def gone(*_):
    raise push.Gone("410")


@pytest.mark.parametrize("failure", [turned_away, gone])
def test_a_push_service_that_turns_a_device_away_is_answering_not_down(failure):
    queue(7)
    push.send_due_pushes(send=failure)
    state = push.circuit_state()
    assert state["breaker"] == "closed" and state["failures_in_a_row"] == 0


def test_a_timeout_counts_as_unreachable():
    def slow(*_):
        raise TimeoutError("no answer")

    queue(6)
    push.send_due_pushes(send=slow)
    assert push.circuit_state()["breaker"] == "open"


def test_the_state_is_counts_only():
    queue(2)
    state = push.circuit_state()
    assert set(state) == {"breaker", "failures_in_a_row", "open_until", "times_opened", "waiting"}
    assert state["waiting"] == 2
