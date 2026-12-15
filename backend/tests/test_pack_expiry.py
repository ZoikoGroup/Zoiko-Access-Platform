"""A signed country pack whose review date is close is announced ahead of it (GHE-04 Packs AT-28,
DEV-616); on the date itself its features stop, as before."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.jurisdiction.api import enabled_capabilities, expiry
from tests.test_packs import full, packs, signed

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def world():
    from tests.test_platform import Platform

    w = Platform()
    w.staff("sam", "R11")
    w.staff("tess", "R11")
    w.staff("iyer", "R12")
    return w


def expiring_in(world, days):
    return signed(world, manifest=full(validity={"expires_on": (
        dt.date.today() + dt.timedelta(days=days)).isoformat()}))


def incidents(world):
    from modules.trust import api as trust

    with tenant_transaction(world.ctx):
        return [i for i in trust.list_incidents()
                if i["status"] == "open" and i["title"] == expiry.INCIDENT_TITLE]


def test_a_pack_a_year_away_raises_nothing(world):
    signed(world)
    assert expiry.check() == 0 and incidents(world) == []
    (shown,) = packs(world)
    assert shown["expires_soon"] is False and shown["days_left"] > 300


def test_a_pack_within_thirty_days_is_announced_once_with_its_date(world):
    expiring_in(world, 12)
    with tenant_transaction(world.ctx):
        (found,) = expiry.expiring()
    assert found["pack"] == "gb-care-navigation@1" and found["days_left"] == 12
    assert expiry.check() == 1 and expiry.check() == 1
    (incident,) = incidents(world)
    assert "gb-care-navigation@1 (GB)" in incident["details"]
    assert "12 day(s) left" in incident["details"]
    (shown,) = packs(world)
    assert shown["expires_soon"] is True and shown["days_left"] == 12


def test_the_last_day_still_counts_and_the_day_after_it_stops(world):
    expiring_in(world, 0)
    with tenant_transaction(world.ctx):
        assert [d["days_left"] for d in expiry.expiring()] == [0]
        assert "booking" in enabled_capabilities("GB")
    tomorrow = FixedClock(utc_now() + dt.timedelta(days=1))
    with tenant_transaction(world.ctx):
        assert expiry.expiring(tomorrow) == []            # expired: nothing left to warn about


def test_a_pack_is_announced_as_its_date_comes_closer(world):
    expiring_in(world, 45)
    assert expiry.check() == 0
    later = FixedClock(utc_now() + dt.timedelta(days=20))
    assert expiry.check(later) == 1
