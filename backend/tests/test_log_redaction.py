"""Secrets never reach the logs (GHE-20 B-05, DEV-186)."""
import io
import logging
import sys
from typing import Any

import pytest
from django.conf import settings

from foundation.log_redaction import REDACTED, SecretRedactionFilter, redact


@pytest.mark.parametrize("line", [
    "partner key pcsec_abcDEF123456_-xyz was rotated",
    "webhook secret whsec_AbCdEfGh12345678 shown once",
    "Authorization: Bearer abc123.def456-ghi789",
    "header was Bearer dev:tenantid:idp:someone@example.org",
    "Zoiko-Signature: t=1700000000,kid=k,v1=" + "a" * 64,
    "stored zf1:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAA value",
    "login failed password=Hunter2!ok for ravi",
    'payload {"password": "Hunter2!ok", "name": "Ravi"}',
    "api_key=abcd1234 was used", "token: abcd1234efgh", "client_secret = s3cretvalue",
])
def test_a_secret_is_replaced_whatever_the_line_around_it(line):
    out = redact(line)
    assert REDACTED in out
    for leaked in ("abcDEF123456", "AbCdEfGh12345678", "abc123.def456", "idp:someone",
                   "a" * 32, "AAAAAAAAAAAAAAAA", "Hunter2", "abcd1234", "s3cretvalue"):
        assert leaked not in out


@pytest.mark.parametrize("line", [
    "booking confirmed for 2027-07-01 09:00", "request GET /api/v1/bookings took 12 ms",
    "user ravi@example.org signed in", "password reset email queued", "token expired",
    "the secret to good service is listening",
])
def test_ordinary_lines_are_left_alone(line):
    assert redact(line) == line


def test_the_words_alone_do_not_trigger_it_only_a_value_after_them():
    assert redact("password: ") == "password: "
    assert redact("a password is required") == "a password is required"


def logged(level_message, *args, exc=False):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(SecretRedactionFilter())
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    log = logging.getLogger("test.redaction")
    log.handlers, log.propagate = [handler], False
    log.setLevel(logging.DEBUG)
    try:
        if exc:
            try:
                raise ValueError("bad password=Hunter2!ok in the request")
            except ValueError:
                log.exception(level_message, *args)
        else:
            log.warning(level_message, *args)
    finally:
        log.handlers = []
    return stream.getvalue()


def test_the_filter_cleans_a_message_and_its_arguments():
    out = logged("rotated %s for %s", "pcsec_abcDEF123456_-xyz", "ravi")
    assert "abcDEF123456" not in out and REDACTED in out and "ravi" in out


def test_the_filter_cleans_exception_text_too():
    out = logged("something failed", exc=True)
    assert "Hunter2" not in out and "ValueError" in out and REDACTED in out


def test_the_filter_never_drops_a_record_or_breaks_on_odd_input():
    flt = SecretRedactionFilter()
    odd = logging.LogRecord("x", logging.INFO, __file__, 1, "%d items", ("not a number",), None)
    assert flt.filter(odd) is True                      # a bad format must not raise
    assert "withheld" in odd.msg
    plain = logging.LogRecord("x", logging.INFO, __file__, 1, "all fine", (), None)
    assert flt.filter(plain) is True and plain.getMessage() == "all fine"


@pytest.mark.parametrize("line, leaked", [
    ("signed in with eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_X",
     "eyJhbGci"),
    ("deploy used AKIAIOSFODNN7EXAMPLE to push", "AKIAIOSFODNN7"),
    ("loaded -----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY----- ok",
     "MIIEowIB"),
    ("lookup for patient 943 476 5919 failed", "476 5919"),
    ("lookup for patient 9434765919 failed", "9434765919"),
])
def test_tokens_keys_and_a_patients_national_number_never_reach_a_log(line, leaked):
    """GHE-20 E-05 (DEV-636): the log scrubber also catches a signed token, a cloud key, a private
    key and an NHS number, shapes the first version did not know."""
    out = redact(line)
    assert REDACTED in out and leaked not in out


def test_an_ordinary_ten_digit_number_that_is_not_an_nhs_number_is_left_alone():
    assert redact("order 1234567890 shipped") == "order 1234567890 shipped"


def test_the_filter_scrubs_a_clinical_identifier_in_an_exception_too():
    try:
        raise ValueError("lookup failed for 943 476 5919")
    except ValueError:
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    SecretRedactionFilter().filter(record)
    assert "476 5919" not in (record.exc_text or "")


def test_the_console_handler_is_configured_with_the_filter():
    conf: dict[str, Any] = settings.LOGGING
    handler = conf["handlers"]["console"]
    assert "secrets" in handler["filters"]
    wanted = "foundation.log_redaction.SecretRedactionFilter"
    assert conf["filters"]["secrets"]["()"] == wanted


@pytest.mark.parametrize("line", [
    "Patient not found for NHS number 943 476 5919.", "id.9434765919", "NHS 9434765919, ok"])
def test_a_national_number_next_to_a_full_stop_is_still_redacted(line):
    assert "5919" not in redact(line)


@pytest.mark.parametrize("line", ["version 1.9434765919.5", "price 9434765919.50"])
def test_a_number_inside_a_longer_dotted_number_is_left_alone(line):
    assert redact(line) == line


def test_a_key_cut_off_before_its_end_marker_loses_only_the_rest_of_its_line():
    line = "key -----BEGIN PRIVATE KEY-----MIIEvQIBADANBg\nnext line: the disk is full"
    assert redact(line) == f"key {REDACTED}\nnext line: the disk is full"
