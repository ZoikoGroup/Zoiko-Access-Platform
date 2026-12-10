"""GHE-08 AT14 (DEV-493): a preliminary or revoked report cannot satisfy "reviewed final". One rule,
`reviewed_final`, is shown to the clinic, the partner and the patient; a withdrawn report keeps its
history but is never shown to the patient as reviewed."""
import json

import pytest

from tests.test_batch9_batch10 import dev_login, review, sent_row, started  # noqa: F401
from tests.test_exchange import step
from tests.test_exchange import world as exchange_world  # noqa: F401 - a fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def mine(clinic, request_id):
    rows = json.loads(clinic.get("exchange/mine", subject="pat").content)["requests"]
    return next(r for r in rows if r["id"] == request_id)


def delivered_and_reviewed(clinic, lab):
    request_id = started(clinic, lab)
    assert step(lab, request_id, "deliver", result_ref="RES-0001").status_code == 200
    assert sent_row(clinic, request_id)["reviewed_final"] is False       # not reviewed yet
    assert review(clinic, request_id).status_code == 200
    return request_id


def test_a_reviewed_final_report_says_so_everywhere(exchange_world):  # noqa: F811
    _, clinic, lab = exchange_world
    request_id = delivered_and_reviewed(clinic, lab)
    assert sent_row(clinic, request_id)["reviewed_final"] is True
    seen = mine(clinic, request_id)
    assert seen["state"] == "reviewed" and seen["reviewed_final"] is True


def test_a_report_withdrawn_after_review_no_longer_counts_and_the_patient_is_told(exchange_world):  # noqa: F811
    _, clinic, lab = exchange_world
    request_id = delivered_and_reviewed(clinic, lab)
    assert step(lab, request_id, "withdraw", note="Sample mislabelled").status_code == 200
    row = sent_row(clinic, request_id)
    assert row["state"] == "reviewed" and row["withdrawn"] is True      # the history stays
    assert row["reviewed_final"] is False
    seen = mine(clinic, request_id)
    assert seen["state"] == "withdrawn" and seen["reviewed_final"] is False
    assert seen["values_ready"] is False


def test_a_correction_after_review_is_not_reviewed_final_until_reviewed_again(exchange_world):  # noqa: F811
    _, clinic, lab = exchange_world
    request_id = delivered_and_reviewed(clinic, lab)
    step(lab, request_id, "correct", result_ref="RES-0001", summary="Changed", flag="abnormal")
    assert sent_row(clinic, request_id)["reviewed_final"] is False
    assert review(clinic, request_id).status_code == 200
    assert sent_row(clinic, request_id)["reviewed_final"] is True
