"""Django's own error pages (bad URL, bad host, crash outside a view) in our error format."""
from __future__ import annotations

from django.http import HttpRequest, HttpResponse, JsonResponse

from . import api_versions
from .errors import ErrorCode
from .problem import problem_response


def bad_request(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    return problem_response(ErrorCode.VALIDATION_FAILED)


def permission_denied(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    return problem_response(ErrorCode.POLICY_DENIED)


def not_found(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    return problem_response(ErrorCode.NOT_FOUND)


def server_error(request: HttpRequest) -> HttpResponse:
    return problem_response(ErrorCode.INTERNAL_ERROR)


def unsupported_version(request: HttpRequest, version: str, rest: str = "",
                        family: str = "api") -> HttpResponse:
    """A request under /api/<version>/ (or /api/public/<version>/) that no route answered (GHE-13
    T-05, DEV-149, DEV-601). A retired version gets 410 with its sunset date, successor and the
    deprecation link; a version that never existed gets 404 with the versions we serve. Never a
    crash, a guess at another version, or a redirect that could replay a request. A served version
    with an unknown path is an ordinary not-found. Nothing from the request is echoed back."""
    known = api_versions.find(family, version)
    if known is not None and known.state != "retired":
        return problem_response(ErrorCode.NOT_FOUND)
    code = ErrorCode.API_VERSION_RETIRED if known else ErrorCode.API_VERSION_UNSUPPORTED
    response = problem_response(code, extra=api_versions.guidance(family, known))
    response["X-Supported-Api-Versions"] = ", ".join(api_versions.served(family))
    if known is not None:
        for name, value in api_versions.guidance_headers(known).items():
            response[name] = value
    else:
        newest = api_versions.find(family, api_versions.latest(family) or "")
        links = [f'<{api_versions.GUIDE}>; rel="deprecation"']
        if newest:
            links.append(f'<{newest.prefix()}>; rel="successor-version"')
        response["Link"] = ", ".join(links)
    return response


def unsupported_public_version(request: HttpRequest, version: str, rest: str = "") -> HttpResponse:
    return unsupported_version(request, version, rest, family="public")


def api_version_list(request: HttpRequest) -> JsonResponse:
    """GET /api/versions: every API version, its state, sunset date and successor. Public: a client
    on a retired version must be able to read where to go."""
    return JsonResponse({"versions": api_versions.describe(),
                         "latest": {f: api_versions.latest(f) for f in ("api", "public")}})
