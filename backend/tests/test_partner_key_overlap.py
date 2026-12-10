"""GHE-13 T-14 (DEV-503): a rotated partner key's old secret works only within the overlap the
administrator approved when rotating (none by default, at most 72 hours), never after it, and never
again once the key is suspended or revoked."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.integration.models import PartnerClient
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_partner_events import body_of, partner, post

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def p():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def rotate(p, c, **body):
    return p.post(f"staff/integrations/partners/{c['public_id']}/rotate-secret", body,
                  subject="boss")


def signed_with(c, secret, delivery):
    return post(None, body_of(), delivery, secret=secret, key_id=c["key_id"]).status_code


def test_within_the_approved_overlap_both_secrets_work(p):
    c = partner(p)
    r = rotate(p, c, overlap_hours=24)
    assert r.status_code == 200, r.content
    new = json.loads(r.content)["client"]
    assert new["previous_secret_until"]
    assert signed_with(c, c["secret"], "delivery-0001") == 202              # the old one, still
    assert signed_with(c, new["secret"], "delivery-0002") == 202            # and the new one
    with tenant_transaction(p.clinic.ctx):
        event = AuditEvent.objects.get(action="integration.partner_secret_rotated")
    assert event.details == {"overlap_hours": 24}


def test_after_the_overlap_the_old_secret_is_refused(p):
    c = partner(p)
    rotate(p, c, overlap_hours=24)
    with tenant_transaction(p.clinic.ctx):
        PartnerClient.objects.filter(public_id=c["public_id"]).update(
            previous_secret_until=dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1))
    assert signed_with(c, c["secret"], "delivery-0001") == 401


def test_without_an_approved_overlap_the_old_secret_ends_at_once(p):
    c = partner(p)
    new = json.loads(rotate(p, c).content)["client"]
    assert new["previous_secret_until"] is None
    assert signed_with(c, c["secret"], "delivery-0001") == 401


@pytest.mark.parametrize("hours", [73, -1, True, "24", 1.5])
def test_the_overlap_is_a_whole_number_of_hours_up_to_72(p, hours):
    c = partner(p)
    assert rotate(p, c, overlap_hours=hours).status_code == 422
    assert signed_with(c, c["secret"], "delivery-0001") == 202              # nothing rotated


def test_suspending_the_key_ends_the_overlap_even_after_it_resumes(p):
    c = partner(p)
    new = json.loads(rotate(p, c, overlap_hours=24).content)["client"]
    base = f"staff/integrations/partners/{c['public_id']}"
    assert p.post(f"{base}/suspend", subject="boss").status_code == 200
    assert p.post(f"{base}/resume", subject="boss").status_code == 200
    assert signed_with(c, c["secret"], "delivery-0001") == 401
    assert signed_with(c, new["secret"], "delivery-0002") == 202
