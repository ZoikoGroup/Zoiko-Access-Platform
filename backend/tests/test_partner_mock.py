"""GHE-13 T-42 (DEV-627): the partner mock server produces signature, timeout, duplicate and
mismatch cases reproducibly, and signs and checks exactly as Zoiko does."""
import hashlib
import hmac
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from django.conf import settings

from modules.integration import delivery
from modules.integration.inbound import audience
from tools import partner_mock as mock

KID = "pc.AbCdEfGh1234.0a1b2c3d"
SECRET = "sandbox-secret-for-tests-only"
AT = 1_800_000_000
AUD = mock.DEFAULT_AUDIENCE


def message(kind="partner.booking.update.v1", **data):
    return json.dumps({"type": kind, "data": data or {"ref": "bk_123"}}).encode()


def signed(raw, delivery_id="dlv_0001abcd", stamp=AT, aud=AUD, secret=SECRET, kid=KID):
    return mock.header(secret, kid, stamp, delivery_id, raw, aud), delivery_id


def receiver(**kw):
    return mock.Receiver(KID, SECRET, **kw)


# ------------------------------------------------------------------ the same signing as Zoiko
def test_the_mock_signs_exactly_as_zoiko_does():
    raw = message()
    assert mock.sign(SECRET, AT, "dlv_1", raw) == delivery.sign(SECRET, AT, "dlv_1", raw)
    assert mock.sign_v2(SECRET, AT, AUD, "dlv_1", raw) == delivery.sign_v2(
        SECRET, AT, AUD, "dlv_1", raw)
    assert mock.header(SECRET, KID, AT, "dlv_1", raw) == delivery.signature_header(
        SECRET, KID, AT, "dlv_1", raw)
    assert mock.header(SECRET, KID, AT, "dlv_1", raw, AUD) == delivery.signature_header_v2(
        SECRET, KID, AT, AUD, "dlv_1", raw)


def test_the_default_audience_has_zoikos_shape():
    assert audience() == f"zoiko:{settings.ZOIKO_CELL_ID}:partner"
    assert mock.DEFAULT_AUDIENCE.startswith("zoiko:") and mock.DEFAULT_AUDIENCE.endswith(
        ":partner")


# ------------------------------------------------------------------ Zoiko receiving
def test_a_good_message_is_accepted_then_a_repeat_is_a_duplicate():
    r, raw = receiver(), message()
    sig, did = signed(raw)
    first = r.check(raw, sig, did, now=AT)
    assert first[0] == 202 and first[1]["duplicate"] is False
    again = r.check(raw, sig, did, now=AT + 30)
    assert again == (202, {"received": True, "duplicate": True, "id": first[1]["id"]})


def test_the_same_delivery_id_with_another_body_is_a_mismatch():
    r = receiver()
    r.check(message(), *signed(message()), now=AT)
    other = message(ref="bk_999")
    assert r.check(other, *signed(other), now=AT) == (
        409, {"error": "delivery_id_reused_with_different_content"})


@pytest.mark.parametrize("case", ["tampered", "wrong_secret", "wrong_key", "stale", "future",
                                  "other_region", "v1_by_default", "no_header", "bad_delivery"])
def test_every_identity_failure_is_the_same_401(case):
    raw = message()
    sig, did = signed(raw)
    if case == "tampered":
        sig = sig[:-1] + ("0" if sig[-1] != "0" else "1")
    elif case == "wrong_secret":
        sig, did = signed(raw, secret=SECRET + "x")
    elif case == "wrong_key":
        sig, did = signed(raw, kid="pc.ZzZzZzZz9999.ffffffff")
    elif case == "stale":
        sig, did = signed(raw, stamp=AT - 301)
    elif case == "future":
        sig, did = signed(raw, stamp=AT + 301)
    elif case == "other_region":
        sig, did = signed(raw, aud="zoiko:US-EAST-01:partner")
    elif case == "v1_by_default":
        sig, did = signed(raw, aud=None)
    elif case == "no_header":
        sig = ""
    elif case == "bad_delivery":
        did = "no"
    assert receiver().check(raw, sig, did, now=AT) == (401, mock.UNAUTHENTICATED)


def test_v1_is_accepted_only_when_allowed():
    raw = message()
    assert receiver(allow_v1=True).check(raw, *signed(raw, aud=None), now=AT)[0] == 202


