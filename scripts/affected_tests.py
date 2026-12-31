"""Pick the tests a change can affect, so a small change does not need the whole suite (DEV-788).

Usage, from the repository root:
  python scripts/affected_tests.py                  # what your uncommitted work affects
  python scripts/affected_tests.py --base origin/main   # everything since that point, too
  python scripts/affected_tests.py --run            # run the backend ones in the container

How it chooses (a heuristic, and it says so): a changed test file runs itself. A changed backend
file runs every test that mentions its package (`modules.safety`) or its foundation module
(`foundation.breaker`). A change to the API, a model, a migration or an identifier list also adds
the guard tests (see `guard_tests.py`), because those look at every route and table. A changed
front-end page names the app to type-check and the browser robots that mention the page by name.
It can miss a test that reaches the code only indirectly: the full suite and CI are the
safety net, and `guard_tests.py` runs before a push."""
from __future__ import annotations

import argparse
import re
import subprocess  # noqa: S404 - runs git and our own fixed commands
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "backend" / "tests"
ROBOTS = ROOT / "frontend" / "e2e" / "tests"
GUARD_FILE = ROOT / "scripts" / "guard_tests.py"

# A change under these paths touches something the guard tests inspect everywhere.
WIDE = ("backend/api/", "backend/foundation/identifiers.py", "backend/foundation/models.py",
        "backend/foundation/person_refs.py")


def git(*args: str) -> list[str]:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,  # noqa: S603, S607
                          check=True)
    return [line for line in done.stdout.splitlines() if line]


def changed(base: str | None) -> list[str]:
    """Paths changed in the working tree (and since `base`, when given), existing ones only."""
    found = set(git("diff", "--name-only", "HEAD"))
    found |= set(git("ls-files", "--others", "--exclude-standard"))
    if base:
        found |= set(git("diff", "--name-only", f"{base}...HEAD"))
    return sorted(p for p in found if (ROOT / p).is_file())


def guard_names() -> list[str]:
    """The guard tests listed in guard_tests.py (read as text: no import, no side effects)."""
    text = GUARD_FILE.read_text(encoding="utf-8")
    block = re.search(r"GUARD_TESTS = \((.*?)\n\)", text, re.S)
    return re.findall(r'"(test_\w+)"', block.group(1)) if block else []


def patterns(path: str) -> tuple[list[re.Pattern[str]], str]:
    """(patterns a test uses to reach this exact file, the package name for the fallback)."""
    parts = Path(path).with_suffix("").parts[1:]            # drop "backend"
    if len(parts) < 2 or parts[0] in ("tests", "scripts") or "migrations" in parts:
        return [], ""
    top, name = parts[0], parts[-1]
    pkg = parts[1] if top == "modules" else top
    found = [rf"\b{top}\.{'.'.join(parts[1:])}\b"]
    if top == "modules" and len(parts) >= 3:
        found += [rf"\b{pkg}\.{name}\b", rf"from modules\.{pkg} import [^\n]*\b{name}\b"]
    if top == "foundation":
        found += [rf"from foundation import [^\n]*\b{name}\b"]
    return [re.compile(f) for f in found], pkg


def backend_tests(paths: list[str]) -> tuple[list[str], list[str]]:
    """(tests, reasons) for the changed backend files: the tests that name the file itself; if none
    do, the tests whose own name carries the package's name."""
    chosen: set[str] = set()
    why: list[str] = []
    texts = {p: p.read_text(encoding="utf-8", errors="ignore") for p in TESTS.glob("test_*.py")}
    for path in paths:
        if path.startswith("backend/tests/") and Path(path).name.startswith("test_"):
            chosen.add(Path(path).stem)
            continue
        if not path.startswith("backend/") or not path.endswith(".py"):
            continue
        found, pkg = patterns(path)
        if path.endswith("/models.py"):          # every test touches models: the guards cover them
            found, pkg = [], ""
        hits = {p.stem for p, text in texts.items() if any(f.search(text) for f in found)}
        if not hits and pkg:
            hits = {p.stem for p in texts if pkg in p.stem}
            if hits:
                why.append(f"{path}: no test names it; {len(hits)} test file(s) carry '{pkg}'")
        elif hits:
            why.append(f"{path}: {len(hits)} test file(s) name it")
        chosen |= hits
        if path.startswith(WIDE) or "/migrations/" in path or path.endswith("/models.py"):
            chosen |= set(guard_names())
            why.append(f"{path}: adds the guard tests (every route and table is checked)")
    return sorted(chosen), why


def words(stem: str) -> str:
    """ServiceLevels -> 'service levels'."""
    return re.sub(r"(?<!^)(?=[A-Z])", " ", stem).lower()


def front_end(paths: list[str]) -> tuple[list[str], list[str]]:
    """(apps to type-check, robots that mention a changed page)."""
    apps: set[str] = set()
    robots: set[str] = set()
    specs = {p: p.read_text(encoding="utf-8", errors="ignore").lower()
             for p in ROBOTS.glob("*.spec.ts")}
    for path in paths:
        match = re.match(r"frontend/(\w+)/src/(.*)", path)
        if match and match.group(1) != "shared":
            apps.add(match.group(1))
        elif match:
            apps |= {d.name for d in (ROOT / "frontend").iterdir()
                     if (d / "tsconfig.json").exists() and d.name not in ("e2e", "shared")}
        if match and "/pages/" in path:
            label = words(Path(path).stem)
            if " " in label:                      # a one-word page name is too common in the text
                robots |= {p.name for p, text in specs.items() if label in text}
            else:
                robots |= {p.name for p in specs if label in p.name.lower()}
        if path.startswith("frontend/e2e/tests/") and path.endswith(".spec.ts"):
            robots.add(Path(path).name)
    return sorted(apps), sorted(robots)


def report(paths: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    tests, why = backend_tests(paths)
    apps, robots = front_end(paths)
    out = {"why": why, "apps": apps, "robots": robots}
    print(f"{len(paths)} changed file(s)")
    print(f"\nBackend tests ({len(tests)}):")
    for name in tests:
        print(f"  tests/{name}.py")
    for line in why:
        print(f"  - {line}")
    if apps:
        print("\nType-check: " + ", ".join(f"cd frontend/{a} && npx tsc --noEmit -p ." for a in apps))
    if robots:
        print("\nBrowser robots:")
        for r in robots:
            print(f"  cd frontend/e2e && npx playwright test tests/{r}")
    if not tests and not apps:
        print("\nNothing here maps to a test: run guard_tests.py --quick to be safe.")
    return tests, out


def main() -> int:
    ask = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ask.add_argument("--base", help="also include what changed since this ref, e.g. origin/main")
    ask.add_argument("--run", action="store_true", help="run the backend tests in the container")
    args = ask.parse_args()
    tests, _ = report(changed(args.base))
    if not args.run or not tests:
        return 0
    sys.path.insert(0, str(ROOT / "scripts"))
    import guard_tests

    return guard_tests.run_docker_command(
        "python -m pytest -q " + " ".join(f"tests/{t}.py" for t in tests), cwd="backend")


if __name__ == "__main__":
    raise SystemExit(main())
