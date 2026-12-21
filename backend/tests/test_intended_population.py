# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""A capability can be limited to patients of an age range, by its approved statement
(GHE-08 AT07, DEV-702). It applies to a patient using it for themselves; staff and doctors are
limited by the roles and specialties instead."""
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
KEEP = "bookings/NOPE/keep"          # past the gate it finds no such booking (404), not a refusal


def limit(world, low=None, high=None):
    with tenant_transaction(world.ctx):
        IntendedPurpose.objects.filter(capability="booking").update(min_age=low, max_age=high)


def open_market(world, p, born="1990-04-12"):
    set_country(world, p, "GB")
    pack(world, "booking")
    if born:
        r = p.post(f"people/{p.person}/profile", {"name": "Asha Rao", "birth_date": born,
                                                  "phone": "+44 7700 900123"}, subject="pat")
        assert r.status_code == 200, r.content


def refused(r):
    return r.status_code == 403 and code_of(r)["code"] == "POLICY_DENIED"


def test_a_patient_inside_the_age_range_is_let_through_and_one_outside_is_not(world, p):
    open_market(world, p)                                  # born 1990: 36 years old
    assert p.post(KEEP, {}, subject="pat").status_code == 404          # no limit stated
    limit(world, 18, 65)
    assert p.post(KEEP, {}, subject="pat").status_code == 404
    limit(world, 40, None)
    assert refused(p.post(KEEP, {}, subject="pat"))
    limit(world, None, 30)
    assert refused(p.post(KEEP, {}, subject="pat"))
    limit(world, 36, 36)
    assert p.post(KEEP, {}, subject="pat").status_code == 404          # the ends count


def test_a_patient_whose_age_is_not_on_record_is_refused_where_a_limit_is_stated(world, p):
    open_market(world, p, born="")
    assert p.post(KEEP, {}, subject="pat").status_code == 404          # no limit: as before
    limit(world, 18, None)
    assert refused(p.post(KEEP, {}, subject="pat"))


def test_staff_are_not_limited_by_the_patients_age(world, p):
    open_market(world, p)
    limit(world, 40, None)
    assert p.get("staff/booking-system", subject="ops").status_code == 200


def test_a_statement_takes_whole_ages_in_order(world):
    one = made(world, min_age=16, max_age=65)
    assert (one["min_age"], one["max_age"]) == (16, 65)
    for wrong in ({"min_age": -1}, {"max_age": 121}, {"min_age": "x"}, {"min_age": True},
                  {"min_age": 30, "max_age": 20}, {"max_age": 1.5}):
        assert propose(world, **wrong).status_code == 422, wrong
    none = made(world, capability="messaging")
    assert none["min_age"] is None and none["max_age"] is None
