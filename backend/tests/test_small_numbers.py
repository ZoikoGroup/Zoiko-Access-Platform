# ruff: noqa: F811
"""Cross-customer totals hide small groups and what would reveal them (GHE-18 E-09, DEV-763)."""
import json

import pytest

from foundation import small_numbers as sn
from tests.test_egress import dev_login as _dev_login
from tests.test_egress import p as p  # noqa: F401
from tests.test_egress import platform as call
from tests.test_egress import zoiko as zoiko  # noqa: F401

dev_login = _dev_login


def test_big_groups_are_shown_with_their_total():
    shown, total = sn.protect({"GB": 40, "IE": 9})
    assert shown == {"GB": 40, "IE": 9} and total == 49


def test_a_small_group_is_hidden_and_so_is_what_would_reveal_it():
    shown, total = sn.protect({"GB": 40, "IE": 2})
    assert shown["IE"] is None and shown["GB"] is None   # 2 alone is a small group: GB hidden too
    assert total == 42                                    # what is hidden together is large


def test_hidden_groups_that_together_reach_the_minimum_are_enough():
    shown, total = sn.protect({"GB": 40, "IE": 3, "FR": 4})
    assert shown == {"GB": 40, "IE": None, "FR": None} and total == 47


def test_a_lone_small_group_drags_the_next_smallest_with_it():
    shown, total = sn.protect({"GB": 40, "IE": 2, "FR": 12})
    assert shown["IE"] is None and shown["FR"] is None and shown["GB"] == 40
    assert total == 54


def test_zero_stays_zero_and_a_single_tiny_group_hides_the_total():
    assert sn.protect({"GB": 0, "IE": 0}) == ({"GB": 0, "IE": 0}, 0)
    shown, total = sn.protect({"GB": 3})
    assert shown == {"GB": None} and total is None


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_the_route_returns_counts_only_and_hides_a_small_group(zoiko, p):
    r = call(zoiko, "GET", "platform/aggregates")
    assert r.status_code == 200
    body = json.loads(r.content)
    assert body["minimum_group"] == 5
    text = r.content.decode()
    assert p.clinic.tenant_public_id not in text and p.clinic.tenant_name not in text
    customers = next(m for m in body["measures"] if m["measure"] == "customers")
    assert all(g["count"] is None or g["count"] == 0 or g["count"] >= 5
               for g in customers["groups"])


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe")
def test_a_clinic_login_is_refused(zoiko, p):
    assert p.get("platform/aggregates", subject="boss").status_code in (403, 404)
