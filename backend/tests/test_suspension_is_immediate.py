"""A suspended country pack gives nothing from the next request (GHE-04 AT-17) and comes back only
with a safety officer's clearance (GHE-18 C-10)."""
import pytest

from modules.jurisdiction import api as jurisdiction
from tests.test_packs import status_of, step, to_review
from tests.test_packs import world as world  # noqa: F401  (the fixture)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def enabled(world):
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    with tenant_transaction(trust.context_for(world.tenant_public_id)):
        return jurisdiction.enabled_capabilities("GB")


def signed(world):
    pack = to_review(world)
    assert step(world, pack, "approve-legal", "tess").status_code == 200
    assert step(world, pack, "approve-clinical", "iyer").status_code == 200
    return pack


def test_a_suspended_pack_gives_nothing_from_the_very_next_question(world):
    pack = signed(world)
    assert "booking" in enabled(world)
    assert step(world, pack, "suspend", "tess", note="Unsafe wording").status_code == 200
    assert enabled(world) == frozenset()                  # nothing remembered from before


def test_it_comes_back_only_after_a_safety_officer_clears_a_new_revision(world):
    pack = signed(world)
    assert step(world, pack, "suspend", "tess", note="Unsafe wording").status_code == 200
    # the suspended revision itself cannot be approved or switched on again
    assert step(world, pack, "approve-clinical", "noor").status_code == 409
    newer = step(world, pack, "revalidate")
    assert newer.status_code == 201 or newer.status_code == 200, newer.content
    again = newer.json()["pack"]
    assert step(world, again, "validate").status_code == 200
    assert step(world, again, "submit").status_code == 200
    assert step(world, again, "approve-legal", "tess").status_code == 200
    assert status_of(world, again) != "signed" and enabled(world) == frozenset()
    assert step(world, again, "approve-clinical", "iyer").status_code == 200
    assert "booking" in enabled(world)
