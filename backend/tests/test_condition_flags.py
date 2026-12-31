# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""A capability not approved for a condition refuses patients a clinician flagged with it
(GHE-08 AT07, DEV-786). The flag is a code from a short fixed list, never text."""
import json
from typing import Any

import pytest

from foundation.cell_context import tenant_transaction
from modules.safety import api as safety
from modules.safety.models import IntendedPurpose
from tests.test_intended_population_clinicians import limit, open_market, refused
from tests.test_market_off_messages_referrals import c, dev_login, world  # noqa: F401 - fixtures

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def exclude(world, capability: str, codes: list[str]) -> None:
    with tenant_transaction(world.ctx):
        assert IntendedPurpose.objects.filter(capability=capability).update(
            excluded_conditions=codes) > 0


def flag(c, code: str, subject: str = "doc") -> Any:
    return c.post(f"clinician/patients/{c.person}/conditions", {"code": code}, subject=subject)


def test_a_doctor_sets_and_clears_a_flag_and_the_patient_can_see_it(world, c, settings):
    open_market(world, c, settings)
    made = flag(c, "pregnancy")
    assert made.status_code == 201, made.content
    body = json.loads(made.content)["condition"]
    assert body["code"] == "pregnancy" and body["status"] == "active"
    mine = json.loads(c.get("my/conditions", subject="pat").content)["conditions"]
    assert [m["code"] for m in mine] == ["pregnancy"]
    assert "set_by" not in mine[0]
    cleared = c.post(f"clinician/conditions/{body['id']}/clear", {}, subject="doc")
    assert cleared.status_code == 200 and json.loads(cleared.content)["condition"][
        "status"] == "cleared"
    assert json.loads(c.get("my/conditions", subject="pat").content)["conditions"] == []
    listed = json.loads(c.get(f"clinician/patients/{c.person}/conditions", subject="doc").content)
    assert [x["status"] for x in listed["conditions"]] == ["cleared"]     # never deleted


def test_only_a_code_from_the_list_is_accepted(world, c, settings):
    open_market(world, c, settings)
    for bad in ("type 2 diabetes mellitus", "", None, 7, "PREGNANCY"):
        r = flag(c, bad)                                         # type: ignore[arg-type]
        assert r.status_code == 422, (bad, r.content)
    assert flag(c, "diabetes").status_code == 201
    assert flag(c, "diabetes").status_code == 409                # already flagged


def test_a_patient_and_the_clinic_staff_cannot_set_a_flag(world, c, settings):
    open_market(world, c, settings)
    assert flag(c, "cardiac", subject="pat").status_code in (401, 403)
    assert flag(c, "cardiac", subject="ops").status_code in (401, 403)


def test_a_statement_not_approved_for_a_condition_refuses_a_flagged_patient(world, c, settings):
    open_market(world, c, settings)
    exclude(world, "referrals", ["pregnancy"])
    assert c.refer().status_code == 201                          # no flag: not refused
    assert flag(c, "pregnancy").status_code == 201
    r = c.refer()
    assert refused(r), r.content
    assert "pregnan" not in r.content.decode().lower()           # the answer does not say why


def test_a_flag_for_another_condition_does_not_refuse(world, c, settings):
    open_market(world, c, settings)
    exclude(world, "referrals", ["pregnancy"])
    assert flag(c, "diabetes").status_code == 201
    assert c.refer().status_code == 201


def test_clearing_the_flag_lets_the_patient_through_again(world, c, settings):
    open_market(world, c, settings)
    exclude(world, "messaging", ["epilepsy"])
    made = json.loads(flag(c, "epilepsy").content)["condition"]
    body = {"subject": "A question", "body": "Hello"}
    assert refused(c.post("messages/threads", body, subject="pat"))      # the patient themselves
    c.post(f"clinician/conditions/{made['id']}/clear", {}, subject="doc")
    assert c.post("messages/threads", body, subject="pat").status_code == 201


def test_it_works_together_with_the_age_limit(world, c, settings):
    open_market(world, c, settings)                              # born 1990
    exclude(world, "referrals", ["cardiac"])
    limit(world, "referrals", 18, 65)
    assert c.refer().status_code == 201
    flag(c, "cardiac")
    assert refused(c.refer())
    limit(world, "referrals", 50, None)
    exclude(world, "referrals", [])
    assert refused(c.refer())                                    # the age limit still holds


def test_in_report_mode_a_flagged_patient_is_logged_but_let_through(world, c, settings, caplog):
    open_market(world, c, settings)
    exclude(world, "referrals", ["renal_impairment"])
    flag(c, "renal_impairment")
    settings.ZOIKO_PACK_GATING = "report"
    with caplog.at_level("WARNING", logger="zoiko.pack_gating"):
        assert c.refer().status_code == 201
    assert "would_refuse patient age capability=referrals" in caplog.text


def test_with_gating_off_a_flagged_patient_is_not_checked(world, c, settings):
    open_market(world, c, settings)
    exclude(world, "referrals", ["renal_impairment"])
    flag(c, "renal_impairment")
    settings.ZOIKO_PACK_GATING = "off"
    assert c.refer().status_code == 201


def test_a_statement_can_only_name_known_codes(world):
    for bad in ("pregnancy", ["not_a_code"], [3], {"a": 1}):
        with pytest.raises(Exception, match="VALIDATION|validation"):
            safety.conditions.clean_codes(bad)
    assert safety.conditions.clean_codes(["cardiac", "pregnancy", "cardiac"]) == [
        "cardiac", "pregnancy"]
    assert safety.conditions.clean_codes(None) == []
