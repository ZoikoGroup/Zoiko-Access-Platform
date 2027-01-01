"""Request middlewares.

ApiVersionMiddleware    marks every answer of a deprecated API version (Deprecation, Sunset).
RequestIdMiddleware     gives every request an id and returns it in the X-Request-ID header.
MetricsMiddleware       counts and times requests by route, for the service-level indicators.
ErrorHandlingMiddleware turns any exception raised in a view into a problem+json response.
                        Unexpected exceptions are logged by TYPE and LOCATION only, never by
                        message, because a message can contain personal data.
"""
from __future__ import annotations

import logging
import os
import time
import traceback
from collections.abc import Callable

from django.http import Http404, HttpRequest, HttpResponse

from . import api_versions, cell_context, log_redaction, metrics, read_only, sli, telemetry_export
from .errors import ErrorCode, ZoikoError
from .problem import problem_response
from .request_context import (
    META_KEY,
    accept_or_new,
    origin_label,
    reset_acting_for,
    reset_device,
    reset_origin,
    reset_request_id,
    reset_stated_purpose,
    set_acting_for,
    set_device,
    set_origin,
    set_request_id,
    set_stated_purpose,
)

logger = logging.getLogger("foundation.errors")


class ApiVersionMiddleware:
    """A deprecated API version is still served, but every answer says so (GHE-13 T-05, DEV-601):
    Deprecation, Sunset and links to the successor and the version list. Current versions get
    nothing extra; retired ones never reach a view (see error_views.unsupported_version)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        version = _version_of(request.path)
        if version is not None and version.state == "deprecated":
            for name, value in api_versions.guidance_headers(version).items():
                response[name] = value
        return response


def _version_of(path: str) -> api_versions.ApiVersion | None:
    parts = path.split("/")
    if len(parts) > 3 and parts[1] == "api":
        if parts[2] == "public" and len(parts) > 4:
            return api_versions.find("public", parts[3])
        return api_versions.find("api", parts[2])
    return None


class RequestIdMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request_id = accept_or_new(request.headers.get("X-Request-ID"))
        request.META[META_KEY] = request_id
        token = set_request_id(request_id)
        purpose_token = set_stated_purpose(request.headers.get("X-Zoiko-Purpose"))
        device_token = set_device(request.headers.get("User-Agent"))
        acting_token = set_acting_for(request.headers.get("X-Zoiko-Acting-For"))
        from django.conf import settings

        origin_token = set_origin(origin_label(request.path, client_address(request),
                                               str(settings.SECRET_KEY)))
        try:
            response = self.get_response(request)
        finally:
            reset_origin(origin_token)
            reset_acting_for(acting_token)
            reset_device(device_token)
            reset_stated_purpose(purpose_token)
            reset_request_id(token)
            # A secret caught in this request's logs becomes a security incident (B-05, DEV-625).
            log_redaction.report_caught()
            telemetry_export.report_refused()
            # Work refused for another cell is audited locally (AT-22, DEV-635).
            cell_context.report_refused()
        response["X-Request-ID"] = request_id
        return response


class MetricsMiddleware:
    """Counts each request by route (the URL PATTERN, never the real address) and times it."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        started = time.monotonic()
        token = sli.begin()
        try:
            response = self.get_response(request)
        finally:
            invalid = sli.end(token)
        match = getattr(request, "resolver_match", None)
        route = match.route if match and match.route else "unmatched"
        seconds = time.monotonic() - started
        metrics.record(route, response.status_code, seconds)
        if invalid:                # a wrong answer, whatever its status (E-02, DEV-464)
            logger.warning("sli_invalid_result route=%s reason=%s status=%s",
                           route, invalid, response.status_code)
        try:                       # the 30-day error budget, in the database (DEV-388)
            from .error_budget import count

            count(route, response.status_code, seconds, invalid=bool(invalid))
        except Exception as exc:   # noqa: BLE001 - counting must never break the answer
            logger.warning("slo_count_failed type=%s", type(exc).__name__)
        return response


def _safe_location(exc: BaseException) -> str:
    """Where the exception was raised (file:line in function). Never the exception message."""
    frames = traceback.extract_tb(exc.__traceback__)
    if not frames:
        return "unknown"
    last = frames[-1]
    return f"{os.path.basename(last.filename)}:{last.lineno} in {last.name}"


