"""A pretend person walks the main journey; when they cannot, an incident opens even if every
monitor is green (GHE-20 G-07, DEV-469)."""
import pytest

from foundation.cell_context import tenant_transaction
from modules.readiness import synthetic
from modules.trust import api as trust
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
GOOD = {
    "/readyz": (200, {"status": "ready"}),
    "/api/v1/public/capabilities": (200, {"approved": ["booking"], "markets": []}),
    "/api/v1/public/clinics": (200, {"clinics": []}),
    "/api/v1/auth/login": (200, {"token": "t0ken"}),
    "/api/v1/me": (200, {"actor": {}}),
}


class Fake:
    def __init__(self, **broken):
        self.answers = {**GOOD, **{path: answer for path, answer in broken.values()}}
        self.calls = []

    def __call__(self, method, url, body, headers):
        path = url.removeprefix("https://zoiko.example")
        self.calls.append((method, path, headers))
        return self.answers[path]


@pytest.fixture(autouse=True)
def configured(settings):
    settings.ZOIKO_SYNTHETIC_BASE_URL = "https://zoiko.example/"
    settings.ZOIKO_SYNTHETIC_LOGIN = ""
    synthetic.forget()
    yield
    synthetic.forget()


def incidents(world):
    with tenant_transaction(world.ctx):
        return [i for i in trust.list_incidents() if i["title"].startswith("Synthetic journey")]


def test_a_good_journey_raises_nothing():
    fake = Fake()
    result = synthetic.run(fake)
    assert result["ok"] and [s["step"] for s in result["steps"]] == [
        "readiness", "capabilities", "clinics"]
    assert synthetic.check(fake) == 0


def test_two_failed_runs_in_a_row_open_one_incident_naming_the_step():
    world = Platform()
    broken = Fake(clinics=("/api/v1/public/clinics", (200, {"unexpected": True})))  # a 200 lie
    assert synthetic.check(broken) == 0                       # one bad run may be a blip
    assert synthetic.check(broken) == 1
    [incident] = incidents(world)
    assert "clinics" in incident["title"] and incident["safety_impact"] is False
    assert synthetic.check(broken) == 0                       # still one open incident
    assert synthetic.check(Fake()) == 0 and synthetic._state["failed_runs"] == 0


def test_with_a_test_login_it_signs_in_and_uses_the_token(settings):
    settings.ZOIKO_SYNTHETIC_LOGIN = "synthetic@zoiko.example"
    settings.ZOIKO_SYNTHETIC_ORG = "Synthetic Clinic"
    fake = Fake()
    assert synthetic.run(fake)["ok"]
    assert fake.calls[-1] == ("GET", "/api/v1/me", {"Authorization": "Bearer t0ken"})
    refused = Fake(login=("/api/v1/auth/login", (401, None)))
    assert synthetic.run(refused)["failed_step"] == "sign_in"


def test_nothing_runs_without_an_address(settings):
    settings.ZOIKO_SYNTHETIC_BASE_URL = ""
    fake = Fake()
    assert synthetic.check(fake) == 0 and fake.calls == []
