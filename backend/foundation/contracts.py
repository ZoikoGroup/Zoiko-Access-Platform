"""Which changes to the published events would break a consumer still running the last release
(GHE-20 F-03, DEV-212).

`foundation/asyncapi.snapshot.json` changes with every edit to the event catalogue, so it shows a
change but cannot say whether the change is safe. `foundation/released_events.json` is frozen at a
release (`manage.py freeze_event_contract <release>`), and a test compares today's catalogue with
it using the rules below. A breaking change has to be published under a NEW name (`.v2`) while the
old one keeps being served, so an old worker never meets a payload it cannot read.

Breaking, for an event that exists in the frozen release:
* the event is gone;
* a field is gone, or a field that was always present becomes optional;
* a field is added (every schema says `additionalProperties: false`, so an old reader that checks
  the schema would refuse the new field);
* a field's type changes, or the event's subject (`x-aggregate`) changes;
* a field widens: a value its list did not allow, its list or pattern dropped, a longer limit.
Adding a whole new event is never breaking, nor is narrowing a field (DEV-600).
"""
from __future__ import annotations

from typing import Any


def _events(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    messages = (doc.get("components") or {}).get("messages") or {}
    return {m["name"]: m["payload"] for m in messages.values()}


def _widened(before: dict[str, Any], after: dict[str, Any]) -> str | None:
    """How a field now carries more than an old reader accepts, or None. Narrowing is safe: a
    list of allowed values, a pattern or a length limit where there was none (DEV-600)."""
    if before.get("type") != after.get("type"):
        return "changed type"
    if "enum" in before:
        if "enum" not in after:
            return "may now carry any value"
        extra = sorted(set(after["enum"]) - set(before["enum"]))
        if extra:
            return f"may now carry {', '.join(extra)}"
    if "pattern" in before and after.get("pattern") != before["pattern"]:
        return "changed its pattern"
    if "maxLength" in before and after.get("maxLength", float("inf")) > before["maxLength"]:
        return "may now be longer"
    return None


def event_breaking_changes(released: dict[str, Any], current: dict[str, Any]) -> list[str]:
    """Plain-words list of what in `current` would break a consumer of `released`. Empty is safe."""
    old, new = _events(released), _events(current)
    problems: list[str] = []
    for name in sorted(old):
        if name not in new:
            problems.append(f"{name}: the event is no longer published")
            continue
        before, after = old[name], new[name]
        if before.get("x-aggregate") != after.get("x-aggregate"):
            problems.append(f"{name}: its subject changed")
        old_props, new_props = before.get("properties", {}), after.get("properties", {})
        for field in sorted(set(old_props) - set(new_props)):
            problems.append(f"{name}: field '{field}' was removed")
        for field in sorted(set(new_props) - set(old_props)):
            problems.append(
                f"{name}: field '{field}' was added (old readers refuse unknown fields)")
        for field in sorted(set(old_props) & set(new_props)):
            widened = _widened(old_props[field], new_props[field])
            if widened:
                problems.append(f"{name}: field '{field}' {widened}")
        for field in sorted(set(before.get("required", [])) - set(after.get("required", []))):
            if field in new_props:
                problems.append(f"{name}: field '{field}' is no longer always present")
        if (before.get("additionalProperties") is False
                and after.get("additionalProperties") is not False):
            problems.append(f"{name}: it now allows fields nobody listed")
    return problems


# ------------------------------------------------------------------ the HTTP API (T-04, DEV-597)
# `api/openapi.snapshot.json` changes with every edit, so it shows a change but cannot say whether
# it is safe. `foundation/released_api.json` keeps the SURFACE of the API at a release
# (`manage.py freeze_api_contract <release>`): what a client of that release relies on. A test
# compares today's API with it, so a breaking change cannot reach a release unless the API's major
# version goes up (`info.version` 1.x to 2.0), which tells every client it must change.
#
# Breaking, for an operation that exists in the frozen release:
# * the operation (path and method) is gone;
# * it needed no login and now does;
# * a parameter that was optional or absent is now required;
# * a success answer it gave is gone (e.g. 201 became 200);
# * a field of the standard error shape is gone, or an error code clients were told about is gone.
# Adding an operation, an optional parameter, a success answer or an error code is never breaking.
_METHODS = ("get", "post", "put", "patch", "delete")


def api_surface(spec: dict[str, Any]) -> dict[str, Any]:
    """What a client of this API relies on, small enough to keep in the repository."""
    operations: dict[str, Any] = {}
    for path, item in (spec.get("paths") or {}).items():
        for method in _METHODS:
            op = item.get(method)
            if op is None:
                continue
            responses = op.get("responses") or {}
            body = _json_schema(op.get("requestBody") or {})
            operations[f"{method.upper()} {path}"] = {
                "login": bool(op.get("security")),
                "required": sorted(f"{p['in']}:{p['name']}" for p in op.get("parameters", [])
                                   if p.get("required")),
                "success": sorted(c for c in responses if c.startswith("2")),
                # DEV-599: body fields a client must send, and answer fields it may count on.
                "body_required": sorted(body.get("required") or []),
                "returns": {c: sorted(_json_schema(r).get("required") or [])
                            for c, r in sorted(responses.items()) if c.startswith("2")
                            and _json_schema(r).get("required")},
            }
    problem = ((spec.get("components") or {}).get("schemas") or {}).get("Problem") or {}
    props = problem.get("properties") or {}
    return {
        "version": str((spec.get("info") or {}).get("version", "")),
        "operations": operations,
        "problem_fields": sorted(props),
        "error_codes": sorted((props.get("code") or {}).get("enum") or []),
    }


def _json_schema(part: dict[str, Any]) -> dict[str, Any]:
    return ((part.get("content") or {}).get("application/json") or {}).get("schema") or {}


def _major(version: str) -> int:
    head = version.split(".", 1)[0]
    return int(head) if head.isdigit() else 0


def api_breaking_changes(released: dict[str, Any], current: dict[str, Any]) -> list[str]:
    """Plain-words list of what in `current` (a surface) breaks a client of `released`. Empty is
    safe. A higher major version allows everything: clients were told."""
    if _major(current.get("version", "")) > _major(released.get("version", "")):
        return []
    problems: list[str] = []
    old, new = released.get("operations", {}), current.get("operations", {})
    for name in sorted(old):
        if name not in new:
            problems.append(f"{name}: the operation is gone")
            continue
        before, after = old[name], new[name]
        if after["login"] and not before["login"]:
            problems.append(f"{name}: it now needs a login")
        for param in sorted(set(after["required"]) - set(before["required"])):
            problems.append(f"{name}: '{param}' is now required")
        for code in sorted(set(before["success"]) - set(after["success"])):
            problems.append(f"{name}: it no longer answers {code}")
        # A release frozen before DEV-599 has no body or answer fields: nothing to compare.
        for field in sorted(set(after.get("body_required", []))
                            - set(before.get("body_required", after.get("body_required", [])))):
            problems.append(f"{name}: body field '{field}' is now required")
        for code, fields in sorted((before.get("returns") or {}).items()):
            if code not in after["success"]:
                continue                                  # already named as gone above
            for field in sorted(set(fields) - set((after.get("returns") or {}).get(code, []))):
                problems.append(f"{name}: the {code} answer no longer always has '{field}'")
    for field in sorted(set(released.get("problem_fields", [])) - set(current.get("problem_fields",
                                                                                  []))):
        problems.append(f"error shape: field '{field}' is gone")
    for code in sorted(set(released.get("error_codes", [])) - set(current.get("error_codes", []))):
        problems.append(f"error shape: code {code} is gone")
    return problems
