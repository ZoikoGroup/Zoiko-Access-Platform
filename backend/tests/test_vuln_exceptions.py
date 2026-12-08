"""Accepting a known flaw is a signed, time-limited decision, never silent (GHE-15 B-04,
DEV-472)."""
import datetime as dt

from foundation import vuln_exceptions as vx

TODAY = dt.date(2026, 12, 8)
GOOD = {"id": "GHSA-xxxx-yyyy-zzzz", "package": "example", "signed_by": ["sam", "iyer"],
        "reason": "No fixed release yet; the affected function is never called.",
        "decided_on": "2026-12-01", "expires_on": "2027-01-15"}


def test_the_file_in_the_repository_is_valid():
    assert vx.problems(vx.load()) == []


def test_a_complete_unexpired_exception_is_honoured():
    assert vx.problems([GOOD], TODAY) == []
    assert vx.ignore_args([GOOD], TODAY) == ["--ignore-vuln", "GHSA-xxxx-yyyy-zzzz"]


def test_nothing_is_assumed_from_an_incomplete_or_expired_entry():
    bad = [
        {**GOOD, "signed_by": ["sam"]},                         # one signer
        {**GOOD, "signed_by": ["sam", "SAM"]},                  # the same person twice
        {**GOOD, "reason": "later"},                            # no real reason
        {**GOOD, "expires_on": "2027-06-01"},                   # longer than 90 days
        {**GOOD, "expires_on": "2026-12-05"},                   # already expired
        {**GOOD, "decided_on": "soon"},                         # no decision date
        {**GOOD, "package": ""},
    ]
    for entry in bad:
        assert vx.problems([entry], TODAY), entry
        assert vx.ignore_args([entry], TODAY) == [], entry


def test_the_check_command_fails_on_a_problem(monkeypatch, capsys):
    monkeypatch.setattr(vx, "load", lambda: [{**GOOD, "signed_by": []}])
    assert vx.main(["--check"]) == 1
    assert "two different people" in capsys.readouterr().out
