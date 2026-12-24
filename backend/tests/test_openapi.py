"""The OpenAPI document matches the live routes and has not drifted (DEV-150)."""
import json
import os
import re
from pathlib import Path

import django
import pytest

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")
if not django.apps.apps.ready:
    django.setup()

from django.test import Client

from api import openapi, urls

SNAPSHOT = Path(__file__).resolve().parent.parent / "api" / "openapi.snapshot.json"


def test_every_live_route_is_in_the_document_and_nothing_else():
    spec = openapi.build_spec()
    live = {"/" + re.sub(r"<(?:[a-z]+:)?(\w+)>", r"{\1}", r)
            for r, _ in openapi._walk(urls.urlpatterns)}
    assert set(spec["paths"]) == live and len(live) > 100


def test_the_document_is_valid_openapi_31_in_structure():
    spec = openapi.build_spec()
    assert spec["openapi"] == "3.1.0" and spec["info"]["title"] and spec["info"]["version"]
    for path, item in spec["paths"].items():
        assert path.startswith("/") and item
        for method, op in item.items():
            assert method in {"get", "post", "put", "patch", "delete"}
            assert op["operationId"] and op["summary"] and "default" in op["responses"]
            names = re.findall(r"{(\w+)}", path)
            assert [p["name"] for p in op["parameters"] if p["in"] == "path"] == names
    ids = [op["operationId"] for i in spec["paths"].values() for op in i.values()]
    assert len(ids) == len(set(ids))


def test_login_requirements_are_stated_and_the_open_routes_are_few():
    spec = openapi.build_spec()
    assert spec["paths"]["/me"]["get"]["security"] == [{"bearerAuth": []}]
    assert spec["paths"]["/auth/login"]["post"]["security"] == []
    assert spec["paths"]["/openapi.json"]["get"]["security"] == []
    # 24: the 18 of main, plus outside sign-in start and finish (they are signing in), plus the
    # public website's form, its list of clinics open to sign-up (DEV-451) and the capabilities it
    # may claim (DEV-456), plus the link that undoes an email change (DEV-647: the person holding
    # it is signed out, like a reset link). 27: plus the three steps of signing in with a code
    # (DEV-896: ask for it, type it back, choose the account), which are signing in too.
    assert sum(1 for i in spec["paths"].values() for o in i.values() if not o["security"]) <= 27


def test_the_error_shape_lists_every_error_code():
    from foundation.errors import CATALOG
    enum = openapi.build_spec()["components"]["schemas"]["Problem"]["properties"]["code"]["enum"]
    assert set(enum) == {c.value for c in CATALOG}


def test_the_only_examples_are_the_invented_error_so_it_holds_no_patient_data():
    import jsonschema

    spec = openapi.build_spec()
    text = json.dumps(spec)
    assert '"example"' not in text
    seen = []
    for item in spec["paths"].values():
        for op in item.values():
            for code, answer in op["responses"].items():
                for kind, media in answer["content"].items():
                    if "examples" in media:
                        seen.append((code, kind, media["examples"]))
    assert seen and all(code == "default" and kind == "application/problem+json"
                        and ex == {"refused": {"value": openapi._PROBLEM_EXAMPLE}}
                        for code, kind, ex in seen)
    jsonschema.validate(openapi._PROBLEM_EXAMPLE, spec["components"]["schemas"]["Problem"])


@pytest.mark.django_db
def test_it_is_served_without_a_login():
    r = Client().get("/api/v1/openapi.json")
    assert r.status_code == 200 and json.loads(r.content)["openapi"] == "3.1.0"


def test_a_route_changed_without_updating_the_snapshot_fails_here():
    """GHE-13 T-04's start: change the API on purpose, then refresh the snapshot with
    ZOIKO_WRITE_OPENAPI=1 so the change is visible in review."""
    current = json.dumps(openapi.build_spec(), indent=1, sort_keys=True) + "\n"
    if os.environ.get("ZOIKO_WRITE_OPENAPI") == "1":
        SNAPSHOT.write_text(current, encoding="utf-8")
    assert SNAPSHOT.read_text(encoding="utf-8") == current, (
        "The API changed. Run with ZOIKO_WRITE_OPENAPI=1 to refresh api/openapi.snapshot.json.")


# ------------------------------------------------------------- field by field (T-01, DEV-599)
def _json(op, code):
    return op["responses"][code]["content"]["application/json"]["schema"]


def test_an_outside_validator_accepts_the_document():
    validator = pytest.importorskip("openapi_spec_validator")
    validator.validate(openapi.build_spec())        # raises on anything not OpenAPI 3.1


def test_request_and_answer_fields_come_from_the_view_code():
    paths = openapi.build_spec()["paths"]
    made = paths["/locations"]["post"]
    body = made["requestBody"]["content"]["application/json"]["schema"]
    assert made["requestBody"]["required"] is True
    assert body["required"] == ["name", "organization", "time_zone"]       # text(body, "x")
    assert {"address", "phone", "latitude", "longitude"} <= set(body["properties"])  # optional
    assert body["properties"]["name"] == {"type": "string"}
    assert _json(made, "201") == {"type": "object", "properties": {"location": {}},
                                  "required": ["location"]}
    assert _json(paths["/locations"]["get"], "200")["required"] == ["locations"]
    assert "201" not in paths["/locations"]["get"]["responses"]          # POST's answer only


def test_a_paged_list_names_its_cursor_as_optional_and_a_replay_answers_200():
    threads = openapi.build_spec()["paths"]["/messages/threads"]
    listed = _json(threads["get"], "200")
    assert set(listed["properties"]) == {"threads", "next_cursor"}
    assert listed["required"] == ["threads"]
    assert {"200", "201"} <= set(threads["post"]["responses"])  # status=200 if replayed else 201


def test_a_download_is_described_as_a_file_not_json():
    op = openapi.build_spec()["paths"]["/messages/attachments/{attachment_id}"]["get"]
    assert list(op["responses"]["200"]["content"]) == ["*/*"]


def test_most_operations_are_described_field_by_field():
    ops = [o for item in openapi.build_spec()["paths"].values() for o in item.values()]
    answered = [o for o in ops if any(
        kind == "*/*" or media["schema"].get("properties")
        for code, r in o["responses"].items() if code.startswith("2")
        for kind, media in r["content"].items())]
    writes = [o for o in ops if "requestBody" in o]
    bodies = [o for o in writes
              if o["requestBody"]["content"]["application/json"]["schema"].get("properties")]
    assert len(answered) >= 0.9 * len(ops)          # 416 of 455 on 10 December 2026
    assert len(bodies) >= 0.7 * len(writes)         # 186 of 248; most others take no body


def test_every_field_an_app_relies_on_is_documented_where_the_answer_is_fully_known():
    fields = json.loads((SNAPSHOT.parent / "consumer_fields.json").read_text(encoding="utf-8"))
    paths = openapi.build_spec()["paths"]
    missing, checked = [], 0
    for app, calls in fields.items():
        for call, need in calls.items():
            op = paths[call.split(" ", 1)[1].split("?")[0]]["get"]
            schemas = [m["schema"] for c, r in op["responses"].items() if c.startswith("2")
                       for m in r["content"].values()]
            if not any(s.get("properties") for s in schemas) or any(
                    "description" in s for s in schemas):
                continue                                    # partly known: says it can carry more
            checked += 1
            documented = set().union(*(s.get("properties", {}) for s in schemas))
            missing += [f"{app}: {call} {f}" for f in need if f not in documented]
    assert missing == []
    assert checked > 100
