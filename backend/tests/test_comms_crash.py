"""GHE-16 TC41 (DEV-874): the communications worker crashes after the outbox write.

A crash is simulated by an exception the worker does not catch (as a killed process would stop it
mid-way), at each point between "the message is in the database" and "it is recorded as sent".
Then a fresh worker run picks up what was left. What must hold:

* nothing is lost: every message queued by a committed change is sent;
* a text is never sent twice: once handed to the provider it may have gone, so it is recorded as
  sent but unconfirmed and never resent (TC22, DEV-198);
* an email whose server already accepted it before the crash is sent once more after the claim
  expires (at least once; the body is the same and its links are single-use), and an email the
  crash stopped BEFORE the server had it is sent exactly once.
"""
import datetime as dt
from typing import Any

import pytest
from django.core import mail

from foundation import mail as mailer
from foundation import texts
from foundation.cell_context import tenant_transaction
from foundation.models import MailState, QueuedEmail, QueuedText
from foundation.timeutil import FixedClock
from tests.test_policy import World


def _note(into: list[Any], item: Any, answer: Any) -> Any:
    """Note what was handed over, then answer as the real call would."""
    into.append(item)
    return answer

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

LINK = {"link": "https://app.test/?action=verify&token=abc123"}
NUMBER = "+447700900123"
START = dt.datetime(2027, 3, 1, 9, 0, tzinfo=dt.timezone.utc)


class Crash(BaseException):
    """The process stopping: not an error the worker can catch and handle."""


@pytest.fixture(autouse=True)
def plain(settings):
    settings.PATIENT_APP_URL = "http://app.test"
    settings.ZOIKO_TEMPLATE_GATING = "off"


@pytest.fixture
def world():
    return World()


def queue_one_email(world):
    with tenant_transaction(world.ctx):           # the change commits with its message
        return mailer.queue_email(kind="verify_email", to_address="a@example.org", values=LINK)


def queue_one_text(world):
    with tenant_transaction(world.ctx):
        return texts.queue_text(kind="test", to_number=NUMBER, template="update")


def crashes(work):
    with pytest.raises(Crash):
        work()


# ------------------------------------------------------------------ email
def test_a_crash_before_any_worker_ran_loses_nothing(world):
    queue_one_email(world)
    clock = FixedClock(START)
    assert mailer.send_due(clock=clock).sent == 1 and len(mail.outbox) == 1
    assert mailer.send_due(clock=clock).sent == 0 and len(mail.outbox) == 1


def test_a_crash_while_claiming_rolls_the_claim_back(world, monkeypatch):
    queue_one_email(world)
    clock = FixedClock(START)
    real_save = QueuedEmail.save

    def dying_save(self, *args, **kwargs):
        raise Crash
    monkeypatch.setattr(QueuedEmail, "save", dying_save)
    crashes(lambda: mailer.send_due(clock=clock))
    monkeypatch.setattr(QueuedEmail, "save", real_save)
    assert QueuedEmail.objects.get().state == MailState.QUEUED      # as if never touched
    assert mailer.send_due(clock=clock).sent == 1 and len(mail.outbox) == 1


def test_a_crash_after_claiming_but_before_sending_sends_it_once_later(world, monkeypatch):
    queue_one_email(world)
    clock = FixedClock(START)

    def dying_send(self, fail_silently=False):
        raise Crash
    monkeypatch.setattr("django.core.mail.EmailMessage.send", dying_send)
    crashes(lambda: mailer.send_due(clock=clock))
    monkeypatch.undo()
    row = QueuedEmail.objects.get()
    assert row.state == MailState.SENDING and len(mail.outbox) == 0
    assert mailer.send_due(clock=clock).sent == 0                  # still claimed: left alone
    clock.advance(mailer.CLAIM_FOR + dt.timedelta(seconds=1))
    assert mailer.send_due(clock=clock).sent == 1 and len(mail.outbox) == 1
    assert QueuedEmail.objects.get().state == MailState.SENT


def test_a_crash_after_the_server_accepted_resends_once_never_more(world, monkeypatch):
    queue_one_email(world)
    clock = FixedClock(START)
    real_record = mailer._record_attempt

    def dying_record(ref, attempt_no, outcome, error=""):
        if outcome == "accepted":
            raise Crash
        return real_record(ref, attempt_no, outcome, error)
    monkeypatch.setattr(mailer, "_record_attempt", dying_record)
    crashes(lambda: mailer.send_due(clock=clock))
    monkeypatch.undo()
    assert len(mail.outbox) == 1                                     # the server had it
    clock.advance(mailer.CLAIM_FOR + dt.timedelta(seconds=1))
    assert mailer.send_due(clock=clock).sent == 1 and len(mail.outbox) == 2
    assert mail.outbox[0].body == mail.outbox[1].body                # the same message again
    clock.advance(dt.timedelta(hours=1))
    assert mailer.send_due(clock=clock).sent == 0 and len(mail.outbox) == 2


# ------------------------------------------------------------------ text
def test_a_text_queued_before_a_crash_is_sent_once(world):
    queue_one_text(world)
    calls: list[str] = []
    clock = FixedClock(START)
    assert texts.send_due_texts(clock=clock, send=lambda n, b: _note(calls, n, "SM1")) == 1
    assert texts.send_due_texts(clock=clock, send=lambda n, b: _note(calls, n, "SM2")) == 0
    assert calls == [NUMBER]


def test_a_crash_while_claiming_a_text_rolls_back(world, monkeypatch):
    queue_one_text(world)
    clock = FixedClock(START)
    calls: list[str] = []

    def dying_save(self, *args, **kwargs):
        raise Crash
    real_save = QueuedText.save
    monkeypatch.setattr(QueuedText, "save", dying_save)
    crashes(lambda: texts.send_due_texts(clock=clock, send=lambda n, b: calls.append(n)))
    monkeypatch.setattr(QueuedText, "save", real_save)
    assert QueuedText.objects.get().state == MailState.QUEUED and calls == []
    assert texts.send_due_texts(clock=clock, send=lambda n, b: _note(calls, n, "SM1")) == 1
    assert calls == [NUMBER]


@pytest.mark.parametrize("provider_had_it", [False, True])
def test_a_crash_while_handing_a_text_over_never_texts_twice(world, provider_had_it):
    queue_one_text(world)
    clock = FixedClock(START)
    calls: list[str] = []

    def dying(number, body):
        if provider_had_it:
            calls.append(number)
        raise Crash
    crashes(lambda: texts.send_due_texts(clock=clock, send=dying))
    row = QueuedText.objects.get()
    assert row.state == MailState.SENDING and row.last_error == texts.HANDED_OVER
    clock.advance(texts.CLAIM_FOR + dt.timedelta(seconds=1))
    assert texts.send_due_texts(clock=clock, send=lambda n, b: _note(calls, n, "SM9")) == 0
    row = QueuedText.objects.get()
    assert row.state == MailState.SENT and row.last_error == texts.UNCONFIRMED
    assert row.body == "" and NUMBER not in row.to_number                 # wiped and masked
    assert calls == ([NUMBER] if provider_had_it else [])                 # never twice
