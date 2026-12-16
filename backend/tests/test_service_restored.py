"""G-10 (DEV-628): closing a serious incident tells customers and partners service is restored."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedEmail
from tests.test_clinician import Practice
from tests.test_exchange import give_email
from tests.test_incidents import made, resolve
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
NOTICE = "Sign-in failed for some customers for two hours and is working again."


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def world():
    platform = Platform()
    platform.staff("sam", "R11")
    return platform, Practice()


def confirm_admin_email(clinic):
    """A clinic administrator whose address is confirmed."""
    admin = clinic.login("boss", "facility_user", "R13")
    give_email(clinic, admin, "boss@example.org")


def restored_emails(clinic) -> list[str]:
    with tenant_transaction(clinic.clinic.ctx):
        return [m.to_address for m in QueuedEmail.objects.filter(template_key="incident_restored")]


def serious(platform, severity="sev1") -> str:
    return str(made(platform, severity=severity))


def notices(clinic, subject="ops"):
    r = clinic.get("service-notices", subject=subject)
    assert r.status_code == 200, r.content
    return json.loads(r.content)["notices"]


def test_closing_a_serious_incident_emails_administrators_and_shows_the_notice(world):
    platform, clinic = world
    confirm_admin_email(clinic)
    assert notices(clinic) == []
    done = resolve(platform, serious(platform), restoration_notice=NOTICE)
    assert done.status_code == 200, done.content
    assert json.loads(done.content)["told"] == 1
    assert restored_emails(clinic) == ["boss@example.org"]
    assert [n["notice"] for n in notices(clinic)] == [NOTICE]


def test_a_minor_incident_sends_and_shows_nothing(world):
    platform, clinic = world
    confirm_admin_email(clinic)
    done = resolve(platform, serious(platform, "sev3"), restoration_notice=NOTICE)
    assert json.loads(done.content)["told"] == 0
    assert restored_emails(clinic) == [] and notices(clinic) == []


def test_a_patient_cannot_read_the_notices(world):
    _, clinic = world
    assert clinic.get("service-notices", subject="pat").status_code == 403
