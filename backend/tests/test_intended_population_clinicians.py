# ruff: noqa: F811  (pytest fixtures imported from other test files are named as arguments)
"""The age limit of a capability's approved statement also holds when it is a doctor, a guardian
or the clinic who starts something for a patient, not only the patient for themselves
(GHE-08 AT07, DEV-704). Only starting something new is checked: what is already open is not."""
import json

import pytest

from foundation.cell_context import tenant_transaction
from modules.safety.models import IntendedPurpose
from tests.test_country_deadline import set_country
from tests.test_market_off_messages_referrals import c, dev_login, world  # noqa: F401 - fixtures
from tests.test_packs import full, signed
from tests.test_referral import issued

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def open_market(world, c, settings, born="1990-04-12"):
    settings.ZOIKO_PACK_GATING = "enforce"
    set_country(world, c, "GB")
    manifest = full()
    manifest["capabilities"] = {name: True for name in (
        "booking", "messaging", "referrals", "provider_directory")}
    signed(world, manifest=manifest)
    if born:
        r = c.post(f"people/{c.person}/profile", {"name": "Asha Rao", "birth_date": born,
                                                  "phone": "+44 7700 900123"}, subject="pat")
        assert r.status_code == 200, r.content


def limit(world, capability, low=None, high=None):
    with tenant_transaction(world.ctx):
        assert IntendedPurpose.objects.filter(capability=capability).update(
            min_age=low, max_age=high) > 0


def refused(r):
    return r.status_code == 403 and json.loads(r.content)["code"] == "POLICY_DENIED"


def test_a_doctor_cannot_refer_a_patient_outside_the_age_range(world, c, settings):
    open_market(world, c, settings)                         # born 1990: 36 years old
    limit(world, "referrals", 40, None)
    r = c.refer()
    assert refused(r), r.content
    limit(world, "referrals", 18, 65)
    assert c.refer().status_code == 201


def test_a_patient_with_no_birth_date_is_refused_where_a_limit_is_stated(world, c, settings):
    open_market(world, c, settings, born="")
    assert c.refer().status_code == 201                      # no limit: as before
    limit(world, "referrals", 18, None)
    assert refused(c.refer())


def test_a_referral_already_open_can_be_questioned_but_not_accepted_outside_the_range(
        world, c, settings):
    open_market(world, c, settings)
    made = issued(c)
    limit(world, "referrals", None, 30)
    assert refused(c.decide(made["id"], "accepted"))
    asked = c.decide(made["id"], "needs_info", "Which side is the pain?")
    assert asked.status_code == 200, asked.content


def test_a_patient_starting_a_thread_is_held_to_the_age_range_too(world, c, settings):
    open_market(world, c, settings)
    body = {"subject": "A question", "body": "Hello"}
    assert c.post("messages/threads", body, subject="pat").status_code == 201
    limit(world, "messaging", 40, None)
    assert refused(c.post("messages/threads", body, subject="pat"))


def test_with_gating_off_nothing_is_checked(world, c, settings):
    open_market(world, c, settings)
    limit(world, "referrals", 40, None)
    settings.ZOIKO_PACK_GATING = "off"
    assert c.refer().status_code == 201


def test_in_report_mode_a_patient_outside_the_range_is_logged_but_let_through(
        world, c, settings, caplog):
    open_market(world, c, settings)
    limit(world, "referrals", 40, None)
    settings.ZOIKO_PACK_GATING = "report"
    with caplog.at_level("WARNING", logger="zoiko.pack_gating"):
        assert c.refer().status_code == 201
    assert "would_refuse patient age capability=referrals" in caplog.text


# ------------------------------------------- roles and specialties on the in-view starters
def limit_users(world, capability, roles=(), specialties=()):
    with tenant_transaction(world.ctx):
        assert IntendedPurpose.objects.filter(capability=capability).update(
            allowed_roles=list(roles), allowed_specialties=list(specialties)) > 0


def test_a_statement_limited_to_other_roles_stops_a_new_referral_thread_and_booking(
        world, c, settings):
    """GHE-08 AT07: the starters are checked in the view, outside the route table, so the roles
    an approved statement names must be applied there too (review finding, DEV-728)."""
    open_market(world, c, settings)
    limit_users(world, "referrals", roles=("R05",))
    limit_users(world, "messaging", roles=("R03",))
    limit_users(world, "booking", roles=("R03",))
    assert refused(c.refer())
    assert refused(c.post("messages/threads", {"subject": "A question", "body": "Hello"},
                          subject="pat"))
    assert refused(c.post("bookings", {}, subject="pat"))
    limit_users(world, "referrals", roles=("R03",))
    limit_users(world, "messaging", roles=("R01",))
    assert c.refer().status_code == 201
    assert c.post("messages/threads", {"subject": "A question", "body": "Hello"},
                  subject="pat").status_code == 201


def test_a_doctor_without_the_named_specialty_cannot_start_a_referral(world, c, settings):
    open_market(world, c, settings)
    limit_users(world, "referrals", specialties=("Cardiology",))
    assert refused(c.refer())
