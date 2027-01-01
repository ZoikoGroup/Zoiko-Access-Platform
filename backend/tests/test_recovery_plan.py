# ruff: noqa: F811
"""A proposed failover is vetoed when it would move patient data somewhere not cleared, weaken the
data policy, use an unapproved vendor or risk two writers; a restore reports how far it fell short
(GHE-18 A-08, D-03, D-04, D-05; GHE-12 WF-T52; GHE-16 TC08, TC48; DEV-755). Mostly what must be
REFUSED."""
import datetime as dt
import json

import pytest

from foundation import recovery_plan as rp
from tests.test_egress import dev_login as _dev_login
from tests.test_egress import platform as call
from tests.test_egress import zoiko as zoiko  # noqa: F401
from tests.test_transfer_corridors import corridor

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
dev_login = _dev_login

GOOD = {"source_country": "GB", "target_country": "GB", "target_policy": ["GB"], "vendor": "aws",
        "witnesses_total": 3, "witnesses_down": 2, "old_primary_fenced": True,
        "fence_epoch": 8, "last_fence_epoch": 7}


def verdict(plan=None, *, allowed=("GB",), corridor=False, policy=("GB",), vendors=("aws", "gcp")):
    return rp.failover_verdict(
        {**GOOD, **(plan or {})}, allowed=lambda c: c in allowed,
        corridor_open=lambda s, t: corridor, source_policy=frozenset(policy),
        vendors=frozenset(vendors))


# ------------------------------------------------------------------ the rules
def test_a_cleared_safe_plan_is_allowed_and_needs_no_continuity_channel():
    assert verdict() == {"allowed": True, "vetoes": [], "continuity": False}


def test_a_target_country_with_no_clearance_is_vetoed_and_the_continuity_channel_engages():
    out = verdict({"target_country": "US", "target_policy": ["GB"]})
    assert out["allowed"] is False and out["vetoes"] == ["target_country_not_cleared"]
    assert out["continuity"] is True


def test_an_open_disaster_recovery_corridor_clears_it():
    assert verdict({"target_country": "US"}, corridor=True)["allowed"] is True


def test_a_weaker_target_policy_is_vetoed_even_in_the_same_country():
    out = verdict({"target_policy": ["GB", "US"]})
    assert out["vetoes"] == ["target_policy_weaker"]
    assert verdict({"target_policy": ["GB", "US"]}, policy=("*",))["allowed"] is True


def test_an_unapproved_vendor_is_vetoed():
    assert verdict({"vendor": "Backups-R-Us"})["vetoes"] == ["vendor_not_approved"]
    assert verdict({"vendor": " AWS "})["allowed"] is True


@pytest.mark.parametrize("change, veto", [
    ({"witnesses_down": 1}, "no_quorum"),                       # 1 of 3 is not a majority
    ({"witnesses_total": 4, "witnesses_down": 2}, "no_quorum"), # half is not a majority
    ({"old_primary_fenced": False}, "old_primary_not_fenced"),
    ({"fence_epoch": 7}, "stale_fence_epoch"),
    ({"fence_epoch": 3}, "stale_fence_epoch"),
])
def test_anything_that_could_leave_two_writers_is_vetoed(change, veto):
    assert verdict(change)["vetoes"] == [veto]


def test_several_vetoes_are_all_listed():
    out = verdict({"vendor": "x", "old_primary_fenced": False, "witnesses_down": 0})
    assert out["vetoes"] == ["vendor_not_approved", "no_quorum", "old_primary_not_fenced"]


@pytest.mark.parametrize("change", [
    {"source_country": ""}, {"target_country": "USA"}, {"target_policy": []},
    {"target_policy": ["GB", ""]}, {"vendor": None}, {"witnesses_total": 0},
    {"witnesses_down": 5}, {"fence_epoch": None}, {"last_fence_epoch": True},
    {"old_primary_fenced": "yes"},
])
def test_a_plan_that_is_missing_or_unclear_is_vetoed_not_passed(change):
    out = verdict(change)
    assert out == {"allowed": False, "vetoes": ["plan_unclear"], "continuity": True}


# ------------------------------------------------------------------ D-03
def at(minutes):
    return dt.datetime(2026, 12, 24, 12, 0, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minutes)


def test_a_restore_up_to_the_time_asked_has_no_gap():
    out = rp.restore_gap(at(0), at(10), 300)
    assert out["gap_seconds"] == 0 and out["within_objective"] is True
    assert out["restored_to"] == at(0).isoformat()


def test_logs_that_stop_early_leave_a_measured_gap_and_fail_past_the_objective():
    small = rp.restore_gap(at(0), at(-3), 300)
    assert small["gap_seconds"] == 180 and small["within_objective"] is True
    big = rp.restore_gap(at(0), at(-30), 300)
    assert big["gap_seconds"] == 1800 and big["within_objective"] is False
    assert big["restored_to"] == at(-30).isoformat()


# ------------------------------------------------------------------ the platform check
def check(world, body, who="sam"):
    return call(world, "POST", "platform/recovery-check", body, who)


