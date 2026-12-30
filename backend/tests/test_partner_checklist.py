"""Decided 27 November 2026 (DEV-401): the first partners are one laboratory and one pharmacy, and
before going live a Zoiko officer records four checks: identity, a signed contract, the security
questionnaire and a passed sandbox test run."""
import json

import pytest

from modules.trust import api as trust
from tests.partner_support import CHECKS, check, record_all_checks
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def p():
    practice = Practice()
    practice.login("boss", trust.ActorType.FACILITY_USER, "R13")
    return practice


def partner(p, kind="partner.lab."):
    r = p.post("staff/integrations/partners", {"label": "First partner",
                                               "allowed_types": [kind]}, subject="boss")
    assert r.status_code == 201, r.content
    return json.loads(r.content)["client"]


def go_live(p, made):
    return p.post(f"staff/integrations/partners/{made['public_id']}/issue-secret", {},
                  subject="boss")


def test_there_are_four_checks_and_three_are_not_enough(p):
    made = partner(p)
    assert set(made["checks"]) == {"identity", "legal", "security", "sandbox_test",
                                   "independent_test", "dpia"}
    for which in CHECKS[:3]:
        assert check(p, made["public_id"], which).status_code == 200
    assert go_live(p, made).status_code == 403                     # no sandbox test run yet
    assert check(p, made["public_id"], "sandbox_test",
                 note="Ran the sandbox test suite: all passed").status_code == 200
    assert go_live(p, made).status_code == 403                     # no independent proof yet
    assert check(p, made["public_id"], "independent_test", subject="ztess",
                 note="Test report ref ITR-1 by an outside tester").status_code == 200
    assert go_live(p, made).status_code == 403                     # no privacy assessment yet
    assert check(p, made["public_id"], "dpia", note="DPIA ref DP-14 reviewed").status_code == 200
    assert go_live(p, made).status_code == 200


@pytest.mark.parametrize("kind", ["partner.lab.", "partner.pharmacy."])
def test_a_laboratory_or_a_pharmacy_can_go_live(p, kind):
    made = partner(p, kind)
    record_all_checks(p, made["public_id"])
    r = go_live(p, made)
    assert r.status_code == 200 and json.loads(r.content)["client"]["secret"]


@pytest.mark.parametrize("kind", ["partner.imaging.", "partner.payer."])
def test_other_kinds_of_partner_wait_even_with_every_check(p, kind):
    made = partner(p, kind)
    record_all_checks(p, made["public_id"])
    r = go_live(p, made)
    assert r.status_code == 403 and json.loads(r.content)["fields"] == ["partner_kind"]


def test_the_list_of_kinds_is_a_setting(p, settings):
    settings.PARTNER_LIVE_KINDS = ("partner.lab.", "partner.pharmacy.", "partner.imaging.")
    made = partner(p, "partner.imaging.")
    record_all_checks(p, made["public_id"])
    assert go_live(p, made).status_code == 200


# ---------------------------------------------- a live pharmacy also needs its licence (DEV-719)
def test_a_live_pharmacy_needs_its_licence_seen_as_a_fifth_check(p):
    made = partner(p, "partner.pharmacy.")
    assert set(made["checks"]) == {"identity", "legal", "security", "sandbox_test", "licence",
                                   "independent_test", "dpia"}
    for which in CHECKS:
        assert check(p, made["public_id"], which).status_code == 200
    assert check(p, made["public_id"], "independent_test", subject="ztess").status_code == 200
    assert check(p, made["public_id"], "dpia").status_code == 200
    assert go_live(p, made).status_code == 403                     # no licence yet
    assert check(p, made["public_id"], "licence",
                 note="Saw the pharmacy's licence from its regulator").status_code == 200
    r = go_live(p, made)
    assert r.status_code == 200 and json.loads(r.content)["client"]["secret"]


def test_a_laboratory_has_no_licence_check_and_cannot_be_given_one(p):
    made = partner(p, "partner.lab.")
    assert set(made["checks"]) == set(CHECKS) | {"independent_test", "dpia"}
    assert check(p, made["public_id"], "licence").status_code == 404


def test_the_licence_check_needs_a_note_like_the_others(p):
    made = partner(p, "partner.pharmacy.")
    assert check(p, made["public_id"], "licence", note="").status_code == 422


# ------------------------- a live partner also needs independent test proof (T-64, DEV-766)
def test_the_sandbox_tester_cannot_also_give_the_independent_proof(p):
    made = partner(p, "partner.lab.")
    assert check(p, made["public_id"], "sandbox_test").status_code == 200       # zsam
    r = check(p, made["public_id"], "independent_test")                          # zsam again
    assert r.status_code == 403 and json.loads(r.content)["fields"] == ["independent"]
    assert check(p, made["public_id"], "independent_test", subject="ztess").status_code == 200


def test_the_rule_holds_whichever_check_comes_first(p):
    made = partner(p, "partner.lab.")
    assert check(p, made["public_id"], "independent_test", subject="ztess").status_code == 200
    r = check(p, made["public_id"], "sandbox_test", subject="ztess")
    assert r.status_code == 403 and json.loads(r.content)["fields"] == ["independent"]
    assert check(p, made["public_id"], "sandbox_test").status_code == 200


def test_a_sandbox_partner_needs_no_independent_proof(p):
    r = p.post("staff/integrations/partners",
               {"label": "Test app", "allowed_types": ["partner.lab."], "environment": "sandbox"},
               subject="boss")
    made = json.loads(r.content)["client"]
    assert "independent_test" not in made["checks"]
    assert check(p, made["public_id"], "independent_test", subject="ztess").status_code == 404
    for which in CHECKS:
        assert check(p, made["public_id"], which).status_code == 200
    assert go_live(p, made).status_code == 200


def test_the_proof_needs_a_note_naming_the_report(p):
    made = partner(p, "partner.lab.")
    r = check(p, made["public_id"], "independent_test", note="", subject="ztess")
    assert r.status_code == 422


# ------------------------------- a live partner also needs its privacy assessment (T-46, DEV-770)
def test_a_live_partner_cannot_go_live_without_its_privacy_assessment(p):
    made = partner(p, "partner.lab.")
    for which in CHECKS:
        assert check(p, made["public_id"], which).status_code == 200
    assert check(p, made["public_id"], "independent_test", subject="ztess").status_code == 200
    r = go_live(p, made)
    assert r.status_code == 403                                    # only the DPIA is missing
    assert check(p, made["public_id"], "dpia", note="DPIA ref DP-14 reviewed").status_code == 200
    assert go_live(p, made).status_code == 200


def test_a_sandbox_partner_needs_no_privacy_assessment(p):
    r = p.post("staff/integrations/partners",
               {"label": "Test app", "allowed_types": ["partner.lab."], "environment": "sandbox"},
               subject="boss")
    made = json.loads(r.content)["client"]
    assert "dpia" not in made["checks"]
    assert check(p, made["public_id"], "dpia").status_code == 404


def test_the_privacy_assessment_needs_a_note_naming_it(p):
    made = partner(p, "partner.lab.")
    assert check(p, made["public_id"], "dpia", note="").status_code == 422
    assert check(p, made["public_id"], "dpia", note="ab").status_code == 422
