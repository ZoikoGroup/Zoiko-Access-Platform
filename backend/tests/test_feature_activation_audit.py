"""GHE-08 AT53 (DEV-492): a feature activation request and its approval are recorded in the cell's
own audit trail, naming the country, the features asked for and what each step switched on or off.
A feature is switched on for a country's customers only by a signed country pack."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from tests.test_packs import dev_login, full, signed, step, to_review, world  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def flags(details, prefix):
    """The features a flat audit entry names under one prefix: asks_, on_ or off_."""
    return sorted(k.removeprefix(prefix) for k, v in details.items()
                  if k.startswith(prefix) and not k.endswith("_count") and v is True)


def trail(w, pack):
    with tenant_transaction(w.ctx):
        rows = AuditEvent.objects.filter(object_ref=pack["id"]).order_by("chain_seq")
        return {e.action: (e.actor_ref, e.details, e.cell_id) for e in rows}


def test_the_request_and_each_approval_name_the_country_and_the_features(world):  # noqa: F811
    pack = signed(world)
    found = trail(world, pack)
    for action in ("jurisdiction.submitted", "jurisdiction.approved_legal",
                   "jurisdiction.approved_clinical", "jurisdiction.signed"):
        _, details, cell = found[action]
        assert (details["country"], details["revision"], details["asks_count"]) == ("GB", 1, 2)
        assert flags(details, "asks_") == ["booking", "provider_directory"], action
        assert cell == world.ctx.cell_id                  # the cell's own trail
    assert found["jurisdiction.approved_legal"][0] != found["jurisdiction.approved_clinical"][0]


def test_signing_records_what_it_switched_on_and_suspending_what_it_switched_off(world):  # noqa: F811
    pack = signed(world)
    found = trail(world, pack)
    assert flags(found["jurisdiction.signed"][1], "on_") == ["booking", "provider_directory"]
    assert found["jurisdiction.submitted"][1]["switched_on_count"] == 0  # a request alone: nothing
    assert step(world, pack, "suspend", "iyer", note="Regulator query").status_code == 200
    off = trail(world, pack)["jurisdiction.suspend"][1]
    assert flags(off, "off_") == ["booking", "provider_directory"]
    assert off["switched_on_count"] == 0


def test_a_second_pack_records_only_what_it_adds(world):  # noqa: F811
    signed(world)
    more = full(capabilities={"provider_directory": True, "booking": True, "messaging": True})
    second = to_review(world, ref="gb-messaging", manifest=more)
    step(world, second, "approve-legal", "tess")
    step(world, second, "approve-clinical", "iyer")
    assert flags(trail(world, second)["jurisdiction.signed"][1], "on_") == ["messaging"]


def test_a_rejected_request_switches_nothing_on_and_says_so(world):  # noqa: F811
    pack = to_review(world)
    assert step(world, pack, "reject", "iyer", note="Clinical evidence missing").status_code == 200
    details = trail(world, pack)["jurisdiction.reject"][1]
    assert details["switched_on_count"] == 0
    assert flags(details, "asks_") == ["booking", "provider_directory"]
