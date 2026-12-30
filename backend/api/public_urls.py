"""Routes of the public partner API, version 1 (DEV-393): /api/public/v1/. See api/public.py."""
from django.urls import path

from . import public

urlpatterns = [
    path("ping", public.ping),
    path("services", public.services),
    path("orders/<str:order_id>", public.order_status),
    path("subprocessors", public.subprocessors),
    path("oauth/token", public.oauth_token),
    path("openapi.json", public.openapi),
]
