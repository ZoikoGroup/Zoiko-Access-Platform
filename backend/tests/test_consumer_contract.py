"""Every call the five front-end apps make is still served (GHE-13 T-03, DEV-168).

api/consumer_contract.json lists the calls each app makes (made by scripts/consumer_contract.py
from the apps' own source). Adding routes passes; removing a route or method an app uses fails."""

import json
import os
import subprocess
import sys
from pathlib import Path

import django
import pytest

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")
if not django.apps.apps.ready:
    django.setup()

from api import openapi

CONTRACT = Path(__file__).resolve().parent.parent / "api" / "consumer_contract.json"
ROOT = CONTRACT.parent.parent.parent


def _served() -> set[str]:
    return {f"{m.upper()} {p}" for p, item in openapi.build_spec()["paths"].items() for m in item}


def _is_served(call: str, served: set[str]) -> bool:
    """A route's {name} part matches any one segment the app sends (a fixed word or an id), and a
    {x} the app sends (an id, or a step word chosen in code) matches any one segment of a route."""
    method, path = call.split(" ", 1)
    parts = path.split("/")
    for route in served:
        m, r = route.split(" ", 1)
        rp = r.split("/")
        if (
            m == method
            and len(rp) == len(parts)
            and all(
                x == y or x.startswith("{") or y == "{x}" for x, y in zip(rp, parts, strict=True)
            )
        ):
            return True
    return False


def _missing(contract: dict[str, list[str]], served: set[str]) -> list[str]:
    return [
        f"{app}: {call}"
        for app, calls in contract.items()
        for call in calls
        if not _is_served(call, served)
    ]


def test_every_call_an_app_makes_is_still_served():
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    assert set(contract) == {"patient", "clinician", "operations", "platform", "partners"}
    assert sum(len(v) for v in contract.values()) > 120
    assert _missing(contract, _served()) == []


def test_adding_a_route_passes_and_removing_one_is_caught():
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    served = _served()
    assert _missing(contract, served | {"GET /brand-new-route"}) == []
    call = next(c for cs in contract.values() for c in cs)
    hit = [f"{a}: {c}" for a, cs in contract.items() for c in cs if c == call]  # every app using it
    assert _missing(contract, served - {call}) == hit
    method, path = call.split(" ", 1)
    other = "DELETE" if method != "DELETE" else "PUT"
    assert _missing(contract, (served - {call}) | {f"{other} {path}"}) == hit


def test_the_contract_file_matches_the_apps_source():
    script = ROOT / "scripts" / "consumer_contract.py"
    if not script.exists() or not (ROOT / "frontend" / "patient" / "src").exists():
        pytest.skip("the front-end source is not visible from here")
    result = subprocess.run(  # noqa: S603 - our own script, fixed arguments
        [sys.executable, str(script), "--check"], capture_output=True
    )
    assert result.returncode == 0, "Refresh it: python scripts/consumer_contract.py"


# ------------------------------------------------------------- response fields (DEV-598)
FIELDS = CONTRACT.parent / "consumer_fields.json"


def _absent(expected: list[str], body: object) -> list[str]:
    """The fields an app relies on that this answer does not carry."""
    if not isinstance(body, dict):
        return sorted(expected)
    return sorted(f for f in expected if f not in body)


def _logins():
    """One clinic with a booking, a partner, payer and employer login, and Zoiko's own staff;
    for each app, a way to read a route as each login that app is for."""
    import json as _json

    from modules.trust import api as trust
    from tests.test_api import API, book
    from tests.test_clinician import Practice
    from tests.test_platform import Platform

    clinic = Practice()
    clinic.boss = clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    clinic.add_times(clinic.doc)
    book(clinic, clinic.slot_of("doc"), subject="pat")
    for subject, kind, role in (("lab", trust.ActorType.FACILITY_USER, "R05"),
                                ("payer", trust.ActorType.PAYER_USER, "R07"),
                                ("hr", trust.ActorType.EMPLOYER_USER, "R08"),
                                ("dev", trust.ActorType.FACILITY_USER, "R10")):
        clinic.login(subject, kind, role)
    zoiko = Platform()
    staff = [f"staff_{role.lower()}" for role in ("R04", "R10", "R11", "R12")]
    for subject in staff:
        zoiko.staff(subject, subject[-3:].upper())

    def at_clinic(*subjects):
        return [lambda path, s=s: clinic.get(path.lstrip("/"), subject=s) for s in subjects]

    def at_zoiko():
        return [lambda path, s=s: zoiko.client.get(
            API + path.lstrip("/"), **zoiko.header(zoiko.tenant_public_id, s)) for s in staff]

    readers = {"patient": at_clinic("pat"), "clinician": at_clinic("doc"),
               "operations": at_clinic("boss", "ops"),
               "partners": at_clinic("lab", "payer", "hr", "dev"), "platform": at_zoiko()}

    def read(app, path):
        for reader in readers[app]:
            r = reader(path)
            if r.status_code == 200 and r["Content-Type"].startswith("application/json"):
                return _json.loads(r.content)
        return None
    return read


@pytest.fixture
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("rls_probe", "dev_login")
def test_every_field_an_app_relies_on_is_still_in_the_answer():
    contract = json.loads(FIELDS.read_text(encoding="utf-8"))
    assert set(contract) == {"patient", "clinician", "operations", "platform", "partners"}
    total = sum(len(v) for v in contract.values())
    assert total > 150
    read = _logins()
    gone, checked, unread = [], 0, []
    for app, calls in contract.items():
        for call, fields in calls.items():
            body = read(app, call.split(" ", 1)[1])
            if body is None:
                unread.append(f"{app}: {call}")
                continue
            checked += 1
            gone += [f"{app}: {call} lacks {f}" for f in _absent(fields, body)]
    assert gone == []
    assert checked >= total - 10, unread       # it reads all but a few needing a person or a grant


def test_a_field_dropped_from_an_answer_is_caught_and_an_added_one_passes():
    assert _absent(["bookings"], {"bookings": [], "next_cursor": None}) == []
    assert _absent(["bookings", "next"], {"bookings": []}) == ["next"]
    assert _absent(["bookings"], []) == ["bookings"]


def test_the_fields_file_comes_from_the_apps_types():
    contract = json.loads(FIELDS.read_text(encoding="utf-8"))
    assert contract["patient"]["GET /bookings"] == ["bookings"]
    assert {"actor", "tenant"} <= set(contract["operations"]["GET /me"])
