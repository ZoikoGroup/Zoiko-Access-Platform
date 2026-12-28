"""GHE-08 AT02 (DEV-732): the history of a capability's marketing claim, version by version, with
who proposed, reviewed and approved each. Read-only; support and safety staff may read it."""
import json

import pytest

from tests.test_packs import call
from tests.test_purposes import approved_first, made, step, world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def history(w, capability="booking", who="sam"):
    r = call(w, "GET", f"platform/purposes/{capability}/claims", who=who)
    assert r.status_code == 200, r.content
    return json.loads(r.content)["versions"]


def test_each_version_shows_its_claim_whether_it_changed_and_who_did_what(world):  # noqa: F811
    first = made(world, marketing_claim="Helps patients find a clinic faster")
    step(world, first, "approve")
    same = made(world, marketing_claim="Helps patients find a clinic faster")
    step(world, same, "approve", "noor")
    changed = made(world, marketing_claim="Diagnoses skin conditions from a photo")
    step(world, changed, "approve", "noor")                              # first of two reviews
    step(world, changed, "approve", "iyer")                              # second: approved
    v1, v2, v3 = history(world)
    assert [v["version"] for v in (v1, v2, v3)] == [1, 2, 3]
    assert v1["changed"] is True and v2["changed"] is False and v3["changed"] is True
    assert v3["marketing_claim"] == "Diagnoses skin conditions from a photo"
    assert v3["reclassifies"] is True and v3["status"] == "approved"
    assert [s["what"] for s in v3["trail"]] == ["proposed", "first_review", "approved"]
    assert v1["status"] == "superseded" or v2["status"] == "superseded"
    assert all(s["by"] for v in (v1, v2, v3) for s in v["trail"])        # a name, never empty


def test_no_statement_means_no_history_and_an_unknown_capability_is_refused(world):  # noqa: F811
    assert history(world, "messaging") == []
    unknown = call(world, "GET", "platform/purposes/teleportation/claims", who="sam")
    assert unknown.status_code == 404


def test_the_history_is_read_only(world):  # noqa: F811
    approved_first(world)
    assert call(world, "POST", "platform/purposes/booking/claims", {}, who="sam").status_code == 405
