"""The approved launch estimate times a stress burst: every essential function must keep working
and everything else may only refuse, never crash (GHE-18 H-01; DEV-768). Mostly what must HOLD a
release, plus a real run of the burst script against a small stand-in server."""
import datetime as dt
import json
import subprocess
import sys
import threading
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from foundation import burst_check as bc

ROOT = Path(__file__).resolve().parents[2]
NOW = dt.datetime(2026, 12, 24, 12, 0, tzinfo=dt.timezone.utc)
ESTIMATE = {
    "approved_by": "A. Person", "approved_on": "2026-12-20", "peak_requests_per_second": 10,
    "burst_factor": 5, "min_essential_success": 0.99,
    "essential": [{"name": "liveness", "method": "GET", "path": "/healthz", "expect": [200]},
                  {"name": "refuse", "method": "GET", "path": "/api/v1/me", "expect": [401]}],
    "degradable": [{"name": "sign-in", "method": "POST", "path": "/api/v1/auth/login",
                    "body": {"login": "x"}}]}


def write(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def good_report(**changes):
    report = {"generated_at": NOW.isoformat(), "target_rps": 50, "seconds": 30,
              "essential": {"liveness": {"sent": 100, "ok": 100},
                            "refuse": {"sent": 100, "ok": 100}},
              "controlled_refusals": 40, "uncontrolled_failures": 0}
    return {**report, **changes}


def problems(tmp_path, report=None, estimate=ESTIMATE):
    return bc.report_problems(write(tmp_path, "r.json", report) if report is not None else None,
                              write(tmp_path, "e.json", estimate), NOW)


def test_the_burst_is_the_peak_times_the_factor():
    assert bc.target_rps(ESTIMATE) == 50
    assert bc.target_rps({"peak_requests_per_second": 0, "burst_factor": 5}) == 0
    assert bc.target_rps({"peak_requests_per_second": True, "burst_factor": 5}) == 0


def test_a_good_report_holds_nothing(tmp_path):
    assert problems(tmp_path, good_report()) == []


def test_no_report_holds_the_release(tmp_path):
    assert "no burst test report" in problems(tmp_path)[0]


def test_an_essential_function_that_failed_halts(tmp_path):
    report = good_report(essential={"liveness": {"sent": 100, "ok": 90},
                                    "refuse": {"sent": 100, "ok": 100}})
    [line] = problems(tmp_path, report)
    assert line.startswith("halt:") and "liveness" in line


def test_a_crash_that_is_not_a_refusal_halts(tmp_path):
    [line] = problems(tmp_path, good_report(uncontrolled_failures=3))
    assert line.startswith("halt:") and "3 call(s)" in line


def test_a_burst_below_the_approved_one_is_not_enough(tmp_path):
    [line] = problems(tmp_path, good_report(target_rps=10))
    assert "did not reach the approved burst" in line


def test_an_essential_function_never_tried_holds(tmp_path):
    report = good_report(essential={"liveness": {"sent": 100, "ok": 100}})
    found = problems(tmp_path, report)
    assert any("did not try the essential function 'refuse'" in x for x in found)


def test_an_old_or_future_or_undated_report_holds(tmp_path):
    old = (NOW - dt.timedelta(days=31)).isoformat()
    assert any("more than 30 days" in x for x in problems(tmp_path, good_report(generated_at=old)))
    soon = (NOW + dt.timedelta(hours=1)).isoformat()
    assert "future" in problems(tmp_path, good_report(generated_at=soon))[0]
    assert "usable date" in problems(tmp_path, good_report(generated_at="yesterday"))[0]
    assert "usable date" in problems(tmp_path, good_report(generated_at="2026-12-24T12:00:00"))[0]


def test_a_report_that_does_not_say_how_many_failed_holds(tmp_path):
    report = good_report()
    del report["uncontrolled_failures"]
    assert any("does not say how many" in x for x in problems(tmp_path, report))


def test_the_estimate_must_be_approved_and_usable(tmp_path):
    assert bc.estimate_problems(write(tmp_path, "ok.json", ESTIMATE)) == []
    assert "no launch estimate" in bc.estimate_problems(None)[0]
    blank = {**ESTIMATE, "approved_by": ""}
    assert "not been approved" in bc.estimate_problems(write(tmp_path, "b.json", blank))[0]
    bad = deepcopy(ESTIMATE)
    bad.update(burst_factor=0, essential=[], min_essential_success=2)
    text = " ".join(bc.estimate_problems(write(tmp_path, "c.json", bad)))
    assert "no usable peak" in text and "no essential function" in text and "success floor" in text


def test_the_shipped_estimate_is_waiting_for_a_named_approver():
    found = bc.estimate_problems(ROOT / "deploy" / "launch_estimate.json")
    assert found == ["held: the launch estimate has not been approved by a named person"]


def test_summary_counts_refusals_apart_from_crashes():
    samples = [("liveness", True, 200, 5.0), ("liveness", True, 503, 5.0),
               ("refuse", True, 401, 5.0), ("sign-in", False, 429, 5.0),
               ("sign-in", False, 401, 5.0), ("sign-in", False, 500, 5.0),
               ("sign-in", False, 0, 5.0)]
    report = bc.summarize(samples, ESTIMATE, 30, NOW)
    assert report["essential"] == {"liveness": {"sent": 2, "ok": 1}, "refuse": {"sent": 1, "ok": 1}}
    assert (report["controlled_refusals"], report["uncontrolled_failures"]) == (1, 2)
    assert report["target_rps"] == 50


# ------------------------------------------------ the real script against a stand-in server
def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def standin(broken: bool):
    class Handler(BaseHTTPRequestHandler):
        def _answer(self):
            if self.path == "/healthz":
                code = 500 if broken else 200
            elif self.path == "/api/v1/me":
                code = 401
            else:
                code = 429                                   # degradable: a controlled refusal
            self.send_response(code)
            self.end_headers()

        do_GET = _answer

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self._answer()

        def log_message(self, *args):
            pass
    return serve(Handler)


def run_script(tmp_path, server):
    estimate = write(tmp_path, "est.json", {**ESTIMATE, "peak_requests_per_second": 4,
                                            "burst_factor": 5})
    out = tmp_path / "burst.json"
    done = subprocess.run(  # noqa: S603 - our own script, fixed arguments
        [sys.executable, str(ROOT / "scripts" / "burst_check.py"), "--base-url",
         f"http://127.0.0.1:{server.server_address[1]}", "--seconds", "3", "--estimate",
         str(estimate), "--out", str(out)], capture_output=True, text=True, timeout=120)
    return done, json.loads(out.read_text(encoding="utf-8"))


def test_the_script_passes_a_service_that_keeps_its_essentials_and_refuses_the_rest(tmp_path):
    server = standin(broken=False)
    try:
        done, report = run_script(tmp_path, server)
    finally:
        server.shutdown()
    assert done.returncode == 0, done.stdout + done.stderr
    assert report["controlled_refusals"] > 0 and report["uncontrolled_failures"] == 0


def test_the_script_fails_a_service_whose_essential_function_breaks(tmp_path):
    server = standin(broken=True)
    try:
        done, report = run_script(tmp_path, server)
    finally:
        server.shutdown()
    assert done.returncode == 1 and "halt:" in done.stdout


def test_the_release_gate_runs_this_check_only_when_asked():
    text = (ROOT / "scripts" / "release_gate.py").read_text(encoding="utf-8")
    assert "--require-burst-test" in text and "burst_check.report_problems" in text
