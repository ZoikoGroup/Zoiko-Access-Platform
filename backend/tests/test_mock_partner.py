"""The mock partner (scripts/mock_partner.py, GHE-13 T-42, DEV-687): it signs exactly as Zoiko does,
its cases get the answers Zoiko really gives, they are repeatable, and its receiver behaves as
a partner's address can (good, failing, slow, refusing, duplicate, mismatched)."""
import importlib.util
import json
import pathlib
import threading
import time
import urllib.error
import urllib.request

import pytest
from django.test import Client

from modules.integration.delivery import http_post, sign, signature_header
from tests.test_partner_events import URL, events, partner
from tests.test_partner_events import dev_login as dev_login  # noqa: F401  (fixtures)
from tests.test_partner_events import p as p  # noqa: F401

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
_spec = importlib.util.spec_from_file_location("mock_partner", REPO / "scripts/mock_partner.py")
assert _spec and _spec.loader
mock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock)
db = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
NOW = 1_800_000_000


def test_it_signs_exactly_as_zoiko_does():
    body = b'{"type":"x"}'
    assert mock.sign("s3cret", NOW, "d-1", body) == sign("s3cret", NOW, "d-1", body)
    assert mock.header("s3cret", "key-00000001", NOW, "d-1", body) == signature_header(
        "s3cret", "key-00000001", NOW, "d-1", body)


def test_the_same_seed_gives_the_same_calls_and_another_seed_gives_others():
    one = mock.build("duplicate", secret="s", key_id="key-00000001", seed=4, now=NOW)
    again = mock.build("duplicate", secret="s", key_id="key-00000001", seed=4, now=NOW)
    other = mock.build("duplicate", secret="s", key_id="key-00000001", seed=5, now=NOW)
    assert one == again and one != other


def test_the_receiver_check_accepts_a_good_signature_and_refuses_the_rest():
    good = mock.header("s", "key-00000001", NOW, "d", b"{}")
    assert mock.check_signature("s", good, "d", b"{}", now=NOW)
    assert not mock.check_signature("other", good, "d", b"{}", now=NOW)
    assert not mock.check_signature("s", good, "d", b"{ }", now=NOW)
    assert not mock.check_signature("s", good, "another", b"{}", now=NOW)
    assert not mock.check_signature("s", good, "d", b"{}", now=NOW + 301)
    assert not mock.check_signature("s", "garbage", "d", b"{}", now=NOW)


@db[0]
@db[1]
def test_every_case_gets_the_answer_zoiko_really_gives(p):  # noqa: F811
    c = partner(p)

    def through_zoiko(url, headers, body, timeout):
        r = Client().post(URL, body, content_type="application/json",
                          HTTP_ZOIKO_SIGNATURE=headers["Zoiko-Signature"],
                          HTTP_ZOIKO_DELIVERY_ID=headers["Zoiko-Delivery-Id"])
        return r.status_code, r.content

    results = mock.play("unused", list(mock.CASES), secret=c["secret"], key_id=c["key_id"],
                        post=through_zoiko)
    assert [r for r in results if not r["ok"]] == []
    assert {r["case"] for r in results} == set(mock.CASES)
    # good, duplicate once, mismatch first, and the malformed one (held)
    assert len(events(p)) == 4


@pytest.fixture
def partner_address():
    receiver = mock.Receiver(secret="s3cret", slow_seconds=0.4)
    httpd = mock.server(receiver)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield receiver, f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture
def private_ok(settings):
    settings.WEBHOOK_ALLOW_PRIVATE_TARGETS = True


def zoiko_sends(url, body=b'{"type":"booking.created.v1"}', delivery="d-1", timeout=5.0,
                wrong_secret=False):
    secret = "wrong" if wrong_secret else "s3cret"
    headers = {"Content-Type": "application/json", "Zoiko-Delivery-Id": delivery,
               "Zoiko-Signature": signature_header(secret, "key-00000001", int(time.time()),
                                                   delivery, body)}
    return http_post(url, headers, body, timeout)


def test_a_zoiko_delivery_is_accepted_and_a_bad_signature_is_not(partner_address, private_ok):
    _, base = partner_address
    assert zoiko_sends(base + "/ok")[0] == 200
    assert zoiko_sends(base + "/ok", delivery="d-2", wrong_secret=True)[0] == 401


def test_the_error_and_refusing_paths_fail_the_way_they_say(partner_address, private_ok):
    _, base = partner_address
    assert zoiko_sends(base + "/error", delivery="e-1")[0] == 500
    assert zoiko_sends(base + "/refuse", delivery="r-1")[0] == 401


def test_the_slow_path_outlasts_a_short_timeout(partner_address, private_ok):
    _, base = partner_address
    with pytest.raises((TimeoutError, urllib.error.URLError, OSError)):
        zoiko_sends(base + "/slow", delivery="s-1", timeout=0.1)


def test_a_repeated_delivery_is_called_a_duplicate_and_a_changed_one_is_refused(
        partner_address, private_ok):
    receiver, base = partner_address
    first = zoiko_sends(base + "/ok", delivery="dup-1")
    again = zoiko_sends(base + "/ok", delivery="dup-1")
    changed = zoiko_sends(base + "/ok", body=b'{"type":"other"}', delivery="dup-1")
    assert json.loads(first[1])["duplicate"] is False
    assert json.loads(again[1])["duplicate"] is True
    assert changed[0] == 409
    assert [e["delivery_id"] for e in receiver.log] == ["dup-1"] * 3


def test_the_address_check_is_answered_with_the_challenge(partner_address, private_ok):
    _, base = partner_address
    body = b'{"type":"webhook.ping.v1","challenge":"abc123"}'
    status, answer = zoiko_sends(base + "/ok", body=body, delivery="ping-1")
    assert status == 200 and json.loads(answer) == {"challenge": "abc123"}


def test_the_log_holds_sizes_and_ids_never_the_body(partner_address, private_ok):
    receiver, base = partner_address
    zoiko_sends(base + "/ok", body=b'{"type":"x","data":{"secret":"PRIVATE-VALUE"}}')
    assert "PRIVATE-VALUE" not in json.dumps(receiver.log)
    assert set(receiver.log[0]) == {"path", "delivery_id", "signature_ok", "bytes"}


def test_the_command_line_runs_a_case_and_fails_when_an_answer_differs(monkeypatch, capsys):
    # run through main with a transport that always answers 500: every expectation fails
    real = mock.play
    monkeypatch.setattr(mock, "play", lambda *a, **k: real(*a, post=lambda *x: (500, b""), **k))
    code = mock.main(["send", "--url", "http://x", "--key-id", "key-00000001", "--secret", "s",
                      "--case", "good"])
    assert code == 1 and "FAIL" in capsys.readouterr().out
