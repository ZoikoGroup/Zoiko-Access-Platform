"""Rows that the spec words as a case to try (DEV-625): a partner credential used as a person, a
doctor reaching another patient, a proxy removed before opening a notice, an employer asking for
messages, and what leaves in measurements and logs."""
import json
import logging
from pathlib import Path

import pytest
from django.test import Client

from modules.comms import api as comms
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_exchange import give_profile, made, world  # noqa: F401 - a fixture
from tests.test_family import booking_for, decide, deliver, requested
from tests.test_public_api import key

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
SPEC = json.loads(
    (Path(__file__).parents[1] / "api" / "openapi.snapshot.json").read_text(encoding="utf-8"))
METRICS_TOKEN = "metrics-token-0123456789abcdef"  # noqa: S105


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def p():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def signed_in_routes():
    for path, item in SPEC["paths"].items():
        for method, op in item.items():
            if op["security"]:
                url = "/api/v1" + path
                while "{" in url:
                    url = url[:url.index("{")] + "x1" + url[url.index("}") + 1:]
                yield method, url


def test_a_partners_credential_opens_nothing_a_person_uses(p, settings):
    """AT-05: a workload credential is not a human login, on any route."""
    made_key = key(p, scopes=("catalog:read", "events:send"))
    settings.DEV_AUTH_STUB = False
    client = Client()
    bearer = f"Bearer {made_key['key_id']}:{made_key['secret']}"
    tried = 0
    for method, url in signed_in_routes():
        r = getattr(client, method)(url, HTTP_AUTHORIZATION=bearer)
        assert r.status_code in (401, 403, 404, 405), f"{method} {url} gave {r.status_code}"
        tried += 1
    assert tried > 200


def test_a_doctor_cannot_reach_a_patient_they_have_no_link_with(p):
    """TC04: the doctor's own login, another patient."""
    for path in (f"people/{p.person}/profile", f"people/{p.person}/coverage",
                 f"people/{p.person}/identity"):
        r = p.get(path, subject="doc")
        assert r.status_code in (403, 404), f"{path} gave {r.status_code}"
    for path in (f"clinician/patients/{p.person}/prescriptions",
                 f"clinician/patients/{p.person}/care-plans",
                 f"clinician/patients/{p.person}/references"):
        r = p.get(path, subject="doc")
        assert r.status_code in (403, 404), f"{path} gave {r.status_code}"


def test_a_removed_proxy_cannot_open_the_notice_already_sent(p):
    """TC10: the notice about the child exists before the guardian is removed, not after."""
    grant = requested(p)
    assert decide(p, grant["id"], "approve", verified=True).status_code == 200
    child = grant["person"]
    booked = booking_for(p, child)
    assert booked.status_code == 201
    booking = json.loads(booked.content)["booking"]["id"]
    assert p.post(f"bookings/{booking}/confirm", subject="ops").status_code == 200
    comms.register_subscribers()
    deliver()                                             # the notice goes out
    before = json.loads(p.get("notifications", subject="pat").content)["notifications"]
    about_child = [n["id"] for n in before if n["person"] == child]
    assert about_child, before                        # the notice had already been sent
    assert decide(p, grant["id"], "suspend", reason="Court order received").status_code == 200
    after = p.get("notifications", subject="pat")
    assert after.status_code == 200 and child not in after.content.decode()
    opened = p.post(f"notifications/{about_child[0]}/read", subject="pat")
    assert opened.status_code in (403, 404), opened.content


def test_an_employer_can_get_no_messages_and_there_is_no_export_of_them(p):
    """TC12: every message route refuses the employer."""
    secret = "Knee pain since Tuesday"
    sent = p.post("messages/threads", {"subject": "A question", "body": secret}, subject="pat")
    assert sent.status_code == 201, sent.content
    thread = json.loads(sent.content)["thread"]["id"]
    p.login("emp", "employer_user", "R08")
    for path in ("messages/threads", f"messages/threads/{thread}", "clinician/messages",
                 "my/export", "notifications"):
        r = p.get(path, subject="emp")
        assert secret not in r.content.decode(), path
        assert thread not in r.content.decode(), path
    exports = [path for path in SPEC["paths"] if "export" in path]
    assert exports == ["/my/export", "/staff/matches/{case_id}/export",
                       "/staff/workflows/{instance_id}/closure-export"]


def test_measurements_and_logs_carry_no_patient_detail(world, settings, caplog):  # noqa: F811
    """AT30: what leaves as telemetry after an order and a result."""
    settings.METRICS_TOKEN = METRICS_TOKEN
    _, clinic, lab = world
    caplog.set_level(logging.DEBUG)
    give_profile(clinic, name="Meenakshi Sundaram", birth="1987-03-09")
    order = made(clinic, lab, label="HIV viral load")
    done = lab.call("post", f"exchange/incoming/{order}/accept")
    assert done.status_code == 200, done.content
    assert Client().get("/metrics").status_code == 404
    scraped = Client().get("/metrics", HTTP_AUTHORIZATION=f"Bearer {METRICS_TOKEN}")
    assert scraped.status_code == 200
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for secret in ("Meenakshi", "1987-03-09", "HIV viral", clinic.person, order):
        assert secret not in scraped.content.decode(), secret
        if secret != order:                  # our own reference may be logged, never the content
            assert secret not in logged, secret
