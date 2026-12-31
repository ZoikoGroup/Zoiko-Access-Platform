"""The affected-tests picker names the tests a change can reach (DEV-788)."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "affected_tests.py"

pytestmark = pytest.mark.skipif(
    not SCRIPT.exists() or not (ROOT / "frontend").exists(),
    reason="the scripts and front-end folders are not visible here")


def load():
    spec = importlib.util.spec_from_file_location("affected_tests", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_changed_test_file_runs_itself():
    tests, _ = load().backend_tests(["backend/tests/test_condition_flags.py"])
    assert tests == ["test_condition_flags"]


def test_a_module_runs_the_tests_that_name_it():
    tests, _ = load().backend_tests(["backend/modules/safety/conditions.py"])
    assert "test_condition_flags" in tests and len(tests) < 10


def test_a_model_or_route_change_adds_the_guard_tests():
    pick = load()
    for path in ("backend/api/urls.py", "backend/modules/safety/models.py",
                 "backend/modules/safety/migrations/0013_condition_flags.py"):
        tests, _ = pick.backend_tests([path])
        assert set(pick.guard_names()) <= set(tests), path


def test_a_models_file_does_not_pull_in_every_test_that_imports_it():
    tests, _ = load().backend_tests(["backend/foundation/models.py"])
    assert len(tests) < 60


def test_a_front_end_page_names_its_app_and_robots_by_name():
    pick = load()
    apps, robots = pick.front_end(["frontend/platform/src/pages/ServiceLevels.tsx"])
    assert apps == ["platform"] and "114-email-breaker.spec.ts" in robots
    assert pick.words("ServiceLevels") == "service levels"


def test_the_guard_list_it_reads_matches_the_guard_script():
    names = load().guard_names()
    assert "test_identity_merge" in names and len(names) > 15
    assert (ROOT / "backend" / "tests" / f"{names[0]}.py").exists()


def test_a_file_that_is_not_code_adds_nothing():
    not_code = ["docs/decisions/REGISTER.md", "backend/api/consumer_fields.json"]
    assert load().backend_tests(not_code) == ([], [])
