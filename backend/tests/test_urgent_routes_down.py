# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""GHE-16 TC62 (DEV-458): every urgent route down. A critical-result alert whose only route was an
email that then fails or bounces opens on the Dashboard; nothing is shown as delivered. One the
mail server takes is closed by the system."""
import pytest

from foundation import mail
from foundation.cell_context import tenant_transaction
from foundation.models import QueuedEmail
from modules.comms import api as comms
from modules.comms.exchange_alerts import settle_watched_emails
from tests.test_exchange import body, give_email
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def unreached(clinic):
    return body(clinic.get("staff/dashboard", subject="ops"))["attention"]["urgent_unreached"]


def alerted(clinic):
    give_email(clinic, clinic.doc2, "doc2@clinic.test")
    with tenant_transaction(clinic.clinic.ctx):
        assert comms.alert_critical_result(clinic.doc2, request_ref="REQ0001") == 1


def test_an_email_that_fails_for_good_opens_it_on_the_dashboard(exchange_world, monkeypatch):
    _, clinic, _ = exchange_world
    alerted(clinic)
    assert unreached(clinic) == 0                          # waiting on the email, not yet shown

    def down(*args, **kwargs):
        raise ConnectionRefusedError("mail server unreachable")

    monkeypatch.setattr("django.core.mail.EmailMessage.send", down)
    for _ in range(mail.MAX_ATTEMPTS):
        QueuedEmail.objects.filter(kind="critical_result").update(next_attempt_at=mail.utc_now())
        mail.send_due()
    assert QueuedEmail.objects.get(kind="critical_result").state == "failed"
    with tenant_transaction(clinic.clinic.ctx):
        assert settle_watched_emails() == 1
        assert settle_watched_emails() == 0
    assert unreached(clinic) == 1


def test_a_bounce_after_sending_opens_it_too(exchange_world):
    _, clinic, _ = exchange_world
    alerted(clinic)
    mail.send_due()
    sent = QueuedEmail.objects.get(kind="critical_result")
    assert sent.state == "sent"
    assert mail.record_delivery(sent.public_id, "bounced", mail.utc_now())
    with tenant_transaction(clinic.clinic.ctx):
        assert settle_watched_emails() == 1
    assert unreached(clinic) == 1


def test_an_email_the_server_took_closes_the_watch(exchange_world):
    _, clinic, _ = exchange_world
    alerted(clinic)
    mail.send_due()
    with tenant_transaction(clinic.clinic.ctx):
        assert settle_watched_emails() == 0
        from modules.comms.models import UrgentFailure

        (row,) = UrgentFailure.objects.all()
        assert row.resolved_by_ref == "system" and not row.waiting_on_email
    assert unreached(clinic) == 0
