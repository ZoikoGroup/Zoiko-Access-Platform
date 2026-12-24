"""Clinical payload in a log line is scrubbed and raised as privacy (GHE-20 E-05, DEV-819)."""
import pytest

from foundation import log_redaction
from foundation.cell_context import tenant_transaction
from foundation.log_redaction import REDACTED, nhs_check_digit_ok, redact, redact_counted
from modules.trust import leaked_secrets
from modules.trust.models import Incident
from tests.test_log_redaction import logged
from tests.test_platform import Platform

VALID_NHS = "9434765919"          # a valid check digit (the NHS's own published test number)


@pytest.mark.parametrize(("line", "leaked"), [
    ('payload {"diagnosis": "type 2 diabetes, mild", "slot": 3}', "diabetes"),
    ("chief_complaint=chest pain since Tuesday", "chest pain"),
    ("symptoms: 'cough and fever'", "fever"),
    ("note_text=Patient anxious about results; next", "anxious"),
    ("medication=metformin 500mg", "metformin"),
    ("allergies: penicillin", "penicillin"),
    ("date_of_birth=1990-01-02", "1990-01-02"),
    ("dob: 02/01/1990", "1990"),
    ("patient NHS number 943 476 5919 arrived", "5919"),
    ("nhs_no=9434765919", "9434765919"),
    ("matched 943-476-5919 to the order", "5919"),
])
def test_clinical_payload_is_replaced(line, leaked):
    out = redact(line)
    assert REDACTED in out and leaked not in out


@pytest.mark.parametrize("line", [
    "booking confirmed for 2027-07-01 09:00",
    "signature t=1700000000 checked",          # a bare ten-digit number is a timestamp, not NHS
    "reference 943 476 5918 refused",           # 3-3-4 with a wrong check digit
    "call 020 7946 0958",
    "the clinical switch is off",                # the word alone, no value after it
    "diagnosis=[redacted] was already clean",
])
def test_ordinary_lines_are_left_alone(line):
    assert redact(line) == line


def test_the_nhs_check_digit():
    assert nhs_check_digit_ok(VALID_NHS)
    assert not nhs_check_digit_ok("9434765918")
    assert not nhs_check_digit_ok("94347659")


def test_clinical_kinds_are_counted_as_privacy_kinds():
    _, kinds = redact_counted(f"diagnosis=flu, nhs number {VALID_NHS}")
    assert set(kinds) == log_redaction.PRIVACY_KINDS


def opened(platform, title):
    with tenant_transaction(platform.ctx):
        return list(Incident.objects.filter(title=title).values(
            "security", "safety_impact", "details", "status"))


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_a_caught_clinical_value_opens_one_privacy_incident_without_the_value():
    platform = Platform()
    logged("saved %s", 'diagnosis="type 2 diabetes"')
    assert leaked_secrets.flush() == 1
    [row] = opened(platform, leaked_secrets.PRIVACY_TITLE)
    assert row["security"] is False and row["safety_impact"] is False and row["status"] == "open"
    assert "diabetes" not in row["details"]
    assert "clinical or identifying field 1" in row["details"]
    assert opened(platform, leaked_secrets.INCIDENT_TITLE) == []      # not a secret
    logged("again diagnosis=flu")
    leaked_secrets.flush()
    assert len(opened(platform, leaked_secrets.PRIVACY_TITLE)) == 1   # still one while open


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_a_line_with_both_raises_both_incidents():
    platform = Platform()
    logged("key pcsec_abcDEF123456_-xyz for nhs number %s", VALID_NHS)
    assert leaked_secrets.flush() == 2
    [secret] = opened(platform, leaked_secrets.INCIDENT_TITLE)
    [privacy] = opened(platform, leaked_secrets.PRIVACY_TITLE)
    assert secret["security"] is True and "NHS" not in secret["details"]
    assert "NHS number 1" in privacy["details"] and VALID_NHS not in privacy["details"]
