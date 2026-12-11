# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""HL7 v2 acknowledgements are transport receipts only (GHE-13 T-26, DEV-603).

Zoiko's acknowledgement of a lab's result says the message arrived and was stored (CA), never that
anyone accepted it clinically: the result still waits for a doctor's review. An acknowledgement a
lab sends Zoiko is recorded and changes no order, result or review, whatever its code."""
import datetime as dt
import time

import pytest
from django.test import Client

from foundation.models import OutboxEvent
from modules.integration import hl7
from modules.integration.delivery import signature_header
from tests.test_exchange import (
    _fhir_partner,
    _for_this_patient,
    accepted,
    body,
    give_email,
    world,  # noqa: F401 - a fixture
)
from tests.test_hl7 import oru

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

NOW = dt.datetime(2026, 12, 11, 10, 0, tzinfo=dt.timezone.utc)


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def post(sender, text, delivery, hl7_answer=True, secret=None):
    raw = text.encode()
    header = signature_header(secret or sender["secret"], sender["key_id"], int(time.time()),
                              delivery, raw)
    accept = hl7.ACK_MEDIA_TYPE if hl7_answer else "application/json"
    return Client().post("/api/v1/hl7", raw, content_type=hl7.ACK_MEDIA_TYPE, HTTP_ACCEPT=accept,
                         HTTP_ZOIKO_SIGNATURE=header, HTTP_ZOIKO_DELIVERY_ID=delivery)


def segments(r):
    return {s.split("|")[0]: s.split("|") for s in r.content.decode().split("\r") if s}


def row(clinic, request_id):
    rows = body(clinic.get("exchange/requests", subject="doc"))["requests"]
    return next(x for x in rows if x["id"] == request_id)


# ------------------------------------------------------------------ the message itself
def test_an_acknowledgement_is_a_commit_accept_naming_the_message_and_nothing_else():
    text = oru(placer="abc_def")
    got = hl7.ack(text, hl7.COMMIT_ACCEPT, "ZK1", NOW).split("\r")
    msh, msa = got[0].split("|"), got[1].split("|")
    assert msh[2:6] == ["ZOIKO", "CLINIC", "LABSYS", "LAB"]        # sender and receiver swap
    assert msh[8] == "ACK^R01^ACK" and msh[9] == "ZK1" and msh[11] == "2.5.1"
    assert msa[:3] == ["MSA", "CA", "MSG0001"] and "Not reviewed by a clinician" in msa[3]
    assert "Testperson" not in "\r".join(got) and "999999" not in "\r".join(got)


def test_zoiko_never_acknowledges_clinically():
    for code in ("AA", "AE", "AR", "XX"):
        with pytest.raises(ValueError):
            hl7.ack(oru(), code, "ZK1", NOW)
    assert {hl7.commit_code(s) for s in (200, 202)} == {"CA"}
    assert {hl7.commit_code(s) for s in (429, 500, 503)} == {"CE"}
    assert {hl7.commit_code(s) for s in (409, 413, 422)} == {"CR"}


def test_an_unreadable_message_still_gets_a_clean_acknowledgement():
    got = hl7.ack("not hl7 at all|AA|", hl7.COMMIT_ERROR, "ZK|2\r", NOW).split("\r")
    assert got[0].split("|")[8:10] == ["ACK", "ZK2"] and got[1].startswith("MSA|CE||")


# ------------------------------------------------------------------ through the real door
def test_a_result_is_acknowledged_as_received_and_still_waits_for_the_doctor(world):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    give_email(clinic, clinic.desk, "desk@clinic.test")
    request_id = accepted(clinic, lab)
    r = post(sender, _for_this_patient(oru(placer=request_id)), "hl7-ack-0001")
    assert r.status_code == 202 and r["Content-Type"] == hl7.ACK_MEDIA_TYPE
    assert segments(r)["MSA"][1:3] == ["CA", "MSG0001"]
    shown = row(clinic, request_id)
    assert shown["state"] == "result_available" and shown["reviewed_at"] is None
    # The same delivery again: received again, nothing new.
    again = post(sender, _for_this_patient(oru(placer=request_id)), "hl7-ack-0001")
    assert segments(again)["MSA"][1] == "CA"
    assert row(clinic, request_id)["reviewed_at"] is None


def test_a_held_message_is_acknowledged_as_received_too(world):
    sender = _fhir_partner(world)
    r = post(sender, oru(placer="no-such-order"), "hl7-ack-0002")
    assert r.status_code == 202 and segments(r)["MSA"][1] == "CA"


def test_json_stays_the_answer_unless_hl7_is_asked_for(world):
    sender = _fhir_partner(world)
    r = post(sender, oru(placer="no-such-order"), "hl7-ack-0003", hl7_answer=False)
    assert r["Content-Type"] == "application/json" and r.json()["received"] is True


def test_a_forged_message_gets_no_acknowledgement(world):
    sender = _fhir_partner(world)
    r = post(sender, oru(), "hl7-ack-0004", secret="0" * 64)
    assert r.status_code == 401 and hl7.ACK_MEDIA_TYPE not in r["Content-Type"]
    assert "MSA" not in r.content.decode()


@pytest.mark.parametrize("code", ["AA", "CA", "AE", "AR"])
def test_a_labs_acknowledgement_changes_no_order_result_or_review(world, code):
    _, clinic, lab = world
    sender = _fhir_partner(world)
    request_id = accepted(clinic, lab)
    before = row(clinic, request_id)
    events = OutboxEvent.objects.count()
    text = "\r".join([r"MSH|^~\&|LABSYS|LAB|ZOIKO|CLINIC|20261211||ACK^O21^ACK|A1|P|2.5.1",
                      f"MSA|{code}|{request_id}|Accepted by the laboratory"])
    r = post(sender, text, f"hl7-ack-in-{code}", hl7_answer=False)
    assert r.status_code == 202, r.content
    assert r.json()["acknowledgement"] is True and r.json()["clinical_effect"] == "none"
    assert row(clinic, request_id) == before
    assert OutboxEvent.objects.count() == events
