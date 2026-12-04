"""The provider refuses a message itself (GHE-16 TC23): the send fails at once and is never retried,
the provider is not blamed for it (the breaker stays shut), the refusal is counted for the
platform's operators, and nothing of the message (its text or full address) reaches a log."""
import io
import logging
import smtplib
import urllib.error

import pytest

from foundation import mail as mailer
from foundation.cell_context import tenant_transaction
from foundation.models import EmailAttempt, MailState, QueuedEmail, QueuedText
from foundation.texts import TextRejected, circuit_state, queue_text, send_due_texts
from tests.test_clinician import Practice
from tests.test_email import LINK
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

NUMBER = "+447700900123"
ADDRESS = "asha@example.org"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def a_text():
    p = Practice()
    with tenant_transaction(p.clinic.ctx):
        queue_text(kind="test", to_number=NUMBER, template="update")


def refused(number, body):
    raise TextRejected("twilio answered 400")


# ------------------------------------------------------------------ texts
def test_a_refused_text_fails_at_once_and_is_never_retried(caplog):
    a_text()
    with caplog.at_level(logging.DEBUG):
        assert send_due_texts(send=refused) == 0
    row = QueuedText.objects.get()
    assert row.state == MailState.FAILED and row.last_error == "rejected" and row.attempts == 1
    assert row.body == "" and NUMBER not in row.to_number
    calls: list[str] = []

    def send(number: str, body: str) -> str:
        calls.append(number)
        return "SM1"

    send_due_texts(send=send)
    assert calls == []                                    # nothing goes again
    state = circuit_state()
    assert state["rejected"] == 1
    assert state["breaker"] == "closed" and state["failures_in_a_row"] == 0   # not the provider
    assert NUMBER not in caplog.text and "Sign in to see it" not in caplog.text  # no number or text
    assert "refused" in caplog.text


def test_twilio_400_is_a_refusal_but_503_is_try_later(settings, monkeypatch):
    from foundation import texts

    settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN = "AC1", "tok"
    settings.TWILIO_FROM = "+447700900000"
    answer = {"code": 400}

    def urlopen(request, timeout):
        # Twilio's error answer may quote the message back: it must never be read or kept.
        raise urllib.error.HTTPError(request.full_url, answer["code"], "no", {},  # type: ignore[arg-type]
                                     io.BytesIO(b'{"message": "body: Your result is ready"}'))

    monkeypatch.setattr(texts.urllib.request, "urlopen", urlopen)
    with pytest.raises(TextRejected) as e:
        texts._twilio(NUMBER, "Your result is ready")
    assert "result" not in str(e.value)
    answer["code"] = 503
    with pytest.raises(texts.TextError) as later:
        texts._twilio(NUMBER, "x")
    assert not isinstance(later.value, TextRejected)


def test_sns_400_is_a_refusal(monkeypatch):
    from foundation import aws, texts

    def call(**_):
        raise aws.AwsError("sns answered 400")

    monkeypatch.setattr(aws, "call", call)
    monkeypatch.setattr(aws, "region", lambda: "eu-west-2")
    with pytest.raises(TextRejected):
        texts._sns(NUMBER, "x")


def test_a_text_the_provider_could_not_take_still_retries():
    a_text()
    send_due_texts(send=lambda n, b: (_ for _ in ()).throw(ConnectionError("down")))
    row = QueuedText.objects.get()
    assert row.state == MailState.QUEUED and row.last_error == "ConnectionError"


# ------------------------------------------------------------------ email
@pytest.fixture
def an_email():
    world = World()
    with tenant_transaction(world.ctx):
        mailer.queue_email(kind="verify_email", to_address=ADDRESS, values=LINK)


@pytest.mark.parametrize("error", [
    smtplib.SMTPDataError(554, b"Message rejected: content for asha@example.org"),
    smtplib.SMTPRecipientsRefused({ADDRESS: (550, b"no such user")}),
])
def test_an_email_the_server_refuses_fails_at_once(an_email, monkeypatch, caplog, error):
    def send(self, fail_silently=False):
        raise error

    monkeypatch.setattr("django.core.mail.EmailMessage.send", send)
    with caplog.at_level(logging.DEBUG):
        assert mailer.send_due().failed == 1
    row = QueuedEmail.objects.get()
    assert row.state == MailState.FAILED and row.last_error == "rejected" and row.attempts == 1
    assert row.body == "" and ADDRESS not in row.to_address
    assert EmailAttempt.objects.get().error == "rejected"
    assert mailer.send_due().failed == 0                  # never tried again
    assert mailer.mail_stats()["rejected"] == 1
    assert ADDRESS not in caplog.text and "content" not in caplog.text


def test_a_temporary_smtp_refusal_still_retries(an_email, monkeypatch):
    def send(self, fail_silently=False):
        raise smtplib.SMTPDataError(451, b"try again later")

    monkeypatch.setattr("django.core.mail.EmailMessage.send", send)
    assert mailer.send_due().retrying == 1
    assert QueuedEmail.objects.get().state == MailState.QUEUED
