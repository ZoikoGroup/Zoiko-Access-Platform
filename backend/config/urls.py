from django.urls import URLPattern, URLResolver, include, path, re_path

from foundation.error_views import api_version_list, unsupported_public_version, unsupported_version

urlpatterns: list[URLPattern | URLResolver] = [
    path("", include("foundation.urls")),
    path("api/v1/", include("api.urls")),
    # The public partner API (DEV-393): API keys, not people. Before the catch-all below.
    path("api/public/v1/", include("api.public_urls")),
    # Careiko public chatbot (ZA-CHAT-004): anonymous, segregated, approved content only.
    path("api/public/careiko/v1/", include("careiko.urls")),
]

# Every API version, its state and successor (DEV-601). Then any other /api/public/<version>/ and
# /api/<version>/ answers safely and says which versions exist (GHE-13 T-05).
urlpatterns.append(path("api/versions", api_version_list, name="api-versions"))
urlpatterns.append(re_path(
    r"^api/public/(?P<version>[A-Za-z0-9._-]{1,16})/(?P<rest>.*)$", unsupported_public_version))
urlpatterns.append(re_path(
    r"^api/(?P<version>[A-Za-z0-9._-]{1,16})/(?P<rest>.*)$", unsupported_version))

# The hand-operated dev console. Every view refuses (404) unless DEBUG and DEV_AUTH_STUB are on.
urlpatterns.append(path("", include("devconsole.urls")))

# Django's own error pages, in our error format (no HTML, no leaked details).
handler400 = "foundation.error_views.bad_request"
handler403 = "foundation.error_views.permission_denied"
handler404 = "foundation.error_views.not_found"
handler500 = "foundation.error_views.server_error"
