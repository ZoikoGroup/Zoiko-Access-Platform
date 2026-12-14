"""Build the HTTP error response. One place, so every error looks the same."""
from __future__ import annotations

from collections.abc import Iterable

from django.http import JsonResponse

from .errors import CATALOG, ErrorCode, problem_body
from .request_context import get_request_id


def problem_response(code: ErrorCode, fields: Iterable[str] = (),
                     extra: dict[str, object] | None = None) -> JsonResponse:
    """`extra` adds RFC 9457 extension members. Only fixed server values go there (the API version
    table, for example), never anything the request sent."""
    body = problem_body(code, get_request_id(), fields)
    for key, value in (extra or {}).items():
        body.setdefault(key, value)
    response = JsonResponse(
        body,
        status=CATALOG[code].status,
        content_type="application/problem+json",
    )
    response["Cache-Control"] = "no-store"
    return response
