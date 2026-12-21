"""DEV-481 (GHE-20 F-02): a signed country pack that no longer matches its signature switches its
features off, is named with the reason, and is announced to support once."""
import base64

import pytest

from foundation.cell_context import tenant_transaction
from modules.jurisdiction.api import drift, enabled_capabilities
from modules.jurisdiction.models import CountryPack
from modules.trust import api as trust
from tests.test_packs import signed

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

ANOTHER_KEY = base64.b64encode(bytes(range(32))).decode()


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


def drifted(world):
    with tenant_transaction(world.ctx):
        return drift.drifted(), enabled_capabilities("GB")


def incidents(world):
    with tenant_transaction(world.ctx):
        return [i for i in trust.list_incidents()
                if i["status"] == "open" and i["title"] == drift.INCIDENT_TITLE]


def test_an_untouched_signed_pack_has_not_drifted(world):
    signed(world)
    found, on = drifted(world)
    assert found == [] and "booking" in on
    assert drift.check() == 0 and incidents(world) == []


def test_a_pack_changed_after_signing_is_switched_off_named_and_announced_once(world):
    pack = signed(world)
    with tenant_transaction(world.ctx):
        row = CountryPack.objects.get(public_id=pack["id"])
        row.manifest["capabilities"]["messaging"] = True          # edited by hand after signing
        CountryPack.objects.filter(pk=row.pk).update(manifest=row.manifest)
    found, on = drifted(world)
    assert found == [{"pack": "gb-care-navigation@1", "country": "GB",
                      "owner": "", "reason": drift.CHANGED}]
    assert on == frozenset()                                       # nothing it switched on counts
    assert drift.check() == 1 and drift.check() == 1
    (incident,) = incidents(world)
    assert "gb-care-navigation@1 (GB): changed after signing" in incident["details"]


def test_a_server_with_another_signing_key_is_named_as_such(world, settings):
    signed(world)
    settings.PACK_SIGNING_KEY = ANOTHER_KEY                        # this server, another key
    found, on = drifted(world)
    assert [d["reason"] for d in found] == [drift.OTHER_KEY]
    assert on == frozenset()


# ------------------------------------------- the region's start-up check (GHE-08 AT36, DEV-489)
def pack_check():
    import io

    from django.core.management import call_command

    out = io.StringIO()
    call_command("pack_check", stdout=out)
    return out.getvalue()


def test_the_start_up_check_passes_a_first_deploy_with_no_platform_record_yet():
    assert "packs ok" in pack_check()


def test_the_start_up_check_passes_untouched_packs(world):
    signed(world)
    assert "packs ok" in pack_check()


def test_the_start_up_check_rejects_a_modified_pack_and_names_it(world):
    from django.core.management.base import CommandError

    pack = signed(world)
    with tenant_transaction(world.ctx):
        row = CountryPack.objects.get(public_id=pack["id"])
        row.manifest["capabilities"]["messaging"] = True
        CountryPack.objects.filter(pk=row.pk).update(manifest=row.manifest)
    with pytest.raises(CommandError, match="1 signed country pack"):
        pack_check()


def test_the_start_up_check_rejects_packs_signed_with_another_key(world, settings):
    import io

    from django.core.management import call_command
    from django.core.management.base import CommandError

    signed(world)
    settings.PACK_SIGNING_KEY = ANOTHER_KEY
    out = io.StringIO()
    with pytest.raises(CommandError):
        call_command("pack_check", stdout=out)
    assert "REJECTED gb-care-navigation@1 (GB): signed with another key" in out.getvalue()
    assert ANOTHER_KEY not in out.getvalue()
