# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""A capability is used only by those its approved statement names (GHE-08 AT07, DEV-620)."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.safety.models import IntendedPurpose
from tests.test_capability_gate import (  # noqa: F401 - fixtures
    code_of,
    dev_login,
    p,
    pack,
    set_country,
    world,
)
from tests.test_purposes import made, propose

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def limit(world, *roles):
    with tenant_transaction(world.ctx):
        IntendedPurpose.objects.filter(capability="booking").update(allowed_roles=list(roles))


def test_only_the_named_roles_may_use_it(world, p):
    set_country(world, p, "GB")
    pack(world, "booking")
    # Seeing a booking is never switched off (DEV-645), so the probe is one that keeps one: past
    # the gate it finds no such booking (404), which is not a refusal.
    keep = "bookings/NOPE/keep"
    assert p.post(keep, {}, subject="pat").status_code == 404        # no limit stated
    limit(world, "R04")
    r = p.post(keep, {}, subject="pat")
    assert r.status_code == 403 and code_of(r)["code"] == "POLICY_DENIED"
    limit(world, "R01", "R04")
    assert p.post(keep, {}, subject="pat").status_code == 404


def test_a_statement_takes_only_real_user_roles(world):
    world.staff("noor", "R12")
    assert made(world, allowed_roles=["R04", "R01", "R04"])["allowed_roles"] == ["R01", "R04"]
    for wrong in (["R99"], ["R12"], "R01", [1]):
        r = propose(world, allowed_roles=wrong)
        assert r.status_code == 422, wrong
