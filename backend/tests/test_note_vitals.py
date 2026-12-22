"""The visit's check-in on the doctor's note (DEV-805): temperature, blood pressure, pulse,
breathing rate, oxygen, weight and the main complaint. Changed only while a draft,
signed with the note, stored encrypted, carried into a correction,
shown to the patient with the note."""
import pytest
from django.db import connection

from tests.test_clinical_notes import TEXT, TEXT2, backdate, body, listing, step
from tests.test_clinical_notes import clinic as clinic  # noqa: F401  (the fixture)
from tests.test_clinical_notes import on as on  # noqa: F401  (the autouse switch)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

VITALS = {"temperature_c": 38.6, "systolic": 124, "diastolic": 82, "pulse": 104,
          "respiratory_rate": 20, "spo2": 97, "weight_kg": 68.5,
          "complaint": "Fever for three days, pain in the left leg after a fall"}


def create(clinic, **extra):
    return clinic.post("clinician/notes", {"patient": clinic.person, "note_date": "2026-11-16",
                                           "body": TEXT, **extra}, subject="doc")


def opened(clinic, note):
    return body(clinic.get(f"clinician/notes/{note}", subject="doc"))["note"]


def test_the_check_in_is_kept_on_the_draft_signed_with_it_and_shown_to_the_patient(clinic):
    r = create(clinic, vitals=VITALS)
    assert r.status_code == 201, r.content
    note = body(r)["note"]["id"]
    got = opened(clinic, note)
    assert got["vitals"] == VITALS and got["has_vitals"] is True
    assert "Fever for three" not in listing(clinic).content.decode()   # never in the list
    step(clinic, note, "edit", body=TEXT2)                              # not given: kept
    assert opened(clinic, note)["vitals"] == VITALS
    step(clinic, note, "edit", body=TEXT2, vitals={"temperature_c": 37.2})
    assert opened(clinic, note)["vitals"] == {"temperature_c": 37.2}
    step(clinic, note, "sign")
    assert step(clinic, note, "edit", body=TEXT, vitals={}).status_code == 409   # signed
    new = body(step(clinic, note, "amend", reason="clarification"))["note"]["id"]
    assert opened(clinic, new)["vitals"] == {"temperature_c": 37.2}  # kept in the correction
    assert clinic.get(f"my/notes/{note}", subject="pat").status_code == 404   # not before 24 hours
    backdate(clinic, note, 25)
    assert body(clinic.get(f"my/notes/{note}", subject="pat"))["note"]["vitals"] == {
        "temperature_c": 37.2}


def test_no_check_in_is_an_empty_one_and_whole_numbers_stay_whole(clinic):
    note = body(create(clinic))["note"]["id"]
    got = opened(clinic, note)
    assert got["vitals"] == {} and got["has_vitals"] is False
    step(clinic, note, "edit", body=TEXT, vitals={"pulse": 72.0, "temperature_c": 37,
                                                  "complaint": "  ", "spo2": ""})
    assert opened(clinic, note)["vitals"] == {"pulse": 72, "temperature_c": 37.0}


@pytest.mark.parametrize("bad", [
    {"temperature_c": 370},                         # a typing slip: outside what a person can have
    {"temperature_c": "38"},                        # a number as text
    {"temperature_c": True},
    {"pulse": 72.5},                                # a pulse is a whole number
    {"spo2": 101},
    {"systolic": 120},                              # blood pressure needs both numbers
    {"systolic": 80, "diastolic": 90},              # the top one is higher
    {"height_cm": 170},                             # not a check-in reading
    {"complaint": "x" * 301},
    {"complaint": "bad\x00text"},
    ["temperature_c", 38],                          # not an object
])
def test_bad_readings_are_refused(clinic, bad):
    r = create(clinic, vitals=bad)
    assert r.status_code == 422, bad
    assert "vitals" in r.content.decode()


def test_the_check_in_is_stored_only_as_ciphertext(clinic):
    create(clinic, vitals=VITALS)
    with connection.cursor() as cur:
        cur.execute("select vitals_enc from clinicalnote_clinicalnote")
        stored = " ".join(row[0] for row in cur.fetchall())
    assert stored and "Fever" not in stored and "38.6" not in stored and "124" not in stored
