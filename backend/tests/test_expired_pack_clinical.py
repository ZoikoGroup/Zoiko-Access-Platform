"""GHE-08 AT04 (DEV-496): an expired market pack blocks clinically consequential use. Starting a lab
order needs the `diagnostics` capability of a signed, current pack for the clinic's country; once
the pack's validity date has passed, the same order is refused (in production's enforce mode)."""
import datetime as dt

import pytest

from tests.test_emergency_number import set_country
from tests.test_exchange import send
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture
from tests.test_packs import dev_login, full, signed  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def gated(exchange_world, settings):  # noqa: F811
    settings.ZOIKO_PACK_GATING = "enforce"
    platform, clinic, lab = exchange_world
    for subject, role in (("sam", "R11"), ("tess", "R11"), ("iyer", "R12")):
        platform.staff(subject, role)
    assert set_country(platform, clinic, "GB").status_code == 200
    expires = (dt.date.today() + dt.timedelta(days=3)).isoformat()
    signed(platform, manifest=full(
        capabilities={"provider_directory": True, "booking": True, "diagnostics": True},
        validity={"expires_on": expires}))
    return clinic, lab


def after(monkeypatch, days):
    """Move the packs' 'today' forward; nothing else about the world changes."""
    import modules.jurisdiction.services as packs
    from foundation.timeutil import utc_now

    moved = utc_now() + dt.timedelta(days=days)
    monkeypatch.setattr(packs, "utc_now", lambda clock=None: moved)


def test_a_lab_order_runs_while_the_pack_is_current_and_stops_when_it_expires(gated, monkeypatch):
    clinic, lab = gated
    assert send(clinic, lab).status_code == 201
    after(monkeypatch, 4)                                            # the pack ran out yesterday
    refused = send(clinic, lab)
    assert refused.status_code == 403 and refused.json()["code"] == "JURISDICTION_INACTIVE"


def test_reading_what_already_exists_is_never_blocked(gated, monkeypatch):
    clinic, lab = gated
    assert send(clinic, lab).status_code == 201
    after(monkeypatch, 4)
    assert clinic.get("exchange/requests", subject="ops").status_code == 200
