"""The referral journey is started by hand only for a referral the clinic received (WF-T08)."""
import pytest

from tests.test_orchestration import begin
from tests.test_referral import Clinic2, issued
from tests.test_standard_journeys import in_use

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.WORKFLOW_CLINICAL_ENABLED = False


def test_a_reference_that_is_no_referral_of_this_clinic_is_refused():
    c = Clinic2()
    key = in_use(c, "referral")
    r = begin(c, key=key, subject="subject-0001", owner=c.boss)
    assert r.status_code == 422, r.content
    assert b"subject_ref" in r.content


def test_a_referral_the_clinic_received_can_start_the_journey():
    c = Clinic2()
    made = issued(c)                       # nothing delivered, so nothing started by itself
    key = in_use(c, "referral")
    r = begin(c, key=key, subject=made["id"], owner=c.boss)
    assert r.status_code == 201, r.content
