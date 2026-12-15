"""Field-level request and response schemas for the OpenAPI document, read from the view code
itself (GHE-13 T-01, DEV-599), so the document cannot describe a field the code does not use.

For each view, the source is parsed (never run) and followed into the helpers in the same file
that it hands the request or its body to:

- **Request fields:** every field read from the JSON body. `text(body, "x")` is a required
  string, `text(body, "x", False)` an optional one; `body.get("x")`, `body["x"]` and
  `"x" in body` are optional fields of any type.
- **Response fields:** the keys of each `JsonResponse({...})` the view returns with a success
  status. A key in every such answer is required. An answer built elsewhere (a variable, or a
  `**spread`) leaves the schema open.
- **Methods:** a branch under `if request.method == "POST":` belongs to POST only, and what
  follows a branch that returns belongs to the other methods.

What it cannot see stays loose: field types other than text, nested objects, and answers built
outside the view's own file."""
from __future__ import annotations

import ast
import inspect
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

_RESPONSE = "JsonResponse"
_RAW = {"HttpResponse", "FileResponse", "StreamingHttpResponse"}
_PAGED = {"_with_cursor": frozenset({"next_cursor"})}   # wrappers adding optional fields
_MAX_DEPTH = 4


@dataclass
class Answer:
    status: int
    keys: frozenset[str] | None          # None: not a literal object, so not known here
    open: bool = False                   # a literal with a **spread or a computed key
    optional: frozenset[str] = frozenset()
    raw: bool = False                    # a file or other non-JSON body


@dataclass
class Shape:
    fields: dict[str, bool] = field(default_factory=dict)       # name -> required
    strings: set[str] = field(default_factory=set)              # fields known to be text
    answers: list[tuple[frozenset[str] | None, set[str], Answer]] = field(default_factory=list)


@lru_cache(maxsize=32)
def _functions(path: str) -> dict[str, ast.FunctionDef]:
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    return {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}


