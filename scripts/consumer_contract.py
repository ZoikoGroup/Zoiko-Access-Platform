"""Lists every API call each front-end app makes, and writes backend/api/consumer_contract.json
(GHE-13 T-03, DEV-168). A test then checks that the API still serves each one: adding to the API
passes, removing or changing a call an app uses fails.

It also writes backend/api/consumer_fields.json (DEV-598): for each GET call whose answer an app
types, the top-level fields that type says are always there (a field marked "?" is optional and
left out). A test reads those routes and fails if a field an app relies on has gone.

    python scripts/consumer_contract.py          # rewrite the file
    python scripts/consumer_contract.py --check  # exit 1 if the file is out of date
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "backend" / "api" / "consumer_contract.json"
FIELDS_OUT = ROOT / "backend" / "api" / "consumer_fields.json"
APPS = ["patient", "clinician", "operations", "platform", "partners"]
# helper(<generic>)("path", { ... })   or   fetch("/api/v1/path", { ... })
CALL = re.compile(
    r"""(?:\b(?:v1|request)(?:<(?:[^()]|\([^()]*\))*?>)?\(\s*|\bfetch\(\s*[`"']/api/v1/)
        (?P<q>[`"'])(?P<path>[^`"']+)(?P=q)""",
    re.X)
METHOD = re.compile(r"method:\s*[\"'](GET|POST|PUT|PATCH|DELETE)[\"']")


def _shape(path: str) -> str | None:
    path = path.split("?")[0].lstrip("/")
    if not path or "${" in path.split("/")[0] or path.startswith("${path}"):
        return None                       # built from a variable: not a fixed route
    return "/" + re.sub(r"\$\{[^}]*\}", "{x}", path)


def collect() -> dict[str, list[str]]:
    found: dict[str, set[str]] = {}
    for app in APPS:
        calls: set[str] = set()
        for src in sorted((ROOT / "frontend" / app / "src").rglob("*.ts*")):
            text = src.read_text(encoding="utf-8")
            hits = list(CALL.finditer(text))
            for i, m in enumerate(hits):
                shaped = _shape(m.group("path"))
                if shaped is None:
                    continue
                end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
                # Only this call's own statement: never the method of the code after it.
                stop = text.find(";", m.end())
                end = min(end, m.end() + 400, stop if stop != -1 else len(text))
                method = METHOD.search(text[m.end():end])
                calls.add(f"{method.group(1) if method else 'GET'} {shaped}")
        found[app] = calls
    return {app: sorted(calls) for app, calls in found.items()}


TYPED = re.compile(r"\b(?:v1|request)<")
NAMED = re.compile(
    r"^(?:export\s+)?(?:interface\s+(\w+)(?:\s+extends\s+[\w,\s<>]+)?\s*|type\s+(\w+)\s*=\s*)\{",
    re.M)
MEMBER = re.compile(r"^(?:readonly\s+)?[\"']?([A-Za-z_]\w*)[\"']?(\?)?\s*:")
OPEN, CLOSE = "<{([", ">})]"


def _balanced(text: str, start: int) -> int:
    """Index just past the bracket closing the one at text[start]."""
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch in OPEN:
            depth += 1
        elif ch in CLOSE and not (ch == ">" and text[i - 1] == "="):   # never an arrow's ">"
            depth -= 1
            if depth == 0:
                return i + 1
    return len(text)


def _required(body: str) -> list[str] | None:
    """The always-present top-level fields of a "{ ... }" object type, or None if not one."""
    body = re.sub(r"//[^\n]*", "", body).strip()
    if not (body.startswith("{") and body.endswith("}")):
        return None
    inner, parts, depth, last = body[1:-1], [], 0, 0
    for i, ch in enumerate(inner):
        if ch in OPEN:
            depth += 1
        elif ch in CLOSE and not (ch == ">" and inner[i - 1] == "="):
            depth -= 1
        elif depth == 0 and ch in ";,\n":
            parts.append(inner[last:i])
            last = i + 1
    parts.append(inner[last:])
    names = []
    for part in parts:
        m = MEMBER.match(part.strip())
        if m and not m.group(2):
            names.append(m.group(1))
    return sorted(set(names))


def _named_types(app: str) -> dict[str, str]:
    types: dict[str, str] = {}
    for folder in (ROOT / "frontend" / "shared" / "src", ROOT / "frontend" / app / "src"):
        for src in sorted(folder.rglob("*.ts*")):
            text = src.read_text(encoding="utf-8")
            for m in NAMED.finditer(text):
                brace = m.end() - 1
                types[m.group(1) or m.group(2)] = text[brace:_balanced(text, brace)]
    return types


def _call_path(path: str) -> str | None:
    """The route to read, keeping a fixed query such as ?all=1; None if any part is computed."""
    base, _, query = path.partition("?")
    shaped = _shape(base)
    if shaped is None or "{x}" in shaped:
        return None
    return shaped + ("?" + query if query and "${" not in query else "")


def collect_fields() -> dict[str, dict[str, list[str]]]:
    found: dict[str, dict[str, list[str]]] = {}
    for app in APPS:
        types, fields = _named_types(app), dict[str, list[str]]()
        for src in sorted((ROOT / "frontend" / app / "src").rglob("*.ts*")):
            text = src.read_text(encoding="utf-8")
            for m in TYPED.finditer(text):
                lt = m.end() - 1
                end = _balanced(text, lt)
                arg = text[lt + 1:end - 1].strip()
                rest = re.match(r"\s*\(\s*([`\"'])([^`\"']+)\1", text[end:])
                if not rest:
                    continue                                # the helper's own definition
                stop = text.find(";", end)
                call = text[end:min(end + 400, stop if stop != -1 else len(text))]
                if METHOD.search(call):
                    continue                                # only reads are checked
                path = _call_path(rest.group(2))
                body = arg if arg.startswith("{") else types.get(arg)
                names = _required(body) if body else None
                if path is None or not names:
                    continue
                key = "GET " + path
                fields[key] = sorted(set(fields.get(key, [])) | set(names))
        found[app] = dict(sorted(fields.items()))
    return found


def main() -> int:
    text = json.dumps(collect(), indent=1, sort_keys=True) + "\n"
    fields = json.dumps(collect_fields(), indent=1, sort_keys=True) + "\n"
    if "--check" in sys.argv:
        same = OUT.read_text(encoding="utf-8") == text and FIELDS_OUT.exists()
        return 0 if same and FIELDS_OUT.read_text(encoding="utf-8") == fields else 1
    OUT.write_text(text, encoding="utf-8")
    FIELDS_OUT.write_text(fields, encoding="utf-8")
    print({k: len(v) for k, v in json.loads(text).items()},
          {k: len(v) for k, v in json.loads(fields).items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
