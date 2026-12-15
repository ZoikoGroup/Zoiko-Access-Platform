"""GHE-13 T-52 (DEV-502): a partner message carrying a live key id with a wrong signature is
refused, audited, and on the fifth within 15 minutes raises one platform security incident."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.integration.inbound import FORGED_TITLE
from modules.trust import api as trust
from modules.trust.models import Incident
from tests.test_clinician import Practice
from tests.test_partner_events import body_of, partner, post, send
from tests.test_platform import Platform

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


def forge(c, n=1, start=1):
    for i in range(start, start + n):
        r = post(None, body_of(), f"forged-{i:04d}", secret="pcsec_not-the-secret",
                 key_id=c["key_id"])
        assert r.status_code == 401


def alerts(platform):
    with tenant_transaction(platform.ctx):
        return list(Incident.objects.filter(title=FORGED_TITLE).values_list("details", flat=True))


def audited(p, c):
    with tenant_transaction(p.clinic.ctx):
        return AuditEvent.objects.filter(action="integration.partner_signature_forged",
                                         object_ref=c["public_id"]).count()


def test_a_forged_signature_is_refused_and_audited_and_the_fifth_raises_one_alert(p):
    platform, c = Platform(), partner(p)
    forge(c, 4)
    assert audited(p, c) == 4 and alerts(platform) == []
    forge(c, 1, start=5)
    [details] = alerts(platform)
    assert c["key_id"] not in details and c["public_id"] not in details    # counts only
    forge(c, 3, start=6)                                                     # still the one
    assert len(alerts(platform)) == 1 and audited(p, c) == 8


def test_the_real_partner_still_gets_through(p):
    Platform()
    c = partner(p)
    forge(c, 5)
    assert send(c).status_code == 202


def test_an_unknown_key_id_is_refused_without_counting_against_anyone(p):
    platform, c = Platform(), partner(p)
    unknown = c["key_id"].rsplit(".", 1)[0] + ".notarealkey000"
    for i in range(6):
        assert post(None, body_of(), f"stray-{i:04d}", secret="x", key_id=unknown
                    ).status_code == 401
    assert audited(p, c) == 0 and alerts(platform) == []
