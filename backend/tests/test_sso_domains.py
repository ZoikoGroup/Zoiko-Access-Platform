# ruff: noqa: F811  (pytest fixtures imported from test_sso are named as arguments)
"""GHE-06 AT-06 (DEV-674, decided 16 December 2026): a foreign global account presents a valid
login. The provider vouching for an account (a personal Google or Microsoft account, or another
company's directory) is not enough for a customer's staff: the administrator lists the customer's
own domains, and a staff organization sign-in from anywhere else is refused and audited, links
made earlier included. A Google account must also be a Workspace account of one of the domains.
Patients are not affected, and an empty list allows any domain, as before."""
from typing import Any

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.trust import api as trust
from modules.trust.models import Actor, Credential, ExternalIdentity, Tenant
from modules.trust.sso_rule import foreign_account
from tests.test_sso import (  # noqa: F401 - fixtures
    PASSWORD,
    audit,
    idp,
    post,
    real_login_only,
    sign_in_with_provider,
    sign_up,
    site,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

DESK = "desk@northclinic.example"


def staff(site, login=DESK, role="R04"):
    actor = site.person(role)
    with tenant_transaction(site.ctx):
        trust.set_password(actor, login=login, password=PASSWORD, by="system", email=login)
        Credential.objects.filter(login=login).update(email_verified_at=utc_now())
    return actor


def domains(site, *names):
    with tenant_transaction(site.ctx):
        trust.set_staff_sso_domains(list(names), by="system")


def as_desk(site, idp, **over: Any):
    return sign_in_with_provider(site, idp, email=over.pop("email", DESK),
                                 sub=over.pop("sub", "desk-sub"), **over)


def test_with_no_domains_any_account_still_signs_in(site, idp):
    staff(site)
    assert as_desk(site, idp).status_code == 200


def test_an_account_from_the_customers_own_domain_signs_in(site, idp):
    staff(site)
    domains(site, "northclinic.example")
    assert as_desk(site, idp).status_code == 200


def test_a_personal_account_linked_earlier_is_refused_once_domains_are_set(site, idp):
    desk = staff(site)
    with tenant_transaction(site.ctx):
        ExternalIdentity.objects.create(
            actor=Actor.objects.get(public_id=desk), provider="acme", subject="personal-sub",
            email="desk.home@gmail.example", linked_at=utc_now(),
            cell_id=site.ctx.cell_id, tenant_id=site.ctx.tenant_id)
    personal = {"email": "desk.home@gmail.example", "sub": "personal-sub"}
    assert as_desk(site, idp, **personal).status_code == 200            # before: it worked
    domains(site, "northclinic.example")
    assert as_desk(site, idp, **personal).status_code == 401
    assert ("denied", "acme:foreign_account") in audit(site, "auth.sso_login")


def test_an_address_the_provider_did_not_verify_does_not_count_as_the_domain(site, idp):
    staff(site)
    assert as_desk(site, idp).status_code == 200                       # linked by subject
    domains(site, "northclinic.example")
    assert as_desk(site, idp, email_verified=False).status_code == 401


def test_patients_are_not_affected(site, idp):
    sign_up(site)                                    # a patient, at asha@example.org
    domains(site, "northclinic.example")
    assert sign_in_with_provider(site, idp).status_code == 200


def test_a_google_account_must_be_a_workspace_of_the_domain(site):
    desk = staff(site)
    domains(site, "northclinic.example")
    with tenant_transaction(site.ctx):
        tenant = Tenant.objects.get(id=site.ctx.tenant_id)
        actor = Actor.objects.get(public_id=desk)
        claims = {"email": DESK, "email_verified": True}
        assert foreign_account(tenant, actor, claims, "google") is True       # personal account
        assert foreign_account(tenant, actor, {**claims, "hd": "northclinic.example"},
                               "google") is False
        assert foreign_account(tenant, actor, {**claims, "hd": "other.example"}, "google") is True
        assert foreign_account(tenant, actor, claims, "acme") is False


def test_only_the_administrator_sets_the_domains_and_bad_ones_are_refused(site):
    staff(site, login="boss@northclinic.example", role="R13")
    staff(site)
    boss = post("auth/login", organization=site.tenant_name, login="boss@northclinic.example",
                password=PASSWORD).json()["token"]
    desk = post("auth/login", organization=site.tenant_name, login=DESK,
                password=PASSWORD).json()["token"]
    assert post("staff/sso-rule", desk, domains=["northclinic.example"]).status_code == 403
    assert post("staff/sso-rule", boss, domains=["not a domain"]).status_code == 422
    assert post("staff/sso-rule", boss, domains="northclinic.example").status_code == 422
    done = post("staff/sso-rule", boss, domains=["NorthClinic.example", "@north.example"])
    assert done.status_code == 200, done.content
    assert done.json()["domains"] == ["north.example", "northclinic.example"]
    assert done.json()["required"] is False                    # the rule itself is unchanged
    assert ("allowed", "2_domains") in audit(site, "tenant.staff_sso_domains")
