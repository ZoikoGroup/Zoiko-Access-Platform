# ruff: noqa: F811  (the pytest fixture imported from test_pack_drift is named)
"""GHE-18 F-02 (DEV-726): a signed country pack changed after signing can be put back to its
approved content, from the copy kept when it was signed, and only while that copy still verifies."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.jurisdiction.api import drift, enabled_capabilities
from modules.jurisdiction.models import CountryPack, SignedPackCopy
from tests.test_pack_drift import ANOTHER_KEY, world  # noqa: F401 - a fixture
from tests.test_packs import call, signed, step

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def tamper(world, pack):
    with tenant_transaction(world.ctx):
        row = CountryPack.objects.get(public_id=pack["id"])
        row.manifest["capabilities"]["messaging"] = True
        CountryPack.objects.filter(pk=row.pk).update(manifest=row.manifest)


def on(world):
    with tenant_transaction(world.ctx):
        return enabled_capabilities("GB")


def test_a_pack_changed_after_signing_is_put_back_and_switches_its_features_on_again(world):
    pack = signed(world)
    original = pack["manifest"]
    tamper(world, pack)
    assert on(world) == frozenset()
    r = step(world, pack, "restore", "sam")
    assert r.status_code == 200, r.content
    done = json.loads(r.content)["pack"]
    assert done["manifest"] == original and done["signature"]["valid"] is True
    assert "booking" in on(world)
    with tenant_transaction(world.ctx):
        assert drift.drifted() == []
        assert AuditEvent.objects.filter(action="jurisdiction.restored_approved_version").exists()


def test_a_safety_officer_may_restore_too_and_a_pack_that_has_not_drifted_is_left_alone(world):
    pack = signed(world)
    assert step(world, pack, "restore", "sam").status_code == 409        # nothing to put back
    tamper(world, pack)
    assert step(world, pack, "restore", "iyer").status_code == 200


def test_nothing_is_restored_without_a_kept_copy_or_when_the_copy_no_longer_verifies(
        world, settings):
    pack = signed(world)
    tamper(world, pack)
    with tenant_transaction(world.ctx):
        SignedPackCopy.objects.all().delete()
    r = step(world, pack, "restore", "sam")
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["no_approved_copy"]


def test_a_copy_signed_with_another_key_is_not_trusted(world, settings):
    pack = signed(world)
    tamper(world, pack)
    settings.PACK_SIGNING_KEY = ANOTHER_KEY                              # this server, another key
    r = step(world, pack, "restore", "sam")
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["approved_copy_not_valid"]


def test_the_check_keeps_a_copy_of_a_valid_pack_signed_before_copies_were_kept(world):
    signed(world)
    with tenant_transaction(world.ctx):
        SignedPackCopy.objects.all().delete()
    assert drift.check() == 0
    with tenant_transaction(world.ctx):
        assert SignedPackCopy.objects.count() == 1


def test_only_platform_support_or_safety_staff_may_restore(world):
    pack = signed(world)
    tamper(world, pack)
    world.staff("amy", "R13")
    assert call(world, "POST", f"platform/packs/{pack['id']}/restore", {}, "amy").status_code == 403
