"""Moving patient data between two countries needs both countries' approval (GHE-04 AT-23, DEV-751).
Mostly what must be REFUSED: one side alone, the same person twice, the person who asked, and a
destination country that has no approved corridor."""
import json

import pytest

from modules.integration import egress
from modules.trust.models import Tenant
from tests.test_egress import HOST, decide, made, permit_for
from tests.test_egress import dev_login as _dev_login
from tests.test_egress import p as p  # noqa: F401
from tests.test_egress import platform as call
from tests.test_egress import zoiko as zoiko  # noqa: F401

# ruff: noqa: F811
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
dev_login = _dev_login

ASK = {"source": "GB", "receiving": "US", "purpose": "partner_webhooks",
       "reason": "A US partner reads results for UK patients."}


def corridors(w, who="sam"):
    return json.loads(call(w, "GET", "platform/transfers", who=who).content)["corridors"]


def ask(w, who="sam", **over):
    return call(w, "POST", "platform/transfers", {**ASK, **over}, who)


def step(w, c, name, who, **body):
    return call(w, "POST", f"platform/transfers/{c['public_id']}/{name}", body, who)


def asked(w):
    return json.loads(ask(w).content)["corridor"]


def test_a_corridor_is_asked_for_by_support_and_waits_for_both_countries(zoiko):
    c = asked(zoiko)
    assert c["state"] == "requested" and c["source_approved_by"] is None


def test_only_support_asks_and_only_with_a_real_pair_of_countries(zoiko):
    assert ask(zoiko, who="iyer").status_code == 403
    assert ask(zoiko, receiving="GB").status_code == 422          # same country
    assert ask(zoiko, receiving="usa").status_code == 422
    assert ask(zoiko, purpose="everything").status_code == 422
    assert ask(zoiko, reason="x").status_code == 422


def test_the_same_corridor_cannot_be_open_twice(zoiko):
    asked(zoiko)
    assert ask(zoiko).status_code == 409


def test_one_country_alone_does_not_open_it(zoiko):
    c = asked(zoiko)
    done = json.loads(step(zoiko, c, "approve-source", "iyer").content)["corridor"]
    assert done["state"] == "requested" and done["source_approved_by"]


def test_the_two_approvers_must_be_different_people(zoiko):
    c = asked(zoiko)
    assert step(zoiko, c, "approve-source", "iyer").status_code == 200
    assert step(zoiko, c, "approve-receiving", "iyer").status_code == 403


def test_the_person_who_asked_cannot_approve_and_support_cannot_approve_at_all(zoiko):
    c = asked(zoiko)
    assert step(zoiko, c, "approve-source", "sam").status_code == 403
    assert step(zoiko, c, "approve-receiving", "tess").status_code == 403


def test_both_countries_approving_opens_it(zoiko):
    zoiko.staff("noor", "R12")
    c = asked(zoiko)
    step(zoiko, c, "approve-source", "iyer")
    done = json.loads(step(zoiko, c, "approve-receiving", "noor").content)["corridor"]
    assert done["state"] == "approved"


def test_repeating_an_approval_changes_nothing(zoiko):
    c = asked(zoiko)
    first = json.loads(step(zoiko, c, "approve-source", "iyer").content)["corridor"]
    again = json.loads(step(zoiko, c, "approve-source", "iyer").content)["corridor"]
    assert first["source_approved_at"] == again["source_approved_at"]


def test_ending_needs_a_reason_and_closes_it(zoiko):
    zoiko.staff("noor", "R12")
    c = asked(zoiko)
    step(zoiko, c, "approve-source", "iyer")
    step(zoiko, c, "approve-receiving", "noor")
    assert step(zoiko, c, "end", "sam", reason="").status_code == 422
    done = json.loads(step(zoiko, c, "end", "sam", reason="The contract ended.").content)
    assert done["corridor"]["state"] == "revoked"
    assert step(zoiko, c, "approve-source", "iyer").status_code == 409
    assert ask(zoiko).status_code == 201                          # a fresh request is allowed again


def test_a_destination_country_is_refused_without_a_corridor_and_allowed_with_one(
        zoiko, p, settings):
    settings.ZOIKO_DATA_COUNTRIES = "GB"
    zoiko.staff("noor", "R12")
    from modules.trust.models import Tenant
    Tenant.objects.filter(public_id=p.clinic.tenant_public_id).update(country="GB")
    made(p)
    permit = permit_for(zoiko, p)
    refused = decide(zoiko, permit, "approve", data_country="US")
    assert refused.status_code == 422 and b"country_not_allowed" in refused.content
    c = asked(zoiko)
    step(zoiko, c, "approve-source", "iyer")
    assert decide(zoiko, permit, "approve", data_country="US").status_code == 422   # half-open
    step(zoiko, c, "approve-receiving", "noor")
    assert decide(zoiko, permit, "approve", data_country="US").status_code == 200
    assert HOST


def test_a_customer_cannot_reach_the_corridors(p):
    got = p.get("platform/transfers", subject="boss")
    assert got.status_code == 403


def corridor(platform_ctx, source, receiving, purpose):
    from foundation.cell_context import tenant_transaction
    from modules.jurisdiction.models import CorridorState, TransferCorridor
    with tenant_transaction(platform_ctx):
        return TransferCorridor.objects.create(
            source_country=source, receiving_country=receiving, purpose=purpose,
            state=CorridorState.APPROVED, requested_by_ref="someone", cell_id=platform_ctx.cell_id,
            tenant_id=platform_ctx.tenant_id).public_id


def end_it(platform_ctx, ref):
    from foundation.cell_context import tenant_transaction
    from modules.jurisdiction.models import CorridorState, TransferCorridor
    with tenant_transaction(platform_ctx):
        TransferCorridor.objects.filter(public_id=ref).update(state=CorridorState.REVOKED)


# ------------------------------------------------------------------ a send (T-16, WF-T50)
def test_ending_a_corridor_stops_the_next_send_to_that_country(zoiko, p, settings):
    settings.ZOIKO_DATA_COUNTRIES = "GB"
    Tenant.objects.filter(public_id=p.clinic.tenant_public_id).update(country="GB")
    made(p)
    permit = permit_for(zoiko, p)
    ref = corridor(zoiko.ctx, "GB", "US", "partner_webhooks")
    done = decide(zoiko, permit, "approve", data_country="US")
    assert done.status_code == 200 and json.loads(done.content)["permit"]["data_country"] == "US"
    url = f"https://{HOST}/hook"
    assert egress.may_send(p.clinic.tenant_public_id, url, "webhook") is True
    end_it(zoiko.ctx, ref)
    assert egress.may_send(p.clinic.tenant_public_id, url, "webhook") is False


def test_a_permit_in_an_allowed_country_never_needs_a_corridor(zoiko, p, settings):
    settings.ZOIKO_DATA_COUNTRIES = "GB"
    made(p)
    assert decide(zoiko, permit_for(zoiko, p), "approve", data_country="GB").status_code == 200
    assert egress.may_send(p.clinic.tenant_public_id, f"https://{HOST}/hook", "webhook") is True

