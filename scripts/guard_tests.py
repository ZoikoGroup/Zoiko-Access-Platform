"""Run the checks CI would catch, before you push (DEV-783).

Usage, from the repository root:
  python scripts/guard_tests.py --docker          # everything, inside the backend container
  python scripts/guard_tests.py --docker --quick  # skip the guard tests, run only the static checks
  python scripts/guard_tests.py                   # where the tools and a database already exist

The checks, in the order CI runs them: ruff, mypy over everything (tests included), import-linter,
a migration check, the five repository scripts (cost tags, outbound rules, synthetic data,
secrets, infrastructure policy), and the "guard" tests: the ones that look at EVERY table, route,
event, public id and matrix row, so a new one is caught here rather than after the push.
About 15 minutes with the tests, a couple without them.
Prints every failure, then a summary; exit 1 on any.

`--docker` copies your working tree (tracked and new files, not ignored ones) into the container, so
uncommitted work is what gets checked."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess  # noqa: S404 - runs our own fixed commands
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"

# Repository scripts CI runs (the same names appear in .github/workflows/ci.yml).
REPO_SCRIPTS = ("check_cost_tags", "check_egress", "check_synthetic_data", "check_secrets",
                "check_iac")

# The tests that look at everything: every table, route, event, public id, contract and matrix row.
GUARD_TESTS = (
    "test_identifiers", "test_identity_merge", "test_public_ids", "test_rls", "test_db_grants",
    "test_capability_gate", "test_cell_context", "test_contracts", "test_consumer_contract",
    "test_openapi", "test_event_catalog", "test_event_approvals", "test_no_client_secrets",
    "test_errors", "test_retention", "test_rights", "test_decommission_check",
    "test_migrate_guard", "test_matrix_documents", "test_traceability", "test_matrix_evidence",
    "test_partner_patient_reads", "test_release_check",
)

Step = tuple[str, Path, list[str]]


def steps(*, quick: bool) -> list[Step]:
    found: list[Step] = [
        ("ruff", BACKEND, ["ruff", "check", "."]),
        ("mypy (everything, tests included)", BACKEND, ["mypy", "."]),
        ("import-linter", BACKEND, ["lint-imports"]),
        ("migrations are complete", BACKEND,
         [sys.executable, "manage.py", "makemigrations", "--check", "--dry-run"]),
    ]
    found += [(name, ROOT, [sys.executable, f"scripts/{name}.py"]) for name in REPO_SCRIPTS]
    if not quick:
        files = [f"tests/{name}.py" for name in GUARD_TESTS]
        found.append(("guard tests", BACKEND, [sys.executable, "-m", "pytest", "-q", *files]))
    return found


def run_local(quick: bool) -> int:
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": os.environ.get(
        "DJANGO_SETTINGS_MODULE", "config.settings.test")}
    failed: list[str] = []
    for name, cwd, command in steps(quick=quick):
        if shutil.which(command[0]) is None and not Path(command[0]).exists():
            print(f"[FAIL] {name}: {command[0]} is not installed here (try --docker)")
            failed.append(name)
            continue
        began = time.monotonic()
        done = subprocess.run(command, cwd=cwd, env=env, check=False)  # noqa: S603
        ok = done.returncode == 0
        print(f"[{'ok' if ok else 'FAIL'}] {name} ({time.monotonic() - began:.0f}s)\n")
        if not ok:
            failed.append(name)
    print(f"guard checks: {len(failed)} failed" + (": " + ", ".join(failed) if failed else ""))
    return 1 if failed else 0


def working_tree_archive(target: Path) -> None:
    """Tracked and new files that are not ignored: what would be committed, uncommitted work too."""
    listed = subprocess.run(  # noqa: S603
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],  # noqa: S607
        cwd=ROOT, capture_output=True, check=True).stdout
    existing = b"\0".join(p for p in listed.split(b"\0") if p and (ROOT / p.decode()).is_file())
    subprocess.run(["tar", "--null", "-T", "-", "-cf", str(target)],  # noqa: S603, S607
                   cwd=ROOT, input=existing, check=True)


def run_docker_command(shell: str, cwd: str = "") -> int:
    """Run one shell command inside the backend container on a copy of the working tree, with the
    check tools installed. `cwd` is relative to the repository root. Used by `affected_tests.py`."""
    with tempfile.TemporaryDirectory() as scratch:
        archive = Path(scratch) / "tree.tar"
        working_tree_archive(archive)
        inside = ("pip install -q ruff mypy django-stubs import-linter >/dev/null 2>&1; "
                  "mkdir -p /tmp/wt && tar -x -C /tmp/wt -f /tree.tar && "
                  f"cd /tmp/wt/{cwd} && {shell}")
        command = ["docker", "compose", "run", "--rm", "-T", "--no-deps",
                   "-v", f"{archive}:/tree.tar:ro",
                   "-e", "DJANGO_SETTINGS_MODULE=config.settings.test",
                   "--entrypoint", "sh", "backend", "-c", inside]
        return subprocess.run(command, cwd=ROOT, check=False,  # noqa: S603
                              env={**os.environ, "MSYS_NO_PATHCONV": "1"}).returncode


def run_docker(quick: bool) -> int:
    return run_docker_command(f"python scripts/guard_tests.py{' --quick' if quick else ''}")


def main() -> int:
    ask = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ask.add_argument("--docker", action="store_true", help="run inside the backend container")
    ask.add_argument("--quick", action="store_true", help="static checks only, no guard tests")
    args = ask.parse_args()
    return run_docker(args.quick) if args.docker else run_local(args.quick)


if __name__ == "__main__":
    raise SystemExit(main())
