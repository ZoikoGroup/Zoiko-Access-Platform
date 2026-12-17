"""A secret caught by the log filter raises a security incident (GHE-20 B-05, DEV-625)."""
import json
from typing import Any

import pytest

from foundation import log_redaction
from foundation.cell_context import tenant_transaction
from modules.trust import leaked_secrets
from modules.trust.models import Incident
from tests.test_log_redaction import logged
from tests.test_platform import Platform

SECRET = "pcsec_abcDEF123456_-xyz"
TITLE = leaked_secrets.INCIDENT_TITLE


def opened(platform):
    with tenant_transaction(platform.ctx):
        return list(Incident.objects.filter(title=TITLE).values(
            "security", "safety_impact", "details", "status"))


# ------------------------------------------------------------------ counting (no database)
def test_the_filter_counts_what_it_replaced_by_kind_only():
    logged("rotated %s, then Authorization: Bearer abc123.def456-ghi789", SECRET)
    logged("something failed", exc=True)                        # password= in the exception
    caught = log_redaction.pending()       # replacements: a traceback repeats a line, so >= 1
    assert set(caught) == {"issued secret or sealed value", "bearer token", "named secret"}
    assert caught["issued secret or sealed value"] == 1 and caught["bearer token"] == 1


def test_ordinary_and_already_redacted_lines_count_nothing():
    logged("booking confirmed for 2027-07-01 09:00")
    logged("password=[redacted] was already clean")
    assert log_redaction.pending() == {}


def test_reporting_hands_the_counts_over_once():
    seen: list[Any] = []
    log_redaction.set_reporter(seen.append)
    try:
        logged("key %s", SECRET)
        assert log_redaction.report_caught() == 1
        assert log_redaction.report_caught() == 0
        assert seen == [{"issued secret or sealed value": 1}]
    finally:
        log_redaction.set_reporter(leaked_secrets.report)


def test_a_failing_reporter_keeps_the_counts_for_next_time():
    def broken(counts):
        raise RuntimeError("database away")
    log_redaction.set_reporter(broken)
    try:
        logged("key %s", SECRET)
        assert log_redaction.report_caught() == 0                 # never raises
        assert log_redaction.pending() == {"issued secret or sealed value": 1}
    finally:
        log_redaction.set_reporter(leaked_secrets.report)


# ------------------------------------------------------------------ the incident
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_a_caught_secret_opens_one_security_incident_without_the_secret():
    platform = Platform()
    logged("key %s", SECRET)
    assert leaked_secrets.flush() == 1
    [row] = opened(platform)
    assert row["security"] is True and row["safety_impact"] is False
    assert row["status"] == "open"
    assert SECRET not in row["details"] and "abcDEF" not in row["details"]
    assert "issued secret or sealed value 1" in row["details"]
    logged("again %s", SECRET)                                   # still open: no second one
    leaked_secrets.flush()
    assert len(opened(platform)) == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_a_web_request_reports_what_its_logs_caught(settings, client):
    settings.DEBUG = True
    platform = Platform()
    logged("a view logged token: abcd1234efgh by mistake")
    assert client.get("/healthz").status_code in (200, 503)
    [row] = opened(platform)
    assert "named secret 1" in row["details"] and "abcd1234" not in row["details"]
    assert log_redaction.pending() == {}
    json.dumps(row)                                              # plain data only


def test_nothing_is_reported_when_nothing_was_caught():
    assert log_redaction.report_caught() == 0
