"""A release is held on infrastructure drift and a canary halts or pauses a rollout
(GHE-18 B-09, F-01, F-09; DEV-753). Mostly what must be REFUSED."""
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import pytest

from foundation import rollout_checks as checks

ROOT = Path(__file__).resolve().parents[2]
NOW = dt.datetime(2026, 12, 23, 12, 0, tzinfo=dt.timezone.utc)
ENVELOPE = {"max_requests_per_second": 50, "max_p95_ms": 800, "max_error_rate": 0.01,
            "max_cpu_percent": 70}
HEALTHY = {"safety_violations": 0, "peak_requests_per_second": 30, "p95_ms": 400,
           "error_rate": 0.001, "cpu_percent": 40}


def write(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def drift(tmp_path, report):
    return checks.drift_problems(write(tmp_path, "drift.json", report), NOW)


def canary(tmp_path, report, envelope=ENVELOPE):
    return checks.canary_problems(write(tmp_path, "c.json", report),
                                  write(tmp_path, "e.json", envelope))


# ------------------------------------------------------------------ B-09
def test_a_recent_check_that_found_no_difference_lets_a_release_go(tmp_path):
    assert drift(tmp_path, {"checked_at": "2026-12-21T05:17:00Z", "result": "same"}) == []


def test_a_release_is_held_with_no_check_on_record():
    assert checks.drift_problems(None, NOW)[0].startswith("held:")
    assert checks.drift_problems(Path("nope.json"), NOW)[0].startswith("held:")


@pytest.mark.parametrize("report, words", [
    ({"checked_at": "2026-12-22T05:00:00Z", "result": "differs"}, "differs from the files"),
    ({"checked_at": "2026-12-22T05:00:00Z", "result": "unknown"}, "could not tell"),
    ({"checked_at": "2026-12-22T05:00:00Z"}, "could not tell"),
    ({"checked_at": "2026-12-01T05:00:00Z", "result": "same"}, "days old"),
    ({"checked_at": "2027-01-30T05:00:00Z", "result": "same"}, "future"),
    ({"checked_at": "yesterday", "result": "same"}, "cannot be read"),
    ({"checked_at": "2026-12-22T05:00:00", "result": "same"}, "cannot be read"),
    ({"result": "same"}, "cannot be read"),
])
def test_a_bad_check_holds_the_release(tmp_path, report, words):
    found = drift(tmp_path, report)
    assert len(found) == 1 and found[0].startswith("held:") and words in found[0]


def test_garbage_in_the_report_file_holds_the_release(tmp_path):
    for name, text in (("d.json", "{not json"), ("d2.json", "[1]")):
        assert checks.drift_problems(write(tmp_path, name, text), NOW)[0].startswith("held:")


def test_the_report_is_made_from_the_plan_exit_code():
    assert checks.make_drift_report(0, NOW)["result"] == "same"
    assert checks.make_drift_report(2, NOW)["result"] == "differs"
    assert checks.make_drift_report(1, NOW)["result"] == "unknown"
    assert checks.make_drift_report(0, NOW)["checked_at"] == "2026-12-23T12:00:00Z"


# ------------------------------------------------------------------ F-01
def test_a_healthy_canary_inside_the_envelope_passes(tmp_path):
    assert canary(tmp_path, HEALTHY) == []


def test_one_safety_violation_halts_even_when_everything_else_is_healthy(tmp_path):
    found = canary(tmp_path, {**HEALTHY, "safety_violations": 1})
    assert len(found) == 1 and found[0].startswith("halt:") and "safety sentinel" in found[0]


@pytest.mark.parametrize("value", [None, "0", -1, True, 1.5])
def test_a_report_that_does_not_say_counts_as_a_violation(tmp_path, value):
    found = canary(tmp_path, {**HEALTHY, "safety_violations": value})
    assert found and found[0].startswith("halt:") and "does not say" in found[0]


def test_a_missing_canary_report_halts():
    found = checks.canary_problems(None, ROOT / "deploy/capacity_envelope.json")
    assert found[0].startswith("halt:")


# ------------------------------------------------------------------ F-09
@pytest.mark.parametrize("key, value, words", [
    ("peak_requests_per_second", 51, "requests a second"), ("p95_ms", 900, "95th percentile"),
    ("error_rate", 0.5, "error rate"), ("cpu_percent", 95, "CPU"),
])
def test_load_past_the_envelope_pauses_for_a_capacity_look(tmp_path, key, value, words):
    found = canary(tmp_path, {**HEALTHY, key: value})
    assert len(found) == 1 and found[0].startswith("pause:") and words in found[0]


def test_exactly_at_the_limit_is_inside_it(tmp_path):
    assert canary(tmp_path, {**HEALTHY, "peak_requests_per_second": 50, "cpu_percent": 70}) == []


def test_a_missing_number_or_limit_pauses_rather_than_passing(tmp_path):
    report = {k: v for k, v in HEALTHY.items() if k != "p95_ms"}
    assert "does not give" in canary(tmp_path, report)[0]
    assert "no usable limit" in canary(tmp_path, HEALTHY, {**ENVELOPE, "max_p95_ms": "fast"})[0]
    assert checks.canary_problems(write(tmp_path, "c.json", HEALTHY), None)[0].startswith("pause:")


def test_a_halt_is_listed_before_a_pause(tmp_path):
    found = canary(tmp_path, {**HEALTHY, "safety_violations": 2, "cpu_percent": 99})
    assert [line.split(":")[0] for line in found] == ["halt", "pause"]


def test_the_shipped_envelope_is_complete():
    envelope = json.loads((ROOT / "deploy/capacity_envelope.json").read_text(encoding="utf-8"))
    assert canary_ok(envelope)


def canary_ok(envelope):
    return all(isinstance(envelope.get(k), int | float) and envelope[k] > 0 for k in ENVELOPE)


# ------------------------------------------------------------------ the scripts, end to end
def gate(tmp_path, drift_report, canary_report):
    """Run the real gate with a fake image only far enough to reach these checks."""
    cmd = [sys.executable, str(ROOT / "scripts/release_gate.py"), "--sbom", str(tmp_path / "none"),
           "--image", "reg.example/app@sha256:" + "a" * 64, "--registry", "reg.example",
           "--drift-report", str(drift_report), "--canary", str(canary_report)]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT).stdout  # noqa: S603


