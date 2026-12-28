"""GHE-16 TC30: quiet hours for routine reminders follow the patient's own choice, else the
clinic's, else the country's signed pack (DEV-642). Urgent notices and changes to an appointment
are never held, whoever set the hours."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from foundation.timeutil import utc_now
from modules.comms import api as comms
from modules.comms.services import effective_quiet_hours, next_allowed_send
from modules.evidence.models import AuditEvent
from modules.jurisdiction.manifest import normalize
from tests.test_emergency_number import set_country
from tests.test_packs import full, signed, step
from tests.test_platform import Platform
from tests.test_referral import Clinic2

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.PATIENT_APP_URL = "http://patient.test"
    comms.register_subscribers()


@pytest.fixture
def c():
    return Clinic2()


@pytest.fixture
def world():
    w = Platform()
    for subject, role in (("sam", "R11"), ("tess", "R11"), ("iyer", "R12")):
        w.staff(subject, role)
    return w


def at(hour, minute=0, day=1, month=7):
    return dt.datetime(2027, month, day, hour, minute, tzinfo=dt.timezone.utc)


def clinic_quiet(c, start="21:00", end="08:00", subject="boss"):
    return c.post("staff/business-hours", {"quiet_hours": {"start": start, "end": end}},
                  subject=subject)


def own_quiet(c, start="22:00", end="07:00", zone="UTC"):
    return c.post("my/email-notices", {"quiet": {"start": start, "end": end, "zone": zone}},
                  subject="pat")


def country_pack(world, quiet=None, **over):
    manifest = full(**over)
    manifest["settings"]["quiet_hours"] = quiet or {"start": "23:00", "end": "06:00"}
    return signed(world, manifest=manifest)


def window(c, org=True):
    with tenant_transaction(c.clinic.ctx):
        return effective_quiet_hours(c.patient_actor, c.clinic.org if org else "")


def next_send(c, now, org=True):
    with tenant_transaction(c.clinic.ctx):
        return next_allowed_send(c.patient_actor, now, c.clinic.org if org else "")


# ------------------------------------------------------------------ the pack's content
def test_a_pack_may_state_quiet_hours_on_its_own_clock():
    manifest = full()
    manifest["settings"]["quiet_hours"] = {"start": "22:00", "end": "07:00"}
    assert normalize(manifest)["settings"]["quiet_hours"] == {"start": "22:00", "end": "07:00"}


def test_a_pack_without_them_keeps_its_old_shape_and_so_its_fingerprint():
    assert "quiet_hours" not in normalize(full())["settings"]
    assert normalize(normalize(full())) == normalize(full())


@pytest.mark.parametrize("bad", [
    {"start": "22:00", "end": "22:00"}, {"start": "25:00", "end": "07:00"},
    {"start": "22:00"}, {"start": "22:00", "end": "07:00", "zone": "UTC"}, "night", 5])
def test_bad_country_quiet_hours_are_refused(bad):
    manifest = full()
    manifest["settings"]["quiet_hours"] = bad
    with pytest.raises(ZoikoError):
        normalize(manifest)


def test_country_quiet_hours_need_the_pack_to_name_its_time_zone():
    manifest = full()
    manifest["settings"]["time_zone"] = ""
    manifest["settings"]["quiet_hours"] = {"start": "22:00", "end": "07:00"}
    with pytest.raises(ZoikoError):
        normalize(manifest)


# ------------------------------------------------------------------ the clinic's own
def test_the_administrator_sets_reads_and_clears_the_clinics_quiet_hours(c):
    assert json.loads(c.get("staff/business-hours", subject="boss").content)["quiet_hours"] is None
    assert clinic_quiet(c).status_code == 200
    seen = json.loads(c.get("staff/business-hours", subject="boss").content)
    assert seen["quiet_hours"] == {"start": "21:00", "end": "08:00"}
    assert c.post("staff/business-hours", {"quiet_hours": None}, subject="boss").status_code == 200
    assert json.loads(c.get("staff/business-hours", subject="boss").content)["quiet_hours"] is None
    with tenant_transaction(c.clinic.ctx):
        assert "organization.set_quiet_hours" in set(
            AuditEvent.objects.values_list("action", flat=True))


def test_other_staff_may_read_but_not_change_them(c):
    clinic_quiet(c)
    seen = json.loads(c.get("staff/business-hours", subject="ops").content)
    assert seen["quiet_hours"]["start"] == "21:00" and seen["can_set"] is False
    assert clinic_quiet(c, "20:00", "06:00", subject="ops").status_code == 403
    assert window(c)["start"] == "21:00"


@pytest.mark.parametrize("bad", [
    {"start": "21:00", "end": "21:00"}, {"start": "9pm", "end": "08:00"}, {"start": "21:00"},
    {"start": "21:00", "end": "08:00", "zone": "UTC"}, "night", 7])
def test_bad_clinic_quiet_hours_are_refused_and_change_nothing(c, bad):
    clinic_quiet(c)
    assert c.post("staff/business-hours", {"quiet_hours": bad}, subject="boss").status_code == 422
    assert window(c)["start"] == "21:00"


def test_saving_opening_hours_alone_leaves_the_quiet_hours(c):
    clinic_quiet(c)
    c.post("staff/business-hours", {"business_hours": None}, subject="boss")
    assert window(c)["source"] == "clinic"


# ------------------------------------------------------------------ who comes first
def test_with_nothing_set_nothing_waits(c):
    assert window(c) is None
    assert next_send(c, at(23)) == at(23)


def test_a_clinics_hours_hold_a_reminder_on_the_clinics_own_clock(c):
    clinic_quiet(c, "21:00", "08:00")                       # the clinic is on Asia/Kolkata
    assert window(c) == {"start": "21:00", "end": "08:00", "zone": "Asia/Kolkata",
                         "source": "clinic"}
    assert next_send(c, at(17)) == at(2, 30, day=2)         # 22:30 IST waits until 08:00 IST
    assert next_send(c, at(9)) == at(9)                     # 14:30 IST: daytime, now


def test_the_clinics_hours_do_not_reach_a_patient_of_another_clinic(c):
    clinic_quiet(c)
    assert next_send(c, at(17), org=False) == at(17)        # no clinic named: not applied


def test_the_patients_own_hours_come_before_the_clinics(c):
    clinic_quiet(c, "21:00", "08:00")
    own_quiet(c, "01:00", "02:00", "UTC")
    assert window(c)["source"] == "own"
    assert next_send(c, at(17)) == at(17)                   # clinic would hold it; they did not ask
    assert next_send(c, at(1, 30)) == at(2)                 # their own hour holds it


def test_clearing_the_patients_own_hours_falls_back_to_the_clinics(c):
    clinic_quiet(c)
    own_quiet(c)
    c.post("my/email-notices", {"quiet": None}, subject="pat")
    assert window(c)["source"] == "clinic"


# ------------------------------------------------------------------ the country's
def test_a_signed_pack_sets_the_countrys_hours_where_nobody_else_has(c, world):
    set_country(world, c, "GB")
    country_pack(world, {"start": "23:00", "end": "06:00"})
    assert window(c) == {"start": "23:00", "end": "06:00", "zone": "Europe/London",
                         "source": "country"}
    assert next_send(c, at(23)) == at(5, day=2)             # 00:00 BST waits until 06:00 BST


def test_the_clinic_comes_before_the_country(c, world):
    set_country(world, c, "GB")
    country_pack(world)
    clinic_quiet(c)
    assert window(c)["source"] == "clinic"


def test_no_country_no_signed_pack_or_a_suspended_one_means_no_country_rule(c, world):
    assert window(c) is None                                    # no country recorded
    set_country(world, c, "GB")
    assert window(c) is None                                    # a country, but no pack
    pack = country_pack(world)
    assert window(c)["source"] == "country"
    assert step(world, pack, "suspend", "iyer", note="Regulator query").status_code == 200
    assert window(c) is None                                    # a suspended pack counts nothing


def test_the_staff_screen_shows_the_countrys_hours(c, world):
    set_country(world, c, "GB")
    country_pack(world, {"start": "22:00", "end": "07:00"})
    seen = json.loads(c.get("staff/business-hours", subject="ops").content)
    assert seen["country_quiet_hours"] == {"start": "22:00", "end": "07:00",
                                           "zone": "Europe/London"}


# ------------------------------------------------------------------ what it holds back
def test_a_routine_reminder_waits_for_the_clinics_hours_but_a_cancellation_does_not(c):
    from zoneinfo import ZoneInfo

    from modules.comms.subscribers import _email_the_patient
    from tests.test_email_notices import give_email, switch, updates

    give_email(c)
    switch(c, True)
    now = utc_now()
    clock = ZoneInfo(json.loads(c.get("staff/business-hours", subject="boss").content)["zone"])

    def local(hours):
        return (now + dt.timedelta(hours=hours)).astimezone(clock).strftime("%H:%M")

    assert clinic_quiet(c, local(-1), local(1)).status_code == 200      # right now is inside it
    with tenant_transaction(c.clinic.ctx):
        _email_the_patient(c.person, "booking_reminder", c.clinic.org)
        _email_the_patient(c.person, "booking_cancelled", c.clinic.org)
    mails = {m.body: m for m in updates()}
    reminder = next(m for b, m in mails.items() if "coming up" in b)
    cancelled = next(m for b, m in mails.items() if "was cancelled" in b)
    assert reminder.next_attempt_at > now + dt.timedelta(minutes=30)
    assert cancelled.next_attempt_at <= utc_now()


def test_a_clinic_whose_zone_cannot_be_found_falls_back_to_the_countrys_window(c, monkeypatch):
    clinic_quiet(c)
    from modules.comms import services

    monkeypatch.setattr(services.catalog, "organization_zone", lambda ref: {"zone": ""})
    seen = window(c)
    assert seen is None or seen["source"] != "clinic"
