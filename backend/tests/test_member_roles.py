# ruff: noqa: F811  (the web fixture is shared with test_team)
"""DEV-444: an administrator sees what each role may do and adds or ends a team member's roles.

URL document: /portal/{role}/permissions. Nobody changes their own roles, a doctor's role goes only
to a doctor's login, a person's only role is not ended (suspend them instead), and every change is
audited with the history kept.
"""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.evidence.models import AuditEvent
from modules.policy.api import role_capabilities
from tests.test_team import dev_login, directory, invite, web  # noqa: F401  (fixtures)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def ids(web):
    return {m["login"]: m["id"] for m in directory(web)["staff"]}


def roles_of(web, login):
    member = next(m for m in directory(web)["staff"] if m["login"] == login)
    return {r["role"]: r["status"] for r in member["roles"]}


def add(web, member, role, subject="boss"):
    return web.post(f"staff/members/{member}/roles", {"role": role}, subject=subject)


def end(web, member, role, reason="Moved to another team", subject="boss"):
    return web.post(f"staff/members/{member}/roles/{role}/end", {"reason": reason},
                    subject=subject)


def test_each_role_offered_says_what_it_may_do_from_the_server_rules(web):
    roles = {r["code"]: r for r in directory(web)["grantable_roles"]}
    assert set(roles) == {"R03", "R04", "R13"}
    assert roles["R04"]["can"] == role_capabilities("R04")
    assert roles["R13"]["can"] and roles["R03"]["login_kind"] == "clinician"


def test_the_administrator_adds_a_role_and_it_takes_effect(web):
    desk = ids(web)["desk"]
    assert invite(web, "x@example.org", "R04", subject="desk").status_code == 403
    r = add(web, desk, "R13")
    assert r.status_code == 201 and json.loads(r.content)["member"]["role"] == "R13"
    assert roles_of(web, "desk") == {"R04": "active", "R13": "active"}
    assert invite(web, "x@example.org", "R04", subject="desk").status_code == 201
    assert add(web, desk, "R13").status_code == 409                 # held already


def test_what_cannot_be_added(web):
    found = ids(web)
    assert add(web, found["boss"], "R04").status_code == 403        # not your own roles
    assert add(web, found["desk"], "R03").status_code == 403        # a doctor's role: doctors only
    assert add(web, found["desk"], "R11").status_code == 422        # not handed out here
    assert add(web, "nobody", "R13").status_code == 404
    assert add(web, found["boss"], "R13", subject="desk").status_code == 403   # not an admin


def test_the_administrator_ends_a_role_with_a_reason_and_the_history_stays(web):
    desk = ids(web)["desk"]
    add(web, desk, "R13")
    assert end(web, desk, "R13", reason="no").status_code == 422     # a reason is needed
    assert end(web, desk, "R13").status_code == 200
    assert roles_of(web, "desk") == {"R04": "active", "R13": "ended"}
    assert invite(web, "x@example.org", "R04", subject="desk").status_code == 403
    assert end(web, desk, "R13").status_code == 404                  # not held any more


def test_what_cannot_be_ended(web):
    found = ids(web)
    assert end(web, found["desk"], "R04").status_code == 409         # their only role: suspend
    assert end(web, found["boss"], "R13").status_code == 403         # not your own
    add(web, found["desk"], "R13")
    assert end(web, found["boss"], "R13", subject="desk").status_code == 409   # boss's only role
    assert end(web, found["desk"], "R04", subject="desk").status_code == 403   # nor their own


def test_every_role_change_is_audited(web):
    desk = ids(web)["desk"]
    add(web, desk, "R13")
    end(web, desk, "R13")
    with tenant_transaction(web.clinic.ctx):
        actions = set(AuditEvent.objects.filter(tenant_id=web.clinic.ctx.tenant_id)
                      .values_list("action", flat=True))
    assert {"staff.role_added", "staff.role_ended", "role.assign", "role.end"} <= actions