def test_the_check_is_a_dry_run_that_vetoes_and_audits(zoiko, settings):
    settings.ZOIKO_DATA_COUNTRIES = "GB"
    r = check(zoiko, {**GOOD, "target_country": "US"})
    assert r.status_code == 200
    body = json.loads(r.content)["verdict"]
    assert body["allowed"] is False and body["vetoes"] == ["target_country_not_cleared"]
    from foundation.cell_context import tenant_transaction
    from modules.evidence.models import AuditEvent
    with tenant_transaction(zoiko.ctx):
        events = AuditEvent.objects.filter(action="recovery.failover_checked")
        assert [(e.outcome, e.reason_code) for e in events] == [
            ("denied", "target_country_not_cleared")]


def test_an_open_recovery_corridor_makes_the_same_plan_allowed(zoiko, settings):
    settings.ZOIKO_DATA_COUNTRIES = "GB"
    corridor(zoiko.ctx, "GB", "US", "partner_webhooks")         # the wrong purpose does not count
    plan = {**GOOD, "target_country": "US"}
    assert not json.loads(check(zoiko, plan).content)["verdict"]["allowed"]
    corridor(zoiko.ctx, "GB", "US", "disaster_recovery")
    done = json.loads(check(zoiko, plan).content)["verdict"]
    assert done["allowed"] is True


def test_the_restore_check_reports_the_gap(zoiko, settings):
    settings.ZOIKO_RPO_SECONDS = 300
    r = check(zoiko, {"asked_for": "2026-12-24T12:00:00Z", "logs_reach": "2026-12-24T11:30:00Z"})
    body = json.loads(r.content)["restore"]
    assert body["gap_seconds"] == 1800 and body["within_objective"] is False
    assert check(zoiko, {"asked_for": "yesterday", "logs_reach": "x"}).status_code == 422
    no_zone = {"asked_for": "2026-12-24T12:00:00", "logs_reach": "2026-12-24T11:00:00Z"}
    assert check(zoiko, no_zone).status_code == 422


def test_a_missing_scheduled_backup_marks_the_objective_at_risk_and_audits(zoiko, settings):
    settings.ZOIKO_BACKUP_MAX_AGE_HOURS = 26
    now = dt.datetime.now(dt.timezone.utc)
    fresh = check(zoiko, {"last_backup_at": (now - dt.timedelta(hours=3)).isoformat()})
    ok = json.loads(fresh.content)["backup"]
    assert ok["covered"] is True and ok["objective_at_risk"] is False
    stale = check(zoiko, {"last_backup_at": (now - dt.timedelta(hours=30)).isoformat()})
    body = json.loads(stale.content)["backup"]
    assert body["objective_at_risk"] is True and body["age_hours"] >= 30
    assert body["allowed_hours"] == 26
    from foundation.cell_context import tenant_transaction
    from modules.evidence.models import AuditEvent
    with tenant_transaction(zoiko.ctx):
        events = AuditEvent.objects.filter(action="recovery.backup_coverage_checked")
        assert sorted((e.outcome, e.reason_code) for e in events) == [
            ("allowed", "covered"), ("denied", "objective_at_risk")]


def test_a_backup_time_that_is_unclear_or_in_the_future_is_refused(zoiko):
    future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat()
    for bad in ("yesterday", "2026-12-24T12:00:00", future, ""):
        assert check(zoiko, {"last_backup_at": bad}).status_code == 422


def test_backup_age_is_measured_in_hours():
    out = rp.backup_coverage(at(0), at(26 * 60), 26)
    assert out["covered"] is True and out["age_hours"] == 26.0
    assert rp.backup_coverage(at(0), at(26 * 60 + 1), 26)["objective_at_risk"] is True


def test_customers_and_unauthenticated_callers_cannot_use_it():
    from django.test import Client
    r = Client().post("/api/v1/platform/recovery-check", "{}", content_type="application/json")
    assert r.status_code in (401, 403)


# ------------------------------------------------------- D-03: read where the logs reach (DEV-799)
def test_log_reach_is_read_from_the_archive_or_the_standby_and_never_guessed(monkeypatch):
    from foundation import log_reach

    when = dt.datetime(2026, 12, 1, 10, 30, tzinfo=dt.timezone.utc)

    class Cur:
        def __init__(self, replica, value):
            self.replica, self.value, self.sql = replica, value, ""

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql):
            self.sql = sql

        def fetchone(self):
            return (self.replica,) if "pg_is_in_recovery" in self.sql else (self.value,)

    def using(replica, value):
        monkeypatch.setattr(log_reach.connection, "cursor", lambda: Cur(replica, value))
        return log_reach.read()

    assert using(False, when) == {"reach": when.isoformat(), "source": "wal_archive"}
    assert using(True, when) == {"reach": when.isoformat(), "source": "replica_replay"}
    assert using(False, None) == {"reach": None, "source": "unknown"}     # nothing archived yet

    def broken():
        raise RuntimeError("password=hunter2")
    monkeypatch.setattr(log_reach.connection, "cursor", broken)
    assert log_reach.read() == {"reach": None, "source": "unknown"}


def test_the_platform_can_read_the_log_reach_and_the_read_is_audited(zoiko, settings):
    from foundation import log_reach

    r = check(zoiko, {"read_logs": True})
    body = json.loads(r.content)
    assert r.status_code == 200 and body["logs"]["source"] in log_reach.SOURCES
    assert set(body["logs"]) == {"reach", "source"}
    from foundation.cell_context import tenant_transaction
    from modules.evidence.models import AuditEvent
    with tenant_transaction(zoiko.ctx):
        events = AuditEvent.objects.filter(action="recovery.log_reach_read")
        assert [e.outcome for e in events] == ["allowed"]
