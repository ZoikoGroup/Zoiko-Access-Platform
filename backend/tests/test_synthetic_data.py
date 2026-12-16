"""Test, demo and staging data must be visibly synthetic (GHE-15 A-09, DEV-473)."""
import pytest

from foundation import synthetic_data as sd


@pytest.mark.parametrize("text", [
    "login = 'pat@example.org'", "ops@zoiko.example", "a@clinic.test", "x@north.example",
    "oncall@example.co.uk", "NHS 999 123 4567", "call +44 7700 900411", "or 020 7946 0123",
    "booked at 2026-12-08 10:00",
    # Ten digits inside a longer code are not an NHS number (0123456789 passes the check digit).
    "body_digest: '0123456789abcdef'", "route53_zone_id = 'Z0123456789ABCDEFGHIJ'",
])
def test_reserved_values_are_fine(text):
    assert sd.findings(text) == []


@pytest.mark.parametrize(("text", "kind"), [
    ("login = 'someone@gmail.com'", "email"),
    ("nhs = '943 476 5919'", "NHS"),
    ("phone = '07912 345678'", "phone"),
])
def test_what_may_be_a_real_person_is_found_without_repeating_it(text, kind):
    [(line, found)] = sd.findings(text)
    assert line == 1 and kind in found
    assert "gmail" not in found and "943" not in found and "07912" not in found


def test_the_nhs_check_digit():
    assert sd.nhs_check_digit_ok("9434765919")
    assert not sd.nhs_check_digit_ok("9434765918")
    assert not sd.nhs_check_digit_ok("12345")
