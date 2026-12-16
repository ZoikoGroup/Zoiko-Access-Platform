"""Patient email and push go only to a market a signed country pack has switched on (GHE-16 TC01,
DEV-601). The development mailbox sends nothing real, so it is not checked."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.comms import subscribers
from modules.comms.contact_needs import digitally_reachable
from tests import test_text_market as base
from tests.test_email_notices import confirmed_booking, give_email, switch, updates
from tests.test_emergency_number import set_country

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

p = base.p
world = base.world
dev_login = base.dev_login


@pytest.fixture
def real_mail(settings):
    settings.MAIL_PROVIDER = "ses"               # nothing is sent: the worker does not run here


def notices(p):
    r = p.get("my/email-notices", subject="pat")
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def test_the_patient_is_told_when_emails_are_not_on_in_their_country(world, p, real_mail):
    assert notices(p)["market_open"] is False
    set_country(world, p, "GB")
    assert notices(p)["market_open"] is False
    base.messaging_pack(world)
    assert notices(p)["market_open"] is True


def test_the_development_mailbox_is_not_checked(world, p, settings):
    settings.MAIL_PROVIDER = ""
    assert notices(p)["market_open"] is True


def test_no_appointment_email_is_queued_until_the_market_is_on(world, p, real_mail):
    give_email(p)
    switch(p, True)
    confirmed_booking(p)
    assert updates() == []
    with tenant_transaction(p.clinic.ctx):
        assert digitally_reachable(p.person) is False      # so the clinic is told to reach them
    set_country(world, p, "GB")
    base.messaging_pack(world)
    with tenant_transaction(p.clinic.ctx):
        subscribers._email_the_patient(p.person, "booking_cancelled")
        assert digitally_reachable(p.person) is True
    assert len(updates()) == 1