def _const(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _is_method(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "method"


def _method_test(test: ast.expr) -> set[str] | None:
    """The methods an `if request.method == ...` / `in (...)` test picks, or None."""
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and _is_method(test.left)):
        return None
    op, right = test.ops[0], test.comparators[0]
    if isinstance(op, ast.Eq) and _const(right):
        return {str(_const(right))}
    if isinstance(op, ast.In) and isinstance(right, ast.Tuple | ast.List | ast.Set):
        names = {_const(e) for e in right.elts}
        return {n for n in names if n} if None not in names else None
    return None


def _returns(stmts: list[ast.stmt]) -> bool:
    return bool(stmts) and isinstance(stmts[-1], ast.Return | ast.Raise)


class _Reader:
    def __init__(self, path: str):
        self.funcs = _functions(path)
        self.shape = Shape()
        self.seen: set[tuple[str, bool, frozenset[str]]] = set()
        self.made: list[dict[str, ast.Call]] = []    # per function: name -> the answer made

    # -- the body --------------------------------------------------------------------------
    def _is_body(self, node: ast.AST, names: set[str]) -> bool:
        if isinstance(node, ast.Name):
            return node.id in names
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "json_body")

    def _field(self, name: str, required: bool, string: bool = False) -> None:
        self.shape.fields[name] = self.shape.fields.get(name, False) or required
        if string:
            self.shape.strings.add(name)

    def _expr(self, node: ast.AST, names: set[str], depth: int) -> None:
        for n in ast.walk(node):
            if isinstance(n, ast.Call):
                self._call(n, names, depth)
            elif isinstance(n, ast.Subscript) and self._is_body(n.value, names):
                key = _const(n.slice)
                if key:
                    self._field(key, False)
            elif (isinstance(n, ast.Compare) and len(n.ops) == 1
                  and isinstance(n.ops[0], ast.In | ast.NotIn)
                  and self._is_body(n.comparators[0], names)):
                key = _const(n.left)
                if key:
                    self._field(key, False)

    def _call(self, n: ast.Call, names: set[str], depth: int) -> None:
        f = n.func
        if isinstance(f, ast.Attribute) and f.attr == "get" and self._is_body(f.value, names):
            key = _const(n.args[0]) if n.args else None
            if key:
                self._field(key, False)
            return
        if not isinstance(f, ast.Name):
            return
        if f.id == "text" and n.args and self._is_body(n.args[0], names):
            key = _const(n.args[1]) if len(n.args) > 1 else None
            optional = (len(n.args) > 2 and isinstance(n.args[2], ast.Constant)
                        and n.args[2].value is False) or any(
                k.arg == "required" and isinstance(k.value, ast.Constant)
                and k.value.value is False for k in n.keywords)
            if key:
                self._field(key, not optional, string=True)
            return
        helper = self.funcs.get(f.id)
        if helper is None or depth >= _MAX_DEPTH:
            return
        handed = self._handed(helper, n, names)
        if handed is not None:
            self._function(helper, handed, None, set(), depth + 1, answers=False)

    def _handed(self, helper: ast.FunctionDef, call: ast.Call, names: set[str]) -> set[str] | None:
        """The helper's parameters that receive the body; None if it gets neither the body nor
        the request (so nothing about the request can happen inside it)."""
        params = [a.arg for a in helper.args.args]
        got: set[str] = set()
        request = False
        pairs = list(zip(params, call.args, strict=False))
        pairs += [(k.arg, k.value) for k in call.keywords if k.arg]
        for param, value in pairs:
            if self._is_body(value, names):
                got.add(param)
            elif isinstance(value, ast.Name) and value.id == "request":
                request = True
        return got if got or request else None

    # -- the statements --------------------------------------------------------------------
    def _function(self, fn: ast.FunctionDef, names: set[str], only: frozenset[str] | None,
                  never: set[str], depth: int, answers: bool) -> None:
        key = (fn.name, answers, frozenset(names))
        if key in self.seen:
            return
        self.seen.add(key)
        self.made.append({})
        self._block(fn.body, set(names), only, set(never), depth, answers)
        self.made.pop()

    def _block(self, stmts: list[ast.stmt], names: set[str], only: frozenset[str] | None,
               never: set[str], depth: int, answers: bool) -> None:
        for s in stmts:
            if isinstance(s, ast.If):
                picked = _method_test(s.test)
                if picked is not None:
                    inner = frozenset(picked if only is None else picked & only)
                    self._block(s.body, names, inner, never, depth, answers)
                    self._block(s.orelse, names, only, never | picked, depth, answers)
                    if _returns(s.body):
                        never = never | picked
                    continue
                self._expr(s.test, names, depth)
                self._block(s.body, names, only, never, depth, answers)
                self._block(s.orelse, names, only, never, depth, answers)
            elif isinstance(s, ast.For | ast.While | ast.With | ast.Try):
                for header in ("iter", "test", "items"):
                    part = getattr(s, header, None)
                    for node in part if isinstance(part, list) else [part]:
                        if node is not None:
                            self._expr(node, names, depth)
                for block in ("body", "orelse", "finalbody"):
                    self._block(getattr(s, block, []), names, only, never, depth, answers)
                for handler in getattr(s, "handlers", []):
                    self._block(handler.body, names, only, never, depth, answers)
            elif isinstance(s, ast.Return):
                if s.value is not None:
                    self._expr(s.value, names, depth)
                    if answers:
                        self._answer(s.value, names, only, never, depth)
            elif isinstance(s, ast.FunctionDef | ast.ClassDef):
                continue
            else:
                if (isinstance(s, ast.Assign) and self._is_body(s.value, names)
                        or isinstance(s, ast.Assign) and isinstance(s.value, ast.BoolOp)
                        and any(self._is_body(v, names) for v in s.value.values)):
                    names |= {t.id for t in s.targets if isinstance(t, ast.Name)}
                if isinstance(s, ast.Assign) and _answer_call(s.value) is not None:
                    for t in s.targets:
                        if isinstance(t, ast.Name):
                            self.made[-1][t.id] = _answer_call(s.value)  # type: ignore[assignment]
                self._expr(s, names, depth)

    def _answer(self, value: ast.expr, names: set[str], only: frozenset[str] | None,
                never: set[str], depth: int) -> None:
        if isinstance(value, ast.Name) and value.id in self.made[-1]:
            value = self.made[-1][value.id]
        found = [n for n in ast.walk(value) if _answer_call(n) is not None]
        if found:
            for call in found:
                self._literal(call, only, never)    # type: ignore[arg-type]
            return
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
            helper = self.funcs.get(value.func.id)
            if helper is not None and depth < _MAX_DEPTH:
                handed = self._handed(helper, value, names) or set()
                self._function(helper, handed, only, never, depth + 1, answers=True)
                return
        self.shape.answers.append((only, set(never), Answer(200, None)))

    def _literal(self, call: ast.Call, only: frozenset[str] | None, never: set[str]) -> None:
        statuses = [200]
        for k in call.keywords:
            if k.arg == "status":
                statuses = _statuses(k.value)
        raw = isinstance(call.func, ast.Name) and call.func.id in _RAW
        first = call.args[0] if call.args else None
        optional: frozenset[str] = frozenset()
        if (isinstance(first, ast.Call) and isinstance(first.func, ast.Name)
                and first.func.id in _PAGED and first.args):
            optional, first = _PAGED[first.func.id], first.args[0]
        for status in statuses:
            if status >= 300:
                continue
            if raw:
                answer = Answer(status, None, raw=True)
            elif isinstance(first, ast.Dict):
                keys = [_const(k) for k in first.keys]
                answer = Answer(status, frozenset(k for k in keys if k), open=None in keys,
                                optional=optional)
            else:
                answer = Answer(status, None)
            self.shape.answers.append((only, set(never), answer))


