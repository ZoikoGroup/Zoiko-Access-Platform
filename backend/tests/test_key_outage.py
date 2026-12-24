"""A key-service outage is noticed, reported once and shown (GHE-18 B-10, DEV-759)."""
import datetime as dt

import pytest
from django.test import Client

from foundation import crypto, key_outage
from foundation.timeutil import utc_now

T0 = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc)


@pytest.fixture(autouse=True)
def clean():
    key_outage.reset()
    key_outage._reporter.clear()
    yield
    key_outage.reset()
    key_outage._reporter.clear()


def test_no_outage_means_no_report():
    assert key_outage.status()["down"] is False
    assert key_outage.report_if_long() is False


def test_a_short_blip_is_not_reported():
    seen: list[int] = []
    key_outage.set_reporter(seen.append)
    key_outage.note(False, T0)
    assert key_outage.report_if_long(T0 + dt.timedelta(seconds=60)) is False and seen == []


def test_a_long_outage_is_reported_once_and_again_after_it_recovers():
    seen: list[int] = []
    key_outage.set_reporter(seen.append)
    key_outage.note(False, T0)
    key_outage.note(False, T0 + dt.timedelta(seconds=30))        # the start is kept
    assert key_outage.report_if_long(T0 + dt.timedelta(seconds=300)) is True
    assert seen == [300]
    assert key_outage.report_if_long(T0 + dt.timedelta(seconds=600)) is False
    key_outage.note(True)
    assert key_outage.status()["down"] is False
    key_outage.note(False, T0)
    assert key_outage.report_if_long(T0 + dt.timedelta(seconds=200)) is True


def test_a_failing_reporter_is_tried_again():
    calls = []

    def bad(n):
        calls.append(n)
        raise RuntimeError("x")

    key_outage.set_reporter(bad)
    key_outage.note(False, T0)
    assert key_outage.report_if_long(T0 + dt.timedelta(seconds=300)) is False
    assert key_outage.report_if_long(T0 + dt.timedelta(seconds=301)) is False and len(calls) == 2


@pytest.mark.django_db
def test_readyz_fails_closed_and_remembers_when_the_key_is_gone(monkeypatch):
    def broken():
        raise crypto.CryptoError("no detail")

    monkeypatch.setattr(crypto, "check_ready", broken)
    r = Client().get("/readyz")
    assert r.status_code == 503 and r.json() == {"status": "unavailable"}
    assert key_outage.status()["down"] is True
    monkeypatch.undo()
    assert Client().get("/readyz").status_code == 200
    assert key_outage.status()["down"] is False
    assert utc_now()
