# API note for the front-end team: public website, sign-up and website requests

Updated 2026-12-08. Backend decisions: DEV-451 and DEV-456 in `docs/decisions/REGISTER.md`.
The full route list is the OpenAPI document at `GET /api/v1/openapi.json`.

Every path below starts with `/api/v1/`. In development, each Vite app proxies `/api` to the
backend (`BACKEND_URL`, or `127.0.0.1:8000`).

## What is wired today

| Route | Used by | State |
|---|---|---|
| `POST auth/register` | Patient app sign-up | Wired (`frontend/patient/src/api.ts`) |
| `GET public/capabilities` | Public website | Wired (`frontend/website/src/claims.ts`) |
| `GET public/clinics` | Patient sign-up clinic picker | Wired (`listSignUpClinics()` in `frontend/patient/src/api.ts`, DEV-475) |
| `POST public/inquiries` | Website "talk to us" form | **Not wired yet** |
| `GET platform/inquiries`, `POST platform/inquiries/{id}/{step}` | Platform console | Wired ("Website requests", `frontend/platform/src/pages/WebsiteRequests.tsx`, DEV-476) |

## Errors (all routes)

Errors come back as `application/problem+json`:

```json
{ "type": "urn:zoiko:error:VALIDATION_FAILED", "title": "...", "status": 422,
  "detail": "...", "code": "VALIDATION_FAILED", "request_id": "...", "retryable": false,
  "fields": ["email", "consent"] }
```

- Switch on `code`, not on `title` or `detail`.
- `fields` lists the inputs to highlight; it is present only when there are some.
- A validation failure is **422**, not 400.
- Show `request_id` on error screens so support can trace the request.

## When the system is read-only (all apps, DEV-467)

During a failover or an incident, the database may accept reads only. Then:

- **Every answer carries `X-Zoiko-Read-Only: 1`.** Show a banner such as "You can look, but changes are paused for now", and disable buttons that save.
- **Every write gets 503 `SERVICE_UNAVAILABLE` with `fields: ["read_only"]` and `Retry-After: 60`.** Nothing was done. Keep what the person entered and let them try again later. Never show it as saved.
- **A read that must be recorded may get the same 503.**

**Wired (DEV-474):** `frontend/shared/src/readOnly.tsx`. Each app's `api.ts` calls `noteReadOnly(res)` on every answer and turns the refusal into `readOnlyMessage(...)`; each app shows `<ReadOnlyBanner />` at the top of the page. A save button can use `useReadOnly()` to disable itself.

## Public routes (no sign-in)

### `GET public/capabilities`

Lists the features the website may claim. A feature appears only when a signed, current country pack switches it on.

```json
{ "approved": ["booking", "messaging"],
  "markets": [{ "country": "GB", "capabilities": ["booking", "messaging"] }] }
```

- Capability names: `provider_directory`, `booking`, `messaging`, `referrals`, `waiting_list`, `diagnostics`, `clinical_ai`, `record_exchange`, `partner_booking`, `emergency_access`.
- Cached for 5 minutes (`Cache-Control: public, max-age=300`).
- **Rule:** a website claim names the capability it depends on. Hide the claim when that capability is not in `approved`, and also hide it when the request fails. `useApprovedCapabilities()` and `mayClaim()` in `claims.ts` already apply this rule.

### `GET public/clinics`

Lists the clinics where a patient may create their own account.

```json
{ "clinics": [{ "name": "Appolo Clinic", "country": "GB" }] }
```

- The list is sorted by name.
- Send the chosen `name` exactly as given, as `organization` in `auth/register`.
- An empty list means nobody can sign up on their own. In that case, show "ask your clinic for an invitation".

### `POST auth/register`

Creates a patient account and signs the patient in.

**Request:**

```json
{ "organization": "Appolo Clinic", "login": "pat@example.com", "password": "..." }
```