def _answer_call(node: ast.AST) -> ast.Call | None:
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and (node.func.id == _RESPONSE or node.func.id in _RAW)):
        return node
    return None


def _statuses(node: ast.expr) -> list[int]:
    """`status=201`, or `status=200 if replayed else 201`: every status it can be."""
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _statuses(node.body) + _statuses(node.orelse)
    return [200]


@lru_cache(maxsize=1024)
def _shape(view: Any) -> Shape | None:
    fn = inspect.unwrap(view)
    try:
        path = inspect.getsourcefile(fn)
    except TypeError:
        return None
    if not path:
        return None
    node = _functions(path).get(fn.__name__)
    if node is None:
        return None
    reader = _Reader(path)
    reader._function(node, set(), None, set(), 0, answers=True)
    return reader.shape


def request_schema(view: Any) -> dict[str, Any] | None:
    """The JSON body this view reads, or None when it reads none that can be seen."""
    shape = _shape(view)
    if shape is None or not shape.fields:
        return None
    props = {name: ({"type": "string"} if name in shape.strings else {})
             for name in sorted(shape.fields)}
    schema: dict[str, Any] = {"type": "object", "properties": props}
    required = sorted(n for n, r in shape.fields.items() if r)
    if required:
        schema["required"] = required
    return schema


def response_schemas(view: Any, method: str) -> dict[int, dict[str, Any]]:
    """Success status -> the JSON object this method answers with, as far as the code shows."""
    shape = _shape(view)
    if shape is None:
        return {}
    mine = [a for only, never, a in shape.answers
            if (only is None or method in only) and method not in never]
    by_status: dict[int, list[Answer]] = {}
    for a in mine:
        by_status.setdefault(a.status, []).append(a)
    out: dict[int, dict[str, Any]] = {}
    for status, answers in sorted(by_status.items()):
        if all(a.raw for a in answers):
            out[status] = {"type": "string", "contentMediaType": "application/octet-stream",
                           "x-zoiko-raw": True}
            continue
        answers = [a for a in answers if not a.raw]
        known = [a.keys for a in answers if a.keys is not None]
        extra = set().union(*(a.optional for a in answers))
        names = sorted(set().union(*known) | extra) if known else []
        schema: dict[str, Any] = {"type": "object"}
        if names:
            schema["properties"] = {n: {} for n in names}
        if known and len(known) == len(answers) and not any(a.open for a in answers):
            always = sorted(frozenset.intersection(*known))
            if always:
                schema["required"] = always
        elif names:
            schema["description"] = ("Only the fields the code names are listed; the answer can "
                                     "carry others.")
        out[status] = schema
    return out
