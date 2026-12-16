# Careiko — segregated public chatbot service (ZA-CHAT-001…004)

Phase A implementation of the public Zoiko Access chatbot backend: an
anonymous, deterministic, approved-content-only service. It is deliberately
segregated from the platform's domain modules — this package imports only
Django + the standard library, holds no database models, and can never reach
patient, tenant, clinical, claims or ZoikoSuite systems (ZA-CHAT-004 §2.3
segregation test).

## Endpoints (`/api/public/careiko/v1/`)

| Endpoint | Purpose |
|---|---|
| `GET config` | Client-safe launcher settings, starters, notice links (cacheable) |
| `POST messages` | Resolve one public visitor turn (intent or ≤500-char question) |
| `POST events` | Aggregate telemetry only — allowlisted fields, no free text |
| `GET health` | Readiness + content release id (restrict at the gateway in production) |

Processing order (ZA-CHAT-004 §5.1): emergency → sensitive data → clinical
boundary → case-specific → unsupported claim → ordinary intent → fallback.
Safety responses use fixed approved templates and never echo detected
sensitive text; visitor text is never logged or persisted.

## Knowledge

`knowledge.py` is the immutable seed release (`pub-careiko-1.0.0-seed`):
8 collections, 13 articles (ZA-CHAT-003 §12.1 backlog) with owners, review
dates and SHA-256 content hashes, plus the CTA registry. CTA destinations
are site-relative paths verified against the Website route tree. The
production absolute-URL route registry, signed manifest pipeline and admin
publish/revoke plane (SSO+MFA, dual approval) are launch blockers owned by
Web Product/Legal/Security (ZA-CHAT-004 D-03/D-09) and are **not** faked here.

## Configuration

- `CAREIKO_CORS_ORIGIN` — single allowed cross-origin for local development
  (website :3000 → API :8000). Leave unset in production: serve same-origin
  behind the website reverse proxy instead.
- In-app rate limits (60 msg/min, 120 events/min per IP) are a backstop;
  production throttling/WAF sits at the gateway (ZA-CHAT-004 §6).

## Run / test

Full platform: `careiko` is in `INSTALLED_APPS` and mounted in
`config/urls.py`; run the backend as usual. Tests:
`backend/tests/test_careiko.py` (repo suite, no DB touched).

The app also runs standalone with minimal Django settings (no database, no
platform settings) — useful for smoke tests:

```python
settings.configure(
    DEBUG=True, SECRET_KEY="...", ALLOWED_HOSTS=["*"],
    INSTALLED_APPS=["django.contrib.contenttypes", "careiko"],
    ROOT_URLCONF="careiko.urls", MIDDLEWARE=[],
)
```
