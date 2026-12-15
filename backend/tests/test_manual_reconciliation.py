# ruff: noqa: F811  (pytest fixtures imported from test_console are named as arguments)
"""T-63 (DEV-608): settling a partner operation by hand cannot fabricate an attestation or erase
the ambiguity it came from.

A person must say how they checked; the note may not carry a patient identifier. The record keeps
what was uncertain before (unknown, gave up, held), shows it as a person's word and never as the
partner's, and the chained history keeps every earlier step. Nothing clinical follows from it.
"""
import pytest

from tests.test_console import c, dev_login, partner  # noqa: F401 - fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def _settle(c, op, **body):
    return c.post(f"staff/connector/{op['public_id']}/resolve", body, subject="desk")


def test_settling_needs_a_note_of_how_it_was_checked(c):
    lost = c.operation("timeout")
    c.work()
    for body in ({"outcome": "confirmed"}, {"outcome": "confirmed", "note": "  "},
                 {"outcome": "confirmed", "note": "ok"}):
        r = _settle(c, lost, **body)
        assert r.status_code == 422 and c.json(r)["fields"] == ["note"], body
    assert c.state(lost) == "unknown"                              # nothing changed


def test_a_note_with_an_nhs_number_is_refused(c):
    lost = c.operation("timeout")
    c.work()
    r = _settle(c, lost, outcome="confirmed", note="Phoned about patient 943 476 5919")
    assert r.status_code == 422 and c.json(r)["fields"] == ["note"]
    assert c.state(lost) == "unknown"


def test_the_settlement_keeps_the_doubt_and_never_reads_as_the_partners_word(c):
    lost = c.operation("timeout")
    c.work()
    r = _settle(c, lost, outcome="confirmed", note="Phoned the partner desk, ref 4471")
    assert r.status_code == 200, r.content
    op = c.json(r)["operation"]
    assert op["state"] == "confirmed" and op["source_confirmed"] is False
    assert op["settled_by_person"] is True and op["settled_from"] == "unknown"
    assert op["resolution_note"] == "Phoned the partner desk, ref 4471"
    page = c.json(c.get("staff/connector", "desk"))
    (recent,) = [o for o in page["recent"] if o["public_id"] == lost["public_id"]]
    assert recent["settled_by_person"] is True and recent["settled_from"] == "unknown"
    history = c.json(c.get(f"staff/connector/{lost['public_id']}/history", "desk"))["history"]
    steps = [e["event_type"] for e in history["events"]]
    assert history["chain_ok"] is True and "unknown" in steps and steps[-1] == "resolved"


def test_a_partners_own_answer_is_not_marked_as_a_persons(c):
    op = c.operation("confirm_now")
    c.work()
    page = c.json(c.get("staff/connector", "desk"))
    (done,) = [o for o in page["recent"] if o["public_id"] == op["public_id"]]
    assert done["source_confirmed"] is True and done["settled_by_person"] is False
    assert done["settled_from"] is None and done["resolution_note"] == ""


def test_a_settled_operation_cannot_be_settled_again(c):
    lost = c.operation("timeout")
    c.work()
    assert _settle(c, lost, outcome="rejected", note="Partner says it never arrived").status_code \
        == 200
    again = _settle(c, lost, outcome="confirmed", note="Changed my mind about it")
    assert again.status_code == 409
    assert c.state(lost) == "rejected"
