"""Every page in a partner login's menu can load what it needs (DEV-791).

The home-care role once had no right to the exchange, so its "Incoming requests" page answered
"Not permitted" for a page its own menu offered (DEV-790). The menu is chosen by the kind of login
in the partner app (`frontend/partners/src/nav.ts`); this walks each kind's pages and asks the
server for what each page loads first. A refusal here is a page the menu offers but the server
will not serve. (Other answers, such as "not ready", are not what this checks.)"""
import json
from pathlib import Path

import pytest

from modules.trust import api as trust
from tests.test_clinician import Practice

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

NAV = Path(__file__).resolve().parents[2] / "frontend" / "partners" / "src" / "nav.ts"

# What each page asks for when it opens. Pages with no entry load nothing the server could refuse
# beyond the common ones: they are listed in LOADS_NOTHING so a new page cannot be forgotten.
LOADS = {
    "home": ["portal/overview", "portal/dashboard"],
    "services": ["services"],
    "requests": ["exchange/incoming", "portal/order-system"],
    "programme": ["portal/program", "programme/activity", "programme/codes"],
    "plans": ["portal/plans", "portal/members"],
    "claims": ["claims/incoming"],
    "authorizations": ["claims/payer-authorizations"],
    "keys": ["staff/integrations/partners"],
    "webhooks": ["staff/integrations/webhooks", "staff/integrations/deliveries"],
    "sandbox": ["portal/sandbox"],
    "certification": ["portal/certification"],
    "team": ["portal/team"],
}
LOADS_NOTHING = {"documents", "account"}          # static documents; the person's own account

LOGINS = [  # role, kind of login, the area the partner app puts it in
    ("R05", trust.ActorType.FACILITY_USER, "partner"),
    ("R06", trust.ActorType.FACILITY_USER, "partner"),
    ("R09", trust.ActorType.FACILITY_USER, "partner"),
    ("R07", trust.ActorType.PAYER_USER, "payer"),
    ("R08", trust.ActorType.EMPLOYER_USER, "employer"),
    ("R10", trust.ActorType.FACILITY_USER, "developer"),
]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def menu() -> list[tuple[str, list[str] | None]]:
    """(page id, areas it is shown to; None for everyone) read from the partner app's menu."""
    text = NAV.read_text(encoding="utf-8")
    found = []
    for line in text.splitlines():
        if line.strip().startswith("{ id:"):
            page = line.split('id: "')[1].split('"')[0]
            areas = line.split("areas: [")[1].split("]")[0].replace('"', "").split(", ") \
                if "areas: [" in line else None
            found.append((page, areas))
    return found


def test_every_page_in_the_menu_is_accounted_for_here():
    pages = {p for p, _ in menu()}
    assert pages, "the menu could not be read"
    assert pages <= set(LOADS) | LOADS_NOTHING, sorted(pages - set(LOADS) - LOADS_NOTHING)


@pytest.mark.parametrize("role,login_kind,area", LOGINS)
def test_each_login_can_load_every_page_its_menu_offers(role, login_kind, area):
    clinic = Practice()
    clinic.login("someone", login_kind, role)
    refused = []
    for page, areas in menu():
        if areas is not None and area not in areas:
            continue
        for path in LOADS.get(page, []):
            r = clinic.get(path, subject="someone")
            if r.status_code in (401, 403):
                refused.append((page, path, json.loads(r.content).get("code")))
    assert refused == [], f"{role} ({area}) is offered pages the server refuses"
