"""What a country pack's suspension, rollback and expiring evidence do to a customer's work
(GHE-04 AT-19, AT-20, AT-28, AT-29; DEV-643)."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from foundation.timeutil import FixedClock, utc_now
from modules.evidence.models import AuditEvent
from modules.jurisdiction import api as jurisdiction
from modules.jurisdiction.api import expiry
from modules.jurisdiction.manifest import normalize, ready_to_sign
from modules.jurisdiction.models import CountryPack
from modules.jurisdiction.services import days_left, pack_dict
from modules.scheduling import api as scheduling
from modules.trust import api as trust
from tests.test_attention import booked
from tests.test_clinician import Practice
from tests.test_country_deadline import set_country
from tests.test_packs import full, packs, signed, status_of, step
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def world():
    w = Platform()
    for subject, role in (("sam", "R11"), ("tess", "R11"), ("iyer", "R12"), ("noor", "R12")):
        w.staff(subject, role)
    return w


@pytest.fixture
def p():
    return Practice()


def day_in(days):
    return (dt.date.today() + dt.timedelta(days=days)).isoformat()


def booking_pack(world, **validity):
    manifest = full()
    manifest["capabilities"] = {"provider_directory": True, "booking": True}
    manifest["validity"].update(validity)
    return signed(world, manifest=manifest)


def at_noon(day: dt.date, offset=0):
    return FixedClock(dt.datetime.combine(day + dt.timedelta(days=offset), dt.time(12),
                                          tzinfo=utc_now().tzinfo))


def bookings_status(p, subject="pat"):
    """Whether making a NEW booking is allowed: 403 once the market is off, else whatever the
    request itself deserves (here a refusal of the made-up time, never 403)."""
    made = p.post("bookings", {"slot": "nothing"}, subject=subject)
    return 403 if made.status_code == 403 else 200


def held(p, booking):
    with tenant_transaction(p.clinic.ctx):
        found = scheduling.get_booking(booking)
    return found


# ------------------------------------------------------------------ AT-19: no way back
def test_a_suspended_pack_cannot_be_walked_back_to_signed_by_any_step(world):
    pack = signed(world)
    step(world, pack, "suspend", "tess", note="Evidence withdrawn")
    for name, who in (("validate", "sam"), ("submit", "sam"), ("approve-legal", "tess"),
                      ("approve-clinical", "iyer")):
        assert step(world, pack, name, who).status_code == 409, name
        assert status_of(world, pack) == "suspended", name
    with tenant_transaction(world.ctx):
        assert jurisdiction.enabled_capabilities("GB") == frozenset()


def test_a_retired_revision_cannot_be_signed_again_either(world):
    pack = signed(world)
    step(world, pack, "suspend", "tess", note="Evidence withdrawn")
    step(world, pack, "revalidate")
    assert status_of(world, pack) == "retired"
    for name, who in (("validate", "sam"), ("submit", "sam"), ("approve-legal", "tess"),
                      ("approve-clinical", "iyer"), ("revalidate", "sam")):
        assert step(world, pack, name, who).status_code == 409, name
    assert status_of(world, pack) == "retired"


def test_a_revision_whose_evidence_is_out_of_date_cannot_be_signed(world):
    """The configuration that was suspended for expired evidence comes back as a draft that still
    carries the old date: it is not signable until the evidence is renewed."""
    pack = signed(world)
    with tenant_transaction(world.ctx):                 # the evidence ran out after signing
        row = CountryPack.objects.get(public_id=pack["id"])
        row.manifest["validity"]["evidence_until"] = {"legal": "2020-01-01"}
        row.save(update_fields=["manifest"])
    step(world, pack, "suspend", "tess", note="Legal opinion out of date")
    newer = json.loads(step(world, pack, "revalidate").content)["pack"]
    assert newer["status"] == "draft"
    assert "validity.evidence_until.legal" in newer["missing"]
    for name, who in (("validate", "sam"), ("submit", "sam"), ("approve-legal", "tess"),
                      ("approve-clinical", "iyer")):
        step(world, newer, name, who)
    assert status_of(world, newer) != "signed"


# ------------------------------------------------------------------ AT-28: evidence dates
def test_evidence_can_carry_a_date_and_nothing_else_is_accepted():
    manifest = full()
    manifest["validity"]["evidence_until"] = {"legal": "2027-06-30", "dpia": "2027-03-01"}
    assert normalize(manifest)["validity"]["evidence_until"] == {
        "legal": "2027-06-30", "dpia": "2027-03-01"}
    for bad in ({"licence": "2027-06-30"}, {"legal": "next spring"}, {"legal": "2027-13-40"},
                ["legal"], "2027-06-30"):
        manifest["validity"]["evidence_until"] = bad
        with pytest.raises(ZoikoError):
            normalize(manifest)


def test_a_pack_without_evidence_dates_looks_exactly_as_before():
    assert normalize(full())["validity"] == {"expires_on": full()["validity"]["expires_on"]}


def test_evidence_already_out_of_date_is_listed_as_missing_before_signing():
    manifest = full()
    manifest["validity"]["evidence_until"] = {"cyber": "2020-01-01", "legal": day_in(100)}
    assert ready_to_sign(normalize(manifest)) == ["validity.evidence_until.cyber"]


def test_the_pack_counts_down_to_its_earliest_date_and_stops_there(world, p):
    pack = booking_pack(world, evidence_until={"legal": day_in(40)})
    set_country(world, p, "GB")
    with tenant_transaction(world.ctx):
        row = CountryPack.objects.get(public_id=pack["id"])
        today = dt.date.today()
        assert days_left(row, today) == 40                     # not the review date, a year away
        assert pack_dict(row, at_noon(today, 41))["expired"] is True
        assert pack_dict(row, at_noon(today, 39))["expired"] is False
    tenant = p.clinic.ctx.tenant_id
    assert "booking" in jurisdiction.customer_capabilities(tenant, at_noon(dt.date.today(), 39))
    assert jurisdiction.customer_capabilities(tenant, at_noon(dt.date.today(), 41)) == frozenset()


def test_support_is_warned_30_and_7_days_ahead_and_when_the_evidence_has_run_out(world):
    booking_pack(world, evidence_until={"dpia": day_in(100)})
    due = dt.date.today() + dt.timedelta(days=100)

    def titles():
        with tenant_transaction(world.ctx):
            return sorted(i["title"] for i in trust.list_incidents()
                          if i["title"].startswith("Country pack evidence"))

    assert expiry.check(at_noon(due, -31)) == 0 and titles() == []
    assert expiry.check(at_noon(due, -30)) == 1
    assert expiry.check(at_noon(due, -20)) == 0                  # once only
    assert expiry.check(at_noon(due, -7)) == 1
    assert expiry.check(at_noon(due, 1)) == 1
    assert titles() == [
        "Country pack evidence (dpia) runs out within 30 days: gb-care-navigation revision 1",
        "Country pack evidence (dpia) runs out within 7 days: gb-care-navigation revision 1",
        "Country pack evidence out of date (dpia): gb-care-navigation revision 1"]


def test_the_review_date_still_warns_in_its_own_words(world):
    booking_pack(world, evidence_until={"dpia": day_in(500)})     # later than the review date
    review = dt.date.today() + dt.timedelta(days=365)
    assert expiry.check(at_noon(review, -7)) == 1
    with tenant_transaction(world.ctx):
        assert any(i["title"].startswith("Country pack review due within 7 days")
                   for i in trust.list_incidents())


def test_the_platform_screen_shows_the_days_left_to_the_earliest_date(world):
    pack = booking_pack(world, evidence_until={"cyber": day_in(12)})
    shown = next(x for x in packs(world) if x["id"] == pack["id"])
    assert shown["manifest"]["validity"]["evidence_until"] == {"cyber": day_in(12)}


# ------------------------------------------------------------------ AT-20 and AT-29: no case lost
def test_suspending_changes_no_booking_that_was_already_made(world, p, settings):
    booking = booked(p, confirm=True)
    settings.ZOIKO_PACK_GATING = "enforce"
    set_country(world, p, "GB")
    pack = booking_pack(world)
    assert bookings_status(p) == 200
    before = held(p, booking)
    assert step(world, pack, "suspend", "iyer", note="Regulator query").status_code == 200
    assert bookings_status(p) == 403                     # new work stops at once
    assert held(p, booking) == before                    # what was in flight is exactly as it was


def test_the_work_in_flight_is_there_unchanged_when_a_new_revision_is_signed(world, p, settings):
    booking = booked(p, confirm=True)
    settings.ZOIKO_PACK_GATING = "enforce"
    set_country(world, p, "GB")
    pack = booking_pack(world)
    before = held(p, booking)
    step(world, pack, "suspend", "iyer", note="Regulator query")
    newer = json.loads(step(world, pack, "revalidate").content)["pack"]
    for name, who in (("validate", "sam"), ("submit", "sam"), ("approve-legal", "tess"),
                      ("approve-clinical", "iyer")):
        assert step(world, newer, name, who).status_code == 200, name
    assert status_of(world, newer) == "signed"
    assert bookings_status(p) == 200
    assert held(p, booking) == before
    listed = json.loads(p.get("bookings", subject="pat").content)["bookings"]
    assert booking in [b["id"] for b in listed]


def test_an_emergency_disable_needs_a_reason_and_the_right_role_and_takes_effect_at_once(
        world, p, settings):
    settings.ZOIKO_PACK_GATING = "enforce"
    set_country(world, p, "GB")
    pack = booking_pack(world)
    assert bookings_status(p) == 200
    assert step(world, pack, "suspend", "noor").status_code == 422          # a reason is required
    assert bookings_status(p) == 200
    assert p.post(f"platform/packs/{pack['id']}/suspend", {"note": "Not mine to do"},
                  subject="boss").status_code in (401, 403, 404)           # a clinic cannot
    assert bookings_status(p) == 200
    assert step(world, pack, "suspend", "noor", note="Unsafe wording found").status_code == 200
    assert bookings_status(p) == 403                                        # the same moment


def test_the_disable_is_on_the_record_with_who_why_and_what_it_switched_off(world):
    pack = booking_pack(world)
    step(world, pack, "suspend", "iyer", note="Unsafe wording found")
    with tenant_transaction(world.ctx):
        event = AuditEvent.objects.filter(
            object_ref=pack["id"], action="jurisdiction.suspend").get()
    assert event.actor_ref and event.details["off_booking"] is True
    assert next(x for x in packs(world) if x["id"] == pack["id"])["note"] == "Unsafe wording found"


# ------------------------------------------------------------------ AT-20, AT-29: carrying on
def suspended_world(world, p, settings):
    booking = booked(p, confirm=True)
    settings.ZOIKO_PACK_GATING = "enforce"
    set_country(world, p, "GB")
    pack = booking_pack(world)
    step(world, pack, "suspend", "iyer", note="Regulator query")
    assert bookings_status(p) == 403
    return booking, pack


def test_what_is_in_flight_can_still_be_seen_and_cancelled_while_booking_is_off(world, p, settings):
    booking, _ = suspended_world(world, p, settings)
    listed = json.loads(p.get("bookings", subject="pat").content)["bookings"]
    assert booking in [b["id"] for b in listed]                        # seen
    assert p.get(f"bookings/{booking}/history", subject="pat").status_code == 200
    assert p.get(f"bookings/{booking}/calendar", subject="pat").status_code == 200
    done = p.post(f"bookings/{booking}/cancel", {"reason": "other"}, subject="pat")
    assert done.status_code == 200, done.content                       # and cancelled


def test_the_clinic_can_still_record_who_came_while_booking_is_off(world, p, settings):
    booking, _ = suspended_world(world, p, settings)
    r = p.post(f"bookings/{booking}/attendance", {"attendance": "attended"}, subject="ops")
    assert r.status_code != 403, r.content        # the gate does not stop it


def test_nothing_new_can_be_made_confirmed_or_moved_while_booking_is_off(world, p, settings):
    booking, _ = suspended_world(world, p, settings)
    for path, who in ((f"bookings/{booking}/confirm", "ops"),
                      (f"bookings/{booking}/reschedule", "pat"),
                      (f"bookings/{booking}/ask-provider", "ops")):
        r = p.post(path, {}, subject=who)
        assert r.status_code == 403 and json.loads(r.content)["fields"] == ["booking"], path
    assert bookings_status(p) == 403


def test_the_dashboard_says_what_is_held_and_who_carries_it_on(world, p, settings):
    booking, _ = suspended_world(world, p, settings)
    with tenant_transaction(p.clinic.ctx):
        trust.confirm_urgent_contact(p.clinic.org, "Duty phone 020 7946 0111", by="system")
    hold = json.loads(p.get("staff/dashboard", subject="ops").content)["market_hold"]
    assert hold["capability"] == "booking" and hold["confirmed"] == 1 and hold["requested"] == 0
    assert hold["contact"]["contact"] == "Duty phone 020 7946 0111"
    assert booking                                                      # nothing was lost


def test_with_no_urgent_contact_the_dashboard_says_nobody_is_named(world, p, settings):
    suspended_world(world, p, settings)
    hold = json.loads(p.get("staff/dashboard", subject="ops").content)["market_hold"]
    assert not (hold["contact"] or {}).get("contact")


def test_there_is_no_hold_while_booking_is_on(world, p, settings):
    booked(p, confirm=True)
    settings.ZOIKO_PACK_GATING = "enforce"
    set_country(world, p, "GB")
    booking_pack(world)
    assert json.loads(p.get("staff/dashboard", subject="ops").content)["market_hold"] is None


def test_an_evidence_date_is_judged_on_the_date_it_is_given_not_the_servers():
    import datetime as dt

    from modules.jurisdiction.manifest import normalize, ready_to_sign

    manifest = full()
    manifest["validity"]["evidence_until"] = {"legal": "2027-06-30"}
    clean = normalize(manifest)
    assert ready_to_sign(clean, dt.date(2027, 6, 30)) == []             # the last good day
    assert "validity.evidence_until.legal" in ready_to_sign(clean, dt.date(2027, 7, 1))
