"""GHE-16 TC39 (DEV-620): what the clinic can do for a patient the app cannot reach, without an
outside supplier.

  * A printable letter for a "contact this patient another way" task, in Zoiko's fixed wording, in
    large print or easy read when the patient needs it. Braille and interpreters are flagged for a
    person to arrange; the app never pretends to make braille. Making a letter is audited.
  * An interpreter need (and its language) shows on the task and on the clinic's appointment list.
  * The clinic's list of patients with needs pages with a cursor and every look is audited.
"""
import json

import pytest

from modules.comms import letters
from modules.evidence.models import AuditEvent
from tests.test_api import book
from tests.test_attention import booked
from tests.test_clinician import Practice
from tests.test_contact_fallback import cancelled, contact_items, deliver, dev_login  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture
def p():
    return Practice()


def needs(p, way, chosen, language=None, subject="pat", person=None, status=200):
    body = {"preferred_way": way, "needs": chosen, "note": ""}
    if language is not None:
        body["language"] = language
    r = p.post(f"people/{person or p.person}/contact-needs", body, subject=subject)
    assert r.status_code == status, r.content
    return json.loads(r.content)


def letter(p, item, subject="ops"):
    return p.get(f"staff/contact-tasks/{item['subject']}/letter", subject=subject)


def test_a_standard_letter_in_fixed_wording_is_made_and_audited(p):
    cancelled(p)
    (item,) = contact_items(p)
    r = letter(p, item)
    assert r.status_code == 200, r.content
    assert r["Content-Type"].startswith("text/html")
    assert r["Cache-Control"] == "no-store" and "default-src 'none'" in r["Content-Security-Policy"]
    page = r.content.decode()
    assert "Your appointment has been cancelled" in page
    assert "<script" not in page and 'class="large' not in page
    assert "Needs a person to arrange" not in page
    made = AuditEvent.objects.filter(action="comms.contact_letter_made")
    assert made.count() == 1 and made.get().object_ref == item["subject"]
    # Recording the letter as sent closes the task, as before.
    done = p.post(f"staff/contact-tasks/{item['subject']}", {"outcome": "letter_sent"},
                  subject="ops")
    assert json.loads(done.content)["task"]["status"] == "done"


def test_large_print_easy_read_braille_and_an_interpreter_shape_the_letter(p):
    needs(p, "letter", ["large_print", "easy_read", "braille", "interpreter"], language="Polish")
    cancelled(p)
    (item,) = contact_items(p)
    task = json.loads(p.get(f"staff/contact-tasks/{item['subject']}", subject="ops").content)
    assert task["task"]["arrange"] == ["braille", "interpreter"]
    assert task["task"]["needs"]["language"] == "Polish"

    page = letter(p, item).content.decode()
    assert 'class="large easy"' in page
    assert "The appointment is cancelled." in page                    # easy-read wording
    assert "We are writing to tell you" not in page
    assert "Needs a person to arrange" in page and "Language: Polish." in page
    assert "The app does not make braille." in page
    assert "@media print { .screen-only { display: none; }" in page    # the flags are not printed


def test_the_letter_is_for_the_clinic_staff_only(p):
    cancelled(p)
    (item,) = contact_items(p)
    assert letter(p, item, subject="pat").status_code == 403
    assert p.get("staff/contact-tasks/nope/letter", subject="ops").status_code == 404
    assert not AuditEvent.objects.filter(action="comms.contact_letter_made").exists()


def test_every_value_on_the_letter_is_escaped():
    task = {"notice_kind": "referral_declined", "needs": {"needs": [], "language": ""},
            "arrange": []}
    page = letters.render(task=task, name="<script>x</script>", clinic="A & B <Clinic>")
    assert "<script>x" not in page and "&lt;script&gt;" in page
    assert "A &amp; B &lt;Clinic&gt;" in page


def test_an_interpreter_language_is_checked_and_dropped_with_the_need(p):
    booked(p, confirm=True)
    needs(p, "phone_call", ["interpreter"], language="<b>", status=422)
    needs(p, "phone_call", ["interpreter"], language="x" * 41, status=422)
    got = needs(p, "phone_call", ["interpreter"], language="British Sign Language")
    assert got["contact"]["language"] == "British Sign Language"
    kept = needs(p, "phone_call", ["interpreter", "large_print"])     # no language: kept
    assert kept["contact"]["language"] == "British Sign Language"
    gone = needs(p, "phone_call", ["large_print"])                     # no interpreter: dropped
    assert gone["contact"]["language"] == ""


def test_the_clinic_appointment_list_says_an_interpreter_is_needed(p):
    booked(p, confirm=True)
    needs(p, "in_person", ["interpreter"], language="Polish")
    staff = json.loads(p.get("bookings", subject="ops").content)["bookings"]
    assert staff and all(b["interpreter"] == {"needs": ["interpreter"], "language": "Polish"}
                         for b in staff)
    mine = json.loads(p.get("bookings", subject="pat").content)["bookings"]
    assert mine and all("interpreter" not in b for b in mine)


def test_the_needs_list_pages_with_a_cursor_and_each_look_is_audited(p):
    booked(p, confirm=True)
    _, other = p.patient("pat2")
    second = json.loads(book(p, p.slot_of("doc", 1), subject="pat2").content)["booking"]["id"]
    p.post(f"bookings/{second}/confirm", subject="ops")
    needs(p, "letter", ["braille"])
    needs(p, "phone_call", ["interpreter"], language="Urdu", subject="pat2", person=other)

    first = json.loads(p.get("staff/contact-needs?limit=1", subject="ops").content)
    assert len(first["patients"]) == 1 and first["next_cursor"]
    nxt = json.loads(p.get(f"staff/contact-needs?limit=1&cursor={first['next_cursor']}",
                           subject="ops").content)
    assert len(nxt["patients"]) == 1 and nxt["next_cursor"] is None
    assert {first["patients"][0]["person"], nxt["patients"][0]["person"]} == {p.person, other}
    # A cursor is for one filter: reusing it with another is refused.
    assert p.get(f"staff/contact-needs?limit=1&need=braille&cursor={first['next_cursor']}",
                 subject="ops").status_code == 422

    only = json.loads(p.get("staff/contact-needs?need=interpreter", subject="ops").content)
    (row,) = only["patients"]
    assert row["language"] == "Urdu" and row["arrange"] == ["interpreter"]
    assert "next_cursor" not in only                                   # unpaged, as before
    assert AuditEvent.objects.filter(action="comms.contact_needs_listed").count() == 3
