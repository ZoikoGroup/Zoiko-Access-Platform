# ruff: noqa: F811  (the pytest fixture imported from test_pack_drift is named)
"""GHE-18 F-02 (DEV-733): each country pack can name the platform person who answers for it, and
the drift incident names that person, or says nobody is named."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.jurisdiction.api import drift
from modules.jurisdiction.models import PackOwner
from tests.test_pack_drift import incidents, tamper, world  # noqa: F401 - a fixture
from tests.test_packs import packs, signed, step

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def test_a_pack_starts_with_no_owner_and_support_can_name_one(world):
    pack = signed(world)
    assert packs(world)[0]["owner"] == ""
    owen = world.staff("owen", "R11")
    r = step(world, pack, "owner", "sam", owner=owen)
    assert r.status_code == 200, r.content
    done = json.loads(r.content)["pack"]
    assert done["owner_id"] == owen and done["owner"]
    assert packs(world)[0]["owner_id"] == owen
    with tenant_transaction(world.ctx):
        assert AuditEvent.objects.filter(action="jurisdiction.set_owner").count() == 1


def test_naming_again_replaces_the_owner_and_never_makes_a_second_row(world):
    pack = signed(world)
    a, b = world.staff("ann", "R11"), world.staff("bob", "R12")
    assert step(world, pack, "owner", "sam", owner=a).status_code == 200
    assert step(world, pack, "owner", "iyer", owner=b).status_code == 200
    with tenant_transaction(world.ctx):
        rows = list(PackOwner.objects.all())
    assert len(rows) == 1 and rows[0].owner_ref == b


def test_the_owner_must_be_a_known_active_login(world):
    pack = signed(world)
    for bad in ("nobody-here", ""):
        r = step(world, pack, "owner", "sam", owner=bad)
        assert r.status_code in (400, 422), r.content


def test_the_drift_incident_names_the_owner_or_says_there_is_none(world):
    pack = signed(world)
    tamper(world, pack, keep_copy=False)      # with its kept copy the worker would put it back
    assert drift.check() == 1
    assert "owner none named" in incidents(world)[0]["details"]


def test_the_drift_incident_carries_the_owners_name(world):
    pack = signed(world)
    owen = world.staff("owen", "R11")
    assert step(world, pack, "owner", "sam", owner=owen).status_code == 200
    tamper(world, pack, keep_copy=False)      # with its kept copy the worker would put it back
    with tenant_transaction(world.ctx):
        found = drift.drifted()
    assert found[0]["owner"] == owen
    assert drift.check() == 1
    assert "owner none named" not in incidents(world)[0]["details"]
