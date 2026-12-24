# ruff: noqa: F811  (pytest fixtures imported from other tests are named as arguments)
"""When sending goes wrong (DEV-587; GHE-16 TC15, TC22, TC24, TC46): a send the worker never
started is picked up again, a text it had already handed to the provider is not sent twice, and a
message to an address reported as wrong while it was being sent is never tried again."""
import datetime as dt

import pytest

from foundation import mail, push, texts
from foundation.cell_context import tenant_transaction
from foundation.models import MailState, QueuedEmail, QueuedPush, QueuedText
from foundation.timeutil import utc_now
from tests.test_email import LINK
from tests.test_email_notices import confirmed_booking
from tests.test_push import Device, turn_on
from tests.test_push import dev_login as push_settings  # noqa: F401 - a fixture
from tests.test_texts import NUMBER, p, queued  # noqa: F401 - p is a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
ADDRESS = "asha@example.org"


def crashed(model, row):
    """The worker took the message and stopped before it could say what happened."""
    model.objects.filter(pk=row.pk).update(
        state=MailState.SENDING, attempts=1, locked_until=utc_now() - dt.timedelta(minutes=1))


def queued_email(p):
    with tenant_transaction(p.clinic.ctx):
        return mail.queue_email(kind="verify_email", to_address=ADDRESS, values=LINK)


def queued_push(p):
    turn_on(p, Device())
    confirmed_booking(p)
    return QueuedPush.objects.get()


# ------------------------------------------------------------------ never finished
def test_a_text_the_worker_never_handed_over_is_picked_up_again(p):
    row = queued(p)
    crashed(QueuedText, row)
    sent = []
    assert texts.send_due_texts(send=lambda number, body: sent.append(number)) == 1
    assert sent == [NUMBER] and QueuedText.objects.get().state == MailState.SENT


def test_a_text_already_with_the_provider_when_the_worker_stopped_is_not_sent_twice(p):
    queued(p)

    def worker_stops(*_):
        raise SystemExit                          # not an Exception: nothing records the outcome

    with pytest.raises(SystemExit):
        texts.send_due_texts(send=worker_stops)
    QueuedText.objects.update(locked_until=utc_now() - dt.timedelta(minutes=1))
    assert texts.send_due_texts(send=lambda *_: pytest.fail("sent twice")) == 0
    row = QueuedText.objects.get()
    assert (row.state, row.last_error) == (MailState.SENT, texts.UNCONFIRMED)
    assert row.body == "" and row.to_number != NUMBER


def test_a_text_another_worker_is_still_sending_is_left_alone(p):
    row = queued(p)
    QueuedText.objects.filter(pk=row.pk).update(
        state=MailState.SENDING, locked_until=utc_now() + dt.timedelta(minutes=4))
    assert texts.send_due_texts(send=lambda *_: pytest.fail("sent twice")) == 0


def test_a_push_the_worker_never_finished_is_picked_up_again(push_settings, p):
    crashed(QueuedPush, queued_push(p))
    assert push.send_due_pushes(send=lambda *_: None) == 1
    assert QueuedPush.objects.get().state == MailState.SENT


# ------------------------------------------------------------------ reported while being sent
def test_a_text_to_a_number_reported_wrong_while_sending_is_never_tried_again(p):
    queued(p)

    def reported_then_fails(number, body):
        assert texts.cancel_texts_to(number) == 0          # too late to call this one back
        raise texts.TextError("provider unavailable")

    texts.send_due_texts(send=reported_then_fails)
    row = QueuedText.objects.get()
    assert row.state == MailState.CANCELLED and row.body == "" and row.to_number != NUMBER
    later = utc_now() + dt.timedelta(days=1)
    assert texts.send_due_texts(send=lambda *_: pytest.fail("resent"),
                                clock=type("C", (), {"now": lambda self: later})()) == 0


def test_a_text_not_yet_started_in_the_same_batch_is_not_sent(p):
    queued(p)
    queued(p)
    sent = []

    def first_only(number, body):
        sent.append(number)
        texts.cancel_texts_to(number)

    assert texts.send_due_texts(send=first_only) == 1
    assert len(sent) == 1
    assert sorted(QueuedText.objects.values_list("state", flat=True)) == ["cancelled", "sent"]


def test_an_email_to_an_address_reported_wrong_while_sending_is_never_tried_again(p, monkeypatch):
    queued_email(p)

    def reported_then_fails(self, fail_silently=False):
        assert mail.cancel_all_to(ADDRESS) == 0
        raise OSError("connection dropped")

    monkeypatch.setattr("django.core.mail.EmailMessage.send", reported_then_fails)
    mail.send_due()
    row = QueuedEmail.objects.get()
    assert row.state == MailState.CANCELLED and row.body == "" and row.to_address != ADDRESS


# ------------------------------------------------------------------ what cannot be undone
def test_cancelling_after_a_text_has_gone_changes_nothing(p):
    queued(p)
    assert texts.send_due_texts(send=lambda *_: "SM-1") == 1
    assert texts.cancel_texts_to(NUMBER) == 0
    assert QueuedText.objects.get().state == MailState.SENT


def test_cancelling_for_one_customer_leaves_a_shared_number_waiting_for_another(p):
    import uuid

    row = queued(p)
    assert texts.cancel_texts_to(NUMBER, tenant_id=uuid.uuid4()) == 0
    assert QueuedText.objects.get().state == MailState.QUEUED
    assert texts.cancel_texts_to(NUMBER, tenant_id=row.tenant_id) == 1