def test_a_body_over_4_kb_and_a_bad_shape():
    big = message(ref="x" * 5000)
    assert receiver().check(big, *signed(big), now=AT)[0] == 413
    for raw in (b"not json", json.dumps({"type": "booking.v1"}).encode(),
                json.dumps({"type": "partner.x.v1", "data": {}, "extra": 1}).encode()):
        status, body = receiver().check(raw, *signed(raw), now=AT)
        assert status == 422 and body["error"] == "schema" and body["held"] is True


# ------------------------------------------------------------------ Zoiko sending
def test_the_webhook_cases_are_reproducible():
    one = mock.cases(SECRET, KID, AT, "seed-1")
    assert one == mock.cases(SECRET, KID, AT, "seed-1")
    assert [c.name for c in one] == ["valid", "duplicate", "mismatch", "bad_signature",
                                     "stale", "unknown_key"]
    assert one != mock.cases(SECRET, KID, AT, "seed-2")


def verifies(case, now=AT):
    """A partner receiver that checks Zoiko's v1 webhook signature with Zoiko's own code."""
    parts = dict(p.split("=", 1) for p in case.headers["Zoiko-Signature"].split(","))
    if parts["kid"] != KID or abs(now - int(parts["t"])) > 300:
        return False
    want = delivery.sign(SECRET, int(parts["t"]), case.headers["Zoiko-Delivery-Id"], case.body)
    return hmac.compare_digest(want, parts["v1"])


def test_each_case_checks_out_or_fails_as_it_says():
    by = {c.name: c for c in mock.cases(SECRET, KID, AT)}
    for name in ("valid", "duplicate", "mismatch"):
        assert verifies(by[name])                           # signed correctly
    assert not verifies(by["bad_signature"])
    assert not verifies(by["stale"])
    assert not verifies(by["unknown_key"])
    assert by["duplicate"].headers == by["valid"].headers and by["duplicate"].body == by[
        "valid"].body
    assert by["mismatch"].headers["Zoiko-Delivery-Id"] == by["valid"].headers["Zoiko-Delivery-Id"]
    assert hashlib.sha256(by["mismatch"].body).digest() != hashlib.sha256(
        by["valid"].body).digest()


# ------------------------------------------------------------------ over HTTP
@pytest.fixture
def serving():
    slept: list[float] = []
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 mock.handler_for(receiver(), 6.0, sleep=slept.append))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/api/v1/partner-events", slept
    server.shutdown()


def post(url, raw, headers):
    request = urllib.request.Request(url, data=raw, headers=headers, method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=5) as answer:  # noqa: S310
            return answer.status, json.loads(answer.read()), dict(answer.headers)
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read()), dict(error.headers)


def test_serve_answers_like_zoiko_over_http(serving):
    url, slept = serving
    raw = message()
    sig, did = signed(raw, stamp=int(time.time()))
    head = {"Zoiko-Signature": sig, "Zoiko-Delivery-Id": did, "Content-Type": "application/json"}
    assert post(url, raw, head)[0] == 202
    assert post(url, raw, head)[1]["duplicate"] is True
    assert post(url, b"{}", head)[0] == 401                    # signature is over another body
    status, _, headers = post(url, raw, {**head, "Zoiko-Mock-Case": "server_error"})
    assert status == 503 and headers["Retry-After"] == "30"
    assert post(url, raw, {**head, "Zoiko-Mock-Case": "rate_limited"})[0] == 429
    assert post(url, raw, {**head, "Zoiko-Mock-Case": "timeout"})[0] == 202
    assert slept == [6.0]                                    # the slow answer, without waiting


def test_send_reports_what_a_receiver_did_with_each_case():
    class Partner(BaseHTTPRequestHandler):
        seen: dict[str, bytes] = {}

        def do_POST(self):  # noqa: N802
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            case = mock.Case("x", dict(self.headers.items()), raw, "")
            did = self.headers["Zoiko-Delivery-Id"]
            good = verifies(case, now=AT)
            code = 401 if not good else (409 if Partner.seen.get(did, raw) != raw else 200)
            if good:
                Partner.seen.setdefault(did, raw)
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Partner)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/hooks"
        results = mock.send(url, mock.cases(SECRET, KID, AT))
    finally:
        server.shutdown()
    assert [(r["case"], r["status"], r["ok"]) for r in results] == [
        ("valid", 200, True), ("duplicate", 200, True), ("mismatch", 409, True),
        ("bad_signature", 401, True), ("stale", 401, True), ("unknown_key", 401, True)]


def test_cases_mode_prints_them(capsys):
    assert mock.main(["cases", "--key-id", KID, "--secret", SECRET, "--at", str(AT)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert [c["case"] for c in printed][:2] == ["valid", "duplicate"]
