"""A pack's review date is warned about ahead of time, once each (GHE-04 AT-28, DEV-604)."""
import datetime as dt

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import FixedClock, utc_now
from modules.jurisdiction.api import expiry, list_packs
from modules.trust import api as trust
from tests.test_pack_drift import world  # noqa: F401
from tests.test_packs import signed

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def review_date(world):  # noqa: F811
    with tenant_transaction(world.ctx):
        return dt.date.fromisoformat(list_packs()[0]["manifest"]["validity"]["expires_on"])


def days_before(day, days):
    noon = dt.datetime.combine(day - dt.timedelta(days), dt.time(12), tzinfo=utc_now().tzinfo)
    return FixedClock(noon)


def titles(world):  # noqa: F811
    with tenant_transaction(world.ctx):
        return sorted(i["title"] for i in trust.list_incidents()
                      if i["title"].startswith("Country pack review"))


def test_each_warning_is_raised_once_and_closing_it_does_not_bring_it_back(world):  # noqa: F811
    signed(world)
    day = review_date(world)
    assert expiry.check(days_before(day, 31)) == 0 and titles(world) == []
    assert expiry.check(days_before(day, 30)) == 1
    assert expiry.check(days_before(day, 20)) == 0
    assert expiry.check(days_before(day, 7)) == 1
    assert expiry.check(days_before(day, 0)) == 0
    assert expiry.check(days_before(day, -1)) == 1
    assert titles(world) == [
        "Country pack review date passed: gb-care-navigation revision 1",
        "Country pack review due within 30 days: gb-care-navigation revision 1",
        "Country pack review due within 7 days: gb-care-navigation revision 1"]
    with tenant_transaction(world.ctx):
        from modules.trust.models import Incident

        Incident.objects.filter(title__startswith="Country pack review").update(status="resolved")
    assert expiry.check(days_before(day, -2)) == 0


def test_the_list_says_how_many_days_are_left_and_a_suspended_pack_is_not_warned(world):  # noqa: F811
    pack = signed(world)
    day = review_date(world)
    with tenant_transaction(world.ctx):
        assert list_packs(days_before(day, 12))[0]["days_left"] == 12
    from tests.test_packs import step

    assert step(world, pack, "suspend", "iyer", note="Regulator query").status_code == 200
    with tenant_transaction(world.ctx):
        assert list_packs()[0]["days_left"] is None
    assert expiry.check(days_before(day, 5)) == 0
