"""Every test file and browser robot the requirements matrix cites as evidence really exists.

The matrix is the record of what is proved. A row that names a test that is not there (a mistyped
name, a renamed or removed file) claims proof nobody can run, so this fails until the evidence is
corrected. It reads the seed files, the same text the matrix page and the trace documents show."""
import json
import re
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
SEEDS = sorted((BACKEND / "modules" / "traceability" / "seed").glob("ghe*.json"))
TESTS = {p.name for p in (BACKEND / "tests").glob("test_*.py")}
ROBOTS_DIR = BACKEND.parent / "frontend" / "e2e" / "tests"

TEST_FILE = re.compile(r"\btest_[A-Za-z0-9_]+\.py\b")
ROBOT_LIST = re.compile(r"\brobots? (\d+(?:(?:, | and | to |, and )\d+)*)")


def rows():
    for seed in SEEDS:
        yield from json.loads(seed.read_text(encoding="utf-8"))


def missing_tests(evidence: str, known: set[str]) -> list[str]:
    return sorted({m for m in TEST_FILE.findall(evidence) if m not in known})


def cited_robots(evidence: str) -> list[int]:
    return [int(n) for found in ROBOT_LIST.findall(evidence) for n in re.findall(r"\d+", found)]


def test_the_seed_files_are_there():
    assert len(SEEDS) >= 7 and sum(1 for _ in rows()) >= 390


def test_every_test_file_a_requirement_cites_exists():
    found = [f"{r['source']} {r['req_id']}: {name}"
             for r in rows() for name in missing_tests(r["evidence"], TESTS)]
    assert found == [], "Evidence names a test file that does not exist: " + "; ".join(found)


def test_every_browser_robot_a_requirement_cites_exists():
    if not ROBOTS_DIR.exists():
        pytest.skip("the front-end source is not visible from here")
    have = {int(m.group(1)) for p in ROBOTS_DIR.glob("*.spec.ts")
            if (m := re.match(r"(\d+)", p.name))}
    found = [f"{r['source']} {r['req_id']}: robot {n}"
             for r in rows() for n in cited_robots(r["evidence"]) if n not in have]
    assert found == [], "Evidence names a browser robot that does not exist: " + "; ".join(found)


def test_the_checker_would_catch_a_wrong_name():
    wrong = missing_tests("proved (test_no_such_thing.py, DEV-1)", TESTS)
    assert wrong == ["test_no_such_thing.py"]
    assert missing_tests("proved (test_matrix_evidence.py)", TESTS) == []
    assert cited_robots("browser robot 105 and robots 3, 4 and 9") == [105, 3, 4, 9]
    assert cited_robots("no robot number here") == []
