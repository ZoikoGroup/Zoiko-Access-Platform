"""Checks every kind of FHIR message Zoiko sends or accepts against the published UK Core package,
with the official HL7 FHIR validator (A9). Zoiko's own checker (backend/foundation/fhir.py) only
holds the rules we are sure of; this is the proof that what it lets through is real UK Core.

    python scripts/ukcore_conformance.py --write out/        # only write the examples
    python scripts/ukcore_conformance.py --jar validator_cli.jar [--java java] [--tx n/a]

The examples come from backend/foundation/synthetic.py (made-up patients, never real data). Each
is checked against its UK Core profile; a Bundle against base FHIR R4. Exit 1 if the validator
reports any error, or if it accepts any of the broken examples (each breaks one profile rule, and
Zoiko's checker holds every one: the two must agree, DEV-602). Terminology is not checked by
default (`--tx n/a`): SNOMED CT UK codes need the NHS terminology server, which CI cannot reach.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import fhir, synthetic  # noqa: E402

FHIR_VERSION = "4.0.1"


def write(folder: Path, broken: bool = False) -> dict[str | None, list[Path]]:
    """Write each example to its own file, grouped by the profile it is checked against. With
    `broken`, the examples that each break one profile rule (DEV-602) instead."""
    folder.mkdir(parents=True, exist_ok=True)
    groups: dict[str | None, list[Path]] = {}
    samples = ([(n, r) for n, r, _ in synthetic.nonconformance_samples()] if broken
               else synthetic.conformance_samples())
    for name, resource in samples:
        path = folder / f"{name}.json"
        path.write_text(json.dumps(resource, indent=2), encoding="utf-8")
        groups.setdefault(synthetic.CONFORMANCE_PROFILES[resource["resourceType"]], []).append(path)
    return groups


def _outcomes(report: dict) -> list[dict]:
    """The validator writes one OperationOutcome, or a Bundle of them for several files."""
    if report.get("resourceType") == "Bundle":
        return [e["resource"] for e in report.get("entry", []) if "resource" in e]
    return [report]


def _file_of(outcome: dict) -> str:
    for ext in outcome.get("extension", []):
        if ext.get("url", "").endswith("operationoutcome-file"):
            return Path(ext.get("valueString", "?")).name
    return "?"


def check(groups: dict[str | None, list[Path]], jar: str, java: str, tx: str,
          per_file: dict[str, int] | None = None) -> int:
    """Run the validator on each group; return the number of errors. `per_file` collects the
    errors of each file by name."""
    errors = 0
    for profile, files in groups.items():
        with tempfile.TemporaryDirectory() as tmp:
            result = Path(tmp) / "result.json"
            cmd = [java, "-jar", jar, *map(str, files), "-version", FHIR_VERSION,
                   "-ig", fhir.UK_CORE_PACKAGE, "-tx", tx, "-output", str(result)]
            if profile:
                cmd += ["-profile", profile]
            names = ", ".join(f.name for f in files)
            print(f"\n== {profile or 'base FHIR R4'}: {names}", flush=True)
            # built here from fixed parts and our own file names, never from outside input
            run = subprocess.run(cmd, capture_output=True, text=True)  # noqa: S603
            if not result.exists():
                print(run.stdout[-3000:], run.stderr[-3000:], sep="\n")
                print("the validator wrote no result")
                errors += 1
                continue
            for outcome in _outcomes(json.loads(result.read_text(encoding="utf-8"))):
                where = _file_of(outcome)
                for issue in outcome.get("issue", []):
                    severity = issue.get("severity")
                    text = issue.get("details", {}).get("text") or issue.get("diagnostics", "")
                    at = ", ".join(issue.get("expression", []) or issue.get("location", []))
                    if severity in ("error", "fatal"):
                        errors += 1
                        if per_file is not None:
                            per_file[where] = per_file.get(where, 0) + 1
                        print(f"  ERROR   {where} {at}: {text}")
                    elif severity == "warning":
                        print(f"  warning {where} {at}: {text}")
    print(f"\n{errors} error(s) against {fhir.UK_CORE_PACKAGE}")
    return errors


def check_broken(folder: Path, jar: str, java: str, tx: str) -> int:
    """Every broken example must get at least one error from the official validator too: else
    Zoiko holds a message the published profile accepts, and the example is wrong (DEV-602)."""
    groups = write(folder, broken=True)
    per_file: dict[str, int] = {}
    check(groups, jar, java, tx, per_file)
    missed = sorted(f.name for files in groups.values() for f in files if not per_file.get(f.name))
    for name in missed:
        print(f"  NOT REFUSED by the validator: {name}")
    total = sum(len(f) for f in groups.values())
    print(f"\n{total - len(missed)} of {total} broken examples refused by the validator")
    return len(missed)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", type=Path, help="only write the examples to this folder")
    ap.add_argument("--jar", help="the HL7 validator_cli.jar")
    ap.add_argument("--java", default="java")
    ap.add_argument("--tx", default="n/a", help="terminology server (n/a: not checked)")
    args = ap.parse_args()
    if args.write:
        groups = write(args.write)
        broken = write(args.write / "broken", broken=True)
        print(sum(len(f) for f in groups.values()), "examples and",
              sum(len(f) for f in broken.values()), "broken ones written to", args.write)
        return 0
    if not args.jar:
        ap.error("give --jar, or --write to only write the examples")
    with tempfile.TemporaryDirectory() as tmp:
        errors = check(write(Path(tmp) / "good"), args.jar, args.java, args.tx)
        missed = check_broken(Path(tmp) / "broken", args.jar, args.java, args.tx)
    return 1 if errors or missed else 0


if __name__ == "__main__":
    sys.exit(main())
