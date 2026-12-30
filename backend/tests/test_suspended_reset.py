"""A suspended customer's patients and administrator can still reset a forgotten password, so they
can reach their rights over their data; other staff cannot (GHE-04 AT-30; DEV-767)."""
import pytest
from django.core import mail

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.trust import api as trust
from modules.trust.models import Actor, Credential, Tenant
from tests.test_email import (
    NEW_PASSWORD,
    PASSWORD,
    deliver_mail,
    forgot,
    post,
    token_from,
    verified_patient,
)
from tests.test_policy import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def real_login_only(settings):
    settings.DEBUG = False
    settings.DEV_AUTH_STUB = False
    settings.PATIENT_APP_URL = "http://app.test"
    settings.STAFF_APP_URL = "http://staff.test"


@pytest.fixture
def site():
    world = World()
    with tenant_transaction(world.ctx):
        trust.set_self_registration(True, by="system")
    return world


def staff(site, role, login):
    who = site.person(role)
    with tenant_transaction(site.ctx):
        actor = Actor.objects.get(public_id=who)
        trust.set_password(who, login=login, password=PASSWORD, by="system")
        Credential.objects.filter(actor=actor).update(email=login, email_verified_at=utc_now())
    return who


def suspend(site):
    Tenant.objects.filter(id=site.ctx.tenant_id).update(status=trust.Status.SUSPENDED)


def sent_to(address):
    deliver_mail()
    return [m for m in mail.outbox if address in m.to]


def test_a_patient_of_a_suspended_customer_can_reset_their_password(site):
    verified_patient(site)
    suspend(site)
    assert forgot(site).status_code == 202
    [message] = sent_to("reset.me@example.org")
    r = post("reset-password", token=token_from(message), password=NEW_PASSWORD)
    assert r.status_code == 200
    assert post("login", organization=site.tenant_name, login="reset.me@example.org",
                password=NEW_PASSWORD).status_code == 200            # may sign in for rights only


def test_the_administrator_can_too(site):
    staff(site, "R13", "boss@example.org")
    suspend(site)
    forgot(site, login="boss@example.org")
    [message] = sent_to("boss@example.org")
    r = post("reset-password", token=token_from(message), password=NEW_PASSWORD)
    assert r.status_code == 200


def test_other_staff_get_no_link_and_the_answer_is_the_same(site):
    staff(site, "R04", "desk@example.org")
    suspend(site)
    r = forgot(site, login="desk@example.org")
    assert r.status_code == 202 and r.json() == {"sent": True}
    assert sent_to("desk@example.org") == []


def test_a_link_given_before_the_suspension_stops_working_for_other_staff(site):
    staff(site, "R04", "desk@example.org")
    forgot(site, login="desk@example.org")
    [message] = sent_to("desk@example.org")
    suspend(site)
    r = post("reset-password", token=token_from(message), password=NEW_PASSWORD)
    assert r.status_code == 422
    r = post("login", organization=site.tenant_name, login="desk@example.org", password=PASSWORD)
    assert r.status_code == 401


def test_an_ended_customer_still_gets_nothing(site):
    verified_patient(site)
    Tenant.objects.filter(id=site.ctx.tenant_id).update(status=trust.Status.ENDED)
    forgot(site)
    assert sent_to("reset.me@example.org") == []
