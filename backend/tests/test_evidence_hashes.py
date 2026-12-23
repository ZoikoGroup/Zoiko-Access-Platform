# ruff: noqa: F811
"""A stored file whose hash differs after a restore is marked an integrity exception, is not opened
and raises a safety incident (GHE-15 D-06, DEV-745)."""
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from foundation.cell_context import tenant_transaction
from modules.clinicalnote.models import NoteAttachment
from modules.evidence.models import AuditEvent, IntegrityException
from modules.readiness.api import restore_check
from modules.trust.models import Incident
from tests.test_clinical_notes import (  # noqa: F401
    _pdf,
    body,
    clinic,
    draft,
    get_att,
    get_pat_att,
    on,
    step,
    upload_att,
)
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
TITLE = "Stored evidence failed its hash check after a restore"


def raised(platform):
    with tenant_transaction(platform.ctx):
        return list(Incident.objects.filter(title=TITLE).values("safety_impact", "details"))


def stored_file(clinic, settings):
    settings.ATTACHMENT_SCANNER = "pretend"
    note = draft(clinic)
    att = body(upload_att(clinic, note, _pdf(), "letter.pdf"))["attachment"]["id"]
    assert step(clinic, note, "sign").status_code == 200
    return note, att


def change_hash(clinic, att, value="0" * 64):
    with tenant_transaction(clinic.clinic.ctx):
        NoteAttachment.objects.filter(public_id=att).update(sha256=value)


def test_files_that_match_their_hash_pass_and_open(clinic, settings):
    note, att = stored_file(clinic, settings)
    with tenant_transaction(clinic.clinic.ctx):
        assert restore_check.evidence_failing() == 0
        assert IntegrityException.objects.count() == 0
    assert get_att(clinic, note, att).status_code == 200


def test_a_file_whose_hash_differs_is_marked_and_no_longer_opened(clinic, settings):
    note, att = stored_file(clinic, settings)
    change_hash(clinic, att)
    with tenant_transaction(clinic.clinic.ctx):
        assert restore_check.evidence_failing() == 1
        row = IntegrityException.objects.get()
        assert (row.kind, row.object_ref, row.reason) == ("note_attachment", att, "hash_differs")
        assert AuditEvent.objects.filter(action="evidence.integrity_exception",
                                         object_ref=att).count() == 1
        assert restore_check.evidence_failing() == 1               # again: still one, not two
        assert IntegrityException.objects.count() == 1
    assert get_att(clinic, note, att).status_code == 409
    assert get_pat_att(clinic, note, att).status_code == 404


def test_a_file_that_cannot_be_read_is_marked_unreadable(clinic, settings):
    note, att = stored_file(clinic, settings)
    with tenant_transaction(clinic.clinic.ctx):
        NoteAttachment.objects.filter(public_id=att).update(content_enc="zf1:nokey:AAAA")
        assert restore_check.evidence_failing() == 1
        assert IntegrityException.objects.get().reason == "unreadable"


def test_the_after_restore_command_raises_one_safety_incident_with_counts_only(clinic, settings):
    platform = Platform()
    note, att = stored_file(clinic, settings)
    out = StringIO()
    call_command("check_evidence_hashes", stdout=out)
    assert out.getvalue().startswith("evidence_failed=0") and raised(platform) == []
    change_hash(clinic, att)
    with pytest.raises(CommandError, match="evidence_failed=1"):
        call_command("check_evidence_hashes")
    [row] = raised(platform)
    assert row["safety_impact"] is True
    assert clinic.clinic.org not in row["details"] and att not in row["details"]
