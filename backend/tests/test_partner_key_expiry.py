"""GHE-13 T-53 (DEV-457): a partner key's secret runs out; then it is refused with a stable reason
until rotated, and the clinic's administrators are told before and when it runs out."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.integration import key_expiry
from modules.integration.models import PartnerClient
from modules.trust import api as trust
from tests.test_exchange import give_email, mails
from tests.test_public_api import get, key

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.ZOIKO_PACK_GATING = "report"
    settings.PARTNER_SECRET_DAYS = 30


@pytest.fixture
def p():
    from tests.test_clinician import Practice

    practice = Practice()
    practice.boss_id = practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def ends_at(p, made, when=None):
    with tenant_transaction(p.clinic.ctx):
        row = PartnerClient.objects.get(public_id=made["public_id"])
        if when is not None:
            row.secret_expires_at = when
            row.save(update_fields=["secret_expires_at"])
        return row.secret_expires_at


def test_a_new_secret_runs_out_after_the_set_term(p):
    made = key(p)
    ends = ends_at(p, made)
    assert abs((ends - utc_now() - dt.timedelta(days=30)).total_seconds()) < 60
    assert get("ping", made).status_code == 200


def test_an_expired_key_is_refused_with_its_reason_until_it_is_rotated(p):
    made = key(p)
    ends_at(p, made, utc_now() - dt.timedelta(minutes=1))
    r = get("ping", made)
    assert r.status_code == 401 and "credential_expired" in r.content.decode()
    wrong = get("ping", {**made, "secret": "pcsec_wrong"})          # a stranger learns nothing more
    assert wrong.status_code == 401 and "credential_expired" not in wrong.content.decode()
    r = p.post(f"staff/integrations/partners/{made['public_id']}/rotate-secret", {}, subject="boss")
    assert r.status_code == 200, r.content
    fresh = json.loads(r.content)["client"]
    assert fresh["secret_expires_at"]
    assert get("ping", {**made, "secret": fresh["secret"]}).status_code == 200


def test_administrators_are_warned_once_before_and_told_once_after(p):
    give_email(p, p.boss_id, "boss@clinic.test")
    made = key(p)
    ends = utc_now() + dt.timedelta(days=5)
    ends_at(p, made, ends)
    with tenant_transaction(p.clinic.ctx):
        assert key_expiry.check_expiry() == 1
        assert key_expiry.check_expiry() == 0                     # once
        assert key_expiry.check_expiry(FixedClock(ends + dt.timedelta(hours=1))) == 1
        assert key_expiry.check_expiry(FixedClock(ends + dt.timedelta(hours=2))) == 0
    sent = mails("partner_key_expiry")
    assert [m.to_address for m in sent] == ["boss@clinic.test", "boss@clinic.test"]
    assert "runs out" in sent[0].subject and "ran out" in sent[1].subject
