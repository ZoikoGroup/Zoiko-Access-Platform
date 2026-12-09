"""After a backup is restored, what retention anonymised stays anonymised; legal holds are still
respected (GHE-15 D-07, DEV-466)."""
import pytest
from django.core.management import call_command

from foundation import retention as registry
from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.retention import api as retention
from modules.rights import api as rights
from modules.scheduling.models import Booking
from tests.test_retention import _approved, _org, report
from tests.test_retention import p as p  # noqa: F401  (the fixture)
from tests.test_retention_batches import approve, dev_login, prepare, two_bookings  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def erased_then_restored(p):
    """Two bookings anonymised by an approved batch, then a backup from before brings them back."""
    two_bookings(p)
    with tenant_transaction(p.clinic.ctx):
        before = {b.pk: b.person_ref for b in Booking.objects.all()}
    _approved(p)
    batch = approve(p, prepare(p))
    with tenant_transaction(p.clinic.ctx):
        assert Booking.objects.filter(person_ref=registry.ERASED).count() == 2
        for pk, person in before.items():                     # what the restore puts back
            Booking.objects.filter(pk=pk).update(person_ref=person)
    return batch, before


def test_a_restore_is_anonymised_again_and_a_second_run_changes_nothing(p):
    batch, _ = erased_then_restored(p)
    with tenant_transaction(p.clinic.ctx):
        assert retention.reapply() == {"batches": 1, "anonymised_again": 2}
        assert Booking.objects.filter(person_ref=registry.ERASED).count() == 2
        assert retention.reapply() == {"batches": 1, "anonymised_again": 0}
        row = AuditEvent.objects.filter(action="retention.reapplied_after_restore").latest("id")
    assert row.details["anonymised_again"] in (0, 2)
    assert batch["gone_from_backups_on"]


def test_a_person_under_a_legal_hold_is_left_out(p):
    _, before = erased_then_restored(p)
    person = next(iter(set(before.values())))
    with tenant_transaction(p.clinic.ctx):
        rights.legal_holds.place(person_ref=person, organization_ref=_org(p),
                                 reason="Litigation hold on this patient", by="test")
        again = retention.reapply()
        kept = Booking.objects.filter(person_ref=person).count()
    assert kept == sum(1 for v in before.values() if v == person) and kept > 0
    assert again["anonymised_again"] == 2 - kept


def test_the_command_covers_every_customer_and_the_report_gives_the_backup_age(p, capsys):
    erased_then_restored(p)
    call_command("reapply_retention")
    assert "anonymised_again=2" in capsys.readouterr().out
    body = report(p)
    assert body["backups_kept_days"] == 30
    assert body["batches"][0]["gone_from_backups_on"]
