# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""A country pack names the cells it is for, and a wrong cell mapping is refused (GHE-04 AT-09,
DEV-743). The cell a pack counts in is the deployment's own, ZOIKO_CELL_ID."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.jurisdiction import api as jurisdiction
from modules.jurisdiction import services
from modules.jurisdiction.models import CountryPack
from tests.test_packs import call, dev_login, full, make, signed, step, world  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def with_cells(cells, **over):
    manifest = full(**over)
    manifest["settings"] = {**manifest["settings"], "cells": cells}
    return manifest


def create(world, cells, ref="gb-cells"):
    return call(world, "POST", "platform/packs",
                {"pack_ref": ref, "country": "GB", "service": "care_navigation",
                 "manifest": with_cells(cells)}, "sam")


def test_a_pack_for_this_cell_is_kept_with_its_cells_in_capitals(world):
    r = create(world, ["test-01", " Other-02 "])
    assert r.status_code == 201, r.content
    stated = json.loads(r.content)["pack"]["manifest"]["settings"]["cells"]
    assert stated == ["OTHER-02", "TEST-01"]


def test_a_pack_that_leaves_out_this_cell_is_refused(world):
    r = create(world, ["OTHER-02"])
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["settings.cells"]


def test_a_draft_cannot_be_edited_to_another_cell(world):
    pack = make(world, ref="gb-cells", manifest=with_cells(["TEST-01"]))
    r = step(world, pack, "edit", manifest=with_cells(["OTHER-02"]))
    assert r.status_code == 422 and json.loads(r.content)["fields"] == ["settings.cells"]


@pytest.mark.parametrize("cells", ["TEST-01", [""], ["bad cell"], ["TEST-01", "test-01"], [1],
                                   [f"CELL-{n}" for n in range(11)]])
def test_a_badly_formed_cell_list_is_refused(world, cells):
    assert create(world, cells).status_code == 422


def test_a_pack_not_tied_to_a_cell_is_for_any_cell(world):
    pack = signed(world, ref="gb-any")
    assert "cells" not in pack["manifest"]["settings"]


def test_a_signed_pack_counts_here(world):
    signed(world, ref="gb-cells", manifest=with_cells(["TEST-01"]))
    with tenant_transaction(world.ctx):
        assert "booking" in jurisdiction.enabled_capabilities("GB")


def test_a_pack_for_other_cells_is_not_for_this_one(settings):
    assert services.for_this_cell({"settings": {}})                       # names none: any cell
    assert services.for_this_cell({"settings": {"cells": ["TEST-01", "UK-02"]}})
    assert not services.for_this_cell({"settings": {"cells": ["UK-01", "UK-02"]}})
    settings.ZOIKO_CELL_ID = "uk-02"                  # the deployment's id, whatever its case
    assert services.for_this_cell({"settings": {"cells": ["TEST-01", "UK-02"]}})


def test_a_signed_pack_counts_for_nothing_in_a_cell_it_is_not_for(world, monkeypatch):
    signed(world, ref="gb-cells", manifest=with_cells(["TEST-01"]))
    with tenant_transaction(world.ctx):
        row = CountryPack.objects.get(pack_ref="gb-cells")
    today = dt.date.today()
    monkeypatch.setattr(services.signing, "is_valid", lambda pack: True)   # only the cell is tested
    assert services._in_force(row, today)
    row.manifest = {**row.manifest, "settings": {**row.manifest["settings"], "cells": ["UK-02"]}}
    assert not services._in_force(row, today)
