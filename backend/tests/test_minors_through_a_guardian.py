# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""A capability whose approved statement is for adults cannot be used for a child through a
guardian (GHE-08 AT08, DEV-705). What a guardian may do for a child at all is chosen by staff
(test_guardian_scope.py); the age limit is checked against the child, not the guardian."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.safety.models import IntendedPurpose
from tests.test_attention import empty_service
from tests.test_capability_gate import (  # noqa: F401 - fixtures
    code_of,
    dev_login,
    p,
    pack,
    set_country,
    world,
)
from tests.test_family import approved, booking_for

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def limit(world, capability, low=None, high=None):
    with tenant_transaction(world.ctx):
        assert IntendedPurpose.objects.filter(capability=capability).update(
            min_age=low, max_age=high) > 0


def refused(r):
    return r.status_code == 403 and code_of(r)["code"] == "POLICY_DENIED"


@pytest.fixture
def child(world, p, settings):
    settings.ZOIKO_PACK_GATING = "enforce"
    set_country(world, p, "GB")
    pack(world, "booking", "messaging", "waiting_list", "provider_directory")
    return approved(p)["person"]                       # born 2018: a child


def test_a_guardian_can_book_for_a_child_while_no_age_is_stated(child, p):
    assert booking_for(p, child).status_code == 201


def test_a_guardian_cannot_book_for_a_child_where_the_statement_is_for_adults(world, child, p):
    limit(world, "booking", 18, None)
    r = booking_for(p, child)
    assert refused(r), r.content


def test_a_guardian_can_book_for_a_child_where_the_statement_covers_children(world, child, p):
    limit(world, "booking", 0, 17)
    assert booking_for(p, child).status_code == 201


def test_a_guardian_cannot_start_a_thread_for_a_child_where_the_statement_is_for_adults(
        world, child, p):
    body = {"subject": "A question", "body": "Hello", "person": child}
    assert p.post("messages/threads", body, subject="pat").status_code == 201
    limit(world, "messaging", 18, None)
    r = p.post("messages/threads", body, subject="pat")
    assert refused(r), json.loads(r.content)


def test_a_guardian_cannot_put_a_child_on_a_waiting_list_where_the_statement_is_for_adults(
        world, child, p):
    body = {"service": empty_service(p), "person": child}
    assert p.post("waitlist", body, subject="pat").status_code == 201
    limit(world, "waiting_list", 18, None)
    r = p.post("waitlist", body, subject="pat")
    assert refused(r), json.loads(r.content)
