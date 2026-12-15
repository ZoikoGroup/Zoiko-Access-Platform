"""The audit record says where a call came from and which evidence a decision rested on (API trace
T-49; DEV-506). The origin is the API door and a keyed network fingerprint, never the address;
both fields are covered by the tamper-evident hash."""
import pytest

from foundation.request_context import origin_label, reset_origin, set_origin
from modules.evidence.audit import AuditError
from tests.test_api import book
from tests.test_audit import check, log, tamper
from tests.test_audit_who import events_by
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def test_the_origin_names_the_door_and_masks_the_address():
    label = origin_label("/api/v1/staff/workflows", "203.0.113.7", "key-one")
    door, net = label.split(":")
    assert door == "staff" and len(net) == 12
    assert "203" not in label and "113" not in label.replace(net, "")
    assert origin_label("/api/v1/staff/x", "203.0.113.7", "key-one") == label   # same place
    assert origin_label("/api/v1/staff/x", "203.0.113.8", "key-one") != label   # another place
    assert origin_label("/api/v1/staff/x", "203.0.113.7", "key-two") != label   # keyed
    assert origin_label("/", "203.0.113.7", "key-one").startswith("web:")


def test_a_request_stamps_its_origin_on_the_audit_row():
    p = Practice()
    p.add_times(p.doc)
    book(p, p.slot_of("doc"), subject="pat")
    (event,) = events_by(p, p.patient_actor, "booking.request")
    assert event.origin.startswith("bookings:") and len(event.origin) == len("bookings:") + 12
    assert "127.0.0.1" not in event.origin


def test_outside_a_request_the_origin_is_system(ctx_a):
    (event,) = log(ctx_a)
    assert event.origin == "system" and event.source_ref == ""


def test_the_source_evidence_is_kept_and_sealed(ctx_a):
    token = set_origin("partners:0123456789ab")
    try:
        (event,) = log(ctx_a, source_ref="msg_42")
    finally:
        reset_origin(token)
    assert event.hash_version == 3
    assert event.origin == "partners:0123456789ab" and event.source_ref == "msg_42"
    assert check(ctx_a).ok
    tamper("UPDATE evidence_auditevent SET source_ref = 'msg_43' WHERE id = %s", [event.id])
    assert not check(ctx_a).ok


def test_a_changed_origin_breaks_the_seal(ctx_a):
    (event,) = log(ctx_a)
    tamper("UPDATE evidence_auditevent SET origin = 'staff:000000000000' WHERE id = %s",
           [event.id])
    assert not check(ctx_a).ok


def test_source_evidence_must_be_a_reference_not_data(ctx_a):
    with pytest.raises(AuditError):
        log(ctx_a, source_ref="Jane Smith, 1 High Street")
