"""Zoiko partner mock server (GHE-13 T-42, DEV-872). Python 3.10+, standard library only.

A partner builds against this before it has sandbox keys, and keeps it in its own tests. It plays
Zoiko in both directions and every case comes out the same on every run:

    # Zoiko RECEIVING: stand in for POST /api/v1/partner-events and check your signed messages.
    python partner_mock.py serve --port 8787 --key-id pc.<customer>.<8 hex> --secret <secret>

    # Zoiko SENDING: post the signed webhook cases to your receiver and say what it should answer.
    python partner_mock.py send --url http://localhost:9000/hooks --key-id <kid> --secret <secret>

    # Just print the cases (headers and bodies) to copy into your own tests.
    python partner_mock.py cases --key-id <kid> --secret <secret>

`serve` checks exactly what Zoiko checks, in the same order, and answers with the same status and
body: 413 over 4 KB; 401 for every identity failure (header shape, a v2 audience for another
region, a timestamp more than 5 minutes away, the wrong key or signature); 202 accepted; 202
`duplicate` for the same delivery id and body again; 409 for the same delivery id with a different
body; 422 `schema` (held) for a body that is not `{"type": "partner.<...>.v<n>", "data": {...}}`.
To test your own client's handling, send header `Zoiko-Mock-Case`:
  `timeout`       the answer comes after --slow seconds (default 6: Zoiko's senders give up at 5)
  `server_error`  a 503 with Retry-After: 30
  `rate_limited`  a 429 with Retry-After: 60
It keeps the delivery ids it has seen in memory only; restart it to forget them.

`send` posts, signed with your webhook secret as Zoiko does (`Zoiko-Signature: t=..,kid=..,v1=..`
over `<t>.<delivery id>.<exact body>`): a valid event, the same event again (a duplicate: answer
2xx and do nothing twice), the same delivery id with a different body (a mismatch), a bad
signature, a timestamp 10 minutes old, and a key id you do not hold (all three: refuse). Fixed
--at (unix time) and --seed give the same delivery ids, times and signatures on every run.

Never point it at production or give it a live secret: it is for sandbox and test secrets.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MAX_BODY = 4096
MAX_SKEW_SECONDS = 5 * 60
DEFAULT_AUDIENCE = "zoiko:EU-WEST-01:partner"
_KEY = re.compile(r"^pc\.([A-Za-z0-9_-]{8,40})\.([0-9a-f]{8})$")
_DELIVERY = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_SIGNATURE = re.compile(r"^t=(?P<t>\d{9,12}),kid=(?P<kid>[A-Za-z0-9._-]{10,80})"
                        r"(?:,aud=(?P<aud>[A-Za-z0-9:._-]{1,80}))?,(?P<v>v1|v2)=(?P<sig>[0-9a-f]{64})$")
_EVENT_TYPE = re.compile(r"^[a-z][a-z0-9_.]{2,90}\.v[0-9]{1,3}$")
UNAUTHENTICATED = {"type": "urn:zoiko:error:UNAUTHENTICATED", "title": "Not authenticated",
                   "status": 401, "code": "UNAUTHENTICATED", "retryable": False}


# ------------------------------------------------------------------ signing (as Zoiko does)
def sign(secret: str, timestamp: int, delivery_id: str, body: bytes) -> str:
    message = f"{timestamp}.{delivery_id}.".encode() + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def sign_v2(secret: str, timestamp: int, audience: str, delivery_id: str, body: bytes) -> str:
    message = f"v2.{timestamp}.{audience}.{delivery_id}.".encode() + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def header(secret: str, key_id: str, timestamp: int, delivery_id: str, body: bytes,
           audience: str | None = None) -> str:
    """A Zoiko-Signature header: v2 (signs the audience) when one is given, else v1."""
    if audience:
        return (f"t={timestamp},kid={key_id},aud={audience},"
                f"v2={sign_v2(secret, timestamp, audience, delivery_id, body)}")
    return f"t={timestamp},kid={key_id},v1={sign(secret, timestamp, delivery_id, body)}"


# ------------------------------------------------------------------ Zoiko receiving
@dataclass
class Receiver:
    """What `serve` checks, without the HTTP: easy to drive from a partner's own unit tests."""

    key_id: str
    secret: str
    audience: str = DEFAULT_AUDIENCE
    allow_v1: bool = False
    seen: dict[str, str] = field(default_factory=dict)       # delivery id -> body digest
    lock: threading.Lock = field(default_factory=threading.Lock)

    def check(self, raw: bytes, signature: str, delivery_id: str,
              now: float | None = None) -> tuple[int, dict[str, Any]]:
        if len(raw) > MAX_BODY:
            return 413, {"error": "body_too_large"}
        parsed = _SIGNATURE.match(signature or "")
        if not parsed or not _KEY.match(parsed.group("kid")) or not _DELIVERY.match(
                delivery_id or ""):
            return 401, UNAUTHENTICATED
        version, aud, stamp = parsed.group("v"), parsed.group("aud"), int(parsed.group("t"))
        if version == "v2" and (aud is None or not hmac.compare_digest(aud, self.audience)):
            return 401, UNAUTHENTICATED
        if version == "v1" and (aud is not None or not self.allow_v1):
            return 401, UNAUTHENTICATED
        if abs((time.time() if now is None else now) - stamp) > MAX_SKEW_SECONDS:
            return 401, UNAUTHENTICATED
        if not hmac.compare_digest(parsed.group("kid"), self.key_id):
            return 401, UNAUTHENTICATED
        expected = (sign_v2(self.secret, stamp, self.audience, delivery_id, raw)
                    if version == "v2" else sign(self.secret, stamp, delivery_id, raw))
        if not hmac.compare_digest(expected, parsed.group("sig")):
            return 401, UNAUTHENTICATED
        digest = hashlib.sha256(raw).hexdigest()
        with self.lock:
            before = self.seen.get(delivery_id)
            if before is not None:
                if before == digest:
                    return 202, {"received": True, "duplicate": True, "id": _id(delivery_id)}
                return 409, {"error": "delivery_id_reused_with_different_content"}
            self.seen[delivery_id] = digest
        if not _shape_ok(raw):
            return 422, {"error": "schema", "held": True, "id": _id(delivery_id)}
        return 202, {"received": True, "duplicate": False, "id": _id(delivery_id)}


