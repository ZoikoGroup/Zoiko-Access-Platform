"""API versions (GHE-13 T-05, DEV-149, DEV-601): an unsupported major version gets a documented,
safe answer with upgrade guidance; a deprecated one is still served but every answer says so; a
retired one gets 410 with its sunset date and successor."""
import datetime as dt
import json

import pytest
from django.test import Client

from foundation import api_versions
from foundation.api_versions import ApiVersion

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "path", ["/api/v2/health", "/api/v0/anything", "/api/v10/a/b", "/api/beta/x"])
def test_an_unknown_version_is_refused_safely_and_points_to_v1(path):
    for method in ("get", "post", "delete"):
        r = getattr(Client(), method)(path)
        assert r.status_code == 404 and r["Content-Type"] == "application/problem+json"
        assert r["X-Supported-Api-Versions"] == "v1" and "successor-version" in r["Link"]
        assert '</api/versions>; rel="deprecation"' in r["Link"]
        assert r["Cache-Control"] == "no-store"
        body = json.loads(r.content)
        assert body["code"] == "API_VERSION_UNSUPPORTED"
        assert body["supported_versions"] == ["v1"] and body["latest_version"] == "v1"
        assert body["versions_url"] == "/api/versions"
        assert path.split("/")[2] not in json.dumps(body)     # nothing echoed back


def test_an_unknown_public_version_points_to_the_public_v1():
    r = Client().get("/api/public/v7/clinics", HTTP_AUTHORIZATION="Bearer anything")
    assert r.status_code == 404 and json.loads(r.content)["code"] == "API_VERSION_UNSUPPORTED"
    assert '</api/public/v1/>; rel="successor-version"' in r["Link"]


def test_a_known_version_with_an_unknown_path_is_a_plain_not_found():
    r = Client().get("/api/v1/no-such-thing-here")
    assert r.status_code == 404 and "X-Supported-Api-Versions" not in r
    assert json.loads(r.content)["code"] == "NOT_FOUND"


def test_the_version_list_is_public_and_matches_the_table():
    r = Client().get("/api/versions")
    assert r.status_code == 200
    body = json.loads(r.content)
    assert body["latest"] == {"api": "v1", "public": "v1"}
    assert {(v["family"], v["version"], v["state"]) for v in body["versions"]} == {
        ("api", "v1", "current"), ("public", "v1", "current")}


def test_the_version_table_keeps_its_rules():
    assert api_versions.problems() == []


def _with(monkeypatch, *extra: ApiVersion) -> None:
    monkeypatch.setattr(api_versions, "VERSIONS", api_versions.VERSIONS + extra)


def test_a_retired_version_gets_410_with_its_sunset_and_successor(monkeypatch):
    _with(monkeypatch, ApiVersion("api", "v0", "retired", dt.date(2025, 1, 1),
                                  dt.date(2026, 3, 1), dt.date(2026, 9, 1), "v1"))
    r = Client().post("/api/v0/bookings", data="{}", content_type="application/json")
    assert r.status_code == 410
    body = json.loads(r.content)
    assert body["code"] == "API_VERSION_RETIRED" and body["retryable"] is False
    assert body["sunset"] == "2026-09-01" and body["successor_version"] == "v1"
    assert r["Sunset"] == "Tue, 01 Sep 2026 00:00:00 GMT"
    deprecated = dt.datetime(2026, 3, 1, tzinfo=dt.timezone.utc)
    assert r["Deprecation"] == f"@{int(deprecated.timestamp())}"
    assert '</api/v1/>; rel="successor-version"' in r["Link"]
    assert api_versions.problems() == []


def test_a_deprecated_version_is_served_with_warnings_on_every_answer(monkeypatch):
    # Pretend v1 is deprecated in favour of a v2 (not routed, but the headers only need the table).
    monkeypatch.setattr(api_versions, "VERSIONS", (
        ApiVersion("api", "v1", "deprecated", dt.date(2026, 10, 30), dt.date(2026, 12, 1),
                   dt.date(2027, 6, 1), "v2"),
        ApiVersion("api", "v2", "current", dt.date(2026, 12, 1)),
        ApiVersion("public", "v1", "current", dt.date(2026, 11, 27))))
    for path in ("/api/v1/no-such-thing-here", "/api/v1/me"):
        r = Client().get(path)
        assert r["Sunset"] == "Tue, 01 Jun 2027 00:00:00 GMT" and r["Deprecation"].startswith("@")
        assert '</api/v2/>; rel="successor-version"' in r["Link"]
    assert "Sunset" not in Client().get("/api/public/v1/clinics")
    assert "Sunset" not in Client().get("/healthz")
    assert api_versions.problems() == []


@pytest.mark.parametrize("bad, words", [
    (ApiVersion("api", "v0", "retired", dt.date(2025, 1, 1)), "needs deprecated_on"),
    (ApiVersion("api", "v0", "deprecated", dt.date(2025, 1, 1), dt.date(2026, 5, 1),
                dt.date(2026, 4, 1), "v1"), "sunset must come after"),
    (ApiVersion("api", "v0", "deprecated", dt.date(2025, 1, 1), dt.date(2026, 1, 1),
                dt.date(2026, 6, 1), "v9"), "successor must exist"),
    (ApiVersion("api", "v3", "current", dt.date(2027, 1, 1), sunset=dt.date(2028, 1, 1)),
     "a current version has no"),
    (ApiVersion("api", "v0", "deprecated", dt.date(2025, 1, 1), dt.date(2026, 3, 1),
                dt.date(2026, 8, 31), "v1"), "less than 6 months' notice"),
])
def test_a_version_table_that_breaks_the_rules_is_caught(monkeypatch, bad, words):
    _with(monkeypatch, bad)
    assert any(words in p for p in api_versions.problems())


@pytest.mark.parametrize("deprecated, earliest", [
    (dt.date(2026, 3, 1), dt.date(2026, 9, 1)),
    (dt.date(2026, 8, 31), dt.date(2027, 2, 28)),    # no 31 February: the month's last day
    (dt.date(2026, 7, 15), dt.date(2027, 1, 15)),    # across the year end
])
def test_six_months_notice_is_counted_in_calendar_months(deprecated, earliest):
    """DEV-713: partners get at least six months between deprecation and sunset."""
    assert api_versions.NOTICE_MONTHS == 6
    assert api_versions.earliest_sunset(deprecated) == earliest


def test_exactly_six_months_notice_passes(monkeypatch):
    _with(monkeypatch, ApiVersion("api", "v0", "retired", dt.date(2025, 1, 1),
                                  dt.date(2026, 3, 1), dt.date(2026, 9, 1), "v1"))
    assert api_versions.problems() == []
