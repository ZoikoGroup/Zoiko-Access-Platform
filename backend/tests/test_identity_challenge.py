# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""A patient challenges what is in their record (GHE-06 AT-40, DEV-619): "something here is about
someone else". While the clinic has not answered, their results are held."""
import pytest

from tests.test_exchange import body, review_result
from tests.test_result_holds import delivered, dev_login, row_of, world  # noqa: F401 - fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def challenge(clinic):
    r = clinic.post("rights", {"type": "identity", "note": "That is not my address."},
                    subject="pat")
    assert r.status_code == 201, r.content
    return body(r)


def test_while_the_challenge_is_open_the_results_are_held_and_cannot_be_reviewed(world):
    _, clinic, lab = world
    request_id = delivered(clinic, lab)
    assert row_of(clinic, request_id)["held"] is None
    challenge(clinic)
    assert row_of(clinic, request_id)["held"] == "identity_check"
    refused = review_result(clinic, request_id)
    assert refused.status_code == 409 and body(refused)["fields"] == ["identity_check_open"]


def test_another_kind_of_request_holds_nothing(world):
    _, clinic, lab = world
    request_id = delivered(clinic, lab)
    assert clinic.post("rights", {"type": "correction", "note": "A spelling."},
                       subject="pat").status_code == 201
    assert row_of(clinic, request_id)["held"] is None
