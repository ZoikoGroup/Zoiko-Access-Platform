"""List everything still to do before launch (GHE-18, DEV-777).

Usage, from the repository root:
  python scripts/launch_readiness.py [--region uk] [--contacts /path/outside/repo/contacts.txt]
        [--release-public-key <base64>]

Reads the same registers as the release gate (deploy/launch_estimate.json, runbook_copies.json,
deploy_credentials.json, the infrastructure files) and shows every gap at once with what to do.
Changes nothing and prints no secret. Exit 1 while anything is not ready."""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import launch_readiness  # noqa: E402


def main() -> int:
    ask = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ask.add_argument("--region", default="")
    ask.add_argument("--contacts", type=Path)
    ask.add_argument("--release-public-key", default=os.environ.get("ZOIKO_RELEASE_PUBLIC_KEY", ""))
    args = ask.parse_args()
    items = launch_readiness.checklist(
        ROOT, dt.date.today(), region=args.region, public_key=args.release_public_key,
        contacts=args.contacts)
    for item in items:
        print(f"[{'ready' if item.ready else 'TO DO'}] {item.name}")
        for line in item.problems:
            print(f"    - {line}")
        if not item.ready:
            print(f"    what to do: {item.todo}")
    waiting = sum(1 for i in items if not i.ready)
    print(f"launch readiness: {len(items) - waiting} of {len(items)} ready")
    return 1 if waiting else 0


if __name__ == "__main__":
    raise SystemExit(main())
