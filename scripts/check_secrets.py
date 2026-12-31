"""Fail the build when a tracked file holds something shaped like a secret (GHE-20 B-05, DEV-637).

    python scripts/check_secrets.py            # every tracked file
    python scripts/check_secrets.py --staged   # what is staged to be committed (the pre-commit hook)

Prints the file and line of each finding, never the value. Exit 1 on any.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import secret_scan  # noqa: E402


def main() -> int:
    staged = "--staged" in sys.argv[1:]
    problems = secret_scan.staged_problems(ROOT) if staged else secret_scan.repository_problems(ROOT)
    for line in problems:
        print("problem:", line)
    print(f"secret scan{' (staged)' if staged else ''}: {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
