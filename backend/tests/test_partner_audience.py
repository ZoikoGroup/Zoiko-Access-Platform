"""A partner's signature names who the message is for (API trace T-10, DEV-595): the v2 signature
signs its audience, this region's partner API ("zoiko:<cell>:partner"). A message for another
region or service is refused like every other identity failure, and a real server refuses the
older v1 signature, which names no audience."""
import json
import time

import pytest
from django.test import Client

from foundation.release_check import release_problems
from modules.integration.delivery import signature_header, signature_header_v2
from modules.integration.inbound import audience
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_partner_events import URL, body_of, partner
from tests.test_release_check import good

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def clinic():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def post_v2(c, aud, delivery="delivery-aud-0001", raw=None):
    raw = raw if raw is not None else body_of()
    header = signature_header_v2(c["secret"], c["key_id"], int(time.time()), aud, delivery, raw)
    return Client().post(URL, raw, content_type="application/json",
                         HTTP_ZOIKO_SIGNATURE=header, HTTP_ZOIKO_DELIVERY_ID=delivery)


def post_v1(c, delivery="delivery-aud-0002"):
    raw = body_of()
    header = signature_header(c["secret"], c["key_id"], int(time.time()), delivery, raw)
    return Client().post(URL, raw, content_type="application/json",
                         HTTP_ZOIKO_SIGNATURE=header, HTTP_ZOIKO_DELIVERY_ID=delivery)


def test_the_audience_names_this_region(settings):
    assert audience() == f"zoiko:{settings.ZOIKO_CELL_ID}:partner"


def test_a_message_for_this_region_is_accepted(clinic, settings):
    settings.ZOIKO_PARTNER_AUDIENCE = "required"
    c = partner(clinic)
    assert post_v2(c, audience()).status_code == 202


@pytest.mark.parametrize("aud", ["zoiko:US-EAST-01:partner", "zoiko:{cell}:billing",
                                 "someone-else", "zoiko:{cell}:partner:x"])
def test_a_message_for_another_region_or_service_is_refused(clinic, settings, aud):
    c = partner(clinic)
    r = post_v2(c, aud.format(cell=settings.ZOIKO_CELL_ID))
    assert r.status_code == 401
    assert json.loads(r.content)["code"] == "UNAUTHENTICATED"


def test_the_audience_cannot_be_swapped_after_signing(clinic, settings):
    c = partner(clinic)
    raw = body_of()
    header = signature_header_v2(c["secret"], c["key_id"], int(time.time()),
                                 "zoiko:US-EAST-01:partner", "delivery-aud-0003", raw)
    swapped = header.replace("aud=zoiko:US-EAST-01:partner", f"aud={audience()}")
    r = Client().post(URL, raw, content_type="application/json",
                      HTTP_ZOIKO_SIGNATURE=swapped, HTTP_ZOIKO_DELIVERY_ID="delivery-aud-0003")
    assert r.status_code == 401


def test_where_the_audience_is_required_the_older_signature_is_refused(clinic, settings):
    c = partner(clinic)
    settings.ZOIKO_PARTNER_AUDIENCE = "optional"
    assert post_v1(c).status_code == 202
    settings.ZOIKO_PARTNER_AUDIENCE = "required"
    assert post_v1(c, delivery="delivery-aud-0004").status_code == 401


def test_a_v1_signature_carrying_an_audience_is_malformed(clinic):
    c = partner(clinic)
    raw = body_of()
    header = signature_header(c["secret"], c["key_id"], int(time.time()), "delivery-aud-0005", raw)
    header = header.replace(",v1=", f",aud={audience()},v1=")
    r = Client().post(URL, raw, content_type="application/json",
                      HTTP_ZOIKO_SIGNATURE=header, HTTP_ZOIKO_DELIVERY_ID="delivery-aud-0005")
    assert r.status_code == 401


@pytest.mark.parametrize("value", ["optional", "off", ""])
def test_a_real_server_must_require_the_audience(value):
    assert any("ZOIKO_PARTNER_AUDIENCE" in p
               for p in release_problems(good(ZOIKO_PARTNER_AUDIENCE=value)))
    assert not any("ZOIKO_PARTNER_AUDIENCE" in p
                   for p in release_problems(good(ZOIKO_PARTNER_AUDIENCE="required")))
