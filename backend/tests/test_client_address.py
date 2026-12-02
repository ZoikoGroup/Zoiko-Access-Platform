"""The caller's real network address behind our proxies (DEV-412): never the load balancer's,
and never an address the client wrote into X-Forwarded-For itself."""
from django.test import RequestFactory

from foundation.middleware import client_address


def req(xff=None, remote="10.20.0.7"):
    extra = {"REMOTE_ADDR": remote}
    if xff is not None:
        extra["HTTP_X_FORWARDED_FOR"] = xff
    return RequestFactory().get("/api/v1/me", **extra)


def test_without_proxies_it_is_the_peer(settings):
    settings.ZOIKO_PROXY_HOPS = 0
    assert client_address(req("203.0.113.9")) == "10.20.0.7"


def test_behind_cloudfront_and_the_load_balancer_it_is_two_from_the_right(settings):
    settings.ZOIKO_PROXY_HOPS = 2
    assert client_address(req("203.0.113.9, 130.176.1.1")) == "203.0.113.9"
    # what the client wrote itself is further left, and ignored
    assert client_address(req("6.6.6.6, 203.0.113.9, 130.176.1.1")) == "203.0.113.9"


def test_too_few_entries_falls_back_to_the_peer(settings):
    settings.ZOIKO_PROXY_HOPS = 2
    assert client_address(req("203.0.113.9")) == "10.20.0.7"
    assert client_address(req()) == "10.20.0.7"
