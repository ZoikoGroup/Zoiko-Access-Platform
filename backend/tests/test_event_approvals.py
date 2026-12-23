"""DEV-830 (T-02, the lead's answer to DEV-600): every new or changed event needs the integration
lead's approval, and the clinical safety officer's too when it is about a person. The record is
foundation/event_approvals.json; this test fails on any event without the approvals it needs."""
from __future__ import annotations

import copy
import datetime as dt

import pytest

from foundation import event_approvals, event_catalog

DAY = dt.date(2026, 12, 21)


def _with_event(monkeypatch, name: str, shape) -> None:
    monkeypatch.setattr(event_catalog, "EVENTS", {**event_catalog.EVENTS, name: shape})


def test_every_event_in_the_catalogue_has_the_approvals_it_needs():
    assert event_approvals.problems() == []


def test_the_record_names_the_lead_decision():
    assert event_approvals.load()["agreed_in"] == "DEV-830"


def test_a_new_event_about_a_person_needs_both_approvals(monkeypatch):
    _with_event(monkeypatch, "booking.noted.v1", ("booking", ("booking_ref",), ()))
    record = copy.deepcopy(event_approvals.load())
    assert any("booking.noted.v1: new or changed" in p and "safety_officer" in p
               for p in event_approvals.problems(record))
    with pytest.raises(ValueError, match="safety officer"):
        event_approvals.approve(record, "booking.noted.v1", lead="Ann Lead", on=DAY)
    record["approvals"].append({"event": "booking.noted.v1", "approved_on": DAY.isoformat(),
                                "schema_hash": event_catalog.schema_hash("booking.noted.v1"),
                                "integration_lead": "Ann Lead"})    # written by hand, one short
    assert "booking.noted.v1: approval still needs safety_officer" in \
        event_approvals.problems(record)
    record["approvals"].pop()
    event_approvals.approve(record, "booking.noted.v1", lead="Ann Lead", safety="Bo Safe", on=DAY)
    assert event_approvals.status("booking.noted.v1", record) == "approved"
    assert event_approvals.problems(record) == []


def test_an_event_not_about_a_person_needs_only_the_integration_lead(monkeypatch):
    _with_event(monkeypatch, "slot.closed.v1", ("service", ("service_ref",), ()))
    assert event_approvals.needed("slot.closed.v1") == ("integration_lead",)
    record = copy.deepcopy(event_approvals.load())
    event_approvals.approve(record, "slot.closed.v1", lead="Ann Lead", on=DAY)
    assert event_approvals.problems(record) == []


def test_an_unknown_subject_is_treated_as_about_a_person(monkeypatch):
    _with_event(monkeypatch, "thing.made.v1", ("brand_new_thing", ("thing_ref",), ()))
    assert event_approvals.needed("thing.made.v1") == ("integration_lead", "safety_officer")


def test_changing_what_an_event_carries_needs_a_new_approval(monkeypatch):
    about, always, sometimes = event_catalog.EVENTS["booking.confirmed.v1"]
    _with_event(monkeypatch, "booking.confirmed.v1", (about, always, (*sometimes, "clinic_ref")))
    record = copy.deepcopy(event_approvals.load())
    assert event_approvals.status("booking.confirmed.v1", record) == "unapproved"
    event_approvals.approve(record, "booking.confirmed.v1", lead="Ann Lead", safety="Bo Safe",
                            on=DAY)
    assert event_approvals.problems(record) == []


def test_an_approval_of_an_event_that_does_not_exist_is_caught():
    record = copy.deepcopy(event_approvals.load())
    record["approvals"].append({"event": "ghost.v1", "schema_hash": "x", "approved_on": "soon",
                                "integration_lead": "Ann Lead"})
    found = event_approvals.problems(record)
    assert "ghost.v1: approved but not in the catalogue" in found
    assert any("approved_on must be a date" in p for p in found)
    with pytest.raises(ValueError, match="not in the catalogue"):
        event_approvals.approve(record, "ghost.v1", lead="Ann Lead", on=DAY)
