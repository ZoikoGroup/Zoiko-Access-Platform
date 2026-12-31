"""Send the approved launch burst at a running service and write a report (GHE-18 H-01, DEV-768).

Usage, from the repository root:
  python scripts/burst_check.py --base-url https://staging.example --seconds 30 --out burst.json

Reads deploy/launch_estimate.json: the peak load times the burst factor is the rate to send. A mix
of the essential functions (which must keep answering correctly) and the degradable ones (which may
only refuse with 429 or 503) is sent at that rate. Run it against a staging copy with synthetic
data, never against production. The report is what `release_gate.py --burst-report` reads."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import burst_check  # noqa: E402


def fetch(base_url: str, item: dict[str, Any], timeout: float) -> tuple[int, float]:
    """One call: (status, milliseconds). Status 0 means no answer at all."""
    body = json.dumps(item["body"]).encode() if item.get("body") is not None else None
    request = urllib.request.Request(  # noqa: S310 - the operator names the address
        base_url.rstrip("/") + item["path"], data=body, method=item.get("method", "GET"),
        headers={"Content-Type": "application/json"} if body else {})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            status = response.status
    except urllib.error.HTTPError as e:
        status = e.code
    except (urllib.error.URLError, OSError, ValueError):
        status = 0
    return status, (time.monotonic() - started) * 1000


def run(base_url: str, estimate: dict[str, Any], seconds: float, timeout: float = 10.0
        ) -> list[tuple[str, bool, int, float]]:
    rate = burst_check.target_rps(estimate)
    mix = [(e, True) for e in estimate.get("essential", [])] + [
        (d, False) for d in estimate.get("degradable", [])]
    if rate <= 0 or not mix:
        return []
    total = int(rate * seconds)
    samples: list[tuple[str, bool, int, float]] = []
    lock = threading.Lock()

    def one(index: int) -> None:
        item, essential = mix[index % len(mix)]
        status, ms = fetch(base_url, item, timeout)
        with lock:
            samples.append((item["name"], essential, status, ms))

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=min(256, max(8, int(rate)))) as pool:
        for i in range(total):
            wait = started + i / rate - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            pool.submit(one, i)
    return samples


def main() -> int:
    ask = argparse.ArgumentParser(description=__doc__)
    ask.add_argument("--base-url", required=True)
    ask.add_argument("--seconds", type=float, default=30.0)
    ask.add_argument("--estimate", type=Path, default=ROOT / "deploy/launch_estimate.json")
    ask.add_argument("--out", type=Path, default=Path("burst.json"))
    args = ask.parse_args()
    try:
        estimate = json.loads(args.estimate.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("problem: the launch estimate cannot be read")
        return 1
    samples = run(args.base_url, estimate, args.seconds)
    now = dt.datetime.now(dt.timezone.utc)
    report = burst_check.summarize(samples, estimate, args.seconds, now)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    problems = burst_check.report_problems(args.out, args.estimate, now)
    for line in problems:
        print("problem:", line)
    print(f"burst check: {report['requests']} calls at {report['target_rps']:g}/s, "
          f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
