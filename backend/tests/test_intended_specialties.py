# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""A capability is used only by doctors holding a specialty its approved statement names
(GHE-08 AT07, DEV-701). Other roles are limited by the roles list alone."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.timeutil import utc_now
from modules.safety.models import IntendedPurpose
from modules.trust import api as trust
from modules.trust.models import Qualification
from tests.test_capability_gate import (  # noqa: F401 - fixtures
    code_of,
    dev_login,
    p,
    pack,
    set_country,
    world,
)
from tests.test_purposes import made, propose
from tests.test_qualifications import add, check

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
SCHEDULE = "clinician/schedule"


def limit(world, *specialties):
    with tenant_transaction(world.ctx):
        IntendedPurpose.objects.filter(capability="booking").update(
            allowed_specialties=list(specialties))


def open_market(world, p):
    p.login("boss", trust.ActorType.FACILITY_USER, "R13")      # the administrator who checks
    set_country(world, p, "GB")
    pack(world, "booking")


def specialty(p, title="Cardiology", checked=True):
    r = add(p, kind="specialty", title=title)
    assert r.status_code == 201, r.content
    ref = json.loads(r.content)["qualifications"][-1]["id"]
    if checked:
        assert check(p, ref).status_code == 200
    return ref


def test_a_doctor_without_the_named_specialty_is_refused_and_one_with_it_is_not(world, p):
    open_market(world, p)
    assert p.get(SCHEDULE, subject="doc").status_code == 200       # no limit stated
    limit(world, "Cardiology")
    r = p.get(SCHEDULE, subject="doc")
    assert r.status_code == 403 and code_of(r)["code"] == "POLICY_DENIED"
    specialty(p, "cardiology")                                     # case does not matter
    assert p.get(SCHEDULE, subject="doc").status_code == 200


def test_a_specialty_written_down_but_not_checked_counts_for_nothing(world, p):
    open_market(world, p)
    limit(world, "Cardiology")
    specialty(p, "Cardiology", checked=False)
    assert p.get(SCHEDULE, subject="doc").status_code == 403


def test_an_expired_or_a_different_specialty_counts_for_nothing(world, p):
    open_market(world, p)
    limit(world, "Cardiology")
    specialty(p, "Dermatology")
    assert p.get(SCHEDULE, subject="doc").status_code == 403
    specialty(p, "Cardiology")
    assert p.get(SCHEDULE, subject="doc").status_code == 200
    with tenant_transaction(p.clinic.ctx):
        Qualification.objects.filter(title="Cardiology").update(
            expires_on=utc_now().date() - dt.timedelta(days=1))
    assert p.get(SCHEDULE, subject="doc").status_code == 403


def test_staff_who_are_not_doctors_are_limited_by_roles_not_specialty(world, p):
    open_market(world, p)
    limit(world, "Cardiology")
    assert p.get("staff/booking-system", subject="ops").status_code == 200


def test_a_statement_takes_a_short_list_of_real_specialty_names(world):
    one = made(world, allowed_specialties=["Cardiology", "cardiology ", "Dermatology"])
    assert one["allowed_specialties"] == ["Cardiology", "Dermatology"]
    for wrong in ("Cardiology", [1], [""], ["x"], ["a" * 61], [f"Spec{i}" for i in range(11)]):
        assert propose(world, allowed_specialties=wrong).status_code == 422, wrong
