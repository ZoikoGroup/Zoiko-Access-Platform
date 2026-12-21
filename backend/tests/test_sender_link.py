# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""A new results sender must name the partner it speaks for; old ones are flagged and can be
linked (T-27, DEV-754, decided 21 December 2026)."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from tests.test_exchange import _fhir_partner, body, world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def register(clinic, types=("partner.lab.",), **extra):
    return clinic.post("staff/integrations/partners",
                       {"label": "Lab system", "allowed_types": list(types), **extra},
                       subject="boss")


@pytest.mark.parametrize(("types", "extra", "status"), [
    (("partner.lab.",), {}, 422),                               # a results sender, unlinked
    (("partner.imaging.",), {}, 422),
    (("partner.lab.",), {"environment": "sandbox"}, 201),       # sandbox keys may test freely
    (("partner.pharmacy.",), {}, 201),                          # does not send results
    (("partner.lab.",), {"speaks_for": "LINKED"}, 201),
])
def test_a_new_live_results_sender_must_name_its_partner(world, settings, types, extra, status):
    _, clinic, lab = world
    _fhir_partner(world)                # signs the administrator in (its own sender is older)
    settings.PARTNER_RESULTS_NEED_SOURCE = True
    if extra.get("speaks_for") == "LINKED":
        extra = {"speaks_for": lab.tenant_public_id}
    r = register(clinic, types, **extra)
    assert r.status_code == status, r.content
    if status == 422:
        assert body(r)["fields"] == ["speaks_for"]


def test_an_old_unlinked_sender_is_flagged_and_linked_by_the_administrator(world, settings):
    _, clinic, lab = world
    _fhir_partner(world)
    old = body(register(clinic))["client"]                 # made before the rule
    assert old["needs_partner_link"] is True
    settings.PARTNER_RESULTS_NEED_SOURCE = True
    step = f"staff/integrations/partners/{old['public_id']}/speaks-for"
    for bad in ("", "not a reference", None):
        r = clinic.post(step, {"speaks_for": bad}, subject="boss")
        assert r.status_code == 422 and body(r)["fields"] == ["speaks_for"]
    r = clinic.post(step, {"speaks_for": lab.tenant_public_id}, subject="boss")
    assert r.status_code == 200, r.content
    linked = body(r)["client"]
    assert linked["speaks_for"] == lab.tenant_public_id and linked["needs_partner_link"] is False
    with tenant_transaction(clinic.clinic.ctx):
        assert AuditEvent.objects.filter(action="integration.partner_source_set",
                                         object_ref=old["public_id"]).count() == 1


def test_only_the_administrator_may_link_a_sender(world):
    _, clinic, lab = world
    _fhir_partner(world)
    old = body(register(clinic))["client"]
    r = clinic.post(f"staff/integrations/partners/{old['public_id']}/speaks-for",
                    {"speaks_for": lab.tenant_public_id}, subject="ops")
    assert r.status_code == 403
