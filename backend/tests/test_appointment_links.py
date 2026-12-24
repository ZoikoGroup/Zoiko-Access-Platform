"""Appointment links (DEV-898): a reminder or confirmation carries a link that opens that one
appointment after the patient signs in. GHE-16: no health detail and no bearer secret in it;
opaque, short-lived and scoped. It grants nothing by itself."""

import datetime as dt
import json

import pytest

from foundation.ids import new_public_id
from foundation.timeutil import FixedClock, utc_now
from modules.comms import api as comms
from modules.scheduling.links import (
    LINK_LIFE,
    LinkExpired,
    appointment_link_token,
    open_appointment_link,
)
from tests.test_running_late import appointment

SAMPLE = new_public_id()
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    comms.register_subscribers()


@pytest.fixture
def web():
    from tests.test_api import Web

    w = Web()
    w.patient("pat")
    w.patient("other")
    w.staff("desk")
    return w


def open_link(web, token, subject="pat"):
    return web.post("appointment-links/open", {"token": token}, subject=subject)


# ---- the token itself
def test_a_token_names_its_booking_and_nothing_else():
    booking = SAMPLE
    token = appointment_link_token(booking)
    assert open_appointment_link(token) == booking
    assert len(token) <= 64                                     # short enough for a text message


def test_a_changed_or_made_up_token_opens_nothing():
    token = appointment_link_token(SAMPLE)
    body, key_id, digest = token[:27], token[27:-24], token[-24:]
    other = appointment_link_token(new_public_id())[:27]
    assert "." not in token                                     # a dot would look like a file
    for bad in (f"{other}{key_id}{digest}",                     # another booking, old seal
                f"{body}{key_id}{'0' * 24}",                    # a made-up seal
                f"{body}nokey{digest}",                         # a key we do not hold
                "", "x", token + "a", token[:-1]):
        with pytest.raises(Exception) as caught:
            open_appointment_link(bad)
        assert not isinstance(caught.value, LinkExpired), bad


def test_a_token_stops_working_after_14_days():
    start = utc_now()
    token = appointment_link_token(SAMPLE, clock=FixedClock(start))
    late = FixedClock(start + LINK_LIFE - dt.timedelta(minutes=1))
    assert open_appointment_link(token, clock=late)
    with pytest.raises(LinkExpired):
        open_appointment_link(token, clock=FixedClock(start + LINK_LIFE + dt.timedelta(minutes=1)))


# ---- opening it through the API
def test_the_patient_opens_their_own_appointment(web):
    booking = appointment(web, starts_in=dt.timedelta(days=1))
    r = open_link(web, appointment_link_token(booking))
    assert r.status_code == 200, r.content
    body = json.loads(r.content)
    assert body["booking"] == booking and body["person"]
    assert r["Cache-Control"] == "no-store"


def test_someone_else_with_the_link_gets_nothing(web):
    booking = appointment(web, starts_in=dt.timedelta(days=1))
    r = open_link(web, appointment_link_token(booking), subject="other")
    assert r.status_code == 403
    assert booking not in r.content.decode()


def test_a_signed_out_visitor_gets_nothing(web):
    booking = appointment(web, starts_in=dt.timedelta(days=1))
    r = web.client.post("/api/v1/appointment-links/open", data=json.dumps(
        {"token": appointment_link_token(booking)}), content_type="application/json")
    assert r.status_code == 401


def test_a_forged_link_is_not_found_and_an_old_one_says_expired(web):
    booking = appointment(web, starts_in=dt.timedelta(days=1))
    r = open_link(web, "AAAAAAAAAAAAAAAAAAAAAAAAAAAk1" + "0" * 24)
    assert r.status_code == 404 and "expired" not in r.content.decode()
    old = appointment_link_token(booking, clock=FixedClock(utc_now() - LINK_LIFE - dt.timedelta(1)))
    r = open_link(web, old)
    assert r.status_code == 404 and json.loads(r.content).get("fields") == ["expired"]


@pytest.mark.parametrize("bad", [None, 7, "x" * 121])
def test_the_token_must_be_a_short_string(web, bad):
    assert open_link(web, bad).status_code == 422


# ---- the messages carry it
def test_a_confirmation_email_carries_the_link_and_no_care_detail(web, settings):
    from foundation import dispatch
    from foundation.cell_context import tenant_transaction
    from foundation.models import QueuedEmail
    from foundation.outbox import relay_once
    from modules.trust.models import Actor, Credential

    settings.PATIENT_APP_URL = "http://patient.test"
    with tenant_transaction(web.clinic.ctx):
        actor = Actor.objects.get(subject="pat")
        Credential.objects.create(actor=actor, login="pat@example.org", password_hash="x",
                                  email="pat@example.org", email_verified_at=utc_now())
    assert web.post("my/email-notices", {"enabled": True}, subject="pat").status_code == 200
    booking = appointment(web, starts_in=dt.timedelta(days=2))
    for _ in range(4):
        relay_once(dispatch.dispatch)
    mail = QueuedEmail.objects.filter(kind="appointment_update").first()
    assert mail is not None
    link = mail.body.split("Sign in to see your appointment: ")[1].split()[0]
    assert link.startswith("http://patient.test/a/")
    assert booking not in mail.body
    assert open_link(web, link.rsplit("/", 1)[1]).status_code == 200


def test_the_text_wording_is_one_message_with_a_real_link():
    from foundation.sms_length import GSM7, measure
    from foundation.texts import TEMPLATES

    wording, gaps = TEMPLATES["appointment"]
    link = "https://app.zoikoaccess.com/a/" + appointment_link_token(
        SAMPLE)
    assert gaps["link"].match(link)
    found = measure(wording.format(link=link))
    assert found.encoding == GSM7 and found.parts == 1
