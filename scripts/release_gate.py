"""The gate before a release reaches a server (GHE-18 B-01, B-02, B-03; DEV-633).

Usage, from the repository root:
  python scripts/release_gate.py --sbom sbom/ [--image-sbom image.cdx.json]
        [--image <registry>/<repository>@sha256:<digest> --registry <registry>]
        [--attestation attestation.json --release-public-key <base64>]
        [--robot-report junit.xml] [--drift-report drift.json] [--canary canary.json --envelope deploy/capacity_envelope.json]
        [--credentials deploy/deploy_credentials.json] [--require-credentials] [--region uk]
        [--burst-report burst.json --require-burst-test]

Checks that every part has a software bill of materials, that the image is named by its digest and
comes from our registry, that a signed attestation ties that image to those bills of materials
(required whenever --image is given; B-03), that a recent drift check found the infrastructure the
same as the files (B-09: otherwise the release is held), that the canary reported no safety
violation (F-01: halt) and stayed inside the capacity envelope (F-09: pause), that the build's robot
report shows the accessibility scan ran and passed (H-06: otherwise held), and that no deploy
credential has run out, that every credential that can deploy into --region is regional there or
global under a delegated grant of at most 30 days (A-05), and (with --require-burst-test) that a recent burst test at the approved
launch estimate times its burst kept every essential function working (H-01). Prints
every problem; exit 1 on any. Warnings (a credential that runs out within 14 days) do not fail it.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import burst_check, offline_copies, pipeline_checks, rollout_checks  # noqa: E402


def main() -> int:
    ask = argparse.ArgumentParser()
    ask.add_argument("--sbom", type=Path, required=True)
    ask.add_argument("--image-sbom", type=Path)
    ask.add_argument("--image")
    ask.add_argument("--registry", default="")
    ask.add_argument("--attestation", type=Path)
    ask.add_argument("--release-public-key", default=os.environ.get("ZOIKO_RELEASE_PUBLIC_KEY", ""))
    ask.add_argument("--drift-report", type=Path)
    ask.add_argument("--canary", type=Path)
    ask.add_argument("--robot-report", type=Path)
    ask.add_argument("--envelope", type=Path, default=ROOT / "deploy/capacity_envelope.json")
    ask.add_argument("--credentials", type=Path, default=ROOT / "deploy/deploy_credentials.json")
    ask.add_argument("--require-credentials", action="store_true")
    ask.add_argument("--region", default="")
    ask.add_argument("--offline-copies", type=Path, default=ROOT / "deploy/runbook_copies.json")
    ask.add_argument("--require-offline-copies", action="store_true")
    ask.add_argument("--burst-report", type=Path)
    ask.add_argument("--launch-estimate", type=Path, default=ROOT / "deploy/launch_estimate.json")
    ask.add_argument("--require-burst-test", action="store_true")
    args = ask.parse_args()
    problems = pipeline_checks.sbom_problems(args.sbom, args.image_sbom)
    if args.image is not None:
        problems += pipeline_checks.image_problems(args.image, args.registry)
        problems += pipeline_checks.attestation_problems(
            args.attestation, args.release_public_key, args.image, args.sbom, args.image_sbom)
        problems += rollout_checks.drift_problems(
            args.drift_report, dt.datetime.now(dt.timezone.utc))
        problems += rollout_checks.canary_problems(args.canary, args.envelope)
        problems += rollout_checks.accessibility_problems(args.robot_report)
    if args.require_burst_test:
        problems += burst_check.estimate_problems(args.launch_estimate)
        problems += burst_check.report_problems(
            args.burst_report, args.launch_estimate, dt.datetime.now(dt.timezone.utc))
    more, warnings = pipeline_checks.credential_problems(
        args.credentials, dt.date.today(), require_any=args.require_credentials,
        region=args.region)
    problems += more
    copy_problems, copy_warnings = offline_copies.problems(
        args.offline_copies, offline_copies.runbook_fingerprint(ROOT / "docs" / "runbooks"),
        dt.date.today(), require=args.require_offline_copies)
    problems += copy_problems
    warnings += copy_warnings
    for line in warnings:
        print("warning:", line)
    for line in problems:
        print("problem:", line)
    print(f"release gate: {len(problems)} problem(s), {len(warnings)} warning(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
