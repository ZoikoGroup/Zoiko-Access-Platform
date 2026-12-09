"""DEV-478 (GHE-15 D-02, D-09): what a restored copy must still have before it counts as recovered.

D-02: a copy whose data needs a key this environment does not hold is named, not called recovered.
D-09: the work still to do (unsent events and messages, the clinics' open work) is counted, so a
restore that lost some of it is caught.
"""
import base64

import pytest

from foundation import crypto
from foundation.cell_context import tenant_transaction
from modules.readiness.api import restore_check
from modules.workflow import api as workflow
from tests.test_attention import booked
from tests.test_clinician import Practice
from tests.test_messaging import started
from tests.test_work_queue import deliver

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

OTHER_KEY = "drillonly:" + base64.b64encode(bytes(range(32))).decode()


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    workflow.register_subscribers()


@pytest.fixture
def p():
    return Practice()


def in_use(p):
    with tenant_transaction(p.clinic.ctx):
        return restore_check.key_ids_in_use()


def test_the_keys_the_data_needs_are_found_and_held(p):
    started(p)                                   # a message: its text is stored encrypted
    needed = in_use(p)
    assert needed.get(crypto.current_key_id(), 0) >= 1
    assert restore_check.missing_keys(needed) == []


def test_a_copy_needing_a_key_this_environment_lacks_is_named(p, settings):
    started(p)
    needed = in_use(p)
    settings.FIELD_KEYS, settings.FIELD_KEY_ID = OTHER_KEY, "drillonly"   # restored with other keys
    assert restore_check.missing_keys(needed) == sorted(needed)
    settings.FIELD_KEYS = ""                                              # or no usable keys at all
    assert restore_check.missing_keys(needed) == sorted(needed)


def test_the_work_still_to_do_is_counted_and_a_loss_is_named(p):
    with tenant_transaction(p.clinic.ctx):
        before = restore_check.queue_state()
    booked(p, confirm=False)                     # a requested booking: the clinic must confirm it
    deliver()
    with tenant_transaction(p.clinic.ctx):
        after = restore_check.queue_state()
    assert after["open_work"] == before["open_work"] + 1
    assert restore_check.queue_differences(after, after) == []
    lost = restore_check.queue_differences(after, before)
    assert f"open_work: {after['open_work']} at backup, {before['open_work']} restored" in lost
