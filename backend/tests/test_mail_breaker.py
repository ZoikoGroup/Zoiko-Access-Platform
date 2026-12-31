"""The circuit breaker for the mail server (GHE-08 AT26, DEV-779): after several failures in a row
nothing is sent for a while and the mail waits with its tries intact; a refused email is an answer,
not an outage; one platform incident says so, with counts only."""
import datetime as dt
import smtplib

import pytest

from foundation import mail
from foundation.cell_context import tenant_transaction
from foundation.models import MailState, ProviderCircuit, QueuedEmail
from foundation.timeutil import FixedClock, utc_now
from modules.comms import api as comms
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


class Server:
    """The mail server the test controls: "down" raises a connection error, "ok" accepts."""

    mode = "ok"
    calls = 0

    @staticmethod
    def send(message, fail_silently=False):
        Server.calls += 1
        if Server.mode == "down":
            raise ConnectionRefusedError("mail server unreachable")
        if Server.mode == "refuse":
            raise smtplib.SMTPDataError(550, b"no")
        return 1


@pytest.fixture(autouse=True)
def server(monkeypatch):
    Server.mode, Server.calls = "ok", 0
    monkeypatch.setattr(mail.EmailMessage, "send", Server.send, raising=True)


def queue(n):
    p = Practice()
    with tenant_transaction(p.clinic.ctx):
        for i in range(n):
            mail.queue_email(kind="verify_email", to_address=f"a{i}@example.org",
                             values={"link": "https://app.example/verify/abc"})


def test_the_breaker_opens_after_failures_in_a_row_and_the_rest_wait_untouched():
    queue(8)
    Server.mode = "down"
    mail.send_due(limit=20)
    state = mail.circuit_state()
    assert state["breaker"] == "open" and state["failures_in_a_row"] == mail.BREAK_AFTER
    assert Server.calls == mail.BREAK_AFTER                  # it stopped asking
    assert QueuedEmail.objects.filter(attempts=1).count() == mail.BREAK_AFTER
    untouched = QueuedEmail.objects.filter(attempts=0, state=MailState.QUEUED).count()
    assert untouched == 8 - mail.BREAK_AFTER                 # the rest kept every try


def test_while_open_nothing_is_sent_and_after_the_pause_one_good_send_closes_it():
    queue(6)
    Server.mode = "down"
    mail.send_due(limit=20)
    calls = Server.calls
    assert mail.send_due(limit=20).sent == 0 and Server.calls == calls
    later = FixedClock(utc_now() + mail.BREAK_FOR + dt.timedelta(minutes=1))
    Server.mode = "ok"
    out = mail.send_due(limit=20, clock=later)
    assert out.sent >= 1
    state = mail.circuit_state(clock=later)
    assert state["breaker"] == "closed" and state["failures_in_a_row"] == 0
    assert state["times_opened"] == 1


def test_an_email_the_server_refuses_is_an_answer_not_an_outage():
    queue(7)
    Server.mode = "refuse"
    mail.send_due(limit=20)
    state = mail.circuit_state()
    assert state["breaker"] == "closed" and state["failures_in_a_row"] == 0
    assert QueuedEmail.objects.filter(state=MailState.FAILED).count() == 7


def test_one_platform_incident_while_open_and_none_when_closed_and_no_addresses_in_it():
    from modules.trust import api as trust
    from tests.test_platform import Platform

    def open_rows():
        with tenant_transaction(world.ctx):
            return [i for i in trust.list_incidents()
                    if i["status"] == "open" and "email server" in i["title"].lower()]

    world = Platform()
    assert comms.check_email_breaker_alert() is None and open_rows() == []
    queue(6)
    Server.mode = "down"
    mail.send_due(limit=20)
    comms.check_email_breaker_alert()
    comms.check_email_breaker_alert()                          # again while still open
    (one,) = open_rows()                                        # one incident, not one per check
    assert "example.org" not in one["details"] and "waiting" in one["details"]


def test_the_state_is_counts_only():
    queue(2)
    state = mail.circuit_state()
    assert set(state) == {"breaker", "failures_in_a_row", "open_until", "times_opened", "waiting"}
    assert state["waiting"] == 2 and ProviderCircuit.objects.filter(name="email").count() == 0
