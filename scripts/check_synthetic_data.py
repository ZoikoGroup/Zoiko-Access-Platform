"""Fail when seed, demo or robot data holds what may be a real person's details (GHE-15 A-09,
DEV-473).

Usage, from the repository root:  python scripts/check_synthetic_data.py
Scans the seed scripts, the traceability seed files and the browser robots' own files (never
node_modules). Prints the file, the line and the kind of finding, never the value. Exit 1 on any.
The rule is backend/foundation/synthetic_data.py (tested by tests/test_synthetic_data.py).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import synthetic_data  # noqa: E402

PATTERNS = ("scripts/seed_*.py", "scripts/set_demo_passwords.py", "scripts/dev_links.py",
            "backend/modules/*/seed/*.json", "frontend/e2e/*.ts", "frontend/e2e/tests/**/*.ts",
            "frontend/e2e/*.json", "deploy/**/*.example")


def check_copies(args: list[str]) -> int:
    """`--copy FILE... [--quarantine DIR]`: a data copy headed for staging. A copy with a finding,
    or one that cannot be read as text, is moved into the quarantine folder and the exit is 1."""
    quarantine_dir = Path("quarantine")
    files: list[Path] = []
    it = iter(args)
    for a in it:
        if a == "--quarantine":
            quarantine_dir = Path(next(it, "quarantine"))
        else:
            files.append(Path(a))
    if not files:
        print("give at least one file after --copy")
        return 2
    bad = 0
    for path in files:
        verdict = synthetic_data.scan_copy(path)
        if verdict.clean:
            print(f"{path.name}: clean")
            continue
        bad += 1
        where = synthetic_data.quarantine(verdict, quarantine_dir)
        print(f"{path.name}: refused ({len(verdict.found)} finding(s)"
              f"{'; ' + verdict.unreadable if verdict.unreadable else ''}), moved to {where}")
    return 1 if bad else 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--copy":
        return check_copies(sys.argv[2:])
    files = sorted({p for pattern in PATTERNS for p in ROOT.glob(pattern)
                    if "node_modules" not in p.parts})
    count = 0
    for path in files:
        for line, kind in synthetic_data.findings(path.read_text(encoding="utf-8")):
            print(f"{path.relative_to(ROOT)}:{line}: {kind}")
            count += 1
    if count:
        print(f"{count} finding(s): synthetic data must use reserved values only.")
        return 1
    print(f"synthetic data clean ({len(files)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
