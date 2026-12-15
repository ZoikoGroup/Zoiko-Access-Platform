"""The clinic's list of patients with contact or access needs (GHE-16 TC39, DEV-617): who needs a
letter, a call or an interpreter, so the clinic can plan for them. Staff only, patients it may read
only, and nothing about a patient who just uses the app."""
import json

import pytest

from tests.test_attention import booked
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def p():
    practice = Practice()
    booked(practice, confirm=True)                  # the patient is this clinic's
    return practice


def set_needs(p, way, needs, subject="pat", person=None):
    r = p.post(f"people/{person or p.person}/contact-needs",
               {"preferred_way": way, "needs": needs, "note": "Prefers mornings"}, subject=subject)
    assert r.status_code == 200, r.content


def listed(p, query="", subject="ops"):
    r = p.get(f"staff/contact-needs{query}", subject=subject)
    assert r.status_code == 200, r.content
    return json.loads(r.content)


def test_a_patient_who_uses_the_app_is_not_listed(p):
    set_needs(p, "digital", [])
    assert listed(p)["patients"] == []


def test_a_patient_with_needs_is_listed_with_their_name_and_needs(p):
    set_needs(p, "letter", ["large_print", "interpreter"])
    body = listed(p)
    (row,) = body["patients"]
    assert row["person"] == p.person and row["preferred_way"] == "letter"
    assert row["needs"] == ["large_print", "interpreter"] and row["note"] == "Prefers mornings"
    assert "name" in row and "interpreter" in body["needs"] and "letter" in body["ways"]


def test_the_list_narrows_to_one_need_or_one_way(p):
    set_needs(p, "phone_call", ["interpreter"])
    assert len(listed(p, "?need=interpreter")["patients"]) == 1
    assert listed(p, "?need=braille")["patients"] == []
    assert len(listed(p, "?way=phone_call")["patients"]) == 1
    assert listed(p, "?way=letter")["patients"] == []
    assert p.get("staff/contact-needs?need=telepathy", subject="ops").status_code == 422


def test_patients_and_doctors_cannot_read_the_list(p):
    set_needs(p, "letter", ["braille"])
    assert p.get("staff/contact-needs", subject="pat").status_code == 403
    assert p.get("staff/contact-needs", subject="doc").status_code == 403
