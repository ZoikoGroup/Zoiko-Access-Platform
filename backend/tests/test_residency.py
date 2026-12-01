"""UK-only for the first release (DEV-416, LEAD DECISION 30 Nov 2026): no customer, country pack
or outgoing destination outside the allowed countries; a real server must not allow any."""
import pytest

from foundation import residency
from foundation.release_check import release_problems
from tests.test_country_deadline import p, set_country  # noqa: F401  (p is a fixture)
from tests.test_packs import call, full
from tests.test_packs import world as world  # noqa: F401  (the fixture)
from tests.test_release_check import good

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def uk_only(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.ZOIKO_DATA_COUNTRIES = "GB"


def test_the_rule(settings):
    assert residency.allowed("GB") and residency.allowed("gb")
    assert not residency.allowed("US") and not residency.allowed("")
    settings.ZOIKO_DATA_COUNTRIES = "GB, IE"
    assert residency.allowed("IE")
    settings.ZOIKO_DATA_COUNTRIES = "*"
    assert residency.allowed("US")


def test_a_customer_cannot_be_put_in_another_country(world, p):  # noqa: F811
    assert set_country(world, p, "GB").status_code == 200
    refused = set_country(world, p, "DE")
    assert refused.status_code == 422 and b"country_not_allowed" in refused.content


def test_no_country_pack_for_a_market_we_do_not_serve(world):  # noqa: F811
    refused = call(world, "POST", "platform/packs",
                   {"pack_ref": "de-care-navigation", "country": "DE",
                    "service": "care_navigation", "manifest": full()})
    assert refused.status_code == 422 and b"country_not_allowed" in refused.content


def test_a_real_server_must_not_allow_every_country():
    assert not any("ZOIKO_DATA_COUNTRIES" in x for x in release_problems(good()))
    allows_any = good(ZOIKO_DATA_COUNTRIES="*")
    assert any("ZOIKO_DATA_COUNTRIES" in x for x in release_problems(allows_any))
