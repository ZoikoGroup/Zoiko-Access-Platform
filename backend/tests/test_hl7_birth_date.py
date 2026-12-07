# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""An HL7 v2 result whose patient date of birth is not the one this order's patient agreed to share
is held for a person (DEV-583). Only the date of birth is read from the PID segment, only to
compare: it is not filed, repeated in the reason or written to the audit log."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.integration.hl7 import birth_date, to_fhir
from tests.test_exchange import (
    _fhir_partner,
    _send_hl7,
    accepted,
    body,
    give_email,
    give_profile,
    mails,
    result,
    world,  # noqa: F401 - a fixture
)
from tests.test_hl7 import oru

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
THEIRS, OTHER = "19900412", "19550130"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def message(request_id, born=THEIRS, **over):
    return oru(placer=request_id, **over).replace("||19800101|F", f"||{born}|F")


# ------------------------------------------------------------------ reading the one field
@pytest.mark.parametrize("field, read", [
    ("19900412", "1990-04-12"), ("19900412083000+0100", "1990-04-12"),
    ("1990", ""), ("199004", ""), ("", ""), ("19901340", ""), ("not-a-date", ""), ('""', "")])
def test_only_a_whole_real_date_is_read(field, read):
    assert birth_date(oru().replace("||19800101|F", f"||{field}|F")) == read


def test_a_message_with_no_patient_segment_gives_no_date():
    text = "\r".join(s for s in oru().split("\r") if not s.startswith("PID"))
    assert birth_date(text) == "" and birth_date("not hl7") == ""


def test_the_date_still_never_enters_what_is_filed():
    assert "1990" not in str(to_fhir(message("abc_def")))


# ------------------------------------------------------------------ end to end
def order(world):
    _, clinic, lab = world
    give_profile(clinic, birth="1990-04-12")
    sender = _fhir_partner(world)
    give_email(clinic, clinic.desk, "desk@clinic.test")
    return clinic, sender, accepted(clinic, lab)


def filed(clinic, request_id):
    return body(result(clinic, request_id)).get("result")


def test_the_patients_own_date_of_birth_is_filed(world):
    clinic, sender, request_id = order(world)
    r = _send_hl7(sender, message(request_id), "hl7-born-0001")
    assert r.status_code == 202 and r.json()["quarantined"] is False, r.content
    assert filed(clinic, request_id)["flag"] == "critical"


@pytest.mark.parametrize("born", ["", "1955"], ids=["none", "year only"])
def test_a_message_with_nothing_to_compare_is_taken_as_before(world, born):
    clinic, sender, request_id = order(world)
    r = _send_hl7(sender, message(request_id, born), f"hl7-born-none-{born or 'x'}")
    assert r.status_code == 202 and r.json()["quarantined"] is False, r.content


def test_another_date_of_birth_is_held_files_nothing_and_alerts_nobody(world):
    clinic, sender, request_id = order(world)
    r = _send_hl7(sender, message(request_id, OTHER), "hl7-born-0002")
    assert r.status_code == 202 and r.json()["quarantined"] is True, r.content
    assert r.json()["error"] == "wrong_patient"
    assert not filed(clinic, request_id) and mails("critical_result") == []
    seen = clinic.get("staff/fhir/quarantine?state=held", subject="boss")
    assert seen.status_code == 200, seen.content
    (item,) = seen.json()["items"]
    assert item["issues"][0]["path"] == "PID-7"
    assert "1955" not in str(item["issues"]) and "1990" not in str(item["issues"])
    with tenant_transaction(clinic.clinic.ctx):
        kept = str(list(AuditEvent.objects.values_list("details", "reason_code")))
    assert "1955" not in kept and OTHER not in kept
    again = clinic.post(f"staff/fhir/quarantine/{item['public_id']}/retry", {}, subject="boss")
    assert again.status_code == 200 and not filed(clinic, request_id)


def test_a_correction_with_another_date_of_birth_changes_nothing(world):
    clinic, sender, request_id = order(world)
    _send_hl7(sender, message(request_id), "hl7-born-0003")
    before = len(mails("critical_result"))
    wrong = message(request_id, OTHER, status="C", nte=["NTE|1||Someone else."]).replace(
        "LAB-REP-77", "LAB-REP-78")
    r = _send_hl7(sender, wrong, "hl7-born-0004")
    assert r.status_code == 202 and r.json()["quarantined"] is True, r.content
    got = filed(clinic, request_id)
    assert got["version"] == 1 and got["summary"] == "Potassium very high; repeat advised."
    assert len(mails("critical_result")) == before
