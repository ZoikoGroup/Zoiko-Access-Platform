"""Fail when a cloud tag or label in deploy/ may carry patient data (GHE-15 H-03, DEV-462).

Usage, from the repository root:  python scripts/check_cost_tags.py
Exit 0 when every tag is clean; exit 1 and one line per problem otherwise.
The rule itself is backend/foundation/tag_policy.py (tested by tests/test_tag_policy.py).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import tag_policy  # noqa: E402


def main() -> int:
    failures = 0
    files = sorted((ROOT / "deploy").rglob("*.tf")) + sorted((ROOT / "deploy").rglob("*.tfvars*"))
    for path in files:
        for line, problem in tag_policy.scan_terraform(path.read_text(encoding="utf-8")):
            print(f"{path.relative_to(ROOT)}:{line}: {problem}")
            failures += 1
    if failures:
        print(f"{failures} tag problem(s): cost tags must describe the system, never a person.")
        return 1
    print(f"cost tags clean ({len(files)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
