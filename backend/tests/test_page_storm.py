"""GHE-18 E-08 (DEV-461): an alert storm. Identical pages are not sent again for 15 minutes, a
raised severity always goes out, and past 20 lesser pages in 5 minutes the rest are held and
summed up in one page; a critical page is never held back."""
import datetime as dt
from typing import Any

import pytest

from foundation import paging
from foundation.timeutil import UTC, FixedClock

T0 = dt.datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


@pytest.fixture
def sent(settings, monkeypatch):
    settings.PAGER_PROVIDER = "pagerduty"
    settings.PAGERDUTY_ROUTING_KEY = "routing-key-test"
    out: list[dict[str, Any]] = []
    def send(body: dict[str, Any]) -> bool:
        out.append(body)
        return True

    monkeypatch.setattr(paging, "_send", send)
    paging.forget()
    yield out
    paging.forget()


def at(minutes):
    return FixedClock(T0 + dt.timedelta(minutes=minutes))


def test_the_same_page_is_not_repeated_for_fifteen_minutes(sent):
    for m in range(0, 15):
        paging.trigger("k-1", "Budget alert", severity="warning", clock=at(m))
    assert len(sent) == 1
    paging.trigger("k-1", "Budget alert", severity="warning", clock=at(15))
    assert len(sent) == 2


def test_a_raised_severity_goes_out_at_once(sent):
    paging.trigger("k-1", "Budget alert", severity="warning", clock=at(0))
    assert paging.trigger("k-1", "Budget alert", severity="critical", clock=at(1)) is True
    assert [b["payload"]["severity"] for b in sent] == ["warning", "critical"]


def test_a_storm_is_summed_up_and_a_critical_page_still_gets_through(sent):
    for n in range(25):
        paging.trigger(f"noise-{n}", "Minor alert", severity="warning", clock=at(0))
    assert len(sent) == paging.STORM_LIMIT and paging.storm_state()["held"] == 5
    assert paging.trigger("safety-1", "Unacknowledged incident", severity="critical",
                          clock=at(1)) is True
    assert sent[-1]["dedup_key"] == "safety-1"
    paging.trigger("noise-late", "Minor alert", severity="warning", clock=at(10))
    summary = [b for b in sent if "alert-storm" in b["dedup_key"]]
    assert len(summary) == 1 and summary[0]["payload"]["custom_details"] == {"held": 5}
    assert sent[-1]["dedup_key"] == "noise-late" and paging.storm_state()["held"] == 0


def test_resolving_lets_the_same_page_open_again(sent):
    paging.trigger("k-1", "Budget alert", clock=at(0))
    paging.resolve("k-1")
    assert paging.trigger("k-1", "Budget alert", clock=at(1)) is True
