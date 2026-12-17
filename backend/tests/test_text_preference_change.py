# ruff: noqa: F811
"""A patient who turns text updates off while one is waiting is not texted (GHE-16 TC37, DEV-691).
The same already holds for email (test_email_notices.py)."""
import pytest

from foundation.cell_context import tenant_transaction
from foundation.models import QueuedText
from foundation.texts import queue_text
from tests.test_email_notices import confirmed_booking, give_email, switch
from tests.test_texts import (  # noqa: F401  (the fixtures)
    NUMBER,
    dev_login,
    give_phone,
    p,
    texts,
    verify_phone,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


def waiting(pr):
    give_email(pr)
    give_phone(pr, "+44 7700 900123")
    verify_phone(pr)
    switch(pr, True)
    assert texts(pr, True).status_code == 200
    confirmed_booking(pr)
    return QueuedText.objects.get(kind="patient_update")


def test_turning_texts_off_stops_an_update_text_still_waiting(p):
    row = waiting(p)
    assert row.state == "queued"
    assert texts(p, False).status_code == 200
    row.refresh_from_db()
    assert row.state == "cancelled" and row.body == "" and NUMBER not in row.to_number


def test_only_the_update_texts_stop_other_kinds_to_the_same_number_go_on(p):
    waiting(p)
    with tenant_transaction(p.clinic.ctx):
        queue_text(kind="critical_result", to_number=NUMBER, template="update")
    assert texts(p, False).status_code == 200
    assert QueuedText.objects.get(kind="critical_result").state == "queued"


def test_turning_texts_on_stops_nothing(p):
    row = waiting(p)
    assert texts(p, True).status_code == 200
    row.refresh_from_db()
    assert row.state == "queued"