**Answer:** `201`, the same body as sign-in (`token`, `expires_at`, `home`, `actor`, `tenant`, `roles`, `must_set_up_two_step`, `remembered`).

**Refusals:**

| Answer | Meaning | What to show |
|---|---|---|
| 422 `fields: ["login"]` | The login is not an email address | Highlight the login field |
| 422 `fields: ["password"]` | The password is missing, shorter than 10 characters, the same as the login, or uses fewer than 4 different characters | Highlight the password field and show these rules |
| 403 `POLICY_DENIED` | The clinic is unknown or does not allow sign-up | "This clinic doesn't take sign-ups here" |
| 409 `CONFLICT_VERSION` | An account with this login already exists | "Sign in instead" (an existing account is never taken over) |
| 429 `RATE_LIMITED` | Too many sign-ups at this clinic just now | "Try again later" |

The email address is not verified at sign-up.

### `POST public/inquiries`

The website's demo or partnership request form.

**Request:**

```json
{ "kind": "clinic", "topic": "demo", "name": "Ana Lee", "organization": "Northside Clinic",
  "email": "ana@northside.example", "phone": "+44 20 7946 0000", "city": "Leeds",
  "message": "We'd like a demo.", "consent": true, "website": "" }
```

**Fields:**

| Field | Rule |
|---|---|
| `kind` | One of `clinic`, `hospital`, `lab`, `pharmacy`, `home_care`, `payer`, `employer`, `partner`, `other` |
| `topic` | `demo` (the default) or `partner` |
| `name` | Required, at least 2 characters, at most 80 |
| `organization` | Required, at least 2 characters, at most 120 |
| `email` | Required |
| `phone` | Optional, up to 24 characters |
| `city` | Optional, up to 80 characters |
| `message` | Optional, up to 1000 characters |
| `consent` | Must be the boolean `true`. Label the checkbox exactly: "Zoiko may contact me about this request." (wording version `v1`). |
| `website` | A hidden robot trap. Keep it in the form, hidden from people (not `type="hidden"`; use CSS and `tabindex="-1"`, `autocomplete="off"`), and always send it empty. |

**Answer:** `201 { "reference": "...", "received": true }`. Show the reference on the thank-you page.

**Behaviour to expect:**

- The same email within 10 minutes gets the first reference back and is stored once.
- A robot gets the same answer, and nothing is stored.
- Requests are rate-limited per network address, like sign-in.
- Do not add fields that ask for health information or anything about a patient.

## Platform console (Zoiko support, role R11)

### `GET platform/inquiries?status=new|contacted|closed`

```json
{ "items": [{ "id": "...", "kind": "clinic", "topic": "demo", "organization": "...",
  "city": "...", "name": "...", "email": "...", "phone": "...", "message": "...",
  "status": "new", "note": "", "handled_by": "", "handled_at": null,
  "received_at": "2026-12-08T09:00:00+00:00" }],
  "kinds": ["clinic", "hospital", "lab", "pharmacy", "home_care", "payer", "employer", "partner", "other"] }
```

Reading the list is audited. Requests are deleted 365 days after they were sent.

### `POST platform/inquiries/{id}/{step}`

- `step` is `contacted`, `close` or `reopen`.
- The body is `{ "note": "..." }` (optional).
- The answer is `{ "item": {...} }` in the same shape as above.
- An unknown step gives 404 `NOT_FOUND`. A note over 300 characters gives 422 with `fields: ["note"]`.
- An unknown `status` filter on the list gives 422 with `fields: ["status"]`.

## Still to build on the front end

1. The patient sign-up page's clinic picker, using `GET public/clinics`.
2. The website form, using `POST public/inquiries`, plus a thank-you page that shows the reference.
3. ~~A platform console screen "Website requests"~~: done (DEV-476), next to Incidents in the menu.
4. The read-only banner and the `read_only` refusal, in each app (see above).
5. Translations: add every new string to `frontend/shared/src/locales/en.ts` and read it through `t(...)`.