def _id(delivery_id: str) -> str:
    """A stable message id for a delivery id (the real one is Zoiko's own public id)."""
    return "mock" + hashlib.sha256(delivery_id.encode()).hexdigest()[:18]


def _shape_ok(raw: bytes) -> bool:
    try:
        data = json.loads(raw)
    except ValueError:
        return False
    return (isinstance(data, dict) and not set(data) - {"type", "data"}
            and isinstance(data.get("type"), str) and bool(_EVENT_TYPE.match(data["type"]))
            and data["type"].startswith("partner.")
            and isinstance(data.get("data", {}), dict))


def handler_for(receiver: Receiver, slow: float,
                sleep: Callable[[float], None] = time.sleep) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "ZoikoPartnerMock/1"

        def do_POST(self) -> None:  # noqa: N802 - the standard library's name
            if self.path.split("?")[0].rstrip("/") not in ("/api/v1/partner-events",
                                                            "/partner-events"):
                return self._answer(404, {"error": "not_found"})
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(length, MAX_BODY + 1))
            case = (self.headers.get("Zoiko-Mock-Case") or "").strip()
            if case == "timeout":
                sleep(slow)
            elif case == "server_error":
                return self._answer(503, {"error": "unavailable"}, {"Retry-After": "30"})
            elif case == "rate_limited":
                return self._answer(429, {"error": "rate_limited"}, {"Retry-After": "60"})
            status, body = receiver.check(raw, self.headers.get("Zoiko-Signature", ""),
                                          self.headers.get("Zoiko-Delivery-Id", ""))
            self._answer(status, body)

        def _answer(self, status: int, body: dict[str, Any],
                    extra: dict[str, str] | None = None) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            kind = "application/problem+json" if status == 401 else "application/json"
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt: str, *args: Any) -> None:   # status lines only, no bodies
            sys.stderr.write(f"{self.command} {self.path} {args[1] if len(args) > 1 else ''}\n")

    return Handler


# ------------------------------------------------------------------ Zoiko sending
@dataclass(frozen=True)
class Case:
    name: str
    headers: dict[str, str]
    body: bytes
    expect: str             # what the partner's receiver should do