def test_the_release_gate_reports_the_hold_halt_and_pause_lines(tmp_path):
    old = {"checked_at": "2020-01-01T00:00:00Z", "result": "same"}
    out = gate(tmp_path, write(tmp_path, "d.json", old),
               write(tmp_path, "c.json", {**HEALTHY, "safety_violations": 1}))
    assert "problem: held:" in out and "problem: halt:" in out


def test_the_drift_script_writes_a_report_the_gate_reads(tmp_path):
    out = tmp_path / "drift.json"
    cmd = [sys.executable, str(ROOT / "scripts/drift_report.py"), "--exit-code", "2",
           "--out", str(out)]
    done = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)  # noqa: S603
    assert done.returncode == 0 and json.loads(out.read_text())["result"] == "differs"
    assert checks.drift_problems(out, dt.datetime.now(dt.timezone.utc))[0].startswith("held:")


# ---- H-06: the accessibility scan must be in the build's robot report (DEV-764) ----------------
def _junit(tmp_path, *cases):
    p = tmp_path / "junit.xml"
    p.write_text('<testsuites><testsuite>' + "".join(cases) + "</testsuite></testsuites>")
    return p


def _scan(inner="", cls="10-accessibility.spec.ts"):
    return f'<testcase name="a" classname="{cls}">{inner}</testcase>'


def test_a_passing_scan_lets_the_release_through(tmp_path):
    assert checks.accessibility_problems(_junit(tmp_path, _scan(), _scan())) == []


def test_no_report_no_scan_or_a_bad_scan_holds_the_release(tmp_path):
    assert checks.accessibility_problems(None)[0].startswith("held:")
    assert checks.accessibility_problems(tmp_path / "none.xml")[0].startswith("held:")
    assert "holds no accessibility scan" in checks.accessibility_problems(
        _junit(tmp_path, _scan(cls="11-other.spec.ts")))[0]
    for inner in ('<failure message="x"/>', "<skipped/>", '<error message="x"/>'):
        assert "failed or did not run" in checks.accessibility_problems(
            _junit(tmp_path, _scan(), _scan(inner)))[0]
    bad = tmp_path / "bad.xml"
    bad.write_text("not xml")
    assert "cannot be read" in checks.accessibility_problems(bad)[0]


def test_the_gate_script_asks_for_the_report_with_an_image_and_ci_passes_it():
    root = Path(__file__).resolve().parents[2]
    assert "--robot-report" in (root / "scripts" / "release_gate.py").read_text()
    assert "--robot-report robot-report/junit.xml" in (
        root / ".github" / "workflows" / "ci.yml").read_text()


# ---- A-07: a difference opens one ticket (DEV-764) ---------------------------------------------
def test_the_drift_workflow_opens_one_ticket_and_comments_on_a_later_difference():
    root = Path(__file__).resolve().parents[2]
    text = (root / ".github" / "workflows" / "drift.yml").read_text()
    assert "issues: write" in text and "labels: 'drift'" in text
    assert "if (code !== '2') { return; }" in text          # only a real difference
    assert "createComment" in text and "issues.create" in text
    assert "10-release-gate-failed.md" in text
