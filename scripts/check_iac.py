"""Fail when the Terraform opens something it should not (GHE-18 A-06, DEV-633).

Usage, from the repository root:  python scripts/check_iac.py [directory ...]
Reads every *.tf file under deploy/ (or the directories given). Prints each problem with the file
and line. Exit 1 on any. The rules are backend/foundation/pipeline_checks.py (tests/test_pipeline_checks.py).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from foundation import pipeline_checks  # noqa: E402


def main() -> int:
    roots = [Path(a) for a in sys.argv[1:]] or [ROOT / "deploy"]
    problems = [p for root in roots for p in pipeline_checks.infrastructure_problems(root)]
    for problem in problems:
        print(problem.replace(str(ROOT) + "\\", "").replace(str(ROOT) + "/", ""))
    print(f"infrastructure policy: {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
