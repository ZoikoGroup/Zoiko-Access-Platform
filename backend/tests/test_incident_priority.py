"""DEV-479 (GHE-20 G-04): several outages at once. The incident commander works patient safety
first, then data isolation (security), then the rest by severity; the one waiting longest first."""
import json

import pytest

from tests.test_incidents import incidents, listing, made, resolve

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

NOTICE = {"restoration_notice": "Customers were told service is back."}


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def platform():
    from tests.test_platform import Platform

    world = Platform()
    world.staff("sam", "R11")
    return world


def at_once(world):
    return json.loads(listing(world).content)["at_once"]


def test_open_incidents_are_ordered_safety_then_isolation_then_severity(platform):
    minor = made(platform, title="Search slow", severity="sev3")
    major = made(platform, title="Region slow", severity="sev1")
    unassessed = made(platform, title="Something odd", severity="unknown")
    leak = made(platform, title="Data seen across customers", severity="sev2", security=True)
    harm = made(platform, title="Results delayed", severity="sev2", safety_impact=True)
    rows = [r for r in incidents(platform) if r["status"] == "open"]
    assert [r["id"] for r in rows] == [harm, leak, unassessed, major, minor]
    assert [r["priority"] for r in rows] == [1, 2, 3, 3, 3]
    assert [r["priority_reason"] for r in rows[:3]] == [
        "patient_safety", "data_isolation", "severity"]
    summary = at_once(platform)
    assert summary == {"open": 5, "simultaneous": True, "first": harm,
                       "first_reason": "patient_safety"}


def test_within_a_priority_the_one_waiting_longest_comes_first(platform):
    older = made(platform, title="Key store slow", severity="sev2", security=True)
    newer = made(platform, title="Token check slow", severity="sev2", security=True)
    rows = [r for r in incidents(platform) if r["status"] == "open"]
    assert [r["id"] for r in rows] == [older, newer]


def test_one_open_incident_is_not_simultaneous_and_closed_ones_have_no_priority(platform):
    still_open = made(platform, title="Mail delayed")
    closed = made(platform, title="Texts delayed", severity="sev3")
    assert resolve(platform, closed, **NOTICE).status_code == 200
    rows = {r["id"]: r for r in incidents(platform)}
    assert rows[closed]["priority"] is None and rows[closed]["priority_reason"] == ""
    assert at_once(platform) == {"open": 1, "simultaneous": False, "first": still_open,
                                 "first_reason": "severity"}