def read_only_refusal() -> HttpResponse:
    """503 `read_only` (C-07, DEV-467): try again later; nothing was done."""
    response = problem_response(ErrorCode.SERVICE_UNAVAILABLE, ["read_only"])
    response["Retry-After"] = "60"
    response[read_only.HEADER] = "1"
    return response


def database_unreachable(exc: BaseException | None) -> bool:
    """True when the database could not be reached or dropped the connection (DEV-798). Walks the
    chain of causes, like `read_only.is_read_only_error`. Says nothing about WHY."""
    from django.db.utils import InterfaceError, OperationalError

    seen = 0
    while exc is not None and seen < 5:
        if isinstance(exc, OperationalError | InterfaceError):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def database_refusal() -> HttpResponse:
    """503 `database` (AT26, DEV-798): the records cannot be reached; nothing was done."""
    response = problem_response(ErrorCode.SERVICE_UNAVAILABLE, ["database"])
    response["Retry-After"] = "30"
    return response


class ReadOnlyMiddleware:
    """While the database can only be read: refuse writes up front, mark reads (C-07)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if not request.path.startswith("/api/") or not read_only.is_read_only():
            return self.get_response(request)
        if request.method in read_only.WRITES:
            return read_only_refusal()
        response = self.get_response(request)
        response[read_only.HEADER] = "1"
        return response


class ErrorHandlingMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        return self.get_response(request)

    def process_exception(self, request: HttpRequest, exception: Exception) -> HttpResponse:
        if read_only.is_read_only_error(exception):          # C-07: never a 500 for this
            logger.warning("read_only_write_refused at=%s", _safe_location(exception))
            return read_only_refusal()
        if database_unreachable(exception):                  # AT26: never a 500 for this
            logger.warning("database_unreachable at=%s", _safe_location(exception))
            return database_refusal()
        if isinstance(exception, ZoikoError):
            response = problem_response(exception.code, exception.fields)
            wait = getattr(exception, "retry_after", None)       # a rate limit (DEV-387)
            if isinstance(wait, int):
                response["Retry-After"] = str(wait)
            return response
        if isinstance(exception, Http404):
            return problem_response(ErrorCode.NOT_FOUND)
        logger.error(
            "unhandled_exception type=%s at=%s",
            type(exception).__name__,
            _safe_location(exception),
        )
        return problem_response(ErrorCode.INTERNAL_ERROR)


# Requests that try a password, a code or an email address: far fewer per network address.
_AUTH_PATHS = ("/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/auth/forgot-password",
               "/api/v1/auth/reset-password", "/api/v1/auth/verify-email",
               "/api/v1/public/inquiries")                       # DEV-451: the open website form


def client_address(request: HttpRequest) -> str:
    """The caller's network address (DEV-412). With ZOIKO_PROXY_HOPS = 0 (development) it is
    REMOTE_ADDR. Behind our own proxies it is read from X-Forwarded-For, counting that many entries
    from the RIGHT: each of our proxies appends the address it saw, so those entries are ours and
    cannot be faked, while anything further left came from the client and is ignored. On AWS the
    path is CloudFront then the load balancer: 2 hops. Too few entries means the request did not
    come the way it should: REMOTE_ADDR is used, so it is never treated as someone else."""
    from django.conf import settings

    hops = int(getattr(settings, "ZOIKO_PROXY_HOPS", 0) or 0)
    remote = str(request.META.get("REMOTE_ADDR", "") or "unknown")
    if hops <= 0:
        return remote
    chain = [p.strip() for p in str(request.META.get("HTTP_X_FORWARDED_FOR", "")).split(",")
             if p.strip()]
    if len(chain) < hops:
        return remote
    return chain[-hops][:64]


class RateLimitMiddleware:
    """Per network address, before anything else is done (DEV-387, foundation/ratelimit.py).
    Every /api/ request counts towards `ip`; sign-in, sign-up, the second step and password
    resets also towards the much smaller `ip_auth`. Health checks are not counted. The address
    is the real client's (`client_address`, DEV-412), never the load balancer's."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        from .ratelimit import check

        path = request.path
        if path.startswith("/api/"):
            address = client_address(request)
            kinds = [("ip", address)]
            if request.method == "POST" and path.startswith(_AUTH_PATHS):
                kinds.append(("ip_auth", address))
            verdict = check(kinds)
            if not verdict.allowed:
                response = problem_response(ErrorCode.RATE_LIMITED)
                response["Retry-After"] = str(verdict.retry_after)
                return response
        return self.get_response(request)
