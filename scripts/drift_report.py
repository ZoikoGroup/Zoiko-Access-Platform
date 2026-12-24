"""Writes the drift report the release gate reads (GHE-18 B-09, DEV-753).

Usage: python scripts/drift_report.py --exit-code <terraform plan -detailed-exitcode result> --out drift.json
The weekly drift workflow runs it after its plan: 0 means the infrastructure matches the files,
2 means it differs, anything else means the plan could not run (recorded as unknown, which holds
a release just as a difference does).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from foundation import rollout_checks  # noqa: E402


def main() -> int:
    ask = argparse.ArgumentParser()
    ask.add_argument("--exit-code", type=int, required=True)
    ask.add_argument("--out", type=Path, required=True)
    args = ask.parse_args()
    report = rollout_checks.make_drift_report(args.exit_code, dt.datetime.now(dt.timezone.utc))
    args.out.write_text(json.dumps(report) + "\n", encoding="utf-8")
    print(f"drift report: {report['result']} at {report['checked_at']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
