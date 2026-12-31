# ruff: noqa: F811
"""Support working from another country rides on an open transfer corridor
(GHE-06 AT-29, DEV-752). Mostly what must be REFUSED: no corridor, a
half-approved one, and a corridor that was ended after the permission was given."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.jurisdiction.models import CorridorState, TransferCorridor
from modules.trust.models import Tenant
from tests.test_support_access import Setting, clock, real_login_only  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def corridor(platform_ctx, source, receiving, purpose, state=CorridorState.APPROVED):
    with tenant_transaction(platform_ctx):
        return TransferCorridor.objects.create(
            source_country=source, receiving_country=receiving, purpose=purpose, state=state,
            requested_by_ref="someone", cell_id=platform_ctx.cell_id,
            tenant_id=platform_ctx.tenant_id).public_id


def end_it(platform_ctx, ref):
    with tenant_transaction(platform_ctx):
        TransferCorridor.objects.filter(public_id=ref).update(state=CorridorState.REVOKED)


# ------------------------------------------------------------------ support (AT-29)
class TestSupport:
    @pytest.fixture
    def s(self, clock):
        s = Setting(clock)
        Tenant.objects.filter(public_id=s.customer.tenant_public_id).update(country="GB")
        return s

    def test_working_from_another_country_needs_an_open_corridor(self, s):
        r = s.ask(working_from="IN")
        assert r.status_code == 403 and r.json()["fields"] == ["transfer"]
        corridor(s.zoiko.ctx, "GB", "IN", "support_access", CorridorState.REQUESTED)  # half-way
        assert s.ask(working_from="IN").status_code == 403
        corridor(s.zoiko.ctx, "GB", "IN", "partner_webhooks")                 # wrong purpose
        assert s.ask(working_from="IN").status_code == 403

    def test_blank_or_the_customers_own_country_needs_nothing(self, s):
        assert s.ask(working_from="gb").status_code == 201

    def test_a_malformed_country_is_refused(self, s):
        assert s.ask(working_from="INDIA").status_code in (403, 422)

    def test_an_open_corridor_lets_the_request_through_and_the_customer_sees_where(self, s):
        corridor(s.zoiko.ctx, "GB", "IN", "support_access")
        r = s.ask(working_from="IN")
        assert r.status_code == 201 and r.json()["access"]["working_from"] == "IN"
        seen = call_get(s)
        assert any(x["working_from"] == "IN" for x in seen["access"])

    def test_ending_the_corridor_stops_the_next_look_and_records_it(self, s):
        ref = corridor(s.zoiko.ctx, "GB", "IN", "support_access")
        access = s.ask(working_from="IN").json()["access"]["id"]
        assert s.decide(access, "approve").status_code == 200
        assert s.look(access).status_code == 200
        end_it(s.zoiko.ctx, ref)
        refused = s.look(access)
        assert refused.status_code == 403 and refused.json()["fields"] == ["transfer"]
        assert ("denied", "transfer") in s.customer_audit("support.access_used")

    def test_a_customer_with_no_country_can_only_be_served_from_blank(self, s):
        Tenant.objects.filter(public_id=s.customer.tenant_public_id).update(country="")
        corridor(s.zoiko.ctx, "GB", "IN", "support_access")
        assert s.ask(working_from="IN").status_code == 403


def call_get(s):
    from tests.test_support_access import call
    return call("GET", "staff/support-access", s.admin).json()
