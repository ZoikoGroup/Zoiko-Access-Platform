"""Fail when a Terraform rule in deploy/ opens outbound traffic to the whole internet without a
written approval on its line (GHE-18 A-06, DEV-686).

Usage, from the repository root:  python scripts/check_egress.py
Exit 0 when every wide rule is approved; exit 1 and one line per problem otherwise.
The rule itself is backend/foundation/egress_policy.py (tested by tests/test_egress_policy.py).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import egress_policy  # noqa: E402


def main() -> int:
    failures = 0
    files = sorted((ROOT / "deploy").rglob("*.tf"))
    for path in files:
        for line, problem in egress_policy.scan_terraform(path.read_text(encoding="utf-8")):
            print(f"{path.relative_to(ROOT)}:{line}: {problem}")
            failures += 1
    if failures:
        print(f"{failures} egress problem(s): say on the line why it must reach the internet.")
        return 1
    print(f"outbound rules approved ({len(files)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