def cases(secret: str, key_id: str, at: int, seed: str = "zoiko") -> list[Case]:
    """The webhook cases, the same for the same secret, key id, time and seed."""
    def did(n: int) -> str:
        return "dlv_" + hashlib.sha256(f"{seed}:{n}".encode()).hexdigest()[:24]

    def body(n: int, note: str = "") -> bytes:
        event: dict[str, Any] = {"id": did(n), "type": "booking.confirmed.v1", "occurred_at": at,
                 "data": {"booking": "bk_" + did(n)[4:16]}}
        if note:
            event["data"]["note"] = note
        return json.dumps(event, separators=(",", ":"), sort_keys=True).encode()

    def signed(delivery: str, raw: bytes, stamp: int = at, kid: str = key_id,
               key: str = secret) -> dict[str, str]:
        return {"Content-Type": "application/json", "User-Agent": "Zoiko-Webhooks/1",
                "Zoiko-Delivery-Id": delivery,
                "Zoiko-Signature": header(key, kid, stamp, delivery, raw)}

    first = body(1)
    changed = body(1, "changed")
    tampered = signed(did(4), body(4))
    tampered["Zoiko-Signature"] = tampered["Zoiko-Signature"][:-4] + (
        "0000" if not tampered["Zoiko-Signature"].endswith("0000") else "1111")
    return [
        Case("valid", signed(did(1), first), first, "accept (2xx)"),
        Case("duplicate", signed(did(1), first), first,
             "accept (2xx) and do nothing a second time"),
        Case("mismatch", signed(did(1), changed), changed,
             "refuse (4xx): this delivery id was used for a different body"),
        Case("bad_signature", tampered, body(4), "refuse (4xx): the signature does not match"),
        Case("stale", signed(did(5), body(5), stamp=at - 600), body(5),
             "refuse (4xx): signed more than 5 minutes ago"),
        Case("unknown_key", signed(did(6), body(6), kid=key_id + "x", key=secret + "x"), body(6),
             "refuse (4xx): a key id you do not hold"),
    ]


def send(url: str, chosen: list[Case], timeout: float = 5.0) -> list[dict[str, Any]]:
    """Post each case and report what came back next to what was expected."""
    if not url.startswith(("http://", "https://")):
        raise ValueError("--url must be an http or https address")
    out = []
    for case in chosen:
        request = urllib.request.Request(  # noqa: S310 - http(s) only, checked above
            url, data=case.body, headers=case.headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as answer:  # noqa: S310
                status = answer.status
        except urllib.error.HTTPError as error:
            status = error.code
        except (urllib.error.URLError, TimeoutError) as error:
            status = 0
            reason = str(getattr(error, "reason", error))[:80]
            out.append({"case": case.name, "status": status, "expect": case.expect,
                        "ok": False, "note": reason})
            continue
        wants_2xx = case.expect.startswith("accept")
        ok = (200 <= status < 300) if wants_2xx else (400 <= status < 500)
        out.append({"case": case.name, "status": status, "expect": case.expect, "ok": ok})
    return out


# ------------------------------------------------------------------ command line
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zoiko partner mock server (sandbox only).")
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in ("serve", "send", "cases"):
        p = sub.add_parser(name)
        p.add_argument("--key-id", required=True)
        p.add_argument("--secret", required=True)
    serve_p, send_p, cases_p = (sub.choices[n] for n in ("serve", "send", "cases"))
    serve_p.add_argument("--port", type=int, default=8787)
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--audience", default=DEFAULT_AUDIENCE)
    serve_p.add_argument("--allow-v1", action="store_true")
    serve_p.add_argument("--slow", type=float, default=6.0)
    for p in (send_p, cases_p):
        p.add_argument("--at", type=int, default=None, help="unix time to sign with")
        p.add_argument("--seed", default="zoiko")
    send_p.add_argument("--url", required=True)
    send_p.add_argument("--only", default="", help="comma-separated case names")
    args = parser.parse_args(argv)

    if args.mode == "serve":
        receiver = Receiver(args.key_id, args.secret, args.audience, args.allow_v1)
        server = ThreadingHTTPServer((args.host, args.port), handler_for(receiver, args.slow))
        sys.stderr.write(f"partner mock on http://{args.host}:{args.port}/api/v1/partner-events"
                         f" (audience {args.audience})\n")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    at = args.at if args.at is not None else int(time.time())
    chosen = cases(args.secret, args.key_id, at, args.seed)
    if args.mode == "cases":
        print(json.dumps([{"case": c.name, "headers": c.headers, "body": c.body.decode(),
                           "expect": c.expect} for c in chosen], indent=2))
        return 0
    wanted = {n.strip() for n in args.only.split(",") if n.strip()}
    results = send(args.url, [c for c in chosen if not wanted or c.name in wanted])
    for r in results:
        print(f"{'ok  ' if r['ok'] else 'FAIL'} {r['case']:<14} {r['status']:>3}  "
              f"expected: {r['expect']}")
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
