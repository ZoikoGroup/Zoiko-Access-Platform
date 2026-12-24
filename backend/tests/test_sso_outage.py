# ruff: noqa: F811
"""Support opens the staff password form while a customer's identity provider is down
(GHE-06 AT-38, DEV-761). Mostly what must be REFUSED: no reason, too long, a customer that never
required organization sign-in, a role that cannot write the platform; and the open window must
end by itself and leave patients and two-step sign-in alone."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.evidence.models import AuditEvent
from modules.trust.models import Tenant
from tests import sso_support as s
from tests.test_egress import platform as call
from tests.test_egress import zoiko as zoiko  # noqa: F401
from tests.test_sso_rule import ACME, PASSWORD, Site, require, sign_in

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_platform(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.GOOGLE_CLIENT_ID = settings.GOOGLE_CLIENT_SECRET = ""
    settings.SSO_REDIRECT_URIS = s.REDIRECT
    settings.SSO_PROVIDERS = json.dumps(ACME)


def open_it(w, site, who="sam", **over):
    body = {"minutes": 60, "reason": "The identity provider is down for everyone.", **over}
    return call(w, "POST", f"platform/customers/{site.tenant_public_id}/sso-outage", body, who)


def close_it(w, site, who="sam"):
    return call(w, "POST", f"platform/customers/{site.tenant_public_id}/sso-outage",
                {"end": True}, who)


def test_a_required_customer_has_no_password_until_support_opens_it_then_has_it(zoiko):
    site = Site()
    require(site)
    assert sign_in(site, "ops").status_code == 403            # the form is closed for staff
    r = open_it(zoiko, site)
    assert r.status_code == 200 and json.loads(r.content)["customer"]["until"]
    assert sign_in(site, "ops").status_code == 200            # the password is right: in
    assert sign_in(site, "ops", "Wrong-Password-1").status_code == 401   # still checked
    assert close_it(zoiko, site).status_code == 200
    assert sign_in(site, "ops").status_code == 403


def test_it_ends_by_itself(zoiko):
    site = Site()
    require(site)
    assert open_it(zoiko, site, minutes=5).status_code == 200
    with tenant_transaction(site.ctx):
        Tenant.objects.filter(id=site.ctx.tenant_id).update(
            sso_outage_until=utc_now() - dt.timedelta(seconds=1))
    assert sign_in(site, "ops").status_code == 403


def test_what_is_refused(zoiko):
    site = Site()
    require(site)
    assert open_it(zoiko, site, reason="down").status_code == 422
    assert open_it(zoiko, site, minutes=241).status_code == 422
    assert open_it(zoiko, site, minutes=0).status_code == 422
    assert open_it(zoiko, site, minutes="60").status_code == 422
    assert open_it(zoiko, site, who="iyer").status_code == 403           # safety cannot write
    assert sign_in(site, "ops").status_code == 403


def test_a_customer_that_never_required_it_has_nothing_to_open(zoiko):
    site = Site()
    assert open_it(zoiko, site).status_code == 409


def test_it_is_recorded_for_the_customer_and_opens_one_incident(zoiko):
    site = Site()
    require(site)
    open_it(zoiko, site)
    open_it(zoiko, site, minutes=30)                      # again: replaces, one incident stays
    with tenant_transaction(site.ctx):
        actions = list(AuditEvent.objects.values_list("action", flat=True))
    assert actions.count("tenant.sso_outage_opened") == 2
    incidents = json.loads(call(zoiko, "GET", "platform/incidents").content)
    titles = [i["title"] for i in incidents.get("incidents", incidents)]
    assert sum("Identity provider outage" in t for t in titles) == 1


def test_the_customers_administrator_sees_it_on_their_screen(zoiko):
    site = Site()
    token = require(site)
    from tests.test_sso_rule import call as api
    assert api("GET", "staff/sso-rule", token).json().get("outage_until", "") == ""
    open_it(zoiko, site)
    assert api("GET", "staff/sso-rule", token).json()["outage_until"]


def test_the_platform_overview_lists_who_requires_it_and_until_when(zoiko):
    site = Site()
    require(site)
    open_it(zoiko, site)
    rows = json.loads(call(zoiko, "GET", "platform/overview").content)["tenants"]
    mine = next(r for r in rows if r["id"] == site.tenant_public_id)
    assert mine["staff_sso_required"] is True and mine["sso_outage_until"]
    assert PASSWORD
