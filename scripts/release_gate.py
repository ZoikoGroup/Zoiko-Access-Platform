"""The gate before a release reaches a server (GHE-18 B-01, B-02, B-03; DEV-633).

Usage, from the repository root:
  python scripts/release_gate.py --sbom sbom/ [--image-sbom image.cdx.json]
        [--image <registry>/<repository>@sha256:<digest> --registry <registry>]
        [--credentials deploy/deploy_credentials.json] [--require-credentials]

Checks that every part has a software bill of materials, that the image is named by its digest and
comes from our registry, and that no deploy credential has run out. Prints every problem; exit 1
on any. Warnings (a credential that runs out within 14 days) do not fail it.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import pipeline_checks  # noqa: E402


def main() -> int:
    ask = argparse.ArgumentParser()
    ask.add_argument("--sbom", type=Path, required=True)
    ask.add_argument("--image-sbom", type=Path)
    ask.add_argument("--image")
    ask.add_argument("--registry", default="")
    ask.add_argument("--credentials", type=Path, default=ROOT / "deploy/deploy_credentials.json")
    ask.add_argument("--require-credentials", action="store_true")
    args = ask.parse_args()
    problems = pipeline_checks.sbom_problems(args.sbom, args.image_sbom)
    if args.image is not None:
        problems += pipeline_checks.image_problems(args.image, args.registry)
    more, warnings = pipeline_checks.credential_problems(
        args.credentials, dt.date.today(), require_any=args.require_credentials)
    problems += more
    for line in warnings:
        print("warning:", line)
    for line in problems:
        print("problem:", line)
    print(f"release gate: {len(problems)} problem(s), {len(warnings)} warning(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
