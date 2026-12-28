# ruff: noqa: F811
"""A claim is made against the patient's own policy (DEV-749)."""
import json

import pytest

from tests.test_claims import TODAY, body, dev_login, send, world  # noqa: F401
from tests.test_coverage import add

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
MEMBER = "STAR-12345-6789"


def policy(clinic, payer, share=True, **over):
    """The patient records a policy with this payer's name, and by default shares it with staff."""
    made = add(clinic, insurer=payer.tenant_name, member_id=MEMBER, **over)
    assert made.status_code == 201, made.content
    if share:
        assert clinic.post("coverage/sharing", {"share": True}, subject="pat").status_code == 200
    return body(made)["coverage"]["id"]


def refused(r, field):
    assert r.status_code == 422, r.content
    assert field in json.loads(r.content)["fields"]


def claim_with(clinic, payer, coverage, **over):
    fields = {"coverage": coverage, "member_id": None, **over}
    return send(clinic, payer, **{k: v for k, v in fields.items() if v is not None})


def test_a_claim_made_against_the_policy_takes_its_member_id(world):
    _, clinic, payer = world
    cov = policy(clinic, payer)
    r = send(clinic, payer, coverage=cov, member_id="")
    assert r.status_code == 201, r.content
    sent = body(r)["claim"]
    assert sent["policy_checked"] is True and sent["coverage_ref"] == cov
    assert sent["member_tail"] == MEMBER[-4:]


def test_a_typed_member_id_must_match_the_policy(world):
    _, clinic, payer = world
    cov = policy(clinic, payer)
    refused(send(clinic, payer, coverage=cov, member_id="WRONG-0001"), "member_id")
    assert send(clinic, payer, coverage=cov, member_id=MEMBER).status_code == 201


def test_a_policy_with_another_insurer_is_refused(world):
    _, clinic, payer = world
    cov = body(add(clinic, insurer="Some Other Insurer", member_id=MEMBER))["coverage"]["id"]
    clinic.post("coverage/sharing", {"share": True}, subject="pat")
    refused(send(clinic, payer, coverage=cov), "coverage_payer")


def test_a_policy_not_in_force_on_the_service_date_is_refused(world):
    _, clinic, payer = world
    cov = policy(clinic, payer, valid_from="2020-01-01", valid_until="2020-12-31")
    refused(send(clinic, payer, coverage=cov), "coverage_not_in_force")


def test_a_policy_the_patient_has_not_shared_is_refused(world):
    _, clinic, payer = world
    cov = policy(clinic, payer, share=False)
    refused(send(clinic, payer, coverage=cov), "coverage_not_shared")


def test_a_policy_that_is_not_this_patients_is_refused(world):
    _, clinic, payer = world
    policy(clinic, payer)
    refused(send(clinic, payer, coverage="notapolicyid0000000000"), "coverage")


def test_a_claim_to_a_payer_the_patient_has_a_policy_with_must_say_which(world):
    _, clinic, payer = world
    policy(clinic, payer)
    refused(send(clinic, payer), "coverage")


def test_with_no_policy_on_file_the_typed_member_id_is_accepted_and_marked_unchecked(world):
    _, clinic, payer = world
    r = send(clinic, payer)
    assert r.status_code == 201, r.content
    sent = body(r)["claim"]
    assert sent["policy_checked"] is False and sent["coverage_ref"] == ""


def test_a_claim_naming_an_unusable_authorization_is_refused_not_a_server_error(world):
    """It used to answer 500: the reason was written with a colon, which a field name may not
    have."""
    _, clinic, payer = world
    refused(send(clinic, payer, authorization="nothere0000000000000000"),
            "authorization_not_found")
