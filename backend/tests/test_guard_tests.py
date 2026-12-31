"""The guard-checks script covers what CI runs, so it cannot quietly fall behind (DEV-783)."""
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "guard_tests.py"
CI = ROOT / ".github" / "workflows" / "ci.yml"

pytestmark = pytest.mark.skipif(
    not SCRIPT.exists(), reason="the scripts folder is not visible here")


def load():
    spec = importlib.util.spec_from_file_location("guard_tests", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_guard_test_it_lists_exists():
    guard = load()
    tests = ROOT / "backend" / "tests"
    missing = [n for n in guard.GUARD_TESTS if not (tests / f"{n}.py").exists()]
    assert missing == [] and len(set(guard.GUARD_TESTS)) == len(guard.GUARD_TESTS)


def test_it_runs_every_repository_script_that_ci_runs():
    if not CI.exists():
        pytest.skip("the CI workflow is not visible from here")
    in_ci = set(re.findall(r"python scripts/(check_[a-z_]+)\.py", CI.read_text(encoding="utf-8")))
    assert in_ci <= set(load().REPO_SCRIPTS), sorted(in_ci - set(load().REPO_SCRIPTS))


def test_it_runs_the_static_checks_in_ci_including_mypy_over_tests():
    names = [n for n, _, _ in load().steps(quick=True)]
    assert names[:3] == ["ruff", "mypy (everything, tests included)", "import-linter"]
    assert "guard tests" not in names
    assert "guard tests" in [n for n, _, _ in load().steps(quick=False)]


def test_a_missing_tool_is_reported_not_passed(capsys, monkeypatch):
    guard = load()
    monkeypatch.setattr(guard, "steps", lambda quick: [("nothing", ROOT, ["no-such-tool-here"])])
    assert guard.run_local(True) == 1
    assert "not installed" in capsys.readouterr().out
