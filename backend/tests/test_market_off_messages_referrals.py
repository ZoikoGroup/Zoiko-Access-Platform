"""When a market is switched off, messages and referrals already open carry on being read and
settled, and nothing new starts (GHE-04 AT-20, AT-29; DEV-688). Booking does the same
(test_pack_continuity.py)."""
import json

import pytest

from tests.test_country_deadline import set_country
from tests.test_messaging import started
from tests.test_packs import full, signed
from tests.test_platform import Platform
from tests.test_referral import Clinic2, issued

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def world():
    w = Platform()
    for subject, role in (("sam", "R11"), ("tess", "R11"), ("iyer", "R12"), ("noor", "R12")):
        w.staff(subject, role)
    return w


@pytest.fixture
def c():
    return Clinic2()


def switch_off(world, c, settings):
    """A signed pack that switches on the directory only: messaging and referrals are off."""
    manifest = full()
    manifest["capabilities"] = {"provider_directory": True}
    settings.ZOIKO_PACK_GATING = "enforce"
    set_country(world, c, "GB")
    signed(world, manifest=manifest)


def refused(r):
    return r.status_code == 403 and json.loads(r.content)["code"] == "JURISDICTION_INACTIVE"


def test_a_thread_already_open_can_still_be_read_and_closed(world, c, settings):
    thread = started(c)
    switch_off(world, c, settings)
    assert [t["id"] for t in json.loads(c.get("messages/threads", subject="pat").content)[
        "threads"]] == [thread]
    assert c.get(f"messages/threads/{thread}", subject="pat").status_code == 200
    assert c.get(f"messages/threads/{thread}", subject="ops").status_code == 200
    closed = c.post(f"messages/threads/{thread}/close", {}, subject="ops")
    assert closed.status_code == 200, closed.content


def test_nothing_new_is_written_while_messaging_is_off(world, c, settings):
    thread = started(c)
    switch_off(world, c, settings)
    new = c.post("messages/threads", {"subject": "Another question", "body": "Hello"},
                 subject="pat")
    assert refused(new)
    assert refused(c.post(f"messages/threads/{thread}/reply", {"body": "Hello"}, subject="ops"))
    assert refused(c.get("staff/clinic-notices", subject="ops"))


def test_a_referral_already_sent_can_still_be_seen_by_everyone(world, c, settings):
    made = issued(c)
    switch_off(world, c, settings)
    assert [r["id"] for r in c.sent()] == [made["id"]]
    assert [r["id"] for r in c.incoming()] == [made["id"]]
    assert [r["id"] for r in c.mine()] == [made["id"]]
    assert c.get(f"referrals/{made['id']}/stages", subject="doc").status_code == 200
    assert c.get("clinician/referral-inbox", subject="doc2").status_code == 200
    assert c.get("staff/referral-inbox", subject="ops").status_code == 200


def test_a_referral_can_still_be_received_questioned_or_declined_but_not_accepted(
        world, c, settings):
    first, second = issued(c), None
    switch_off(world, c, settings)
    received = c.post(f"referrals/{first['id']}/acknowledge", {}, subject="ops")
    assert received.status_code == 200, received.content
    assert refused(c.decide(first["id"], "accepted"))              # taking on new care
    asked = c.decide(first["id"], "needs_info", "Which side is the pain?")
    assert asked.status_code == 200, asked.content
    assert second is None


def test_a_referral_can_be_declined_while_the_market_is_off(world, c, settings):
    made = issued(c)
    switch_off(world, c, settings)
    done = c.decide(made["id"], "declined", "We cannot take this on at present")
    assert done.status_code == 200, done.content
    assert json.loads(done.content)["referral"]["state"] == "declined"


def test_no_new_referral_is_sent_while_referrals_are_off(world, c, settings):
    switch_off(world, c, settings)
    assert refused(c.refer())


def test_everything_works_while_the_market_is_on(c, settings):
    settings.ZOIKO_PACK_GATING = "enforce"
    manifest = full()
    manifest["capabilities"] = {"provider_directory": True, "messaging": True, "referrals": True}
    world = Platform()
    for subject, role in (("sam", "R11"), ("iyer", "R12"), ("noor", "R12"), ("tess", "R11")):
        world.staff(subject, role)
    set_country(world, c, "GB")
    signed(world, manifest=manifest)
    thread = started(c)
    made = issued(c)
    assert c.post(f"messages/threads/{thread}/reply", {"body": "Hello"},
                  subject="ops").status_code == 200
    assert c.decide(made["id"], "accepted").status_code == 200
