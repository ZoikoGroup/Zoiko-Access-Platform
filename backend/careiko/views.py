"""HTTP layer for the Careiko public API (ZA-CHAT-004 §3-4).

Deliberately dependency-free beyond Django itself: no tenant, auth or
database access on this path. The platform middleware still applies
(request ids, metrics), and the strict same-origin deployment rule is
enforced at the gateway in production; `CAREIKO_CORS_ORIGIN` exists only so
local development (website on :3000, API on :8000) can run cross-origin.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import knowledge, service

log = logging.getLogger("careiko.public_api")

MAX_BODY_BYTES = 4096
MESSAGES_PER_MINUTE = 60
EVENTS_PER_MINUTE = 120
_WINDOW_SECONDS = 60.0

_lock = threading.Lock()
_buckets: dict[str, tuple[float, int]] = {}
_event_counts: dict[str, int] = {}


def reset_rate_limits() -> None:
    """Test helper: clear the in-memory limiters and event counters."""
    with _lock:
        _buckets.clear()
        _event_counts.clear()


def event_counts() -> dict[str, int]:
    with _lock:
        return dict(_event_counts)


def _rate_allows(key: str, limit: int) -> tuple[bool, int]:
    now = time.monotonic()
    with _lock:
        start, count = _buckets.get(key, (now, 0))
        if now - start >= _WINDOW_SECONDS:
            start, count = now, 0
        count += 1
        _buckets[key] = (start, count)
        if count > limit:
            return False, max(1, int(_WINDOW_SECONDS - (now - start)))
    return True, 0


def _client_ip(request: HttpRequest) -> str:
    # REMOTE_ADDR only: forwarding headers are trusted solely where the
    # deployment sets proxy hops (platform settings), never from the wire here.
    return request.META.get("REMOTE_ADDR") or "unknown"


def _allowed_origin() -> str:
    return os.getenv("CAREIKO_CORS_ORIGIN", "").strip()


def _with_cors(request: HttpRequest, response: HttpResponse) -> HttpResponse:
    allowed = _allowed_origin()
    if allowed and request.headers.get("Origin") == allowed:
        response["Access-Control-Allow-Origin"] = allowed
        response["Vary"] = "Origin"
    return response


def _preflight(request: HttpRequest) -> HttpResponse | None:
    allowed = _allowed_origin()
    if (request.method == "OPTIONS" and allowed
            and request.headers.get("Origin") == allowed):
        response = JsonResponse({}, status=204)
        response["Access-Control-Allow-Origin"] = allowed
        response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response["Access-Control-Allow-Headers"] = "Content-Type"
        response["Access-Control-Max-Age"] = "600"
        return response
    return None


def _error(request: HttpRequest, status: int, code: str,
           fields: list[str] | None = None) -> HttpResponse:
    body: dict[str, Any] = {"code": code}
    if fields:
        body["fields"] = fields
    response = JsonResponse(body, status=status)
    response["Cache-Control"] = "no-store"
    return _with_cors(request, response)


def _method_not_allowed(request: HttpRequest, methods: tuple[str, ...]) -> HttpResponse:
    response = _error(request, 405, "METHOD_NOT_ALLOWED")
    response["Allow"] = ", ".join(methods)
    return response


class _BadBody(Exception):
    def __init__(self, status: int, code: str, fields: list[str]) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.fields = fields


def _parse_body(request: HttpRequest) -> Any:
    if len(request.body) > MAX_BODY_BYTES:
        raise _BadBody(413, "INPUT_TOO_LARGE", ["body"])
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        raise _BadBody(400, "INVALID_REQUEST", ["body"]) from None


def _handle_error(request: HttpRequest, exc: Exception) -> HttpResponse:
    if isinstance(exc, _BadBody):
        return _error(request, exc.status, exc.code, exc.fields)
    if isinstance(exc, service.CareikoValidationError):
        return _error(request, exc.status, exc.code, list(exc.fields))
    # Never leak internals (or anything about the request) in a 500.
    log.error("careiko request failed error_type=%s", type(exc).__name__)
    return _error(request, 500, "INTERNAL_ERROR")


def config(request: HttpRequest) -> HttpResponse:
    """GET /api/public/careiko/v1/config — client-safe launcher settings."""
    if request.method != "GET":
        return _method_not_allowed(request, ("GET",))
    response = JsonResponse(service.config_payload())
    response["Cache-Control"] = "public, max-age=300"
    return _with_cors(request, response)


def health(request: HttpRequest) -> HttpResponse:
    """GET /api/public/careiko/v1/health — readiness (restrict in production)."""
    if request.method != "GET":
        return _method_not_allowed(request, ("GET",))
    response = JsonResponse({
        "status": "ok",
        "service": "careiko",
        "content_release_id": knowledge.CONTENT_RELEASE_ID,
        "knowledge_release": knowledge.KNOWLEDGE_RELEASE,
    })
    response["Cache-Control"] = "no-store"
    return _with_cors(request, response)


@csrf_exempt
def messages(request: HttpRequest) -> HttpResponse:
    """POST /api/public/careiko/v1/messages — resolve one public visitor turn."""
    preflight = _preflight(request)
    if preflight is not None:
        return preflight
    if request.method != "POST":
        return _method_not_allowed(request, ("POST", "OPTIONS"))
    allowed, retry_after = _rate_allows(f"messages:{_client_ip(request)}", MESSAGES_PER_MINUTE)
    if not allowed:
        response = _error(request, 429, "RATE_LIMITED")
        response["Retry-After"] = str(retry_after)
        return response
    try:
        envelope = service.resolve_turn(_parse_body(request))
    except Exception as exc:  # mapped below; nothing about the request is returned
        return _handle_error(request, exc)
    response = JsonResponse(envelope)
    response["Cache-Control"] = "no-store"
    return _with_cors(request, response)


@csrf_exempt
def events(request: HttpRequest) -> HttpResponse:
    """POST /api/public/careiko/v1/events — aggregate telemetry only (Doc 04 §9.2)."""
    preflight = _preflight(request)
    if preflight is not None:
        return preflight
    if request.method != "POST":
        return _method_not_allowed(request, ("POST", "OPTIONS"))
    allowed, retry_after = _rate_allows(f"events:{_client_ip(request)}", EVENTS_PER_MINUTE)
    if not allowed:
        response = _error(request, 429, "RATE_LIMITED")
        response["Retry-After"] = str(retry_after)
        return response
    try:
        payload = service.validate_event(_parse_body(request))
    except Exception as exc:
        return _handle_error(request, exc)
    with _lock:
        _event_counts[payload["event_name"]] = _event_counts.get(payload["event_name"], 0) + 1
    log.info(
        "careiko event name=%s intent=%s safety=%s",
        payload.get("event_name"), payload.get("intent_id"), payload.get("safety_state_enum"),
    )
    response = JsonResponse({"accepted": True}, status=202)
    response["Cache-Control"] = "no-store"
    return _with_cors(request, response)
