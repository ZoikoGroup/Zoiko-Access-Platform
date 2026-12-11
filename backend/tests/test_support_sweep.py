"""What Zoiko's own staff see across customers, and what the logs keep, never reveal a patient
(API trace T-50, DEV-596). A clinic gets a patient with a booking and a partner's lab message
carrying a name, an NHS-style number, a birth date and a critical result (all invented, and
distinctive so a leak cannot hide); a forged message and failed webhooks happen too. Then every
cross-customer screen is read by each kind of Zoiko staff, and none of it, nor any log line written
on the way, may contain any of those details. Zoiko has no separate ticket system: these screens
are what support works from."""
import json
import logging
import time

import pytest
from django.test import Client
from django.urls import get_resolver

from foundation.cell_context import tenant_transaction
from modules.integration import services
from modules.integration.models import InboundEvent
from modules.trust import api as trust
from tests.test_api import API, book
from tests.test_clinician import Practice
from tests.test_partner_events import URL, partner
from tests.test_platform import Platform
from tests.test_webhooks import Receiver, active, happen, send

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

NAME, FAMILY = "Zebedee", "Quillfeather"
NHS_NUMBER, BIRTH = "9434765919", "1937-02-29"
RESULT = "Haemoglobin 4.2 g/dL CRITICAL"
PLATFORM_ROLES = ("R04", "R10", "R11", "R12")


@pytest.fixture(autouse=True)
def dev_login(settings, monkeypatch):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    services.register_subscribers()
    monkeypatch.setattr(services, "http_post", Receiver())


def lab_message(c, delivery, secret=None):
    from modules.integration.delivery import signature_header

    raw = json.dumps({"type": "partner.lab.result_ready.v1", "data": {
        "patient": f"{NAME} {FAMILY}", "nhs_number": NHS_NUMBER, "birth_date": BIRTH,
        "result": RESULT}}, separators=(",", ":")).encode()
    header = signature_header(secret or c["secret"], c["key_id"], int(time.time()), delivery, raw)
    return Client().post(URL, raw, content_type="application/json",
                         HTTP_ZOIKO_SIGNATURE=header, HTTP_ZOIKO_DELIVERY_ID=delivery)


def a_busy_clinic():
    p = Practice()
    p.login("boss", trust.ActorType.FACILITY_USER, "R13")
    p.add_times(p.doc)
    made = book(p, p.slot_of("doc"), subject="pat").json()["booking"]
    c = partner(p)
    assert lab_message(c, "delivery-sweep-0001").status_code in (200, 202)
    assert lab_message(c, "delivery-sweep-0002", secret="0" * 64).status_code == 401  # forged
    active(p)
    happen(p, ref=made["id"])
    send(p, Receiver(status=500))                          # a delivery that fails
    return p, {made["id"], p.patient_actor, p.person}


def platform_screens() -> list[str]:
    """Every cross-customer screen that can be read without naming one record."""
    routes = set()
    for pattern in get_resolver().url_patterns:
        for inner in getattr(pattern, "url_patterns", [pattern]):
            route = str(inner.pattern)
            if route.startswith("platform/") and "<" not in route:
                routes.add(route)
    return sorted(routes)


def test_no_cross_customer_screen_or_log_line_reveals_a_patient(caplog):
    caplog.set_level(logging.DEBUG)
    clinic, refs = a_busy_clinic()
    with tenant_transaction(clinic.clinic.ctx):              # the details really are stored
        assert InboundEvent.objects.filter(body__contains=NHS_NUMBER).exists()
    secrets_ = {NAME, FAMILY, NHS_NUMBER, BIRTH, "Haemoglobin", "CRITICAL", *refs}
    zoiko = Platform()
    screens = platform_screens()
    assert len(screens) >= 20                              # the sweep really covers the screens
    read = 0
    for role in PLATFORM_ROLES:
        subject = f"staff_{role.lower()}"
        zoiko.staff(subject, role)
        for route in screens:
            r = zoiko.client.get(API + route, **zoiko.header(zoiko.tenant_public_id, subject))
            if r.status_code == 200:
                read += 1
            text = r.content.decode(errors="replace")
            leaked = sorted(s for s in secrets_ if s and s in text)
            assert not leaked, f"{route} as {role} shows {leaked}"
    assert read >= 10                                       # staff could open many of them
    logged = "\n".join(rec.getMessage() for rec in caplog.records)
    leaked = sorted(s for s in secrets_ if s and s in logged)
    assert not leaked, f"the logs show {leaked}"
