"""The provider times out, then delivers the message anyway (GHE-16 TC22, DEV-432): a send whose
answer never came is never repeated, so the person is not texted twice; a late delivery receipt,
matched by the signed address that names our own row, records what really happened."""
import io
import urllib.error

import pytest
from django.test import Client

from foundation.cell_context import tenant_transaction
from foundation.models import MailState, QueuedText
from foundation.texts import (
    UNCONFIRMED,
    TextOutcomeUnknown,
    circuit_state,
    queue_text,
    send_due_texts,
    twilio_signature,
)
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

NUMBER = "+447700900123"
URL = "https://api.example.co.uk/api/v1/webhooks/twilio/status"
TOKEN = "test-auth-token"


@pytest.fixture(autouse=True)
def twilio(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN = "AC1", TOKEN
    settings.TWILIO_FROM = "+447700900000"
    settings.TWILIO_STATUS_URL = URL
    settings.TEXT_PROVIDER = "twilio"


@pytest.fixture
def a_text():
    p = Practice()
    with tenant_transaction(p.clinic.ctx):
        queue_text(kind="test", to_number=NUMBER, template="update")
    return QueuedText.objects.get()


def timed_out(number, body):
    raise TextOutcomeUnknown("twilio did not answer in time")


def receipt(status, ref, sid="SM9", url=URL):
    params = {"MessageSid": sid, "MessageStatus": status, "AccountSid": "AC1"}
    address = f"{url}?ref={ref}"
    return Client().post(f"/api/v1/webhooks/twilio/status?ref={ref}", params,
                         HTTP_X_TWILIO_SIGNATURE=twilio_signature(address, params, TOKEN))


def test_a_send_that_timed_out_is_never_sent_again(a_text):
    assert send_due_texts(send=timed_out) == 0
    a_text.refresh_from_db()
    assert a_text.state == MailState.SENT and a_text.last_error == UNCONFIRMED
    assert a_text.body == "" and NUMBER not in a_text.to_number
    calls: list[str] = []

    def send(number: str, body: str) -> str:
        calls.append(number)
        return "SM1"

    send_due_texts(send=send)
    assert calls == []                                    # no second copy, ever
    assert circuit_state()["unconfirmed"] == 1
    assert circuit_state()["failures_in_a_row"] == 1      # no answer counts against the provider


def test_the_late_receipt_finds_the_text_and_records_it_was_delivered(a_text):
    send_due_texts(send=timed_out)
    assert receipt("delivered", a_text.public_id).status_code == 200
    a_text.refresh_from_db()
    assert a_text.provider_ref == "SM9" and a_text.delivery_status == "delivered"
    assert circuit_state()["unconfirmed"] == 0
    # Later receipts now match by Twilio's own id, and still only move forward.
    assert receipt("sent", "someone-else").status_code == 200
    a_text.refresh_from_db()
    assert a_text.delivery_status == "delivered"


def test_a_ref_cannot_be_used_to_claim_a_text_that_was_confirmed(a_text):
    send_due_texts(send=lambda n, b: "SM1")
    assert receipt("failed", a_text.public_id, sid="SM-forged").status_code == 200
    a_text.refresh_from_db()
    assert a_text.provider_ref == "SM1" and a_text.delivery_status == ""


def test_a_receipt_with_a_ref_but_a_bad_signature_changes_nothing(a_text):
    send_due_texts(send=timed_out)
    params = {"MessageSid": "SM9", "MessageStatus": "delivered", "AccountSid": "AC1"}
    signed_without_ref = twilio_signature(URL, params, TOKEN)   # the ref is part of what is signed
    r = Client().post(f"/api/v1/webhooks/twilio/status?ref={a_text.public_id}", params,
                      HTTP_X_TWILIO_SIGNATURE=signed_without_ref)
    assert r.status_code == 403
    a_text.refresh_from_db()
    assert a_text.provider_ref == "" and a_text.delivery_status == ""


def test_twilio_is_told_our_ref_and_a_timeout_is_an_unknown_outcome(a_text, monkeypatch):
    from foundation import texts

    seen: dict[str, str] = {}

    def urlopen(request, timeout):
        seen["body"] = request.data.decode()
        raise TimeoutError

    monkeypatch.setattr(texts.urllib.request, "urlopen", urlopen)
    send_due_texts()                                      # the real Twilio adapter
    assert f"ref%3D{a_text.public_id}" in seen["body"]    # the callback names our row
    a_text.refresh_from_db()
    assert a_text.last_error == UNCONFIRMED


def test_a_provider_that_could_not_be_reached_still_retries(a_text, monkeypatch):
    from foundation import texts

    def urlopen(request, timeout):
        raise urllib.error.URLError(ConnectionRefusedError())

    monkeypatch.setattr(texts.urllib.request, "urlopen", urlopen)
    send_due_texts()
    a_text.refresh_from_db()
    assert a_text.state == MailState.QUEUED                # never reached it: safe to try again


def test_a_twilio_error_answer_is_still_not_an_unknown_outcome(monkeypatch):
    from foundation import texts

    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 503, "busy", {},  # type: ignore[arg-type]
                                     io.BytesIO(b""))

    monkeypatch.setattr(texts.urllib.request, "urlopen", urlopen)
    with pytest.raises(texts.TextError) as e:
        texts._twilio(NUMBER, "x")
    assert not isinstance(e.value, TextOutcomeUnknown)


def test_sns_timing_out_is_an_unknown_outcome(monkeypatch):
    from foundation import aws, texts

    def urlopen(request, timeout):
        raise TimeoutError

    monkeypatch.setattr(aws, "credentials", lambda: aws.Credentials("AKID", "secret", ""))
    monkeypatch.setattr(aws, "region", lambda: "eu-west-2")
    monkeypatch.setattr(aws.urllib.request, "urlopen", urlopen)
    with pytest.raises(TextOutcomeUnknown):
        texts._sns(NUMBER, "x")
