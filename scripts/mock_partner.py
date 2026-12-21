"""A mock partner, for building and certifying an integration without a contract (GHE-13 T-42).

Standard library only, so a partner's developer can run it with no install. Synthetic data only:
it never needs, and must never be given, a real person's details or a live secret.

  python scripts/mock_partner.py send  --url URL --key-id ID --secret S [--case NAME|all] [--seed N]
      Plays the partner's side of the signed `partner-events` call and prints, for every case,
      the answer Zoiko should give and the answer it did give. Exit 1 if any differs. Ids and
      bodies come from --seed (default 1), so a run is repeatable; --at fixes the clock.

        good           a correctly signed message                    -> 202
        bad_signature  signed with the wrong secret                  -> 401
        stale          correctly signed but ten minutes old          -> 401
        duplicate      the same delivery twice                       -> 202, then 202 "duplicate"
        mismatch       the same delivery id with a different body    -> 202, then 409
        malformed      correctly signed, but not the allowed shape   -> 422 (held)
        oversized      a body over 4 KB                              -> 413

  python scripts/mock_partner.py serve [--port 9100] [--secret S] [--slow-seconds 10]
      Plays the partner's side of Zoiko's webhooks: it checks Zoiko's signature, remembers
      delivery ids, answers the address check, and answers by path:

        /ok       200 received                      /error    500
        /slow     waits --slow-seconds, then 200    /refuse   401

      A delivery id seen before with the same body answers 200 "duplicate"; with another body,
      409. One JSON line is printed per request (path, delivery id, whether the signature held,
      body size), never the body.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import http.server
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

MAX_SKEW = 300                                   # seconds: Zoiko refuses an older message
MAX_BODY = 4096
SIGNATURE = re.compile(
    r"^t=(?P<t>\d{9,12}),kid=(?P<kid>[A-Za-z0-9._-]{1,80}),v1=(?P<v1>[0-9a-f]{64})$")


def sign(secret: str, timestamp: int, delivery_id: str, body: bytes) -> str:
    """The same HMAC-SHA256 over `<unix time>.<delivery id>.<exact body>` Zoiko uses."""
    message = f"{timestamp}.{delivery_id}.".encode() + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def header(secret: str, key_id: str, timestamp: int, delivery_id: str, body: bytes) -> str:
    return f"t={timestamp},kid={key_id},v1={sign(secret, timestamp, delivery_id, body)}"


def check_signature(secret: str, signature: str, delivery_id: str, body: bytes,
                    now: float | None = None) -> bool:
    found = SIGNATURE.match(signature or "")
    if not found:
        return False
    stamp = int(found["t"])
    if abs((time.time() if now is None else now) - stamp) > MAX_SKEW:
        return False
    return hmac.compare_digest(sign(secret, stamp, delivery_id, body), found["v1"])


# ------------------------------------------------------------------ the partner sending to Zoiko
def _body(kind: str, seed: int, **more: Any) -> bytes:
    data = {"order": f"ord-{seed:06d}", **more}
    return json.dumps({"type": kind, "data": data}, separators=(",", ":")).encode()


CASES = ("good", "bad_signature", "stale", "duplicate", "mismatch", "malformed", "oversized")


def build(case: str, *, secret: str, key_id: str, seed: int = 1, now: int | None = None,
          kind: str = "partner.lab.result_ready.v1") -> list[dict[str, Any]]:
    """The calls of one case: each has the body, the two headers and the answer Zoiko should give.
    The same arguments always give the same calls."""
    at = int(time.time()) if now is None else now
    ident = f"mock-{seed}-{case}"

    def call(n: int, raw: bytes, *, expect: int, stamp: int | None = None, key: str | None = None,
             duplicate: bool = False) -> dict[str, Any]:
        delivery = f"{ident}-{n}" if key is None else key
        return {"delivery_id": delivery, "body": raw, "expect": expect, "duplicate": duplicate,
                "signature": header(secret, key_id, at if stamp is None else stamp, delivery, raw)}

    if case == "good":
        return [call(1, _body(kind, seed), expect=202)]
    if case == "bad_signature":
        out = call(1, _body(kind, seed), expect=401)
        out["signature"] = header("not-the-secret-" + secret, key_id, at, out["delivery_id"],
                                  out["body"])
        return [out]
    if case == "stale":
        return [call(1, _body(kind, seed), expect=401, stamp=at - 600)]
    if case == "duplicate":
        raw = _body(kind, seed)
        return [call(1, raw, expect=202, key=f"{ident}-1"),
                call(2, raw, expect=202, key=f"{ident}-1", duplicate=True)]
    if case == "mismatch":
        return [call(1, _body(kind, seed), expect=202, key=f"{ident}-1"),
                call(2, _body(kind, seed, order_changed=True), expect=409, key=f"{ident}-1")]
    if case == "malformed":
        return [call(1, b'{"type":5}', expect=422)]
    if case == "oversized":
        return [call(1, _body(kind, seed, filler="x" * (MAX_BODY + 100)), expect=413)]
    raise ValueError(f"unknown case {case!r}")


Post = Callable[[str, dict[str, str], bytes, float], tuple[int, bytes]]


def _http(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, response.read(4096)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(4096)


def play(url: str, cases: list[str], *, secret: str, key_id: str, seed: int = 1,
         now: int | None = None, post: Post = _http, timeout: float = 10.0,
         kind: str = "partner.lab.result_ready.v1") -> list[dict[str, Any]]:
    """Make every call of the cases. Each result says what was expected and what happened."""
    results = []
    for case in cases:
        for n, one in enumerate(build(case, secret=secret, key_id=key_id, seed=seed, now=now,
                                      kind=kind), 1):
            status, answer = post(url, {
                "Content-Type": "application/json", "User-Agent": "Zoiko-Mock-Partner/1",
                "Zoiko-Delivery-Id": one["delivery_id"], "Zoiko-Signature": one["signature"],
            }, one["body"], timeout)
            try:
                said_duplicate = bool(json.loads(answer or b"{}").get("duplicate"))
            except (ValueError, AttributeError):
                said_duplicate = False
            ok = status == one["expect"] and (not one["duplicate"] or said_duplicate)
            results.append({"case": case, "call": n, "expected": one["expect"],
                            "duplicate_expected": one["duplicate"], "status": status, "ok": ok})
    return results


# ------------------------------------------------------------------ Zoiko sending to the partner
class Receiver:
    """The partner's webhook address. `seen` remembers delivery ids, to tell a repeat."""

    def __init__(self, secret: str = "", slow_seconds: float = 10.0) -> None:
        self.secret, self.slow_seconds = secret, slow_seconds
        self.seen: dict[str, str] = {}
        self.log: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def answer(self, path: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
        delivery = headers.get("Zoiko-Delivery-Id", "")
        signed = (not self.secret) or check_signature(
            self.secret, headers.get("Zoiko-Signature", ""), delivery, body)
        entry = {"path": path, "delivery_id": delivery, "signature_ok": signed, "bytes": len(body)}
        with self.lock:
            self.log.append(entry)
        if not signed:
            return 401, b'{"error":"bad signature"}'
        try:
            parsed = json.loads(body or b"{}")
        except ValueError:
            parsed = {}
        if isinstance(parsed, dict) and "challenge" in parsed:
            return 200, json.dumps({"challenge": parsed["challenge"]}).encode()
        fingerprint = hashlib.sha256(body).hexdigest()
        with self.lock:
            repeat = delivery in self.seen
            before = self.seen.setdefault(delivery, fingerprint)
        if before != fingerprint:
            return 409, b'{"error":"delivery id reused with different content"}'
        if path == "/error":
            return 500, b'{"error":"mock failure"}'
        if path == "/refuse":
            return 401, b'{"error":"refused"}'
        if path == "/slow":
            time.sleep(self.slow_seconds)
        return 200, json.dumps({"received": True, "duplicate": repeat}).encode()


def server(receiver: Receiver, port: int = 0) -> http.server.ThreadingHTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            size = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(min(size, 65536))
            status, answer = receiver.answer(self.path.split("?")[0], dict(self.headers), body)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)
            print(json.dumps(receiver.log[-1]), flush=True)

        def log_message(self, *args: object) -> None:
            return

    return http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main(argv: list[str] | None = None) -> int:
    ask = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ask.add_subparsers(dest="command", required=True)
    s = sub.add_parser("send")
    s.add_argument("--url", required=True)
    s.add_argument("--key-id", required=True)
    s.add_argument("--secret", required=True)
    s.add_argument("--case", default="all", choices=("all", *CASES))
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--at", type=int, default=None, help="fix the clock (unix seconds)")
    s.add_argument("--type", default="partner.lab.result_ready.v1")
    v = sub.add_parser("serve")
    v.add_argument("--port", type=int, default=9100)
    v.add_argument("--secret", default="")
    v.add_argument("--slow-seconds", type=float, default=10.0)
    args = ask.parse_args(argv)
    if args.command == "serve":
        httpd = server(Receiver(args.secret, args.slow_seconds), args.port)
        print(f"mock partner listening on http://127.0.0.1:{httpd.server_port}/ "
              "(/ok /error /slow /refuse)", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            return 0
        return 0
    results = play(args.url, list(CASES) if args.case == "all" else [args.case],
                   secret=args.secret, key_id=args.key_id, seed=args.seed, now=args.at,
                   kind=args.type)
    for r in results:
        extra = " (and said duplicate)" if r["duplicate_expected"] else ""
        print(f"{'ok  ' if r['ok'] else 'FAIL'} {r['case']:<14} call {r['call']}: expected "
              f"{r['expected']}{extra}, got {r['status']}")
    bad = [r for r in results if not r["ok"]]
    print(f"{len(results) - len(bad)} of {len(results)} calls as expected")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
