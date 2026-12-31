# ruff: noqa: F811
"""A real server never sends to, registers or approves an address that names itself a sandbox
(GHE-18 F-10, DEV-762). Mostly what must be REFUSED, and that a development server is left alone."""
import pytest

from foundation import environment_guard as guard
from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from modules.integration import egress
from modules.integration.models import EgressPermit
from tests.test_egress import dev_login as _dev_login
from tests.test_egress import p as p  # noqa: F401
from tests.test_egress import zoiko as zoiko  # noqa: F401

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
dev_login = _dev_login
SANDBOX = "sandbox.lab.example.com"


@pytest.mark.parametrize("host", [
    "sandbox.partner.com", "api-sandbox.partner.com", "partner-staging.example.com",
    "lab.uat.nhs.uk", "demo.lab.org", "localhost", "10.0.0.4", "127.0.0.1", "lab.test",
    "partner.internal", "test-api.partner.com"])
def test_sandbox_looking_names_are_named(host):
    assert guard.sandbox_reason(host)


@pytest.mark.parametrize("host", [
    "lab.partner.com", "results.nhs.uk", "api.testimonial-clinic.com", "8.8.8.8", "",
    "latest.org"])
def test_real_looking_names_are_not(host):
    assert guard.sandbox_reason(host) == ""


def test_a_development_server_is_left_alone(settings):
    settings.DEBUG = True
    assert guard.refuses(SANDBOX) == ""


def real(settings):
    settings.DEBUG, settings.DEV_AUTH_STUB = False, False


def test_a_real_server_refuses_only_sandbox_names(settings):
    real(settings)
    assert guard.refuses(SANDBOX) and guard.refuses("lab.partner.com") == ""


def test_asking_for_a_sandbox_address_is_refused_on_a_real_server(settings, p, zoiko):
    real(settings)
    with pytest.raises(ZoikoError) as e:
        egress.ask(p.clinic.tenant_public_id, SANDBOX, "connector")
    assert list(e.value.fields) == ["sandbox_address"]


def test_approving_one_that_was_asked_for_earlier_is_refused(settings, p, zoiko):
    egress.ask(p.clinic.tenant_public_id, SANDBOX, "connector")       # a development server
    real(settings)
    with tenant_transaction(zoiko.ctx):
        ref = EgressPermit.objects.get(host=SANDBOX).public_id
        with pytest.raises(ZoikoError) as e:
            egress.decide(ref, step="approve", by="someone", data_country="GB")
    assert list(e.value.fields) == ["sandbox_address"]


def test_sending_to_a_sandbox_address_stops_on_a_real_server(settings, p, zoiko):
    real(settings)
    assert egress.may_send(p.clinic.tenant_public_id, f"https://{SANDBOX}/x", "connector") is False


def test_report_mode_logs_but_still_sends(settings, p, zoiko):
    real(settings)
    settings.ZOIKO_EGRESS = "report"
    assert egress.may_send(p.clinic.tenant_public_id, f"https://{SANDBOX}/x", "connector") is True
