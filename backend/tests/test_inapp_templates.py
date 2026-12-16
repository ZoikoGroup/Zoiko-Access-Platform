"""GHE-16 TC49: an in-app notice, like an email or a text, is approved wording with named gaps.
A value its template does not name, a missing one, or one of the wrong shape is refused, and a
patient never reads anything the template list does not hold (DEV-641)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from foundation.errors import ZoikoError
from foundation.message_templates import (
    INAPP_TEMPLATES,
    catalogue,
    render_inapp,
    safe_name,
)

WHEN = "Mon 14 Dec 2026, 09:30 (Europe/London)"
BOOKING = {"service": "Check-up", "org": "Riverside Clinic", "when": WHEN}


def test_a_notice_is_the_template_with_its_gaps_filled():
    title, body = render_inapp("booking_confirmed", BOOKING)
    assert title == "Appointment confirmed"
    assert body == f"Riverside Clinic confirmed your Check-up on {WHEN}."


def test_a_value_the_template_does_not_name_is_refused():
    with pytest.raises(ZoikoError) as caught:
        render_inapp("booking_confirmed", {**BOOKING, "diagnosis": "asthma"})
    assert list(caught.value.fields) == ["values"]


def test_a_missing_value_is_refused():
    with pytest.raises(ZoikoError):
        render_inapp("booking_confirmed", {"service": "Check-up"})


@pytest.mark.parametrize("name,value", [
    ("org", "<script>alert(1)</script>"), ("org", "{service}"), ("org", "x" * 121),
    ("when", "tomorrow\nat nine"), ("service", "")])
def test_a_value_of_the_wrong_shape_is_refused(name, value):
    with pytest.raises(ZoikoError) as caught:
        render_inapp("booking_confirmed", {**BOOKING, name: value})
    assert list(caught.value.fields) == [f"values.{name}"]


def test_an_unknown_template_is_refused():
    with pytest.raises(ZoikoError) as caught:
        render_inapp("diagnosis_ready", {})
    assert list(caught.value.fields) == ["template"]


def test_a_gap_that_takes_a_fixed_sentence_takes_nothing_else():
    ok = {**BOOKING, "outcome": " It is confirmed."}
    assert render_inapp("booking_rescheduled", ok)[1].endswith("It is confirmed.")
    with pytest.raises(ZoikoError):
        render_inapp("booking_rescheduled", {**BOOKING, "outcome": " Call 0800 123 456 now."})
    with pytest.raises(ZoikoError):
        render_inapp("booking_cancelled", {**BOOKING, "reason": " Your results were bad."})


def test_a_value_is_put_in_literally_never_read_as_a_format_string():
    _, body = render_inapp("message_received", {"org": "Clinic (north)"})
    assert body == "Clinic (north) sent you a message. Open Messages to read it."
    with pytest.raises(ZoikoError):                       # braces never get in to be read
        render_inapp("message_received", {"org": "{0.__class__}"})


def test_a_name_from_the_data_is_made_safe_not_trusted():
    assert safe_name("A <b>Clinic</b>\x00{x}") == "A bClinic/bx"
    assert safe_name("") == "the clinic" and safe_name(None, "the service") == "the service"
    assert len(safe_name("y" * 500)) == 120
    render_inapp("message_received", {"org": safe_name("Bad <name> {here}\n")})   # accepted


def test_a_change_of_wording_is_a_new_version(monkeypatch):
    before = INAPP_TEMPLATES["claim_consent"].version
    other = type(INAPP_TEMPLATES["claim_consent"])(
        "claim_consent", "service", "A claim needs your agreement", "Changed words.", {})
    assert other.version != before


def test_the_approval_screen_lists_every_notice_and_none_names_care():
    rows = [r for r in catalogue() if r["channel"] == "in_app"]
    assert {r["key"] for r in rows} == set(INAPP_TEMPLATES)
    assert all(r["exposure"] == "none" for r in rows)
    for t in INAPP_TEMPLATES.values():                  # every gap is named in the wording
        assert set(re.findall(r"{(\w+)}", t.body)) == set(t.variables), t.key
        assert len(t.title) <= 120 and len(t.body) <= 300, t.key


def test_no_notice_is_worded_in_code_outside_the_template_list():
    """Notification rows are created in one place, from a template."""
    root = Path(__file__).resolve().parents[1] / "modules"
    makers = [p for p in root.rglob("*.py") if "migrations" not in p.parts
              and "Notification.objects.create(" in p.read_text("utf-8")]
    assert [p.name for p in makers] == ["subscribers.py"]
    assert "render_inapp(" in (root / "comms" / "subscribers.py").read_text("utf-8")
