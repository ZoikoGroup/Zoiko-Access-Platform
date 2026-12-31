"""Every screen of the staff, doctor, patient and platform apps can load what it needs for the
roles that use it (DEV-792, after DEV-790 and DEV-791).

The home-care partner was once offered a page the server refused. This is the same guard for the
other four apps. It reads each app's source (`frontend/<app>/src`) for the plain GET addresses
every page asks for when it opens, and asks the server for each as each kind of login. A refusal
(401 or 403) fails, unless it is listed in `REFUSED_ON_PURPOSE` with the reason: a screen that is
only for an administrator, say. A listed refusal that no longer happens fails too, so the list
stays true. Addresses with an id or a query in them are not asked (they need real data)."""
import json
import re
from pathlib import Path
from typing import Any

import pytest

from modules.trust import api as trust
from tests.test_api import API
from tests.test_clinician import Practice
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

FRONT = Path(__file__).resolve().parents[2] / "frontend"

# (app, login) -> {screen file: why the server refuses it on purpose}
ADMIN_ONLY = "the clinic's administrator (R13) only; the receptionist's screen says so"
TWO_STEP = "support (R11) with two-step sign-in only; a test login has no second step"
REFUSED_ON_PURPOSE: dict[tuple[str, str], dict[str, str]] = {
    ("operations", "R04"): {
        "AiPermits": ADMIN_ONLY, "CriticalCover": ADMIN_ONLY, "Integrations": ADMIN_ONLY,
        "Partners": ADMIN_ONLY, "SafetyCards": ADMIN_ONLY, "Team": ADMIN_ONLY,
    },
    ("platform", "R11"): {"SupportAccess": TWO_STEP},
    ("platform", "R12"): {"SupportAccess": "support (R11) only, not the safety officers"},
}


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def plain_gets(app: str) -> dict[str, list[str]]:
    """{screen file: [plain GET addresses it asks for]} read from the app's own source."""
    src = FRONT / app / "src"
    api = (src / "api.ts").read_text(encoding="utf-8")
    routes: dict[str, str] = {}
    exports = r"export (?:const|async function) (\w+)\b(.*?)(?=\nexport |\Z)"
    for m in re.finditer(exports, api, re.S):
        body = m.group(2)
        call = re.search(r'(?:v1|request|get)\s*(?:<[^>]*>)?\s*\(\s*(["`])([^"`$]*)\1', body)
        if call and "method:" not in body[: call.end() + 160].split("\n\n")[0]:
            route = call.group(2)
            if route and "?" not in route and "{" not in route:
                routes[m.group(1)] = route
    found: dict[str, list[str]] = {}
    for page in sorted((src / "pages").glob("*.tsx")):
        text = page.read_text(encoding="utf-8")
        used = sorted({r for name, r in routes.items() if re.search(rf"\b{name}\b", text)})
        if used:
            found[page.stem] = used
    return found


def refused(call, app: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for page, paths in plain_gets(app).items():
        for path in paths:
            if call(path).status_code in (401, 403):
                out.setdefault(page, []).append(path)
    return out


def check(app: str, login: str, call) -> None:
    got = refused(call, app)
    allowed = REFUSED_ON_PURPOSE.get((app, login), {})
    unexpected = {p: r for p, r in got.items() if p not in allowed}
    stale = sorted(p for p in allowed if p not in got)
    assert unexpected == {}, f"{app} as {login}: screens the server refuses {unexpected}"
    assert stale == [], f"{app} as {login}: no longer refused, remove from the list: {stale}"


def test_the_staff_console_for_a_receptionist_and_an_administrator():
    clinic = Practice()
    clinic.login("boss", trust.ActorType.FACILITY_USER, "R13")
    check("operations", "R04", lambda path: clinic.get(path, subject="ops"))
    check("operations", "R13", lambda path: clinic.get(path, subject="boss"))


def test_the_doctor_app_for_a_doctor():
    clinic = Practice()
    check("clinician", "R03", lambda path: clinic.get(path, subject="doc"))


def test_the_patient_app_for_a_patient():
    clinic = Practice()
    check("patient", "R01", lambda path: clinic.get(path, subject="pat"))


def test_the_platform_console_for_support_and_a_safety_officer():
    platform = Platform()
    platform.staff("vikram", "R11")
    platform.staff("iyer", "R12")

    def call(subject: str) -> Any:
        def go(path: str) -> Any:
            return platform.client.get(API + path, **platform.header(
                platform.tenant_public_id, subject))
        return go

    check("platform", "R11", call("vikram"))
    check("platform", "R12", call("iyer"))


def test_the_reader_finds_pages_and_addresses_in_every_app():
    for app in ("operations", "clinician", "patient", "platform"):
        found = plain_gets(app)
        assert len(found) > 5 and any(found.values()), app
        assert all(not p.startswith("/") and "$" not in p for ps in found.values() for p in ps)
    assert "staff/dashboard" in json.dumps(plain_gets("operations"))
