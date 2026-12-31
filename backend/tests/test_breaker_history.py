"""Each time a circuit breaker opens or closes is kept, so on-call can see how often and how long
a provider was down (GHE-08 AT26, DEV-787). Counts and times only."""
import datetime as dt

import pytest

from foundation import breaker, texts
from foundation.models import CircuitChange

pytestmark = pytest.mark.django_db
T0 = dt.datetime(2026, 12, 31, 10, 0, tzinfo=dt.timezone.utc)


def at(minutes: int) -> dt.datetime:
    return T0 + dt.timedelta(minutes=minutes)


def trip(name: str, start: int) -> None:
    for i in range(breaker.BREAK_AFTER):
        breaker.note(name, False, at(start + i))


def test_opening_and_closing_are_each_recorded_with_how_long_it_was_down():
    trip("email", 0)                                     # opens at minute 4
    breaker.note("email", True, at(10))
    rows = breaker.history()
    assert [(r["service"], r["kind"]) for r in rows] == [("email", "closed"), ("email", "opened")]
    assert rows[1]["failures"] == 5 and rows[0]["seconds_open"] == 6 * 60


def test_failures_below_the_limit_and_good_calls_add_nothing():
    breaker.note("push", False, at(0))
    breaker.note("push", True, at(1))
    assert breaker.history() == []


def test_a_second_open_while_still_open_is_not_recorded_again():
    trip("push", 0)
    breaker.note("push", False, at(5))                   # still inside the pause: no new open
    assert [r["kind"] for r in breaker.history()] == ["opened"]


def test_the_text_breaker_is_recorded_too():
    for i in range(texts.BREAK_AFTER):
        texts._note(False, at(i))
    texts._note(True, at(9))
    rows = breaker.history()
    assert [(r["service"], r["kind"]) for r in rows] == [("texts", "closed"), ("texts", "opened")]
    assert rows[0]["seconds_open"] == 5 * 60


def test_newest_first_across_services_and_limited():
    trip("email", 0)
    trip("push", 30)
    assert [r["service"] for r in breaker.history(1)] == ["push"]
    assert len(breaker.history()) == 2


def test_only_the_newest_are_kept_per_service(monkeypatch):
    monkeypatch.setattr(breaker, "KEEP", 3)
    for k in range(4):                                   # four opens and four closes
        trip("email", k * 20)
        breaker.note("email", True, at(k * 20 + 10))
    assert CircuitChange.objects.filter(name="email").count() == 3
    assert CircuitChange.objects.filter(name="push").count() == 0
