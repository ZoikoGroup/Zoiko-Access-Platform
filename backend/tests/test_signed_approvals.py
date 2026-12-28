# ruff: noqa: F811
"""Each step that takes a partner's interface towards live is signed, and a row someone changed in
the database is not live (GHE-13 T-47, DEV-744)."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.connector import approvals, certification
from modules.connector.models import ConnectorCertification
from tests.test_connector_certification import (  # noqa: F401
    dev_login,
    overview,
    partner,
    step,
    take_live,
    world,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

KEY = "acme-booking"


def edit(world, **changes):
    with tenant_transaction(world.ctx):
        row = ConnectorCertification.objects.get(connector_key=KEY)
        for name, value in changes.items():
            setattr(row, name, value)
        row.save()


def test_every_step_is_signed_and_the_partner_is_live(world, partner):
    take_live(world)
    cert = overview(world)[KEY]["certification"]
    assert cert["signed"] is True
    assert [a["step"] for a in cert["approvals"]] == ["enrolled", "certified", "live"]
    assert all(a["valid"] for a in cert["approvals"])
    assert certification.is_live(KEY)


def test_a_stage_set_to_live_in_the_database_with_no_signature_is_not_live(world, partner):
    assert step(world, "enrol", "sam").status_code == 201
    edit(world, stage="live", certified_by_ref="a", live_by_ref="b", approvals=[])
    assert not certification.is_live(KEY)
    assert overview(world)[KEY]["certification"]["signed"] is False


def test_widening_the_scope_after_signing_breaks_the_signature(world, partner):
    take_live(world)
    assert certification.is_live(KEY)
    edit(world, regions=["GB", "US"])
    assert not certification.is_live(KEY)


def test_swapping_the_approver_breaks_the_signature(world, partner):
    take_live(world)
    edit(world, live_by_ref="someone-else")
    assert not certification.is_live(KEY)


def test_a_signature_copied_from_another_certification_does_not_hold(world, partner):
    take_live(world)
    with tenant_transaction(world.ctx):
        row = ConnectorCertification.objects.get(connector_key=KEY)
        copied = [dict(a) for a in row.approvals]
    edit(world, profile_version="9", approvals=copied)
    with tenant_transaction(world.ctx):
        row = ConnectorCertification.objects.get(connector_key=KEY)
        assert not approvals.verified(row)


def test_going_live_is_refused_when_an_earlier_signature_no_longer_holds(world, partner):
    assert step(world, "enrol", "sam").status_code == 201
    assert step(world, "certify", "iyer").status_code == 200
    edit(world, contract_ref="CHANGED-1")                 # changed after it was certified
    assert step(world, "live", "tess").status_code == 403
    assert not certification.is_live(KEY)
