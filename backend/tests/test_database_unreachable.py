"""A database that cannot be reached is a clean 503, never a 500 (GHE-08 AT26, DEV-798)."""
import json

from django.db.utils import InterfaceError, OperationalError
from django.http import HttpResponse
from django.test import RequestFactory

from foundation.errors import ErrorCode, ZoikoError
from foundation.middleware import ErrorHandlingMiddleware, database_unreachable


def answer(exc: Exception) -> HttpResponse:
    request = RequestFactory().get("/api/v1/my/bookings")
    return ErrorHandlingMiddleware(lambda r: HttpResponse()).process_exception(request, exc)


def test_a_dropped_connection_is_a_503_that_says_nothing_was_done():
    r = answer(OperationalError("connection refused: password=hunter2 host=10.0.0.5"))
    body = json.loads(r.content)
    assert r.status_code == 503 and body["fields"] == ["database"]
    assert r["Retry-After"] == "30" and r["Cache-Control"] == "no-store"
    assert "hunter2" not in r.content.decode() and "10.0.0.5" not in r.content.decode()


def test_a_closed_cursor_and_a_wrapped_failure_are_the_same_answer():
    assert answer(InterfaceError("connection already closed")).status_code == 503
    try:
        try:
            raise OperationalError("server closed the connection")
        except OperationalError as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as outer:
        assert database_unreachable(outer)
        assert answer(outer).status_code == 503


def test_other_failures_keep_their_own_answers():
    assert answer(RuntimeError("bug")).status_code == 500
    assert answer(ZoikoError(ErrorCode.NOT_FOUND)).status_code == 404
    assert not database_unreachable(ValueError("x"))
