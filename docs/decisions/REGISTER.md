# Deviation register

Seeded 2026-10-29 from the work so far. Entries are PROPOSED unless stated. "Eng" = engineering can decide.

## A. Decided in the build (engineering)

### DEV-001: a separate random `public_id` next to the UUIDv7 `id`
- **Kind:** FIX | **Status:** PROPOSED | **Owner:** lead to confirm
- **Docs:** GHE-10 §4 allows UUIDv7 for internal ids. GHE-13 §03 says public ids must never encode a timestamp, national id, MRN or name.
- **Problem:** UUIDv7 has the creation time in its first 48 bits, so it cannot be a public id.
- **We do:** `id` (UUIDv7) stays inside the cell; `public_id` (128 random bits) is used in URLs, APIs, events.
- **Why:** satisfies both documents. **Risk:** two identifiers per row. **Reversible:** yes, `foundation/ids.py` only.
- **Affects:** every table; `backend/foundation/ids.py`

### DEV-002: human-readable `ref_no` serial numbers
- **Kind:** ADD | **Status:** PROPOSED | **Owner:** lead (format, year or no year)
- **Docs:** silent; the docs only forbid public ids that encode time or personal data.
- **We do:** per-cell, per-entity DB sequence formatted like `APT-C01-000042`, for staff, support and invoices. Never used in URLs, never an access key, no year by default.
- **Why:** people need a short number to quote. **Risk:** enumerable, so every read still passes the policy check.

### DEV-003: package named `foundation`, not `platform`
- **Kind:** FIX | **Status:** ACCEPTED (Eng) | The architecture sketch said `platform`; a top-level `platform` package shadows Python's standard library module. Affects `backend/foundation/`.

### DEV-004: no `django.contrib.auth`, `admin` or `sessions`
- **Kind:** ADD | **Status:** PROPOSED
- **Why:** actors, roles and delegation are our own models and login is OIDC token validation. Django's built-in User model is hard to replace later. **Risk:** we must build our own permission plumbing and any admin screens.

### DEV-005: one polymorphic `evidence_record` table
- **Kind:** MERGE | **Status:** PROPOSED
- **Docs:** the same idea is called EvidenceRecord (GHE-20), EvidenceArtifact (GHE-21), evidence (GHE-19), evidence_ref (GHE-22/23).
- **We do:** one table typed by `evidence_class`. **Risk:** a wide table; add per-class views if it grows awkward.

### DEV-006: one `approval_decision` table and one `hold` table
- **Kind:** MERGE | **Status:** PROPOSED
- **Docs:** GateDecision, AssessmentDecision, approval_event, pack_approval, sign-offs; and Hold, feature suspension, connector/market suspension.
- **We do:** one table each, typed by subject. Same risk and remedy as DEV-005.

### DEV-007: GHE-12 workflow states are authoritative; GHE-01 words are journey labels
- **Kind:** CONFLICT | **Status:** PROPOSED | **Owner:** workflow/clinical-safety owner
- **Docs:** GHE-01 lists REQUESTED, VERIFIED, ROUTED, PARTNER_ACCEPTED...; R3.0 and GHE-12 list REQUESTED, VALIDATED, ACCEPTED, IN_PROGRESS, OUTPUT_AVAILABLE, CLINICAL_REVIEWED, HANDOFF_ACKNOWLEDGED, CLOSED/CANCELLED/BLOCKED.
- **We do:** store the GHE-12 set; map GHE-01 words per journey in the workflow definition.

### DEV-008: column types, field lengths, indexes are ours
- **Kind:** GAP | **Status:** PROPOSED. The docs give no types. All types in docs/schema are INFERRED.

### DEV-009: role is a catalog table, not a hardcoded list
- **Kind:** CONFLICT | **Status:** PROPOSED
- **Docs:** GHE-01 names 12 actor categories; GHE-15 names 12 roles R01..R12; the lists are not identical.
- **We do:** `trust.role` rows, so either list can be configured without code changes.

### DEV-010: working technology defaults (Django, Postgres, own workflow engine, Postgres outbox, OIDC stub)
- **Kind:** ESCALATE (ADR-08 is OPEN in the docs) | **Status:** OPEN
- **We do:** use these to learn and build, each behind an interface. **Owner to confirm:** CTO / Architecture Council.
- **Risk:** rework if another framework or workflow engine is chosen. Keep module boundaries strict to limit it.

### DEV-017: strict handling of impossible and repeated local times
- **Kind:** GAP | **Status:** PROPOSED | **Owner:** workflow / clinical-safety owner to confirm
- **Docs:** GHE-12 §11 says store UTC plus source time, and test DST changes and clock skew. It does not say what to do with a wall-clock time that does not exist or happens twice.
- **We do:** reject a time inside a spring-forward gap; reject a repeated fall-back time unless the caller explicitly picks EARLIER or LATER; reject any datetime without a zone; keep date-only values as dates; require an offset or a default zone for timestamps. Implemented in `backend/foundation/timeutil.py`.
- **Why:** guessing a time on an appointment or a result deadline is a safety risk; an error is better than a silent shift.
- **Risk:** partner data with sloppy times will be rejected or quarantined instead of accepted. A clinical lead may want a different rule for specific journeys.
- **Reversible?** yes, one module.

### DEV-018: PostgreSQL row-level security as a second fence, with two database roles
- **Kind:** ADD | **Status:** PROPOSED | **Owner:** lead / DBA to confirm the role split
- **Docs:** GHE-11 CT-04 requires cell_id and tenant_id on every protected row. GHE-10 notes that row isolation alone is NOT enough for multi-role clinical records.
- **We do:** every tenant table gets a row-level-security policy (`foundation/rls.py`, `EnableRLS`) keyed on per-transaction settings; field and record rules still live in the policy module. The app must connect as a restricted role that is neither superuser nor table owner; migrations run as a separate owner role.
- **Why:** if a developer forgets a filter, the database still hides other tenants. **Risk:** if the app is ever deployed with a superuser or owner login, RLS silently does nothing. A test documents this. Deployment setup must create both roles.
- **Not yet done:** the real role setup in Docker/infra; today only the tests create the restricted role.

### DEV-019: outbox has no row-level security; idempotency failures are not cached; payload guard
- **Kind:** ADD | **Status:** PROPOSED | **Owner:** lead / security to confirm
- **Docs:** GHE-11 §7 requires a transactional outbox, inbox dedupe and idempotency; GHE-13 requires idempotency keys of 16-128 characters; payloads must hold references, not PHI.
- **We do:**
  - The OUTBOX table is not protected by row-level security, because the relay worker must deliver events for every tenant in the cell. Mitigation: payloads are limited to flat, short, reference-only values (`foundation/payloads.py`), and only foundation code reads the table. INBOX and IDEMPOTENCY tables do have row-level security.
  - A failed request is NOT remembered, so the same key can be retried. Only a completed result is saved. Two identical requests at once make the second wait, then replay the first's result.
  - Retention for saved results has no default; each operation must choose.
  - Delivery order is per `ordering_key` (a database sequence). It is not a global order. A quarantined event keeps blocking later events with the same key until a person resolves it.
- **Risk:** the payload guard cannot recognize personal data by meaning, only by shape. A future developer could still put an identifier in a short string. Review event payloads in code review. Nothing yet deletes expired idempotency rows or published outbox rows.
- **Not yet done:** a purge job and the production grants for the restricted app role on these tables and the sequence. (The worker command now exists: see DEV-034.)

### DEV-020: audit log is a per-tenant hash chain, append-only in the database
- **Kind:** ADD | **Status:** PROPOSED | **Owner:** security / privacy to confirm
- **Docs:** the docs require an audit trail of who did what (GHE-11, GHE-20 evidence) but do not say how tampering is detected.
- **We do:** `modules/evidence` stores audit events numbered 1, 2, 3... per tenant. Each row holds the hash of the row before it, so changing or removing an old row breaks everything after it. `verify_chain()` re-checks it. The database also refuses UPDATE and DELETE (trigger, even for the table owner), and the app role is granted only SELECT and INSERT. Writers for one tenant take it in turns (advisory lock).
- **Risk:** someone with full database control can disable the trigger and rewrite the WHOLE chain from some point onward, hashes included. Real protection needs the latest hash copied somewhere they cannot reach (external anchor / WORM storage). TRUNCATE is not trapped. One tenant's audit writes are serialized, so very busy tenants may need batching later.
- **Not yet done:** the external anchor, a scheduled verify job, the disclosure log (who saw which patient data), and partitioning for size.

### DEV-021: tenant table is not row-level secured; roles are seeded per tenant; dev login stub
- **Kind:** ADD | **Status:** PROPOSED | **Owner:** lead / security to confirm
- **Docs:** `trust.tenant`, `organization`, `actor`, `role`, `role_assignment` (docs/schema 02 B); GHE-15 R01..R12; GHE-06 says a role alone is never authorization.
- **We do:**
  - `Tenant` has no row-level security, because login must find the tenant before any tenant is bound. It holds no personal data and only trust code reads it. Everything else in trust has row-level security.
  - The twelve roles are copied into every new tenant as rows (`roles_seed.py`), so a tenant can adjust its own catalog. A later change to the seed does not reach existing tenants by itself.
  - Role assignments are ended, never deleted, and hold start and end times in UTC. An assignment grants nothing alone: `active_roles()` only reports what is in force, and the policy module (next) decides requests.
  - A development login (`Bearer dev:<tenant>:<issuer>:<subject>`, unsigned) exists for building. It works only if BOTH `DEBUG` and `DEV_AUTH_STUB` are on, and every failure gives the same UNAUTHENTICATED answer.
- **Risk:** the unsigned dev login must never be reachable in production; production settings must keep both flags off (base default is off). Seeded roles can drift between tenants.
- **Not yet done:** persons (patients) and links between actors and persons, facilities, qualifications, delegation, sessions, the real OIDC validation, and the HTTP endpoints that use `authenticate`.

### DEV-022: access decisions are default-deny, rules are data, relationships fail closed
- **Kind:** ADD + GAP | **Status:** PROPOSED | **Owner:** privacy / clinical safety / security to confirm the rule table
- **Docs:** docs/schema 07 (role x data matrix, "a role alone is never sufficient"), GHE-06 C9 (access decision inputs), GHE-10 W13 (employer denial tests). The docs give no exact allow-list per role and resource, no verbs, and no purpose-per-role table beyond examples.
- **We do:** `modules/policy` answers "may this actor do this operation for this purpose" (`decide()`). Rules are a table in `rules.py`, not code. Anything unlisted is denied. Order: hard prohibitions, then role rule and verb, then purpose, then conditions (ORG: role held at that organization; OWN/REL/PROXY: a verified relationship). Roles come from the trust module only. Every decision is stored (append-only, enforced by a database trigger) and audited, allowed or denied.
- **Important limit:** the patient and relationship tables do not exist yet, so OWN, REL and PROXY cannot be verified and ALWAYS DENY today. That means no clinician, patient or guardian can read patient data yet. Only organization-scoped operations and public catalog reads can be allowed. This is deliberate until persons and care relationships are built; a `RelationshipChecker` seam is ready and tested with a stub.
- **Our invention:** the verb set (read/write/attest), the resource classes, the purpose list, and which role may use which purpose. They come from reading the matrix, not from the documents directly. The "minimal"/"status only" fields in the matrix are NOT yet modelled (a role either has a class or not); field-level limits come later.
- **Risk:** the rule table is the product's real security policy and nobody authorized has reviewed it. R11 support staff are hard-blocked from patient data until the just-in-time privileged grant exists.
- **Not yet done:** field-level filtering, purpose grants and consent, break-glass, jurisdiction packs, HTTP wiring of `decide`, and caching (none, on purpose).

### DEV-023: a dev-only console to operate the backend by hand
- **Kind:** ADD | **Status:** PROPOSED | **Owner:** lead to confirm it stays dev-only
- **We do:** `backend/devconsole/` serves one page at `/` and a small JSON API under `/dev/api/`, calling the same public module APIs as real code (create tenant, organization, person, role; run an access check; see decisions, the audit log and chain status). Every view returns 404 unless `DEBUG` and `DEV_AUTH_STUB` are both on. There is no login.
- **Risk:** it can create anything in any tenant with no authentication. It must never be reachable in production; production settings keep both flags off (tested). It is not the product frontend and will be deleted when the real one exists. It reads other modules only through their `api.py`, but it sits outside `modules/` so the import rule does not cover it.
- **Not yet done:** nothing it shows is a real clinical screen; the real frontend is a later step.

### DEV-024: patients carry no demographics yet; links are the only way to reach a patient
- **Kind:** ADD + GAP | **Status:** PROPOSED | **Owner:** privacy / DPO / clinical safety to confirm
- **Docs:** `trust.person_subject` (docs/schema 02 B) lists legal name, birth date, sex or gender "encrypted, D2"; GHE-06 separates login, identity proof, record match, delegation and purpose.
- **We do:** `Person` is only an id, a language and a link status. **No name, birth date or contact details are stored**, because the docs require field-level encryption and key handling that is not built. Three link types feed the access decision: OWN (the patient's login), REL (a care relationship for a clinician or home-care role), PROXY (a guardian grant). A link counts only while active, inside its dates, not contested, and with both people active. A proxy needs approval by a different person than the delegate. Ended links keep their history.
- **Risk:** the care-relationship rule is ours: any R03 or R09 role holder can be given a link, and nothing yet checks that the clinician is licensed, at the right facility, or that the patient agreed. A proxy approver can be any active person; the real rule (legal instrument, proof of authority, who may approve) is not defined in the docs. Matching a person to a source record (match cases), identity proofing and merges are not built.
- **Update (DEV-048):** name, birth date and phone are now stored encrypted.
- **Not yet done:** other demographics, identity proofing, record matching, professional qualifications, facility privileges, consent and purpose grants, and the HTTP endpoints that return a person's data (today a check only says allowed or denied; nothing returns patient data).

### DEV-025: first frontend is a Vite single-page app, built in parallel with the backend
- **Kind:** CONFLICT (with our own plan) | **Status:** PROPOSED | **Owner:** lead / CTO (ties to DEV-010, stack not approved)
- **Docs / plan:** `frontend/README.md` said React with Next.js, one app per audience. The product owner supplied a dashboard mockup (navy sidebar, stat cards, charts, tables) to build in parallel with the backend.
- **We do:** `frontend/operations/` is React 18 + TypeScript + Vite (not Next.js): the first app is a staff dashboard behind a future login, so server rendering is not needed yet. Every screen shows only real backend data; menu items with nothing behind them show "not built yet" and the step they wait for. The mockup's sample numbers and names are NOT reproduced. Until real login exists it calls the dev-only API (DEV-023); only `src/api.ts` knows that.
- **Risk:** if the lead picks Next.js, the pages move over but the build tooling changes. The dev API must not be shipped. The patient and clinician apps do not exist yet. Accessibility (WCAG 2.2 AA) has had only a first pass (labels, contrast tokens, keyboard-reachable controls), no audit.
- **Not yet done:** login, per-role navigation, real search, forms for creating things (the old dev console still does that), charts beyond the access-outcome donut, tests for the frontend, a Docker service for it.

### DEV-026: service catalog, slots and bookings, and the first real HTTP API (/api/v1)
- **Kind:** ADD + GAP | **Status:** PROPOSED | **Owner:** workflow / clinical-safety owner (booking states), privacy (what a booking list may show)
- **Docs:** GHE-01 J1 (book a care appointment), GHE-12 (workflow states, partner confirmation, UTC plus source time). The docs do not define the booking states for a first-party clinic, slot generation, or cancellation rules.
- **We do:**
  - `catalog` holds locations (with an IANA time zone) and services. `scheduling` holds slots and bookings. Other modules are referenced by public id, never by a database link.
  - Slots are created from the clinic's wall-clock time and refused if the time does not exist or repeats (DEV-017). Stored in UTC with the clinic zone kept.
  - A booking is `requested`, then `confirmed` by organization staff (role R04 only), or `cancelled`. One active booking per slot is enforced by a database unique index (and a row lock). Cancelling frees the slot.
  - Booking, confirming and cancelling need a **policy receipt**: an allowed decision for exactly that actor, operation, organization and patient, no older than 2 minutes (`policy.authorize` then `check_receipt`). Denials are stored in their own committed transaction so a refused request still leaves a trace.
  - Every change is audited and emits an outbox event (`booking.requested.v1`, `.confirmed.v1`, `.cancelled.v1`) with references only.
  - `/api/v1/` endpoints (`me`, `services`, `services/<id>/slots`, `bookings`, confirm, cancel) use the dev login, bind the tenant, and require an `Idempotency-Key` header on booking.
  - The dev login now allows `@` and `+` in login ids.
- **Risk:** "confirmed" here means the clinic accepted it. The docs' partner-confirmation and clinical-acceptance steps (B8 workflow) are not modelled. The "purpose" of a login is guessed from its type (`api/support.py`), which the real login must replace. The booking list is built per request from several policy checks, which writes many decision rows. Booking list and `me` leak existence of an id by returning 404 vs 403. No reminders, no rescheduling, no waitlist, no capacity above one per slot, no provider (clinician) on a slot.
- **Not yet done:** the staff screens (the operations app still has no Services or Appointments pages), real OIDC, rescheduling, notifications (comms), and the public marketing site.

### DEV-027: staff manage the catalog and confirm bookings through the real API; catalog writes are enforced at the API layer
- **Kind:** ADD + GAP | **Status:** PROPOSED | **Owner:** security (where enforcement lives), clinic-operations lead (who may edit the catalog)
- **We do:** `/api/v1` gains `POST /locations`, `POST /services`, `POST /services/<id>/status`, `POST /services/<id>/slots`, `GET /locations`, and `GET /services?all=1` (includes hidden services). Each asks the policy engine for `write:catalog` at the organization first; only clinic operations (R04) of THAT organization pass. Patients, employers and staff of another organization are refused (tested). The operations app gets live Services and Appointments screens, and an "Acting as" box choosing which staff login its staff calls run as.
- **Gap (CLOSED by DEV-028):** catalog writes were first protected only at the HTTP layer; see DEV-028.
- **Risk:** the "Acting as" box lets whoever opens the operations app act as any staff login (dev stub, no password). A hidden service keeps its existing bookings. Hiding or editing a service does not notify patients. Slots cannot be removed or edited once created, only booked or left open.
- **Not yet done:** withdraw or edit slots, rename or edit a service, receipts on catalog writes, per-role navigation, notifications to patients when a booking is confirmed.

### DEV-028: catalog writes demand a policy receipt in the domain (closes the DEV-027 gap)
- **Kind:** FIX | **Status:** PROPOSED | **Owner:** security to confirm
- **We do:** `catalog.create_location`, `create_service`, `set_service_status` and `scheduling.create_slots` now take `actor_public_id` and a policy `decision` and check it first (`write:catalog` for exactly that organization, recent, allowed, for that actor). They no longer accept `by="system"`. The HTTP endpoints pass the decision from `authorize`. The dev console now runs these actions as a named staff login (`actor` in the request) and authorizes first, so it can no longer write the catalog unchecked. Refused cases are tested: a stored denial, a made-up decision, a receipt for another organization, another operation, or another actor all give POLICY_DENIED and write nothing.
- **Risk:** bootstrap or import jobs have no "system" shortcut: a job must act as a real login holding the right role (intended). A receipt is reusable for 2 minutes, not single-use. Other module writes (trust, people, audit-adjacent) still rely on callers; only scheduling and catalog demand receipts so far.
- **Not yet done:** receipts for trust writes (organizations, actors, roles, care and proxy links), and single-use receipts.

### DEV-029: patient home follows the second design; unbuilt sections say so
- **Kind:** ADD | **Status:** PROPOSED
- **We do:** the patient app's menu has the design's 14 items in its order, and the home screen has the design's sections. Real data: upcoming appointments, bookable services ("Recommended for You" is simply the live catalog, not a recommendation engine), and recent activity (from booking records; `created_at` is now returned by the bookings API). NOT drawn because nothing real exists: doctor profiles and ratings, vitals, referrals, bills, messages, a "Join video visit" button, "Reschedule", and the "Need help?" support card. Each unbuilt section is a visible "not built yet" card.
- **Risk:** the design implies providers (named clinicians with reviews), rescheduling, and a care team; none exist in the backend yet.

### DEV-030: password login with signed, revocable tokens and role-based landing (a stand-in identity provider)
- **Kind:** ADD + CONFLICT (with the docs' "secrets live in the IAM product") | **Status:** PROPOSED | **Owner:** CTO / security (ties to DEV-010, IAM vendor not chosen)
- **Docs:** GHE-06 says authentication is OIDC and "secrets live in the IAM product, not here"; ADR-08 (IAM vendor) is open. The docs do not define lockout, token lifetime or session revocation.
- **We do:** a development-grade identity provider inside `modules/trust` behind one function, `authenticate()`, so a real OIDC verifier can replace it without touching callers.
  - `POST /api/v1/auth/login` takes organization name, login and password. Passwords are salted scrypt hashes. Every failure (unknown organization, unknown login, wrong password, locked, suspended) is the same 401, and unknown logins cost the same hashing time.
  - Five wrong passwords lock a login for 15 minutes (committed even though the request fails).
  - The result is an HMAC-signed token valid 8 hours, signed with `SECRET_KEY`. Every request re-checks the database (tenant active, actor active, session epoch). Sign-out and password change raise the epoch, which kills every token already issued.
  - The response says which area a person belongs in (`patient`, `operations`, `clinician`, `payer`, `employer`, `partner`, `none`), decided from actor type and roles (`home_for`). Each app only admits its own area and points others to the right app.
  - Logins and refusals for known actors are audited; passwords and tokens are never logged.
  - The unsigned dev token (`Bearer dev:...`) still exists but only works when DEBUG and DEV_AUTH_STUB are both on.
- **Risk:**
  - No rate limit per IP or per organization: an attacker can lock any known login (a lockout is also a denial of service) and can try many logins quickly. Failures for UNKNOWN logins are deliberately not audited (they would let an attacker flood the audit chain).
  - Tokens live in `sessionStorage`, readable by any script on the page, so a cross-site-scripting bug would expose them. No CSRF issue because tokens are sent in a header, not a cookie.
  - `SECRET_KEY` signs the tokens: leaking or rotating it signs everyone out or lets anyone forge tokens. Production must set a long random key.
  - No password reset, no invitations, no email verification, no multi-factor step (the docs require step-up for sensitive actions), no password history. Only length (10-128), not-the-login and not-one-repeated-character are checked.
  - The organization is typed by name at login (names are unique per cell). Real login should resolve the organization from an invitation or email domain.
  - `set_password` has no policy receipt: only the dev console calls it.
  - (Closed by DEV-032) The staff console's dashboard, patients, organizations and compliance screens used to read the unauthenticated dev data feed.
- **Not yet done:** authenticated staff data endpoints (then delete the dev feed), per-IP rate limiting, password reset and invitations, MFA and step-up, token refresh, clinician/payer/employer/partner apps.

### DEV-031: patient self-registration (off by default per organization); Google sign-in deferred; who is an admin
- **Kind:** ADD + ESCALATE | **Status:** PROPOSED | **Owner:** product + security + privacy (who may self-register; Google needs the business to create an OAuth client)
- **Docs:** GHE-06 separates login, identity proof and record matching, so a new account proves none of them. The docs do not say who may self-register or how.
- **We do:**
  - `POST /api/v1/auth/register` lets a patient create their own account in an organization, but ONLY if that organization has switched `self_registration` on (default off; dev console action `self-registration`). It creates a patient actor, a patient record linked to it, the patient role (R01) at the organization's first active site, and a password login, all in one transaction, and signs them in. Staff are never self-registered; an administrator creates them.
  - It never takes over an existing account (a taken login or an existing actor gives 409 and changes nothing). A failed registration leaves nothing behind. At most 20 new accounts per organization per 10 minutes (RATE_LIMITED after).
  - The patient record starts `unverified`. The email is NOT verified (no email sending exists), so the login proves nothing about who owns the address.
  - New sign-in and create-account pages in both apps (staff app has no Create account). A "Continue with Google" button is shown DISABLED with the reason. `GET /api/v1/auth/providers` reports whether a `GOOGLE_CLIENT_ID` is configured.
- **Google sign-in is NOT built.** It needs a Google OAuth client id that the business must create, and the server code that verifies Google's token cannot be tested without it. One rule must hold when it is built: never link a Google identity to an existing account just because the email matches unless that account's email was verified, otherwise anyone could pre-register a victim's email and take the account over when the victim signs in with Google.
- **Risk:** registration reveals whether an email is already taken (409). Unverified emails mean spam accounts are possible even with the cap. The new patient's role is held at "the first active site", which is arbitrary for multi-site organizations. There is no password reset, so a forgotten password cannot be recovered.
- **Roles in plain words (the admin question):** the CUSTOMER is the organization (a hospital group, payer, employer). Its ADMIN is its own clinic-operations staff (R04), who manage that organization only. Patients are the customer's users. Zoiko staff have narrow roles (R11 support, R12 safety officer, R10 integration) with no patient data. There is deliberately NO super admin who can open any patient record (docs: "no global admin to PHI"). Checking the platform's health would need a separate platform console with no patient data, which is not built.

### DEV-032: every staff-console screen uses authenticated, policy-checked endpoints; the dev data feed is gone from the app
- **Kind:** ADD + FIX | **Status:** PROPOSED | **Owner:** privacy / security (what staff may see), clinic-operations lead
- **We do:** `GET /api/v1/staff/dashboard | directory | patients | compliance`. Each one (1) requires an operations-area account (R04, R10, R11 or R12) whatever the policy table says, then (2) asks the policy engine: `read:analytics` (dashboard), `read:directory` (directory), `read:person` (patients), `read:evidence` (compliance). The dashboard includes the audit and decision panels only if `read:evidence` is also allowed. The staff console no longer calls `/dev/api` at all.
- **Rule table changes (ours, to be reviewed):** a new resource class `directory` (read, ORG) for R04, R10, R11, R12; and `analytics` (read, ORG) for R11, which matches the role matrix ("Ops: analytics T0/T1").
- **Privacy applied in the data:** staff views never show a patient's or guardian's login. Staff appear by login; patients and guardians appear as "Patient ab12cd" / "Guardian ab12cd". The directory lists organizations and staff logins only. R11 support staff are refused the patients list (hard prohibition) but may see the directory, the dashboard counts and compliance.
- **Risk / limits:**
  - "ORG" conditions are checked against the FIRST organization where the account holds a role; multi-site staff are not handled.
  - Patient records are tenant-wide, not per organization, so any R04 at any site of a tenant sees all of its patients (the patients list also shows which clinicians treat each one).
  - The dashboard shows exact counts; there is no small-number suppression.
  - Compliance shows the most recent 50 decisions and 50 audit entries only; no paging, search or export.
  - The old dev console at port 8000 (DEV-023) still exists, is unauthenticated, and must stay dev-only.
- **Not yet done:** paging and search, per-organization patient scoping, small-number suppression, a platform console for Zoiko staff across tenants (no patient data), and removing the dev console when real tooling exists.

### DEV-033: a platform console for Zoiko's own staff, with aggregate numbers only
- **Kind:** ADD | **Status:** PROPOSED | **Owner:** CTO / security / privacy (who at Zoiko may see what across customers)
- **Docs:** the docs separate a global governance plane (no patient data) from regional cells, forbid a "global admin to PHI", and give R11 (regional operations and support) and R12 (clinical safety officer) narrow, metadata-only roles.
- **We do:** `GET /api/v1/platform/overview` and a third app, `frontend/platform/` (port 5175). One row per customer tenant in the cell with AGGREGATE numbers only (patients, staff, sites, services, bookings by status, free slots, access checks and denials in 24h, failed sign-ins in 24h, audit-chain check, last activity), plus the cell-wide event-delivery backlog (waiting, stuck, oldest age) and system health. A "needs attention" list flags a broken audit chain, a suspended customer, 5+ failed sign-ins in a day, stuck events, and events waiting over 5 minutes. No patient rows, names, emails, ids or booking ids appear (tested).
- **Three independent gates, all required:** the account belongs to a tenant of TYPE `platform` (customers cannot create one), it holds R11 or R12, and the policy engine allows `read:platform` (new resource class; R11 and R12 only). A customer's own R11 would pass the policy table alone, so the tenant-type gate is what stops it (tested).
- **Landing:** `home_for` now returns `platform` for R11/R12 in a platform tenant; the same roles in a customer's tenant land in that customer's staff console. Each app points wrong-area accounts to the right app.
- **Audit:** every view is recorded in the PLATFORM tenant's own audit chain ("platform.overview"). Nothing is written into customers' chains, and the page does not poll (a manual Refresh), so the log is not flooded. Customers therefore cannot see that Zoiko looked at their aggregates.
- **Also changed (a real bug found by the tests):** the "purpose" a person acts under was guessed from the kind of login, which refused a safety officer who is a support-type login. It is now derived from the roles they hold (R12 acts for SAFETY_REVIEW, R11 for SUPPORT, and so on); the login type is only a fallback. Role codes now travel on the authenticated result.
- **Risk / limits:**
  - Read-only. There is no suspend, onboard or configure action, on purpose: suspending a customer should need two people's approval, which is not built.
  - Loading it opens every customer's data context one after another and verifies each full audit chain, which costs more as customers grow. It needs caching or a background job before it is used with many customers.
  - It sees every customer in the CELL; there is no cross-cell view yet.
  - Aggregate counts can still reveal facts about small customers (for example exactly 1 patient). No small-number suppression.
  - Customers are not told that Zoiko viewed their aggregates.
  - Zoiko accounts are created through the dev console; there is no onboarding flow.
- **Real finding it already surfaced:** events waiting 79 minutes. Nothing runs the outbox delivery worker (DEV-019 "Not yet done"), so events pile up; this is expected until the relay worker command is built.

### DEV-034: the event-delivery worker and an in-process subscriber registry
- **Kind:** ADD | **Status:** PROPOSED | **Owner:** CTO / architecture (ties to DEV-010: the message broker is not chosen)
- **Docs:** GHE-11 requires a transactional outbox with at-least-once delivery and consumer dedupe; ADR-08 (message broker) is open.
- **We do:**
  - `python manage.py relay_outbox` runs `relay_once` in a loop (`--once` for a single pass, `--interval`, `--batch`), stops cleanly on Ctrl+C or SIGTERM, and survives a database outage by waiting 5 seconds and retrying. A full batch triggers an immediate next pass. It prints counts only, never a payload or an error message. Several copies may run at once.
  - `foundation/dispatch.py` is a small in-process registry: a module calls `subscribe(consumer_name, event_prefix, handler)` at start-up. For each due event, `dispatch` binds the event's OWN tenant (never anything from the payload) and runs each matching handler inside the inbox's once-per-consumer guard, in a savepoint. A failing handler leaves nothing behind and the event is retried with backoff; a subscriber that already succeeded is not run again; a duplicate delivery does nothing. An event nobody subscribes to is simply marked delivered.
  - Docker Compose has a `worker` service (same image, restarts unless stopped), so the stack delivers events with no manual step. The platform console's backlog warning cleared.
- **Risk / limits:**
  - There are NO subscribers yet, so today the worker only drains the queue; nothing reacts to bookings. Notifications (comms) will be the first.
  - It is in-process, not a broker: handlers run inside the relay's database transaction, so a slow handler holds the claim on its row and a handler must never call a slow outside service directly (it should queue a job instead). Subscribers must be registered in the process that runs the worker.
  - Delivery is at least once and per ordering key only. A stuck (quarantined) event still blocks later events with the same key until a person resolves it; there is no screen or command to inspect, retry or discard a quarantined event.
  - Nothing reports that the worker itself is alive: the platform console only sees lag (oldest waiting event), so a dead worker shows up as growing lag, not as "worker down".
  - No purge of old published events yet; the table grows.
- **Not yet done:** a worker heartbeat, a quarantine inspect/retry tool, a purge job, the first subscriber (patient notifications), and a real broker.

### DEV-035: patient notifications, the first subscriber of the event worker
- **Kind:** ADD + GAP | **Status:** PROPOSED | **Owner:** privacy (what a notification may say), clinical safety (which events notify), product (channels)
- **Docs:** GHE-11 / GHE-13 list messaging and notification channels; they do not define which events notify a patient or what the text may contain.
- **We do:** the comms module's notifier subscribes to `booking.*` events. When a booking is requested, confirmed or cancelled, the worker creates an in-app notification for the PATIENT RECORD (not a login), so the patient's own login and a guardian with an approved proxy both see it. The event carries only references; the text is written in the patient's tenant by reading the booking, service and organization there, so no personal detail travels in an event. `GET /api/v1/notifications` lists notifications for every patient the login may read (policy `read:comms`, per patient); `POST /api/v1/notifications/<id>/read` marks one read (policy receipt for `write:comms` for that patient, checked inside the domain). Staff reach no patient and see none. The patient app has a bell with an unread count, a live Notifications page, and a home card. One notification per event is enforced by the inbox and a database unique constraint.
- **Risk / limits:**
  - In-app only. No email, SMS or push, so a patient who does not open the app learns nothing. Email needs sending, verification and consent that do not exist yet.
  - The text names the service, the organization and the time. That is health information; it is stored in the cell database (row-level security) and shown only to people the policy allows, but it is not encrypted at field level (DEV-024).
  - Only patients are notified. The clinic is not told when a patient books or cancels (staff see it on the Appointments screen only).
  - Every list call records a policy decision and an audit entry per reachable patient, so the app refreshes every 60 seconds (not 15) to limit noise. Reading your OWN data is still logged; an "own reads are not logged" rule would need a policy decision.
  - Changing a notification's text later does not update ones already sent. No deletion or retention rule yet.
  - The worker does not reload code: after a change to a subscriber it must be restarted (`docker compose restart worker`).
- **Not yet done:** email and push channels, clinic-side notifications, preferences and consent, notification retention, paging beyond the latest 50.

### DEV-036: email (a queued, worker-sent mail system), address verification and password reset
- **Kind:** ADD | **Status:** PROPOSED | **Owner:** security / privacy (reset rules, link lifetimes), CTO (mail provider, DEV-016)
- **Docs:** the docs require identity proofing separate from login (GHE-06) but do not say how an email address is verified or how a lost password is recovered.
- **We do:**
  - **Mail queue** (`foundation/mail.py`): an email is queued in the same transaction as the change that needs it, and the worker (`relay_outbox`) sends it over SMTP outside any transaction, retrying with backoff (5 tries, then marked failed). Addresses and subjects containing line breaks are refused. After sending, the body (which holds a one-time link) is erased and the address is masked. Only the failure's exception class is kept. A mail server outage never blocks sign-up.
  - **Verification:** registration emails a link (works once, expires in 48 hours). A newer link cancels the older one. Resending is limited to once a minute and 5 a day. `GET /api/v1/me` reports the masked address and whether it is verified; the patient app shows a banner with a Resend button until it is.
  - **Password reset:** "Forgot password" always gives the same answer whether or not the account exists. A reset email is sent only to a VERIFIED address, at most 3 an hour per person. The link works once and expires in 1 hour. A weak new password is refused without using up the link. A successful reset signs the person out everywhere and clears any lockout.
  - **Tokens:** `<tenant id>.<secret>`; only a hash of the secret is stored; never in logs, audit entries or the database after sending. Every token lookup filters by tenant itself (a test found it relying on row-level security alone).
  - **Dev inbox:** Docker Compose runs Mailpit (http://127.0.0.1:8025): every email is caught there and nothing is delivered to a real address.
  - The platform console shows emails waiting and emails that gave up.
- **Risk / limits:**
  - **No real mail provider.** Production needs one configured (SMTP host, sender domain, SPF/DKIM). Until then, emails only reach the dev inbox.
  - The platform-console and staff apps have no "forgot password" screen; only the patient app does, and staff accounts have no email address yet.
  - An unverified patient can still use the app and book; verification does not yet gate anything. Self-registered accounts with an unverified (possibly someone else's) address are still allowed.
  - A person who registered with a wrong address and never verified it cannot reset their password (by design) and cannot re-register (the login is taken). They need an administrator.
  - Reset-request timing can differ slightly between an existing and a non-existing account (a database write happens only for real accounts); the answer itself is identical.
  - The email text is plain, English only, no unsubscribe or preference handling. Links point at `PATIENT_APP_URL`, which must be set per environment.
  - Mail is at least once: a crash after sending but before recording sends it again.
- **Not yet done:** a production mail provider, staff and platform "forgot password", gating booking on a verified address, HTML and translated templates, bounce handling, Google sign-in (now unblocked: it still needs a Google client id).

### DEV-037: an Organization Administrator role (R13) and a Team screen with email invitations
- **Kind:** ADD + GAP | **Status:** PROPOSED | **Owner:** product, security, privacy (what an organization's administrator may do)
- **Docs:** the role list R01..R12 has no "administrator of a customer"; R04 (clinic operations) is the closest. The docs forbid a platform-wide admin to PHI but are silent on an admin of ONE customer.
- **We do:** a new role `R13 Organization administrator`, held by the customer's own manager. It has every right R04 has (copied) plus `write:staff`. It lands in the staff console like R04 and can confirm bookings. An administrator can invite people as a doctor (R03), a receptionist (R04) or another administrator (R13), switch a person off or back on, and resend an invitation. The roles that can be handed out are an allow-list in code: Zoiko's own roles (R10-R12), patient, guardian, payer, employer and partner roles can never be granted this way (tested).
  - **Invitation, not passwords:** the new person is created with a random password nobody knows and gets an email with a one-time link (valid 7 days) to choose their own. The email names the ORGANIZATION to type at sign-in (a bug where it named the site instead was found by reading the real email and fixed). Using the link also verifies the address (it only ever went there). The Team screen marks "invited, not accepted".
  - **Fences:** every change needs a policy receipt for `write:staff` at the administrator's organization, checked inside the domain as well as at the endpoint. An administrator cannot switch themselves off. Patients, guardians and people with no role at the administrator's organization are "not found". Existing logins are never taken over (409).
  - The role is added to old tenants the first time it is assigned.
- **Risk / limits:**
  - Switching someone off does not delete anything and their access to already-open pages ends at their next request. There is no "remove" and no history screen.
  - An administrator can create other administrators: nothing limits how many, and there is no "owner" or "last administrator" protection (only the self-switch-off rule).
  - Administrators act on their FIRST organization only; multi-site administration is not handled.
  - No approval step: one administrator alone can add a doctor. Clinical staff are not checked against any licence register (the docs require qualification checks, not built).
  - A doctor can be invited and sign in but has no app yet (no clinician console).
  - Invitation resend is limited to once a minute and 5 a day per person.
  - Customers (organizations) themselves are still created only through the developer console; there is no onboarding screen and no Zoiko-side approval flow.
- **Not yet done:** onboarding a new customer with its first administrator by invitation, change or remove a person's role, administrator audit view, two-person approval for adding administrators, multi-site administration.

### DEV-038 Doctor app: doctors on appointment times (ADD)

- **What:** A time slot can name the doctor it belongs to. A doctor signs in to a new app (`frontend/clinician`, port 5176) and sees "My schedule" and "My patients".
- **Rules we added:**
  - Only an active doctor (R03) of the same organization can be put on a time; a doctor cannot be double-booked at the same moment (database constraint), but two doctors can share a time.
  - When the clinic confirms a booking, the doctor gets a care-team link to that patient, valid until 30 days after the visit. A repeat visit reuses the link. If the doctor is suspended, the booking still confirms and no link is made.
  - A doctor sees only CONFIRMED appointments on their own times, and each patient is checked against the access policy before showing.
  - Doctor endpoints answer 403 to anyone who is not a doctor.
- **Why:** The docs require a patient to be visible only through a real relationship; booking confirmation is the first real event that creates one.
- **Limits:** Patients show as ids (no names stored, DEV-024). Notes, results, referrals and messages are marked "soon". The 30-day figure is our choice, not from the docs.
- **Invitations:** a doctor's invitation (and its resend) links to the doctor app (`CLINICIAN_APP_URL`, default http://localhost:5176); receptionists and administrators still go to the staff console. The doctor app now has the "choose your password" and "verify email" link page.

### DEV-039 Referrals: a doctor sends a patient to a service (ADD)

- **What:** New module `modules/referral`. A doctor (R03) refers a patient they have a care relationship with to a service (of any organization of the same customer). The receiving organization's operations staff (R04, R13) accept, ask for more information, or decline. The patient and the doctor see each step; the patient is notified.
- **Rules we added:**
  - Only a doctor may issue; only the receiving organization's staff may decide. Both need a policy receipt for that exact patient and organization.
  - A reason is required (max 500 characters). "Ask for more" and "decline" also need a reason from the clinic.
  - The same patient cannot have two open referrals to the same service (database constraint). After a decline or accept, a new one is allowed.
  - "Ask for more" keeps the referral open; accepted and declined are final.
  - Events carry only the referral id and state, never the reason text. Each patient notification is worded from the state at the time of the event, so a slow worker still tells every step.
- **Differences from the docs (GHE-03 C):** a simple 4-state set (sent, accepted, needs information, declined) instead of the full 10-state list; the latest decision is stored on the referral row (the audit chain keeps the history) instead of an append-only decision table; destinations are our own services, not the `referral_destination` catalog, so no referrals to other customers or outside partners; no documents attached; self-referral not built.
- **Limits:** the doctor cannot withdraw or edit a referral; "needs information" has no reply channel yet (messages are not built); an accepted referral does not yet create a booking by itself.

### DEV-040: Zoiko support adds a customer by invitation (ADD)

- **What:** In the platform console, Customers page, support staff (R11) fill in a customer name, a first site and the first administrator's email. The system creates the customer, the site and an administrator (R13), and emails the administrator the usual invitation link to choose their own password. Endpoint: `POST /api/v1/platform/customers`. Before this, only the developer console could create a customer.
- **Rules we added:**
  - R11 now has WRITE on the `platform` resource (it had read). R12 (safety) stays read only. The rule is checked three ways: platform tenant, role R11 or R12, and a policy receipt for `write:platform`.
  - Everything is checked BEFORE the customer exists (names 2 to 120 characters, no line breaks, a clean email address), so a bad request never leaves a half-made customer. A name already in use gives 409 and sends no email.
  - The customer starts of type `provider_org`, active, with self sign-up closed. Other types (payer, employer, partner) cannot be created here yet.
  - Zoiko staff never see the administrator's address again: it is not returned and the platform audit entry has no personal detail. The new customer's own audit chain records the setup.
- **Limits:** if the database fails after the customer is created but before the invitation is queued, a customer without an administrator remains (the steps are not one transaction, because creating a tenant commits on its own); support would have to remove it by hand. No second approval step: one support login can add a customer (the docs call for two people on tenant-level actions, not built). No way to suspend, rename or delete a customer, and no re-send of the first invitation from the platform console (the administrator can use "Forgot password"). The first site's time zone and address are not asked.

### DEV-041: clinical notes and results are deferred (ESCALATE)

> **Update 17 Nov 2026:** the lead decided Zoiko may hold the text of consultation notes, encrypted. See DEV-304, which supersedes the "pointers only, no text" answer below for consultation notes. Orders and results are still not built.

- **What:** We did not build doctor notes and results, although they were planned next.
- **Why:** The docs describe Zoiko Access as a coordination platform, not an electronic health record, and they require encrypted storage of health data with key handling (DEV-024). That is not built. Free-text clinical notes would make us store health records without those protections, and no one has decided whether Zoiko is a record keeper or only a link to the provider's own system (ADR-06, DEV-012).
- **Needed first:** a decision on Zoiko's role for clinical data, field-level encryption and key handling, retention rules, and the clinical exchange design (docs 03 section D).

### DEV-042: rescheduling an appointment (ADD)

- **What:** A patient (or guardian with the right) can change the time of an upcoming appointment, and clinic staff (R04, R13) can move one too. Endpoint: `POST /api/v1/bookings/<id>/reschedule` with the new slot. The patient app has "Change time" on the Appointments page, and the staff console has "Move".
- **Rules we added:**
  - A move is ONE step: the old booking is cancelled and a new one made together. If the new time was taken a moment before, nothing changes (409).
  - The new time must be a free, future time of the SAME service at the SAME organization. Anything else is refused (422) and the old booking is left alone. A cancelled or past booking cannot be moved (409).
  - A move by the patient needs the clinic to confirm again (the new booking is "requested"). A move by clinic staff of a confirmed appointment stays confirmed, and the doctor is linked to the patient as with any confirmation. A move by staff of a waiting one stays waiting.
  - The new booking records the one it replaced (`rescheduled_from`), so history is kept: the old row stays as cancelled.
  - The patient gets ONE notification, "Appointment moved" (not a cancel plus a new request).
- **Limits:** a move is limited to the same service (no switching to a different doctor service); there is no reason field and no clinic-side notification; no limit on how many times it can be moved; a doctor cannot move or ask to move a booking; the confirmed doctor link from the OLD booking is not removed (it lasts until 30 days after the visit it was made for).

### DEV-043: shared frontend code, and a build fix (FIX)

- **What:** `frontend/shared/` now holds the code that four apps had copied: `ui.tsx` (cards, tables, pills, icons, logo), `AuthShell.tsx` (sign-in frame, password field, Google button) and `auth.css`. Each app reaches it as `@shared/...` and keeps one-line `ui.tsx` and `AuthShell.tsx` files that re-export it, so no page import changed. There is no install step and no package manager change: the shared files use each app's own React (set up in `frontend/shared/vite.shared.ts`, each `vite.config.ts` and `tsconfig.json`).
- **Why:** a fix to a shared piece used to be made four times and the copies could drift (the patient app already had one extra icon).
- **Build fix found on the way:** the repository root holds another team's Next.js app, including a Tailwind `postcss.config.mjs`. Vite searches parent folders for a PostCSS config and loaded it, so all four builds failed with "Cannot find module @tailwindcss/postcss". Each app now declares an empty PostCSS config inline, which stops the search. The same would happen to any new app, so it is in the shared config.
- **Not shared yet:** `useLoad.tsx` (the copies differ in polling default and a reload key) and `styles.css` (small per-app differences). The API client files stay per app on purpose (each app has its own login and storage key).
- **Limit:** the apps still cannot be built from one command and share no tests; there are still no frontend tests.

### DEV-044: attendance at a confirmed appointment (ADD)

- **What:** Journey J1 in the docs is "discover, book, **attend**". Clinic staff (R04, R13) can now record whether the patient attended or did not attend a CONFIRMED appointment whose start time has passed. Endpoint: `POST /api/v1/bookings/<id>/attendance` with `attended` or `no_show`. The staff console shows "Attended" and "Did not come" buttons on past confirmed bookings; the patient app shows "Attended" or "Missed"; the doctor's schedule shows the same.
- **Rules we added:**
  - Only clinic operations staff may record it. The patient and the doctor cannot (the doctor's own attestation of a visit is clinical and belongs to a later phase).
  - Only after the start time, and only for a confirmed booking. Before that, or for a waiting or cancelled booking, the answer is 409.
  - It can be corrected, and saying the same thing twice changes nothing. Every change is audited; the audit chain keeps the earlier answer.
  - The patient is told with one notification per recorded change ("Visit recorded" or "Missed appointment"), worded from what the event recorded, so a slow worker still tells each step.
  - A past booking that has a recorded attendance can no longer be cancelled or moved from the staff console (the buttons are hidden; moving a past booking is refused anyway).
- **Limits:** this is administrative only. Nothing here says anything about the visit itself (no notes, no outcome, no diagnosis; see DEV-041). There is no automatic no-show after a deadline, no late-arrival state, no partner (`ATTENDANCE_SUPPORTED`) feed, and no effect yet on billing or reminders. A no-show is recorded with no consequence for the patient.

### DEV-045: appointment reminders, and a recurring-job hook for the worker (ADD)

- **What:** A patient is reminded once about each CONFIRMED appointment that starts within the next 24 hours ("Appointment reminder" in the patient app's notifications). The lead time is a setting (`REMINDER_LEAD_HOURS`, default 24), not a number in code. The docs list reminders under secure communications (GHE-16) but give no timing.
- **How it runs:** a new, small hook `foundation/periodic.py`. A module registers a job at start-up and the worker calls the due jobs on every pass, after events and email. The scheduling module registers `scheduling.reminders` (checked every 5 minutes) which visits every active customer. The foundation depends on no domain module, so the module registers itself.
- **Rules:**
  - One reminder per booking: the "reminded" mark and the event are written together, and rows another worker holds are skipped, so two workers never send two.
  - Only confirmed bookings that have not started. Waiting, cancelled and past bookings get none. A booking cancelled after the reminder was queued but before delivery produces no message.
  - A moved appointment is a new booking and gets its own reminder.
  - The event carries only the booking id, never the service, clinic or time; the text is written from the booking when delivered.
  - A job that fails never stops the worker or other jobs, and only the error CLASS is logged.
- **Limits:** the reminder is an in-app notification only (no email, SMS or push; the mail queue exists but reminders do not use it yet). One fixed lead time for everybody: no per-patient preference, no "remind me earlier", no second reminder, no time-zone or quiet-hours rule. A booking confirmed less than 24 hours before the visit is reminded right away. The recurring-job hook has no persistence: after a restart every job runs once at once.

### DEV-046: provider directory search and filters (ADD)

- **What:** The docs (GHE-14) describe a provider directory for discovery. Our directory is the service catalog, so "Find Healthcare" now filters it: search text (name, description or category), specialty (the categories that have services, with counts), in person or video, "only with free times", and sort by name or soonest free time. API: `GET /api/v1/services?q=&category=&mode=&available=1&sort=name|soonest`, which now also returns the list of categories.
- **Rules:** filters combine; the category filter is exact (spelling and case forgiving, "General physician" equals `general_physician`); an unknown mode or sort is refused (422); inactive services never appear (also in the category menu); only the patient's own customer is searched; search text is cut at 100 characters. With "soonest", services with no free time come last.
- **Limits:** this is a search of the services of ONE customer, not a national directory: no provider (doctor) profiles, no location or distance, no language, price, insurance or rating filter, no ranking beyond the two sorts, no paging, and no partner or outside listings (listing states and evidence in GHE-14 are not built). The filter lists categories as the staff typed them (`general_physician` shown as "general physician"), so inconsistent staff spelling shows as separate entries.

### DEV-047: a waiting list for services with no free time (ADD)

- **What:** The docs list a waitlist capability for partners (`WAITLIST_SUPPORTED`, GHE-14) but give no rules. When a service has no free time, the patient app offers "Tell me when one opens". The patient is told ("A time opened up") when a time appears, sees the list under Appointments, and can leave it. The staff Services page shows how many are waiting for each service. API: `GET/POST /api/v1/waitlist`, `POST /api/v1/waitlist/<id>/leave`; a new module `modules/waitlist`.
- **How it works:** the scheduling module now announces `slot.opened.v1` (carrying only the service id) when times are added, and when a booking is cancelled or moved and its time is free again. The waiting list listens in the worker. Joining and leaving use the same right as booking (`write:booking`), so the patient, or a guardian with a proxy, can do it and nobody else can.
- **Rules we added:**
  - A patient can join only a service that has NO free time right now (otherwise they should just book), once at a time (database constraint), and only an active service.
  - When times open, the people waiting longest are offered them: ONE person for each free time that nobody was told about, so a time is not promised to ten people. Each person is told once per offer.
  - The entry closes when the patient books that service (or moves a booking into it), or leaves. A stale notification is skipped if the entry closed before delivery.
  - An offer nobody uses goes back to waiting after `WAITLIST_OFFER_HOURS` (default 24), so the next opening can be offered again. A recurring job does this (same hook as DEV-045).
  - Events carry only ids; the text is written from the data when delivered.
- **Limits:** an offer is only a message: it does NOT hold the time, so someone else may still book it first (the patient is told to book soon). First come, first served by joining time: no priority, urgency or referral weighting (a referred patient waits like anyone else). One list entry per service, not per doctor or place. Staff have a Waiting list screen (queue order, place per service, remove someone), but cannot add a patient to the list, and a removed patient is not told. Staff removal is recorded in the audit chain under the staff login. No email or SMS for offers. Existing tests that counted events were updated because creating times now emits an event.

### DEV-048: encrypted storage of health data, and patient names (ADD, closes the first half of DEV-024)

- **What:** DEV-024 said names and birth dates were not stored because field-level encryption was not built. It now is (`foundation/crypto.py`), and the first data to use it is a patient's **legal name, birth date and phone**, kept in their own table (`trust_personprofile`). Patients enter their own under "My Profile"; clinic staff can enter or correct a patient's under Patients > Details. Staff screens, the doctor's screens, referrals and the waiting list now show the NAME where the viewer is allowed to see it, and fall back to the id otherwise.
- **How the encryption works:** AES-256-GCM (library `cryptography`; we do not write our own crypto). One master key per key id comes from `ZOIKO_FIELD_KEYS`; each customer gets its own data key derived from it (HKDF); each stored value is bound to its customer, table, field and row, so a ciphertext copied to another row, field or customer fails to decrypt (a test pastes one patient's name into another's row: it shows nothing). A fresh random nonce every time. Keys can be rotated (add a new key id; old values still open and are flagged `needs_rotation`). Errors reveal nothing; a value that cannot be decrypted shows as blank, not as junk.
- **Rules we added:**
  - Patients may read and write their OWN details (`person` is now read+write for R01); clinic operations staff (R04, and R13 who copies R04) may read and write details of patients of their organization. Doctors may READ the details of patients they have a care relationship with, never write. Zoiko support and safety staff, employers and others stay locked out of `person`.
  - Every read passes the policy engine for that patient (and is recorded as an access decision); the audit entry for a save says who changed it, never what it contains. Input is checked: a name of 1 to 120 characters without control characters; a birth date that is a real date between 1900 and today; a phone of 6 to 20 digits and simple punctuation.
  - Saving replaces all three fields together (the staff form loads the current values first, so nothing is blanked by accident).
- **Needs a decision from you or your lead (DEV-016):** where the production master key lives. Today it is an environment variable (`.env`, never committed; `.env.example` has a placeholder). That is only as safe as the server it sits on. The docs expect a managed key service, a rotation schedule and a plan for losing a key (a lost key means lost data). Until then this is good for development and demos, NOT a production claim.
- **Limits:** no search by name (values are random per encryption, so they cannot be looked up; a "blind index" would be needed); no sex or gender, address, national id or email-as-identity; no identity proofing or matching (DEV-024's other half is still open); a guardian cannot edit a child's details yet (read only through the proxy); existing rows are not re-encrypted automatically when keys rotate (`needs_rotation` exists, the job does not); backups contain the ciphertext but also depend on the key backup. The Docker image gained one dependency (`cryptography`); if a full image rebuild fails on a slow network, retry it.

### DEV-049: a patient's insurance coverage (ADD, first slice of D12 / GHE-17)

- **What:** A patient can record the insurance they hold (insurer, plan, member number, valid from and until) under Insurance & Claims, and the front desk can record or correct it for them (staff console, Patients > Details). This follows the docs' `finance.coverage_policy` (person, payer, plan, member reference, valid dates, several policies per person) and nothing more. API: `GET/POST /api/v1/coverage`, `GET /api/v1/people/<id>/coverage`, `POST /api/v1/coverage/<id>/end`; a new module `modules/coverage`.
- **Rules we added:**
  - The member or policy number is stored ONLY encrypted (DEV-048), bound to its own row. Lists show just its last four characters; the full number is never returned by any endpoint.
  - Patients may read and write their own coverage (`coverage` is now read+write for R01); clinic operations staff (R04, R13) may read and write it for patients of their organization. Doctors cannot read or change insurance (they have no `coverage` right), nor can Zoiko support, safety, or employers (R08 and R11 stay hard-prohibited).
  - A patient can hold up to 5 active policies at once; ending one makes room. A coverage past its end date is shown as expired, not deleted. Ending is a status change (history kept); repeating it is harmless.
  - Every add and end is audited with who did it, never what it contains.
- **Not built, and not claimed:** the insurer is just a name (insurers are not customers of the platform yet, so there is no payer organization, no insurer login, and no payer portal, role R07 has rules but no app). No eligibility check (we never ask the insurer whether the policy is valid), no claims, no pre-authorisation, no billing or quotes, no coordination of benefits order, no disputed-policy flag, no copy of the insurance card, and no use of insurance in booking or pricing. A patient's entry is self-declared and unverified.
- **Needs a decision from you or your lead:** the commercial model (who the insurers are, whether they join as customers, how a policy is verified, who pays whom, which markets) before anything beyond recording can be built.

### DEV-050: "My Care Team" and "who looked at my information" for patients (ADD)

- **What:** Two patient pages that were marked "soon". **My Care Team** lists the doctors who can see the patient right now (active, uncontested care relationships) and why (an appointment, a care-team assignment, a referral), with the dates. **Privacy & Consent** shows an access log: every time ANOTHER person looked at, or tried to look at, the patient's information, newest first, with who, when, the plain-words action ("Looked at your details") and the purpose ("to treat you"), and whether it was allowed or blocked. The sign-in page already promised "See who has looked at your information". API: `GET /api/v1/care-team`, `GET /api/v1/access-log`.
- **Rules we added:** the log is built from the access decisions the policy engine already records (nothing new is stored), only for patients this login may read (the patient, or a guardian with an approved proxy); the patient's OWN visits are left out, so the list is about other people; refused attempts are shown, because a blocked attempt is something a patient may want to know about. The log says nothing about WHAT was read, only that an access happened. It is capped at the latest 100.
- **Limits:**
  - People appear by login (an email address for staff and doctors), not by real name or role title: staff names are not stored (DEV-024 covered patients only).
  - The log only holds checks the system made: a read the policy engine never saw (for example a database administrator) is not there; this is evidence of application use, not a guarantee against misuse.
  - Every list read by staff creates one decision per patient shown, so a clinic receptionist opening a list fills the patient's log with "looked at your details" lines; a smarter grouping (one line per day per person) is not built.
  - The patient cannot dispute an access, ask who it was, or change who may see what: consent choices are still not built (the page says so).
  - A care team member is listed for as long as the care link is valid (30 days after the visit); there is no way for the patient to end it.

### DEV-051: family members: a patient acts for a child or relative, after the clinic approves (ADD)

- **What:** The docs (GHE-06) describe delegation: a guardian may act for someone else, only after proof and approval by a different person. The backend already had the building blocks (a guardian grant that is proposed, then approved by someone else). This adds the whole flow. A patient (a login with its own patient record) asks to add a family member under **Family Members**: relationship, full name, birth date. A patient record is created for that person and the request is **waiting**: nothing is shared. Clinic staff (R04, R13) see it under **Family requests**, check proof of identity and authority at the desk, tick a box saying so, optionally set an end date, and approve or reject. API: `GET/POST /api/v1/family`, `POST /api/v1/family/<id>/withdraw`, `GET /api/v1/staff/family-requests`, `POST .../approve`, `POST .../reject`.
- **Rules we added:**
  - Only a patient with a record of their own may ask (a doctor or receptionist cannot). At most 5 requests may wait at once. The relationship is one of parent, guardian, caregiver. The person's name and a real past birth date are required, and stored encrypted (DEV-048).
  - Approval requires the staff member to confirm they checked proof (the request is refused without it), and the approver can never be the person who asked (403). A request is approved or rejected only once (409 after).
  - Approval gives the patient the guardian role (R02). R02 can read the family member's details and book and see their appointments, never edit their details (read-only). It does not give access to the family member's insurance, which the guardian rule also leaves as read-only (`coverage` stays read for R02, read-write only for the patient's own).
  - The requester can withdraw a waiting request, or stop acting for an approved person, at any time; history stays. A rejected or withdrawn request closes the empty patient record that was made for it (it is ended, not deleted).
  - "Book for" now shows people by name, defaults to the patient themselves, and "My Profile" labels family members by name.
  - Audit entries say who requested, approved, rejected or withdrew, never the person's details.
- **Needs a decision from you or your lead (privacy, legal, clinical safety):** what counts as proof of identity and of authority in each market; whether a minor's own login or consent changes at some age (an adolescent may be entitled to privacy even from a parent; the docs list "adolescent services" as an exclusion, not built); how long approval should last by default (today: no end date unless staff set one); who may act for an adult who cannot decide for themselves; and what happens when two people each claim to be the guardian.
- **Limits:** there is no way for a guardian to add a family member who already has their own record or login (a new empty record is always made, so a duplicate record can exist); the clinic is not notified that a request is waiting (staff see it when they open the page); the patient IS told when the clinic approves or declines (an in-app notice that names nobody, written from an event that carries only the request id and the outcome), but not when a request is withdrawn; the guardian cannot edit the family member's phone or details; no documents are uploaded or stored (the check happens at the desk and is only recorded as a tick); and the family member has no login of their own.

### DEV-052: secure messages between a patient and their clinic (ADD, first slice of D16 / GHE-16)

- **What:** A patient (or a guardian, for the person they act for) writes to their clinic under **Messages**; clinic staff answer under **Messages** in the staff console and close a conversation when it is finished. A conversation is a THREAD with a subject and a list of messages. API: `GET/POST /api/v1/messages/threads`, `GET /api/v1/messages/threads/<id>`, `POST .../reply`, `POST .../close`; a new module `modules/messaging`.
- **Rules we added:**
  - The subject and every message are stored ONLY encrypted (DEV-048), each bound to its own row. Events, audit entries and notices carry ids only, never text.
  - Only patients and guardians (R01, R02) start a thread, and only to a clinic they belong to. Only clinic operations staff (R04, R13) answer, and only for threads of their OWN organization, which is checked twice (in the HTTP layer and again in the domain). Doctors and Zoiko staff are not part of this version (a doctor gets 403).
  - Unread is counted per side. Opening a thread marks it read for the side that opened it. The staff dashboard counts conversations with a new patient message; the patient is told ("New message") when the clinic writes, without saying what.
  - A closed thread cannot be replied to (409). A person is limited to 30 messages an hour (429). A message is 1 to 2000 characters, a subject 1 to 120; control characters are refused.
  - The patient page states plainly that messaging is NOT for emergencies or urgent medical problems.
- **Needs a decision from you or your lead (clinical safety, legal, privacy):** whether free-text messages with a clinic are allowed at all in each market and under what notice; what the clinic must do when a message describes a medical problem (who reads it, how fast, what is recorded); how long messages are kept and who may delete them; whether doctors may message patients directly (a message that gives advice may count as a clinical service); and whether patients may attach photos or documents.
- **Limits:** no attachments; no doctor messages; no patient-to-patient or staff-to-staff chat; no assigning a thread to a particular staff member or showing who answered by name (staff appear by login); no reply-by-email or push alert (a notice appears in the app); a closed thread cannot be reopened (the patient starts a new one); messages cannot be edited or deleted; nothing detects or escalates a message that mentions an emergency; the patient list does not refresh by itself except when the page is opened; the 30-per-hour limit is per person across all threads.

### DEV-053: clinic reports, counts only (ADD)

- **What:** The staff **Reports** page (it was marked "soon") shows operational numbers for the staff member's own organization over the last 7, 30 or 90 days: bookings made each day, where those bookings stand now, how many past confirmed appointments were attended, missed or not yet recorded (with an attendance rate), the busiest services, referrals received and how they stand, waiting-list activity, and conversation activity. API: `GET /api/v1/staff/reports?days=`; each module (scheduling, referral, waiting list, messaging) supplies its own `report` function and the endpoint combines them. It needs the `analytics` right, which only clinic operations staff hold.
- **Rules we added:** the result holds COUNTS ONLY: no patient id, name, message text or subject appears (a test checks this); numbers are for one organization, so another customer, or another site of the same customer, sees none of them; a period outside 7 to 90 days is refused (422); the attendance rate uses only confirmed visits whose time has passed.
- **Response times (added after the first version):** the system now records when a booking is confirmed (`confirmed_at`) and when the clinic first answers a message (`first_reply_at`), and Reports shows the middle value and the average of each. Only confirmations of waiting bookings count (a confirmed booking staff moved is not counted as a quick confirmation, and confirming twice changes nothing); only the FIRST reply counts. Earlier bookings and messages have no recorded time and are left out, so the figures start from this change. Hours are shown as minutes, hours or days; with no data the page shows a dash, never a zero.
- **Limits:** days are UTC dates, not the clinic's local days, so a booking made late in the evening can fall on the next day; there is no comparison with a previous period, only a CSV download of the page (DEV-056), no per-doctor or per-service filter (a single response target with a dashboard warning exists, see DEV-054; no per-service targets); counts are not suppressed when small, which is acceptable for a clinic's own staff but would not be for any wider audience; the page does not show money, claims or clinical outcomes, because none are stored.

### DEV-054: "running late" warning on the staff dashboard (ADD)

- **What:** the staff Dashboard shows a red-flag line when work has waited longer than the clinic's response target: bookings still waiting for confirmation, and conversations whose newest patient message the clinic has not opened. The target is one setting for the whole deployment, `RESPONSE_TARGET_HOURS` (default 24). API: the `late` block of `GET /api/v1/staff/dashboard` (`hours`, `bookings`, `messages`: numbers only).
- **Rules we added:** a booking counts only after it has waited MORE than the target, counted from when it was made; a message counts only when the clinic has not opened it and its newest message is older than the target; confirming or opening clears it at once.
- **Appointments list:** each booking in the staff list carries `late` (true only for a booking still waiting for confirmation after the target) and the page shows a red "Late: needs confirmation" label, so staff can see WHICH bookings the dashboard count refers to.
- **Usual confirmation time for patients:** the service list (`GET /services`) now carries `usual_confirmation_hours` per service: the middle value of how long that clinic took to confirm bookings made in the last 90 days, shown on Find care as "Usually confirms within about N hours". It appears only when the clinic has at least 5 confirmations in that window, so a few bookings can never be traced to one patient; below that it is null and nothing is shown. It is clinic-wide, not per service, and uses the existing `read:catalog` right (it is aggregate numbers only). Bookings made before response times were recorded are not counted.
- **Limits:** the target is not per clinic or per service (choosing the right number is a business decision, so 24 is only a starting value); a message is timed from the newest patient message, so a thread that has waited long but just got another message is not flagged until that one is old too; no email or push alert, only the dashboard line; bookings are counted for the whole customer, like the existing "to confirm" count.

### DEV-055: add an appointment to the patient's calendar (ADD)

- **What:** an "Add to calendar" button on each upcoming appointment in the patient app. API: `GET /api/v1/bookings/<id>/calendar` returns a standard `.ics` file (service and clinic, place, start and end in UTC, `CONFIRMED` or `TENTATIVE`).
- **Rules we added:** it needs the same `read:booking` right as viewing the booking (the patient who owns it, or the clinic's staff); a cancelled booking has no file (404); the file holds no patient name, id or message text, and no calendar alarm (the system's own reminder does that job).
- **Limits:** it is a one-time download, not a live calendar feed, so it does not update if the appointment is moved (the patient downloads it again; the same booking id as UID lets most calendars replace the old entry); no doctor name in the file (names are not stored, DEV-024); the file is only checked by tests, not opened in every calendar app.

### DEV-056: download the Reports page as CSV (ADD)

- **What:** a "Download CSV" button on Reports saves the numbers on the page (period, bookings, attendance, busiest services, referrals, waiting lists, messages, response times, bookings per day) as a spreadsheet file `zoiko-report-<from>-to-<to>.csv`, in three columns: section, measure, value.
- **Rules we added:** the file is built in the browser from the numbers already loaded, so no new server call and no new data leaves the system: it holds counts only, exactly as the page does; a service name that starts with `=`, `+`, `-` or `@` gets a leading `'` so a spreadsheet can never run it as a formula; an empty response time stays empty, never 0; a byte-order mark is added so Excel reads it as UTF-8.
- **Limits:** the file reflects the period chosen on the page; there is no scheduled or emailed report; only the file-building logic was checked (a script of 11 checks), not an automated test in the repo, because the staff app has no test runner yet.

### DEV-057: daily "running late" email to clinic operations staff (ADD)

- **What:** once an hour the worker checks every active customer. If an organization has bookings waiting for confirmation, or patient messages unopened, for longer than `RESPONSE_TARGET_HOURS` (DEV-054), it queues ONE email per recipient for that day, and the usual mail sender delivers it. The email holds counts and a link to the staff app only: no patient name, message text or booking detail.
- **Assumption (open question, see DECISIONS-NEEDED):** recipients are people holding **R04 (clinic operations)** at that organization whose email address is VERIFIED (they clicked our link). Doctors, patients and unverified addresses never receive it. This was chosen because R04 is the role that confirms bookings and reads messages, not because anyone decided it.
- **Rules we added:** at most one digest per organization per UTC day (the day is in the subject; a queued email with the same subject means it was sent); nothing is queued when nothing is late or nobody has a verified address; another customer's or organization's late work is never counted (per-organization counts).
- **Limits:** needs the worker running (`docker compose restart worker` after this change); it can arrive at any hour (no quiet hours, no per-person opt-out, no digest of anything else); the once-a-day check relies on the queued row, which is kept after sending; if a recipient is added later the same day they get nothing until tomorrow; the opened-message clock is the newest patient message (see DEV-054).

### DEV-058: staff Providers page (ADD)

- **What:** the staff **Providers** page (it was marked "soon") lists the clinic's doctors (people holding R03 at the organization) with, for the next 14 days: confirmed appointments, free times, and when the next appointment starts. API: `GET /api/v1/staff/providers`; it needs the same `analytics` right as Reports (clinic operations).
- **Rules we added:** only confirmed appointments count as appointments; a time with a waiting or confirmed booking is not "free", and a cancelled booking gives the time back; numbers and times only: no patient id or name appears (a test checks this); another customer's doctors and bookings are never shown. Doctors are shown by login until names are stored (DEV-024).
- **Limits:** the page does NOT show qualifications, licences, specialities or facility privileges (not stored, B-phase trust work); the 14-day window is fixed; no way yet to add or remove a doctor from this page (use the Team page); free times are counted per doctor across all services of the clinic.

### DEV-059: read-only staff Settings page (ADD)

- **What:** the staff **Settings** page (it was marked "soon") shows the timing rules the service runs by (response target, appointment reminder lead time, waiting-list offer time) and how many clinic operations people would receive the daily late-work email, with a warning when that is nobody. API: `GET /api/v1/staff/settings`, with the same `analytics` right as Reports.
- **Rules we added:** it is read only: the values come from the deployment's settings (`RESPONSE_TARGET_HOURS`, `REMINDER_LEAD_HOURS`, `WAITLIST_OFFER_HOURS`), and only a NUMBER of recipients is shown, never an address.
- **Limits:** nothing can be changed here. Per-clinic or per-service values, and anyone changing them from the screen, are not built because they need a decision first (DECISIONS-NEEDED 22 and 23) and a place to store them (a new table).

### DEV-060: working search box in all four top bars (ADD)

- **What:** the search box in the staff, patient, doctor and platform apps (it said "Search is not built yet") now works as a quick jump, from one shared component (`frontend/shared/src/QuickSearch.tsx`). In the patient app the last choice is "Find care ...", which opens Find Healthcare with the text already searched. In the doctor app it is "Find my patient ...", which opens My patients with the name already searched; My patients also got its own search box, which filters only the patients the server already lets that doctor see. Typing shows the pages whose name starts with or contains the text (only pages that are built), and "Find patient ..." which opens the Patients page with that name already searched. Enter opens the best page match, or the patient search when no page matches. Escape clears it.
- **Rules we added:** it adds no new server call and no new data: pages are matched against the menu, and patient names are matched by the Patients page on the list it already loads (so it shows only what that page shows to this login); the search text is never sent anywhere or stored; choosing a page from the side menu clears an earlier patient search.
- **Limits:** it searches page names and patient NAMES only (no ids, bookings, messages or referrals); no keyboard arrow selection in the result list yet; in the platform app the last choice is "Find customer ...", which opens Customers filtered by that name (the Customers card also got its own search box; names only, numbers are not searched); only the page matching was checked by a script (8 checks on the shared function), plus type checks and builds of both apps, not an automated test in the repo, and the screen was not opened in a browser.

### DEV-061: staff work queue, the first slice of the workflow module (ADD)

- **What:** the staff **Work queue** page (the menu item "Workflows", which said "soon") lists what the clinic still has to do: appointments to confirm, referrals to decide, patient messages to answer. Each item has a due time (the response target, DEV-054), shows when it is overdue, and can be TAKEN by one staff member so colleagues see who is on it, and given back. New module table `workflow_workitem` (migration `workflow/0001`, row-level security on). API: `GET /api/v1/staff/work` (`?mine=1`, `?unassigned=1`), `POST /staff/work/<id>/claim` and `/release`; the same `analytics` right as Reports.
- **How items open and close:** from the events of the other modules, never by hand: a requested booking, an issued referral or a patient message opens one; confirming or cancelling a booking, deciding a referral, or a clinic reply closes it. A second event for work already open changes nothing. Every ten minutes a worker job (`workflow.sync`) also opens an item for anything waiting that has none (work from before the queue existed, or a lost event); it only opens, closing stays with the events.
- **Rules we added:** an item holds a kind and the id of the booking, referral or thread and NOTHING about the patient (a test checks this); an item can be taken by one person at a time: taking one a colleague holds, or giving back one you do not hold, is refused (409); taking and giving back are written to the audit trail; one open item per piece of work (database constraint); another customer, and another site of the same customer, see and take nothing.
- **Deviation:** unlike the booking, referral and message writes, taking an item does not need a policy receipt (it changes no patient record, only who is on a task): it is guarded by the staff-only check and the `analytics` right, and audited. Say if you want a receipt required here too.
- **Limits:** this is only the work queue, NOT the documented workflow engine (definitions, states and transitions, timers, exception cases, partner handoffs, closure snapshots are not built); waiting-list offers and family requests are not in the queue yet; items cannot be assigned TO someone else, only taken; a message item is timed from the newest patient message on the first sync; the worker must be restarted after this change (done locally).

### DEV-062: download my data (ADD)

- **What:** on Privacy & Consent the patient (or guardian) can **Download my data**: one JSON file with their appointments, referrals, care team, access list, profile details, family links, insurance, waiting list, notifications, and every conversation WITH its message text. API: `GET /api/v1/my/export`.
- **Rules we added:** the file is assembled from the patient's own screens (the same code and the same rights checks), so it holds only what that login can already see, never more; only patient and guardian accounts may ask (staff and doctors get 403, because the same screens would otherwise return the clinic's records for them); reading the messages for the file does NOT mark them read (a dedicated read-only function); every download is written to the audit trail (`data.export`).
- **Limits:** this is the right to a COPY only. Deleting or correcting data, restricting its use, and a request workflow with deadlines are NOT built and need the retention and legal decisions (DECISIONS-NEEDED 2 and the retention item); the file is plain JSON, not encrypted or password protected (the page says so); there is no limit on how often it can be downloaded; it is built in one request, so a person with a very large record could be slow; file contents of a section the person is not allowed to read show `{"available": false}`.

### DEV-063: clinic phone numbers and the patient Help & Support page (ADD)

- **What:** a site (location) can now have a phone number (new column `catalog_location.phone`, migration `catalog/0002`). Staff set it when they add a location, or later with **Edit contact** on the Services page (API: `POST /api/v1/locations/<id>/contact`, which also changes the address). The patient app's **Help & Support** page (it said "not built yet") shows the sites the patient has booked, with address, a tap-to-call phone link, and a button to send a message; the phone also appears in the booking data.
- **Rules we added:** a phone is digits with an optional leading `+` or `(`, spaces, brackets and dashes, at least 5 digits and at most 24 characters; anything else is refused (422), and empty clears it; only clinic staff with the catalog-write right at that site can change it (patients, doctors, other sites and other customers cannot); changes are audited (`location.contact`); a clinic is listed only if the patient has an appointment there.
- **Emergency wording (needs review):** the page says "Zoiko Access is not an emergency service... call your local emergency number straight away". We wrote this text ourselves. It is generic safety wording, but it has NOT been reviewed by a clinical-safety owner and is not localised to any country's number: add it to the clinical-safety review (DECISIONS-NEEDED section 4).
- **Limits:** no opening hours, email or support-desk contact; there is no Zoiko-level support contact yet (the page only lists clinics); a patient with no appointments sees no clinic phone; the phone number is not checked against any real phone format by country; the clinic list logic was checked by a script (5 checks), not an automated test in the repo.

### DEV-064: change my password while signed in (ADD)

- **What:** a signed-in person can change their own password: **My Profile** in the patient app, **Settings** in the staff app (both use one shared form, `frontend/shared/src/ChangePassword.tsx`). Before this, a password could only be changed by the "forgot password" email link. API: `POST /api/v1/auth/change-password` with `current_password` and `new_password`; the answer is a fresh session token.
- **Rules we added:** the CURRENT password must be right, so a stolen open session alone cannot lock the owner out; wrong guesses count towards the same lockout as sign-in (5 wrong, then 15 minutes locked, and even the right password is refused meanwhile); a wrong current password is a 422, not a 401, so the app does not think the session ended; the new password must pass the usual strength rules and differ from the current one; success ends EVERY other session and signs this one in again with a fresh token; a verified email address gets a notice ("your password was changed"), with no password in it; each attempt, allowed or denied, is audited without any password text.
- **Doctor and platform apps:** both now have a **My account** page (a shared component, `frontend/shared/src/Account.tsx`) showing who is signed in, their organization and roles, and the same change-password form; the platform one works even if the account is not allowed into the console. The error wording is shared too (`friendlyPasswordError`).
- **Limits:** the account pages show only what the sign-in returned (no name or email yet); a development link (`?as=`) has no password, so the form says so; the notice email does not say from which device; there is no "sign out other devices but keep my password" button (the existing sign-out signs out everywhere); the form shows one generic message for a wrong current password or a weak new one (the server does not say which, by design); the form logic was checked by type checks, a build and a live run against the stack, not by an automated test in the repo.

### DEV-065: set or change my email address while signed in (ADD)

- **What:** a signed-in person can add or change their own email address. A **My email address** card sits next to change-password in the patient app (My Profile), the staff app (Settings), and the doctor and platform apps (My account), with "Send the confirmation link again". API: `POST /api/v1/auth/email` (`email`, `current_password`). Before this, an address could only be set by the person who invited an account, so staff and doctors often had none, and with no verified address they could not use "forgot password" or receive the daily late-work email (DEV-057).
- **Rules we added:** the CURRENT password is required, so a stolen open session cannot redirect password-reset mail to an attacker; wrong guesses share the sign-in lockout (one shared check for this and change-password); the new address starts UNVERIFIED and gets a verification link (older unused verification links are cancelled); if the OLD address had been verified it receives a notice naming the new address in masked form; setting the same address again changes nothing; a verification link sent too soon (one a minute) does not stop the address being saved ("sent: false" is returned and the card says to wait); every attempt is audited without any password.
- **Links now open the right app:** verification and password-reset emails used to open the patient app for everyone. They now open the patient app for patients and guardians, the doctor app for doctors, and the staff console for everyone else (`app_url_for`). Zoiko's platform staff are sent to the platform console (new setting `PLATFORM_APP_URL`, default http://localhost:5175), which now has its own link page. The link page itself is one shared component (`frontend/shared/src/LinkActions.tsx`) that the staff, doctor and platform apps each wrap with their own text and server calls, replacing two near-identical copies.
- **Limits:** one address per login (no second or backup address); no check that the address really exists beyond its shape, and none that it is not already used by someone else (logins are unique, emails are not); the account stays signed in after the change (a new address does not end sessions); the card shows the address masked, never in full; the card forms were checked by type checks, builds and a live run against the stack (including the dev inbox), not by repo tests.

### DEV-066: display names for staff, doctors and platform users (ADD)

- **What:** until now every staff member, doctor and platform user appeared as their login (an email address) everywhere: on a patient's appointment ("with doc"), in the work queue, in messages, in the Providers and Team lists. A person can now choose the name they are shown by (**Settings** in the staff app, **My account** in the doctor and platform apps; API `POST` or `DELETE /api/v1/auth/display-name`, and `display_name` in `GET /me`). New table `trust_actorname` (migration `trust/0007`, row-level security on). The shared label function (`actor_labels`) uses the name when there is one, so every screen that showed a login now shows the name.
- **Rules we added:** the name is stored ENCRYPTED and bound to the person (a name copied to another person's row does not decrypt, and that person is shown by login); only the person can set or remove their own name, nobody else can (not even an administrator); 2 to 80 characters, spaces tidied, no control characters, and no `@` (so an email address cannot be used as a name); patients and guardians cannot have one (their name is a patient detail in My Profile; refused with 403); changes are audited without the name; a name that cannot be decrypted is skipped, never an error. The Team page shows the name with the login underneath.
- **NOT VERIFIED (important):** the name is typed by the person and nobody checks it against an identity, a licence or a registration. A patient could be shown "Dr. Somebody" for someone who is not a doctor. The card says so, but patients are not told on their own screens. Verified professional names and titles need the practitioner-credential work (docs `catalog.practitioner`, `trust.professional_qualification`) and a decision on who verifies (DECISIONS-NEEDED, clinical safety). Until then treat this as a convenience, not as proof.
- **Limits:** an administrator cannot set or correct someone else's name; no title or speciality field; the top bar still shows the login (only lists and appointments use the name); the card was checked by type checks, builds and tests of the server side, not by a screen test.
- **Lesson recorded:** a new migration must be applied to the local database (`manage.py migrate`) as soon as it is created; I forgot, and every page that lists people returned a 500 until I did.

### DEV-067: reasons for cancelling an appointment (ADD)

- **What:** when an appointment is cancelled the person can say why (optional). The patient app and the staff app show a "Why?" list next to "Yes, cancel". The staff Appointments list shows the reason under "Cancelled", the Reports page has a **Why bookings were cancelled** card, and the CSV download has the same breakdown. New column `scheduling_booking.cancel_reason` (migration `scheduling/0007`). API: `POST /bookings/<id>/cancel` takes an optional `reason`.
- **Rules we added:** the reasons are FIXED CODES, never free text, so nothing personal can be typed into one: patients and guardians choose from four (cannot make that time, no longer needed, booked elsewhere, other) and clinic staff from four (clinic unavailable, doctor unavailable, service changed, other); a code from the wrong side, or an unknown code, is refused (422) and the booking stays as it was; the FIRST reason is kept if a cancelled booking is cancelled again; when CLINIC staff cancel, the patient's notice says why in plain words ("The clinic said: the doctor is unavailable then"), but a patient's own reason is not repeated back to them; "other" adds nothing to the notice; the report counts reasons for bookings made in the chosen period, with "No reason given" for none.
- **Limits:** no free-text explanation (deliberate, it keeps personal data out); a move (reschedule) cancels the old booking internally and does NOT record a reason; the reason is not shown to the doctor; older cancellations have no reason (counted as "No reason given"); no per-doctor or per-service breakdown.

### DEV-068: optional short emails to patients about their care (ADD)

- **What:** a patient can turn on short emails ("Email me about changes" on the Notifications page; API `GET` or `POST /api/v1/my/email-notices`). Until now every notice lived only inside the app, so a patient learned of a confirmation, a cancellation or a reply only by signing in. New table `comms_emailpreference` (migration `comms/0002`, row-level security on). The mail goes through the normal mail queue and the worker sends it.
- **What an email may say:** ONLY that something changed, never what: "An appointment was confirmed / cancelled / moved", "You have an appointment coming up", or "You have a new message from your clinic", plus a link to the Notifications page. It names no clinic, service, doctor, time, reason or message text (tests check this), so a forwarded or glanced-at email reveals almost nothing.
- **Rules we added:** OFF by default and opt-in (the patient turns it on); sent only to an address the patient has CONFIRMED (a switch on with no confirmed address sends nothing, and the page says so); only to the patient's OWN login: a guardian's login is never emailed about the person they look after, and one patient's choice never affects another; not for a booking request, an attendance record, a referral, the waiting list or a family request (only confirm, cancel, move, reminder and a clinic message); staff, doctors and platform users have no such switch (403); turning it on or off is audited.
- **Limits:** no per-kind choices and no quiet hours (all or nothing); no daily cap per patient (a patient with a lot of activity gets one email per event); no SMS or push; the email says which kind of change but links to the Notifications page, not the item; whether an email reached the inbox is not shown anywhere except the platform's failed-mail count; the guardian case has no email option at all (a decision on consent for emailing about a child is needed first, see DECISIONS-NEEDED 2).

### DEV-069: "Confirm all waiting" on the staff Appointments page (ADD)

- **What:** when two or more bookings are waiting for confirmation, the staff Appointments page shows **Confirm all waiting (N)**. It asks "Confirm N appointments?" and then confirms them one after another, saying afterwards how many were confirmed and how many could not be.
- **Rules we added:** there is NO new server action: each booking is confirmed by the same call as the single Confirm button, so every one passes the same permission check, is audited on its own, sends its own patient notice, and closes its own work-queue item; only waiting bookings whose time has NOT passed are included (an old waiting booking must be looked at one by one); a booking that cannot be confirmed (for example someone changed it a moment earlier) is counted as failed and stays waiting, and the others still go ahead; nothing happens without the second click.
- **Limits:** it confirms everything that is waiting, not a chosen set (no checkboxes yet), and it does not look at the filter; a long list is confirmed one by one, so it can take a few seconds; the page cannot undo it (a confirmed booking can only be moved or cancelled); this is screen logic checked by type check and build, not by a repo test, and it was not clicked through in a browser.

### DEV-070: create a whole run of days of free times at once (ADD)

- **What:** on the staff Services page, "Create times" can now repeat the same times for several days in one go: **Repeat for N days** (1 to 31) and **Skip Saturday and Sunday**. A clinic that opens 09:00 to 13:00 Monday to Friday can make a month of availability with one click, instead of one day at a time. The button says how many times it will make ("Create 160 times"). API: `POST /services/<id>/slots` takes optional `days` and `weekdays_only` (the old request still works and means one day).
- **Rules we added:** the same wall-clock times are made on every day, in the location's own time zone (no drift across a clock change; a time that does not exist or happens twice is still refused); with "skip weekends", Saturdays and Sundays are skipped and do NOT use up one of the N days (5 weekdays starting on a Friday ends on the next Thursday); at most 31 days and at most 400 times in one request (more is refused, nothing is made); ALL OR NOTHING: if any one time clashes with an existing time, or any start is in the past, nothing at all is created; only staff with the catalog-write right at that clinic can do it (403 for patients and doctors); one audit entry for the run.
- **Limits:** weekends are the only days that can be skipped (no public holidays, no lunch break, no different hours on different days); a run can be undone by removing those days' free times (see DEV-071); the same doctor and location apply to every day; the screen was checked by type check and build, and the server rules by 21 tests, but the form was not clicked through in a browser.

### DEV-071: take free times off the calendar (ADD)

- **What:** until now a clinic could create free times but never remove them: a public holiday, a doctor away, or a mistake in a repeated run (DEV-070) left unwanted times for patients to book. The staff Services page now has **Remove free times**: pick a first and last day (both included), optionally one doctor, press **Count them** to see how many, then **Yes, remove them**. API: `POST /services/<id>/slots/withdraw` (`first_day`, `last_day`, optional `provider`, optional `dry_run`).
- **Rules we added:** only FREE, FUTURE times are removed; a time that has a booking (waiting or confirmed) is NEVER touched, so no patient loses an appointment this way (those are cancelled or moved one by one, with a reason); times in the past are left alone; the days are the clinic's own calendar days at each time's location; at most 62 days at once and the range must not run backwards (else refused, nothing changes); a dry run only counts; the removed times are marked "withdrawn", not deleted, so the history stays; creating the SAME time again (same service, place, doctor and start) brings the withdrawn one back instead of clashing with it; one audit entry per run; only staff with the catalog-write right at that clinic can do it.
- **Limits:** no way to remove a single chosen time (a range of days only); patients who were looking at a time when it was removed see it vanish the next time they load (a booking attempt on it is refused); no notice is sent to anyone; a time with a booking can only be dealt with by cancelling or moving that booking; the form was checked by type check and build, and the server rules by 18 tests, but not clicked through in a browser.

### DEV-072: patient dashboard shows real referrals (FIX)

- **What:** the patient Dashboard still marked "My Referrals" and "Referral Status" as "not built yet", although referrals have been live for a while. The tile now opens the Referrals page, and the card lists the patient's three latest referrals (clinic, who referred, urgent or not) with a plain status: sent and waiting, accepted, clinic needs more information, declined. No new data is fetched: it uses the referrals the app already loads.
- **Limits:** only the three latest are shown (the full list is one click away); no backend change, so no new tests; checked by type check and build only, not clicked through in a browser.

### DEV-073: "Today" card on the staff dashboard (ADD)

- **What:** the staff Dashboard now shows how today looks at the clinic: how many appointments are confirmed today, how many requests for today are still waiting for staff, and how many of those have not started yet. API: `today` in `GET /staff/dashboard` (`confirmed`, `waiting`, `still_to_come`). Numbers only, no patient names.
- **Rules we added:** "today" is the clinic's own calendar day at each appointment's location (not UTC, so a 02:00 appointment is counted on the right day); cancelled appointments are not counted; only the signed-in staff member's own organization is counted; a login with no organization sees zeros.
- **Limits:** no list of today's appointments yet (the Appointments page has it); the "still to come" number compares with the server's clock; checked by 8 tests, with each rule broken on purpose to make sure a test fails, plus type check and build, but not clicked through in a browser.

### DEV-074: refused checks by person and by day on the Compliance page (ADD)

- **What:** the staff Compliance page now starts with two small tables for the last 7 days: **who was refused most** (how many refused checks, out of how many checks that person made) and **refused checks per day** (every day listed, quiet days show zero). It helps a compliance officer notice someone repeatedly trying something they may not do. API: `refused` in `GET /staff/compliance`; numbers only, no patient and no reason text.
- **Rules we added:** only the signed-in organization's own checks are counted; days are UTC days with today as the last row; the 7-day window starts at midnight UTC six days ago; the list shows at most 10 people and only people who were refused at least once; people appear by their login (as everywhere else for staff). Only staff who may read evidence can see it (a patient is refused).
- **Limits:** the window is fixed at 7 days on the screen (the server accepts 1 to 31); no click-through from a person to their checks; the existing 50-row decision table below is unchanged; checked by 15 tests with every rule broken on purpose to make sure a test fails, plus type check and build, but not clicked through in a browser.

### DEV-075: remove one single free time (ADD)

- **What:** DEV-071 could only remove free times by a range of days. On the staff Services page, pressing **Add times** on a service now also lists its **next 15 free times**, each with a **Remove** button, for a single cancelled slot or a doctor who cannot do one hour. API: `POST /slots/<id>/withdraw`.
- **Rules we added:** a time that has a booking (waiting or confirmed), that was already removed, or that has already started is refused with a conflict and nothing changes; a time whose booking was cancelled counts as free again and can be removed; the removed time can be put back by creating it again (DEV-071); one audit entry per removal (refusals leave none); only staff with the catalog-write right at that clinic can do it, and another customer's staff get "not found".
- **Limits:** only the next 15 times are listed (use the range form for more); nobody is told when a time they were looking at disappears; checked by 13 tests (each rule broken on purpose; the customer-scope filter in the service cannot be tested separately because the database's row-level security already blocks it), type check and build, but not clicked through in a browser.

### DEV-076: missed visits by doctor and busiest days of the week in Reports (ADD)

- **What:** the staff Reports page has two new tables. **Missed visits by doctor:** for each doctor, visits that already happened and were recorded as attended or missed, how many are not recorded yet, and the share missed. **Busiest days of the week:** appointments in the period, Monday to Sunday, by the clinic's own day. Both are in the CSV download too. API: `by_doctor` and `by_weekday` inside `bookings` of `GET /staff/reports`.
- **Rules we added:** only confirmed visits whose time has passed count as visits (waiting, cancelled and future ones do not); the missed share is missed divided by (attended + missed), so visits nobody recorded yet do not make a doctor look better or worse, and it is empty, not 0%, when nothing was recorded; doctors are listed busiest first, shown by login name; the weekday table counts waiting and confirmed appointments whose time falls in the period (by the appointment date, not by when it was booked) on each location's own clock, and leaves cancelled ones out; other clinics are never counted.
- **Limits:** one doctor with very few visits can show a dramatic share, so read it together with the counts; the weekday table counts at most 5,000 appointments; no filter by doctor or service yet; checked by 13 tests (each rule broken on purpose to make sure a test fails), type check and build, but not clicked through in a browser.

### DEV-077: platform Releases log (ADD)

- **What:** the platform app's **Releases** page was a placeholder. It is now a hand-written log of what went live and when: version, date, one-line summary and optional details. Zoiko support staff can add an entry; support and safety staff can read the log. API: `GET` and `POST /platform/releases`. New table `trust_releasenote` (migration `trust.0008`, with row-level security).
- **Rules we added:** it is a record only and deploys nothing; entries are add-only (a wrong entry is answered by a new one, never edited or deleted, and the app database role is not granted UPDATE or DELETE); a version can be recorded once per platform (stray spaces are trimmed first, so "1.0" and " 1.0 " clash); version up to 40 characters, summary up to 200, details up to 2,000; control characters are refused, and line breaks are allowed in the details only; the date may be today or earlier, with one day of slack for time zones; newest release date first, then newest entry; reading needs `read:platform` (support R11 and safety R12), adding needs `write:platform` (support only); a customer's own staff, even with a support role, are refused because the account must be in the platform tenant; each entry writes one audit entry (refusals write none) and each read leaves its normal access-decision record.
- **Limits:** this is "release evidence" in the weakest sense: nobody checks the entries against what was really deployed, and there is no rollout control, approval or rollback (the menu text said "a later phase" and that is still true for those); the list shows the newest 100; no search; the platform Incidents and Settings pages are still placeholders; checked by 34 tests (each rule broken on purpose to make sure a test fails), type check, build and a migration drift check, but not clicked through in a browser.

### DEV-078: platform Incidents log (ADD)

- **What:** the platform app's **Incidents** page was a placeholder. It is now a hand-written log of what went wrong and how it ended: title, severity (low, medium, high), the date it happened and optional details. An incident starts **open** and can be **closed once** with a note on how it ended. API: `GET` and `POST /platform/incidents`, `POST /platform/incidents/<id>/resolve`. New table `trust_incident` (migration `trust.0009`, with row-level security).
- **Rules we added:** it is a record only: it raises no alarm and fixes nothing; the three severity labels are **provisional** because the real scale is undecided (DEV-014), and they can be replaced later without losing entries; an entry is never deleted and is changed only by being closed, which sets the status, the note, the closing date and who closed it; the closing date is the server's today, never typed; a closed incident cannot be closed again (the first note stays); the title and severity cannot be changed; title up to 120 characters, details up to 2,000, closing note up to 1,000; control characters are refused and line breaks are allowed in details and notes only; the date may be today or earlier with one day of slack for time zones; open incidents are listed first, then the newest date, then the newest entry; reading needs `read:platform` (support R11 and safety R12), adding and closing need `write:platform` (support only); a customer's own staff, even with a support role, are refused; each record and each closing writes one audit entry (refusals write none).
- **Limits:** the text is free and **cannot be checked for patient details**; the screen warns against it, but it relies on the person writing it; no link to the audit log entry, no owner or follow-up tasks, no reopening, no notification to anyone, and no link with the real severity scale or any reporting duty (decision 14 and the legal questions stay open); the list shows the newest 100; no search; checked by 51 tests (each rule broken on purpose to make sure a test fails), type check, build and a migration drift check, but not clicked through in a browser.

### DEV-079: platform Settings: open or close a customer's patient sign-up (ADD)

- **What:** the platform app's **Settings** page was a placeholder. It now lists every customer with whether patient self-sign-up is **open** or **closed**, and support staff can switch it, with a "Yes, open it" or "Yes, close it" confirmation. Until now only the development console could do this, with no access check. API: `POST /platform/customers/<id>/sign-up` with `{"enabled": true|false}`.
- **Rules we added:** needs the right to write the platform (support R11); safety officers and other platform roles can look but not change; a customer's own staff are refused even with a support role; `enabled` must be a real true or false (the words "true", "yes", 1 and so on are refused, nothing changes); the platform's own tenant has no patient sign-up and is refused; an unknown customer is "not found"; setting the value it already has changes nothing and writes no audit entry; a real change is written to the audit chain of the customer (who made it) and of the platform (which customer, and open or closed); closing sign-up does not remove or lock accounts that already exist; new customers still start closed (DEV-040).
- **Limits:** this is the only setting on the page; suspending a customer is still not built and should need two people's approval; changing the sign-up setting needs one person's confirmation click, not two; there is no per-customer limit on how many accounts open sign-up can create beyond the existing sign-up rate limit; checked by 26 tests (each of 12 rules broken on purpose to make sure a test fails; one weak test was strengthened), type check, build and a migration drift check, but not clicked through in a browser.

### DEV-080: two-person approval to suspend or reinstate a customer (ADD)

- **What:** the docs say tenant-level actions should take two people's approval (DEV-040 and the platform console notes). The platform Settings page now has **Suspend or reinstate a customer**: one support person asks, with a reason; a DIFFERENT support person approves, which applies it at once, or rejects it with an optional note; the person who asked can only take their own request back. A suspended customer cannot sign in and its open sessions stop working (the sign-in and token checks already required an active customer), and reinstating restores the same accounts. API: `GET /platform/suspensions`, `POST /platform/customers/<id>/suspension`, `POST /platform/suspensions/<id>/approve|reject|cancel`. New table `trust_suspension` (migration `trust.0010`, row-level security, never deleted).
- **Rules we added:** only support (R11) may ask, approve, reject or cancel; the safety officer (R12) can read the list; nobody can decide their own request; one request can wait for a customer at a time; suspending needs an active customer and reinstating a suspended one, checked when asking AND again when approving (a request that no longer fits stays waiting and can be rejected); the platform's own tenant can never be suspended and an ended customer cannot be touched; the reason is required (up to 500 characters, one line); the note is optional (up to 300); every step writes one audit entry in the platform's chain, and an applied change also writes one in the customer's chain naming who approved it; refusals write nothing.
- **Limits:** "different person" means a different login, not a different employee; the approver must hold the support role, so a safety officer cannot approve (open question 26); nothing notifies the customer or the other support person; a suspension request has no expiry; the status change and the customer's own audit entry are two separate database steps, so a failure between them would leave the status changed without the customer-side entry (the platform-side entry is written together with the status); suspended customers' data is not hidden from Zoiko staff; checked by 50 tests (each of 27 rules broken on purpose to make sure a test fails; two weak tests were strengthened), type check, build and a migration drift check, but not clicked through in a browser.

### DEV-081: booking history, the design's `booking_event` (ADD)

- **What:** the design (docs/schema 03, section B) lists `scheduling.booking_event` as a first-phase table: an append-only record of every step of a booking. Until now we only had the booking's current state plus the general audit log. Every step is now written to a new table `scheduling_bookingevent` (migration `scheduling.0008`, row-level security) in the SAME transaction as the step itself: **requested, confirmed, cancelled** (with the reason code), **moved** (written on both the old and the new booking), **attended / did not attend** (a correction is a new step) and **reminder sent**. Each step carries the digest of the one before it, so a changed, missing or swapped step is detected. Patients get a **History** button on each appointment and staff a **History** button in the Appointments table; both call `GET /bookings/<id>/history`.
- **Rules we added:** the database refuses UPDATE and DELETE on the table, even for the table owner (a trigger, the same approach as the audit log), and the application role is only granted SELECT and INSERT; a booking can have only one step in each place of its chain (two writers racing get a conflict, not a fork); a step that changes nothing (confirming twice, cancelling twice, same attendance twice) writes nothing; a refused action writes nothing; a patient sees the steps as "You or your family", "The clinic" or "Automatic" and never which staff member acted, while staff see which login acted on the clinic side but only "The patient or family" for the patient side, never a name; reading needs the same right as reading the booking, so a doctor with no link to the patient, or any other customer, is refused; the answer says whether the chain still checks out, and the screens warn when it does not.
- **Where we differ from the design (for review):** the design's row (standard column set B) has a tenant-wide chain, an event id, a schema version, an actor authority reference, a policy decision reference, an evidence reference, a receipt type and a causation id. We chain per booking (so two bookings never wait for each other), keep the actor, the side (`source`, our version of "authoritative source"), the reason code and the related booking, and leave the rest out. The design's separate booking intent, partner booking, hold and operation tables are still not built: a booking is one row. The design's 16 internal booking states are still our three (requested, confirmed, cancelled).
- **Limits:** bookings made before today have **no history** and say so (nothing was invented for them); the chain detects a changed, removed or swapped step but cannot detect the newest steps being cut off, because nothing outside the chain records how many there should be (the general audit log still has them); the digest and the chain-link check each back up the other, so removing just one of them changes nothing; the history is about this booking only (a move is two linked histories, shown separately); nothing is exported or searchable across bookings; checked by 25 tests (41 rules broken on purpose to make sure a test fails; two real gaps found and closed, plus four pairs of checks that cover for each other), 193 related tests, type check, build and a migration drift check, but the screens were not clicked through in a browser.

### DEV-082: work queue history, the design's `workflow_transition` (ADD)

- **What:** the design (docs/schema 03, section D) lists `workflow.workflow_transition` as a first-phase table: the permanent record of every move of a task. Our work queue (DEV-064) kept only an item's current state. Every step of a work item is now written to the new table `workflow_workitemevent` (migration `workflow.0002`, row-level security) in the same transaction as the change: **opened** (work arrived), **taken** by a named person, **given back**, **done** and **no longer needed**. The staff Work queue has a **History** button on each row showing who did what and when, oldest first. API: `GET /staff/work/<id>/history`. The chaining logic is now a small shared helper (`foundation/chain.py`), tested on its own.
- **Rules we added:** the database refuses UPDATE and DELETE on the table, even for the table owner (a trigger, as for the audit log and the booking history), and the application role is only granted SELECT and INSERT; each step carries the digest of the one before it, so a changed, missing or swapped step is detected, and the screen warns when the check fails; a step that changes nothing (taking an item you already hold, opening or closing the same work twice, an event delivered twice) writes nothing, and a refused action writes nothing; closing by an event is recorded as "Automatic" (no person closed it), while taking and giving back name the staff login; the history holds only references and kinds of work, never the patient, the booking or the thread (tested); only staff of the clinic that owns the item may read it, with the same right as the work queue itself, and the read leaves its normal decision record.
- **Limits:** items opened before today have no history and say so (nothing was invented); the chain detects a changed, removed or swapped step but cannot detect the newest steps being cut off; the screen only reaches items that are still open (the API also serves closed ones by id); who closed the work in the real world (the person who confirmed the booking, for instance) is not recorded, because the event that closes an item does not carry the actor; the booking history (DEV-081) still has its own copy of the chaining code and should move onto the shared helper; there is no history for referrals or message threads themselves; checked by 25 tests (34 rules broken on purpose to make sure a test fails, with 4 gaps closed and 2 pairs of checks that cover for each other), 144 related tests, type check, build and a migration drift check, but the screen was not clicked through in a browser.

### DEV-083: the app refuses to start on a database login that skips row-level security (ADD)

- **What:** DEV-018 made PostgreSQL row-level security the second fence between customers, and recorded the risk that if the app were ever deployed on a superuser or owner login, "RLS silently does nothing", with a test that only documents it. Nothing stopped that deployment. Now the web server and the worker check, as they start, which database login they are running as. If it is a **superuser** or has the **BYPASSRLS** attribute, then with `DEBUG` off they **refuse to start** with a plain message saying what to fix; in development (`DEBUG` on, which is how the Docker setup runs, on one superuser login) they only **log a warning**. New file `foundation/dbrole.py`; called from `config/wsgi.py`, `config/asgi.py` and the `relay_outbox` worker.
- **Rules we added:** the check uses the login in force (`current_user`), so a role switched to with `SET ROLE` is judged as that role; migrations are NOT guarded (they run as a separate owner role, as DEV-018 says); the only way to turn the refusal off is the setting `REQUIRE_RESTRICTED_DB_ROLE`, which is `True` in the base settings and `False` only in the test settings (the test database user is a superuser); there is no environment variable or flag to bypass it in a real deployment; if the database is not reachable when the worker starts, it retries (as it already did) and asks again, instead of treating the outage as a refusal.
- **Checked against the real stack:** started with the base settings (`DEBUG` off) against the real superuser login, both the web entry point and the worker refused with the message; in the Docker development setup the backend and the worker both start and log the warning once.
- **Limits:** it checks the two attributes that bypass row-level security, not whether the login also owns the tables (owners are covered by the `FORCE ROW LEVEL SECURITY` that every table gets, DEV-018); it runs once at start, so changing the role's attributes while the server is up is not noticed; the deployment setup (creating the two roles and the connection settings for each) is still not written, so a real deployment today would simply refuse to start until someone does it; checked by 19 tests (15 rules broken on purpose, all caught), type check and lint.

### DEV-084: the application login's rights, in one list, with a setup script and guide (ADD)

- **What:** DEV-083 makes the app refuse to start on a login that skips row-level security, but nothing said what the restricted login should be allowed to do, how to create it, or how to prove it has exactly those rights. Now: **`foundation/dbgrants.py`** is the single list (audit, booking-history, work-history and release-log tables: read and add only; the delivery plumbing: also delete; every other table: read, add, change; Django's own tables: none; plus the outbox sequence). **`manage.py db_grants`** prints the SQL, applies it (`--apply`, as the owner) or compares it with what the login really has (`--check`, exit code 1 if anything differs). **`deploy/create_db_roles.sql`** creates the owner and app logins (neither superuser, neither `BYPASSRLS`). **`docs/DEPLOYMENT.md`** has the first-time steps and the every-release routine. The test setup now grants its restricted role from the same list, so the tests run with exactly the rights production gets.
- **Rules we added:** applying always starts from a clean slate (everything revoked, then the list granted, in one transaction), so a right added by hand is taken away and a failed apply changes nothing; a table added by a release has no rights for the app until `db_grants --apply` is run after `migrate` (fail closed: the app errors on it instead of quietly using it); role and table names are restricted to lower-case words before they go into SQL; the list is checked against the database itself: the tables that carry an "append-only" trigger must be exactly the add-only list, and every table with a `tenant_id` must be covered.
- **Found and fixed on the way:** the release log (DEV-077) was add-only only because the app login was never given UPDATE or DELETE; unlike the audit log, booking history and work history it had no database trigger, so an owner login could still change it. Migration `trust.0011` adds the trigger, with a test.
- **Rehearsed end to end** on a scratch PostgreSQL 16 database (then removed): script, migrate as owner, `--check` (105 rights missing) then `--apply` then `--check` (exactly as listed); as the app login the web entry point and the worker started, `migrate` was refused, two customers could each see only their own rows, nothing was visible with no customer selected, and editing audit rows, deleting, dropping or creating tables and truncating were refused.
- **Limits:** not tried on a managed cloud database (no true superuser there); passwords are shown on a command line in the guide for clarity; rotating passwords, backups and server moves are not written; an unexpected table the app needs but that is not one of our models would have no rights; checked by 31 tests (21 rules broken on purpose, all caught), type check, lint and the rehearsal above.

### DEV-085: the platform Overview shows the platform team's own open work (ADD)

- **What:** the platform Overview only looked at customers and system health. It now also shows what the platform team itself has open: how many **incidents** are still open (and how many of those are **high** severity, DEV-078), how many **suspension or reinstatement requests** are waiting for a second person (DEV-080), and the **latest release** (DEV-077). They appear in the "Needs attention" list (a high-severity open incident is "urgent", the rest "check"), each with an **Open** button to the right page, and as a "Latest release" card. API: a `work` block in `GET /platform/overview`.
- **Rules we added:** counts and a version only: no incident title or details, no suspension reason or customer, and no release summary or notes ever appear on the Overview (tested); the numbers are read from the signed-in login's own platform tenant, so one platform tenant never sees another's; they use the same permission as the rest of the Overview (support and safety staff can read; other roles and signed-out visitors cannot); closed incidents and finished (approved, rejected or taken-back) requests are not counted.
- **Limits:** the counts come from the newest 100 incidents and 100 requests (a platform with more than 100 open at once would under-count; far beyond today's use); a suspension request waiting for a second person is not marked as yours or someone else's here (the Settings page does that); no history or trend; checked by 10 tests (9 rules broken on purpose, one weak test strengthened and re-checked), type check, build and lint, but the screen was not clicked through in a browser.

### DEV-086: booking history moves onto the shared chain helper, with a digest version (CHANGE)

- **What:** DEV-081 (booking history) had its own copy of the chaining code, and DEV-082 (work history) used the shared helper in `foundation/chain.py`. Two copies of security code can drift apart. The booking history now uses the shared helper for every NEW row. Because the two layouts produce different digests, each booking-history row now records `digest_version`: rows written before this change are **version 1** (the first layout, kept only for checking them), new rows are **version 2** (the shared helper). The check reads each row's version and uses the matching layout, so a chain may mix both. Migration `scheduling.0009` adds the column; existing rows get version 1 without being rewritten (adding a column with a default does not trip the table's append-only trigger).
- **Rules we added:** the version has no default in the model, so a row written without one is refused instead of guessed; flipping a row's version label to make it pass fails the check (the digest no longer matches); an unknown version (0, 3, 99) fails; both digest layouts are pinned to fixed known values in tests, and the tests say that a change there needs a NEW version number, never an edit; `verify_chain` takes either the usual parts or a function that says what each row's digest must be (exactly one of the two).
- **Facts:** the local development database held no booking-history rows at all (every booking in it predates DEV-081), so nothing local was at risk; the version protects any other copy of the database that has used the feature. The real migration was run in a test against a row written the old way: it became version 1 and still checked out (rolled back afterwards).
- **Limits:** the check still cannot detect the newest steps being cut off; the work history has only one layout so far and no version column (it can get one the same way if its layout ever changes); old rows stay on the old layout for good, so the old digest function must be kept as long as any such row may exist; checked by 16 new tests (13 rules broken on purpose, all caught) and 158 related tests, type check and lint, but the screens were not re-clicked in a browser.

### DEV-087: the work history says who closed the work in the real world (CHANGE)

- **What:** DEV-082 recorded who TOOK and GAVE BACK a work item, but when work closed (a booking confirmed, a referral decided, a message answered, a booking cancelled) the history said "Automatic", because the event that closes it carried no actor. The booking, referral and message events now say who acted, and the work history shows it: a clinic login's name, "The patient or family" when the patient side did it (for example by cancelling), and "Automatic" only when nothing human did.
- **Rules we added:** a clinic login's public id travels in the event; a **patient's id never does**: the event carries only the side ("patient"), and the history stores the word "patient", not an id (tested: the patient's person id and booking id never appear in a work history, and a patient-side event has no actor id); an event that names nobody (events queued before this change, or work closed by the system) still closes as "Automatic"; only references go in events, as before; the booking history, work history and event payload rules are unchanged otherwise.
- **Limits:** the work-queue screen (not the history) still lists only open items, so a closed item's history is reachable only by its id through the API; "the clinic" acting as a whole (a staff member acting on a patient's behalf, such as booking for them) is recorded as clinic side with that login, not as the patient; the opening of work stays "Automatic" ("Work arrived") because a patient's action opens it and we do not name them; checked by 34 work-history tests (22 rules broken on purpose, one gap closed and re-checked), 225 related tests, type check and lint, but the screen was not re-clicked in a browser.

### DEV-088: a release check refuses development-only settings in production (ADD)

- **What:** the development setup deliberately runs with an unsigned sign-in, short passwords, placeholder secrets, only-local host names and a catch-all development inbox. Nothing stopped those reaching a real server (open question 15). New `foundation/release_check.py` holds one list of them. `manage.py check --deploy` reports each as a numbered error (`zoiko.E001`...). With `DEBUG` off, the web servers (`wsgi.py`, `asgi.py`) and the worker (`relay_outbox`) call it as they start and **refuse to start** while any remains, in one message that lists all of them. The worker runs it before the database-login check (DEV-083).
- **What it checks:** `DEBUG`; `DEV_AUTH_STUB`; `PASSWORD_MIN_LENGTH` under 10; the secret key, database password and field-encryption keys containing a placeholder word (`dev-only`, `replace-me`, `replace-with`, `change-me`, `changeme`, `test-only`) or being empty; a secret key under 40 characters; `ALLOWED_HOSTS` empty, `*` or only local addresses; `ZOIKO_CELL_ID` starting `DEV-` or `TEST-`; email going to `localhost`, `mail`, `mailpit`, `mailhog` or port 1025. The placeholder words are the ones in the committed `.env.example`, so copying that file to a server unedited is caught (tested against its real values).
- **Rules we added:** nothing is checked with `DEBUG` on (development is expected to break all of them); the only switch is `REQUIRE_PRODUCTION_SETTINGS`, `True` in the base settings and `False` only in the test settings (which are placeholders on purpose); a missing database password counts as a placeholder (found while testing: it was being read as the text "None"); comparisons ignore upper and lower case.
- **Checked against the real environment:** with production-like settings on the current development environment, the web entry point, the worker and `check --deploy` each refused and listed six problems; a clean set of values reported none; the Docker development setup still starts normally.
- **Limits:** it checks values, not whether they are good: a long random-looking key that was pasted into a chat would pass; the field-encryption key cannot be recognised as a "development" key unless it contains a placeholder word (the developer's own local key does not, so the same key reused on a server would pass: decision 13 on key management is still open); the mail check treats any `localhost` mail server as development; Django's own deploy checks (HTTPS redirect, secure cookies) are not configured or required, because the apps use bearer tokens and TLS is decided at hosting (DEV-016); checked by 73 tests (41 rules broken on purpose: 40 caught, and the one left is harmless because an empty host list is reported by the "only local addresses" rule anyway; two weaknesses found and fixed: a missing database password was read as the text "None", and the placeholder-word test took its list from the code it was testing), type check and lint.

### DEV-089: the Work queue can show recently closed work (ADD)

- **What:** DEV-082 and DEV-087 noted that closed work disappeared from the Work queue, so its history could not be reached from the screen. The Work queue now has a choice "closed in the last 14 days": the work the clinic closed, newest first, with when it closed and the result (Done, or No longer needed), and a **History** button on each row. API: `GET /staff/work?closed=<days>` (1 to 30). The dashboard's "items are running late" alert also gained an **Open the work queue** button.
- **Rules we added:** the closed list carries exactly the fields the open list does (the booking, referral or thread is only the pointer "subject" that has always been there; a test pins the field set so a new field that could carry patient information would fail), plus the status and the closing time; the days must be a whole number from 1 to 30, anything else is refused with nothing returned; the service itself keeps the number in range (0 or negative acts as 1 day, more than 30 acts as 30); only the signed-in clinic's own work is listed; the same staff-only right as the open list, with a decision record for each read; `mine` and `unassigned` are ignored when asking for closed work; a new open item for the same thing (the patient writes again) is open while the old one stays in the closed list.
- **Limits:** the screen looks back a fixed 14 days (the API takes up to 30); at most 200 items are listed (the newest); the list does not say who closed each item (open the history for that); no search or paging; checked by 34 tests (25 rules broken on purpose: 23 caught, and two harmless: open work has no closing time so it was already excluded, and a second tenant filter that the organization filter already covers; two real gaps in the day limits were found and closed), 107 related tests, type check, lint and a build, but the screen was not clicked through in a browser.

### DEV-090: "Download my data" includes each appointment's steps (FIX)

- **What:** the patient export says "everything here is information you can already see in the app", but the History button on each appointment (DEV-081) was not in it. The export now has an `appointment_history` section: one entry per appointment, in the same order as the appointments, each with its steps (requested, confirmed, cancelled with the reason, moved, attended or missed, reminded) and whether the record still checks out. It is built by the same code as the History button, so a patient sees the same wording ("You or your family", "The clinic", "Automatic") and never which staff member acted; the export and the button are tested to give identical content.
- **Rules we added:** appointments made before steps were recorded have an entry with an empty list (nothing is invented); an appointment whose steps cannot be read is listed as `available: false` instead of being left out or stopping the export; if the whole appointments section is unavailable, so is its history; the file format name stays `zoiko-access-export-1` (a section was added, nothing changed or removed, so existing readers of the file are not affected).
- **Also:** the Privacy page's description of the download now mentions the appointment steps. While doing this the developer checked the privacy promises written on the screens against the code: appointments and patients listed by staff are recorded per patient in the patient's own access list; insurance numbers, names, birth dates, phones and messages are stored encrypted; every profile save is audited; staff screens never show a patient's email. All held; nothing else needed changing.
- **Limits:** only the patient's own appointments (and those of people they may act for) are exported, as before; the work-queue histories are clinic records and are not in a patient's export; the file still holds only what the app shows, so internal digests and staff logins are not included; checked by 10 new export tests (9 rules broken on purpose: 7 caught at once, the 2 "cannot be read" branches caught after two direct tests were added), type check and lint, but not re-run in a browser.

### DEV-091: the Reports page says its days are UTC days (FIX, wording only)

- **What:** an audit of the staff Reports page against how each number is computed found one mismatch between what a reader would assume and what happens. "Bookings made each day" and the report period count days from midnight to midnight **UTC**, while "Busiest days of the week" uses each clinic's own clock. For a clinic east of UTC (for example India, UTC+5:30) a booking made at 02:00 local time is counted on the previous day's bar. The page and the CSV now say so: the heading note, the card note and a "Days run" row in the CSV.
- **Why wording and not the counting:** counting by the clinic's own day needs a clinic time zone per customer (a customer can have sites in several zones) and a window that follows it; done carelessly it would drop or move bookings at the edges of the period, so the totals would no longer add up. That is a bigger change with its own tests and is left as a known limit.
- **Audited and found correct:** the attendance rate is attended divided by attended plus missed and says "of N recorded visits"; "Bookings made" equals the sum of the three statuses; "Time to confirm" is the middle value and says so; the stated length limits (messages 2,000 characters, names 2 to 80, the platform forms) and the "5 failed sign-ins in 24 hours" warning all match the code.
- **Limits:** the daily bars and the period still follow UTC days; counting by clinic day is not built; no behaviour changed, so no new tests (the staff app builds; lint and types unaffected).

### DEV-092: browser tests (robots) that click through the real apps (ADD, development only)

- **What:** `frontend/e2e` holds Playwright tests that open the real apps in a headless browser and act like a person: Robot 1 a patient books a free time and sees "Waiting for the clinic"; Robot 2 clinic staff confirm it and the patient then sees "Confirmed"; Robot 3 the doctor sees a booking only after the clinic confirms it; Robot 4 a patient moves an appointment, reads its History, then cancels with a reason; Robot 5 one support person asks to suspend the test clinic, a different one approves, the clinic's staff are refused, and the same two-person rule reinstates it (it also repairs a clinic left suspended by a crashed run).
- **Robot 6 (every page loads):** signs in to each app and opens every menu page (about 45 pages in all); fails on the "Something went wrong" screen, a browser error or a server 5xx. It checks that pages load, not that the numbers on them are right, so it does not replace a human click-through (backlog A8). Checked by making one patient page throw: the robot failed; restored, it passed.
- **Setup:** the stack and the four apps must be running (ports 5173 to 5176); `python scripts/seed_e2e.py` creates a separate "E2E Clinic" so the demo data is never touched; each robot adds its own free times on a random far-future day and cancels what it booked, so runs can repeat (cancelled cards from earlier runs stay in the patient's list; the robots allow for that). Run: `cd frontend/e2e && npx playwright test`.
- **Checked by breaking it:** changing the staff word "Confirmed" made Robot 2 fail; skipping the clinic's confirmation made Robot 3 fail; restoring each made them pass. Robot 5 was not broken on purpose.
- **Limits:** needs a running stack, so it is not part of the backend test run and nothing runs it automatically yet (no CI); the robots use screen words, so a wording change means updating them; Chromium only.

### DEV-093: AI governance foundation, switched off by default (ADD)

- **What:** the `ai` module (`backend/modules/ai`) builds the rules the docs set for AI (file 05 section G), not any real AI model. A feature runs only with an unexpired AUTHORIZED permit (a SHADOW permit allows a dry run that acts on nothing); with none it is refused. A permit moves along the docs' path (PROPOSED to AUTHORIZED, then SUSPENDED, CHANGE_REVIEW, RETIRED) and steps cannot be skipped. Authorizing needs two people other than the creator, and an expiry of at most a year. Tools are whitelist-only; `order_medication` and `release_critical_result` can never be on a list. A write the AI proposes waits for a named human who is not the proposer (two people where the permit says so). Prompt and answer text is never stored, only fingerprints; the request, answer-evidence and permit-history tables are append-only in the database; every step is audited and tenant-scoped (row-level security).
- **The one "agent":** `message.reply_draft` (lane A, admin assist) returns a fixed template that never repeats the input and goes to human review. No outside model, no network.
- **Choices I made where the docs are silent (please confirm):** a change review leads to validation or, if approved as not material, back to authorized (corrected in DEV-104: GHE-23 states this); features at level A3 or lanes C and D cannot be authorized at all (no regulatory qualification exists here); a clinical-content feature needs a named clinical owner; two sign-offs rather than the four named teams (Legal, Clinical, QA, SRE) because roles for them do not exist yet.
- **Not built, needs the lead:** who may create and authorize permits (no role or screen exists, so nothing can call this over the web yet); any real model provider (cost, contract, region, privacy); evaluation, drift monitoring and safety-event tables; the executor that carries out an approved write. Until then AI stays off.
- **Found in review and fixed:** an approval could still be given after its permit was suspended or had expired; approving now needs a live permit (refusing is always allowed). One more test covers it.
- **Also fixed:** two permits could be authorized for one feature at once, so suspending the newer left an older one live. Authorizing now needs the feature to have no other authorized permit (retire or suspend the old one first).
- **Checked:** 31 tests (one pins the forbidden list); six rules broken one at a time, five caught at once, and one weak test and one unreachable condition found and fixed; ruff, mypy, import rules and migrations clean; grants test corrected for append-only tables.

### DEV-094: staff screen for AI permits, with a temporary access rule (ADD)

- **What:** the staff console has an "AI permits" page (administrators only) and four staff endpoints (`staff/ai/permits`, `.../sign`, `.../advance`). An administrator proposes a permit (model and prompt are kept only as fingerprints), moves it along the approved path, and retires or suspends it with a written reason. To authorize, two administrators other than the proposer must sign it off first; then the authorize step sets how many days it is valid (1 to 365). A new rule in the module (`sign_off`) records each signature once, only while the permit is in release review.
- **Temporary rule (please confirm or replace):** only an organization administrator (R13) may use it. Note it is tenant-wide: permits belong to the whole customer, so an administrator of any one site can manage them for all sites (found in review, DEV-102). Permits belong to one customer's own account, so Zoiko support staff (who sit in Zoiko's own account) cannot act on them; the choice offered earlier ("only Zoiko support approves") is not possible without a way for support to act inside a customer, which has privacy consequences and needs the lead's decision (backlog B14).
- **Still switched off:** nothing can run until a permit is authorized, and the only feature that exists is the fixed reply template. The screen has no way to approve an AI-proposed action (no executor exists), and no way to run anything.
- **Checked:** 14 new endpoint tests plus the 31 module tests pass; five rules were broken one at a time and four were caught at once (the fifth, a duplicate limit on the days field, is also enforced inside the module, so removing the early check changes nothing); ruff, mypy, import rules clean; the staff app type-checks and builds; browser robot 7 passes and robot 6 now also opens the new page. **Full backend run on 2026-11-05 before this screen: 1370 passed, 1 skipped.**
- **Limits:** the page lists at most 200 permits; wording is first-draft; no screen for the AI's request log yet.

### DEV-095: verified doctor names, with a temporary rule (ADD)

- **What:** a doctor chooses their own display name and nobody had checked it. A clinic administrator can now record that they checked a doctor's current name, say on the licence register, with a short note of what they saw (`trust.NameCheck`, migration trust 0012, row-level security on). The Providers page shows each doctor's state (Not checked, Verified, Name changed: check again, Check withdrawn). Patients see a small "Verified" mark next to the doctor on free times, in the booking confirmation and in their appointments.
- **A check belongs to one name:** the check stores a fingerprint of the name it covered. If the doctor changes or removes their name, the mark disappears at once and stays gone until an administrator checks the new name. Withdrawing a check needs a written reason, and a fresh check after a withdrawal is allowed. Every check and withdrawal is in the audit log.
- **Temporary rule (please confirm or replace):** one organization administrator (R13) may check any doctor at their own organization, but never themselves (and never a doctor of another site). Open question 25 is still the real decision: who verifies, whether two people are needed (like suspensions), and what proof counts.
- **The doctor sees their own state (added the same day):** the doctor app's My account page has an "Is my name checked?" card (Not checked, Verified, Check ended after a name change, Check withdrawn with the reason). The administrator's private note is never sent to the doctor. One more test covers it; making the note leak made it fail.
- **Not built:** a public directory of doctors, qualifications or licence numbers as fields (only a free-text note, which must not hold patient details), and expiry dates for checks.
- **Checked:** 21 new tests; seven rules were broken one at a time and six were caught at once (the seventh showed a missing test for a doctor of another site, which I added and then confirmed catches it); two older tests that compared a doctor's details exactly were updated for the new `verified` field; ruff, mypy and import rules clean; the staff and patient apps type-check and build; browser robot 8 passes, and hiding the patient mark made it fail.
- **Limits:** the Verified mark means "an administrator says they checked", not that Zoiko verified it independently; the note is free text.

### DEV-096: the patient decides whether clinic staff see their insurance (ADD, a behaviour change)

- **What:** a patient (or someone acting for them) can choose "Let the clinic's staff see my insurance details" on their Insurance page. The choice is stored per patient (`coverage.InsuranceSharing`, coverage migration 0002, row-level security on) and every change is audited. **The default is NOT shared.**
- **Behaviour change you should know about:** before this, the front desk could read any patient's insurance. Now they get an empty list and a notice ("this patient has not chosen to share ... ") until the patient shares. The patient and anyone acting for them always see their own. The front desk can still RECORD insurance a patient hands over (and remove it using the id from the answer), but cannot read it back unless it is shared. One older test was changed to match (the front desk test now has the patient share first).
- **Why this default:** it is the cautious one. Your lead may decide the opposite (share by default, patient can switch off), or that staff need it for billing; billing is not built (B3), so nothing breaks today.
- **Not built:** a general consent record for other data (appointment history, messages, referrals), consent for guardians' own views, a "break glass" for emergencies, expiry of a choice, and any per-staff-role setting (it is all staff of the clinic).
- **Found by the tests and fixed:** the front desk could set the patient's sharing choice (it may write insurance for patients, and the same permission covered the choice), which would let staff grant themselves access. Now only the patient, or someone acting for them, can choose.
- **Checked:** 14 new tests; seven rules broken one at a time and all seven caught; one older coverage test changed (the patient shares first) and one older providers test updated for the doctor name-check field (found by the full run); ruff, mypy, import rules and migrations clean; both apps type-check and build; 164 surrounding tests pass; browser robot 9 passes and hiding the staff notice made it fail. **Full backend run on 2026-11-06 (before the sharing code was added): 1404 passed, 1 skipped, 1 failed (the providers test above, now fixed).**

### DEV-097: "the next 7 days" on the staff Reports page (ADD)

- **What:** a card on Reports showing, for each of the next seven days, the appointments booked so far and what that weekday usually has (a plain average of the last up to eight weeks, by the clinic's own day, empty days counted as zero). A day with at least three bookings and 25% more than usual is marked "busier than usual". Counts only: no patient, name or message appears.
- **Free times left (added after):** each day also shows how many free times are still open (a day with none is marked "none left"), so staff can see which days are nearly full. Checked by one run of the forecast tests (5 passed).
- **What it is NOT:** not a trained model and not machine learning. It is a simple average, so it ignores holidays, seasons and one-off events, and the page says so. With under two weeks of history it shows only the booked counts and says it cannot yet say what a usual day looks like. It needs no AI permit because nothing learns and nothing is stored.
- **Limits:** the "usual" figure counts requested and confirmed appointments (cancelled ones are left out); history is read from at most 20,000 bookings; a clinic with several sites in different time zones is counted by each appointment's own zone.
- **Checked (kept small, per the request not to rerun tests):** 5 new tests run once, and the reports tests (24 passed in that run); one rule broken (average replaced by a sum) and caught; ruff, mypy and import rules clean; the staff app type-checks and builds. The whole robot set and the full backend suite were NOT rerun for this change.

### DEV-098: automated accessibility scan, and the contrast fixes it found (ADD + FIX)

- **Why:** the Product Orientation document (section 12, item 06, and the definition of done in section 13) says the first deliverable's user screens must be tested for accessibility, with WCAG 2.2 AA as the target. We had no accessibility test at all.
- **What:** browser robot 10 opens every page of all four apps (and the four sign-in pages) and runs the axe-core rules for WCAG 2.0, 2.1 and 2.2 level A and AA. It fails on any serious or critical finding and names the exact elements.
- **What it found and what was fixed:** (1) text contrast was just under the 4.5:1 minimum on every page of every app: muted grey text, green "ok" labels, the "soon" label on the active menu item, the red unread-count badge and the faded "not built yet" cards (changed `--muted` from #62718d to #5a6985, `--ok` from #138a4d to #0f7a43, the badge to the existing red `--bad`, the "soon" label on the active item to a darker backing, and the faded cards now use a dashed border instead of reduced opacity); (2) the patient app's "unread" dot had a label but no role (added `role="img"`). After the fixes all five scans pass.
- **What this does NOT prove:** automated rules catch only part of the problems (roughly a third). It scans each page in its first, default state: not open forms, error messages, pop-ups, the dark colour scheme, zoom or narrow windows, keyboard-only use, or a screen reader. Those still need a person (added to `docs/CLICK-THROUGH.md`). Dark-mode colours were not changed or scanned.
- **Checked:** the scan failed on the real problems before the fixes (so it can fail), and passes after; the patient app type-checks. Other robots were not rerun for the colour changes.

### DEV-099: the five product prohibitions as named tests (ADD)

- **Why:** the Product Orientation document (section 12) lists five things the product must never do and asks for them "in test form". `backend/tests/test_prohibitions.py` has one named test for each, written against the real web interface and rules.
- **The five:** (1) an employer never sees a health record because of employment or funding (an employer login is refused every page that could show a booking, referral, patient or insurance, and cannot confirm a booking); (2) a slot is never confirmed unless the provider confirms it (the patient, an employer and a doctor are all refused, the patient's own list says "requested" until the clinic confirms); (3) a critical result is never marked reviewed from a message or an opened screen; (4) protected information does not cross cells or customers just because someone has an account (a different cell is refused, and another customer's staff see none of this customer's data); (5) clinical AI cannot be switched on by a general setting (no AI runs without an authorized permit whether debug is on or off, and a clinical-decision feature cannot be authorized at all).
- **Prohibition 3 is only a tripwire:** results are not built (backlog B1), so there is nothing to mark reviewed. The test fails the day any route mentioning "result" or "critical" appears, so it must then be replaced by the real rule.
- **Checked (small, as asked):** the five tests ran once and passed. Two bad changes were tried: letting a patient confirm their own booking (caught), and granting employers access while keeping the ban (still refused, as it should be) versus granting access and removing the ban (caught). Removing the ban alone changes nothing, because employers are also refused by default; that is defence in depth, and the policy tests cover the ban itself. Ruff is clean.
- **Not covered by these tests:** nothing about real regions or hosting (there is one cell); employers' aggregate billing view is allowed by design and is not tested here.

### DEV-100: backup-and-restore rehearsal with evidence (ADD)

- **Why:** the Product Orientation document (section 12, item 08, and the "Reliability" line of the definition of done) asks for recovery evidence. We had never restored a backup.
- **What:** `python scripts/recovery_drill.py` (development only; Docker must be up) takes a backup of the live database, restores it into a fresh scratch database, and checks: nothing changed during the backup; the restore had no errors; every table came back with the same number of rows; each customer's audit chain still verifies in the restored copy; and encrypted display names still decrypt with our keys. It writes `docs/evidence/recovery-drill-<date>.md`, removes the scratch database and the dump file, prints no passwords or settings, and exits non-zero on any failure.
- **First result (2026-11-06):** passed. 44 tables, 48,992 rows, 11 customers' audit chains (24,151 entries), backup 5.2 MB, backup 1.8 s, restore 3.3 s.
- **Checked by breaking it:** one audit row in the live development database was changed on purpose (with the append-only trigger switched off). The drill reported FAILED ("row content was changed") and exited 1. The row was then put back exactly as it was and the drill passed again (a bad restore cannot slip through).
- **What it does NOT prove:** a regional failover, a restore on different hardware or at production size, that backups run on a schedule, are kept somewhere safe and are themselves encrypted, or how long a real recovery would take. Those need the hosting decisions (DEV-013, DEV-016, backlog "production setup"). The word "recovery" in a release dossier should point to a drill at production size, not this one.
- **Limits:** the drill needs the database quiet for the few seconds it takes (it says so if rows changed); the audit chains are checked, but the booking and work-item history chains are covered only by the row counts.

### DEV-101: one launcher page with every local link and one-click demo sign-in (ADD, development only)

- **What:** `python scripts/dev_links.py` writes `dev-links.html` (ignored by git) and opens it: the four apps, the mail inbox, the developer console and the API check, each with a live green or red dot, and an "Open signed in" button for each demo account.
- **How the buttons work:** each sign-in page reads `?dev_org=&dev_login=&dev_pw=`, signs in once through the real sign-in, and removes the password from the address bar at once (`frontend/shared/src/devLogin.ts`). This only exists when an app runs through the Vite dev server: `import.meta.env.DEV` is false in a production build, and a production build of the staff and patient apps was checked to contain no such code.
- **Risks, stated plainly:** the launcher file holds the DEMO passwords from `docs/RUNNING-LOCALLY.md` and the E2E accounts. It is ignored by git and must never be shared. The links must never be used with a real person's password: the address, even for a second, can reach browser history, screen shares and logs. It signs in through the normal login, so a wrong or locked account still fails.
- **Checked (kept small):** browser robot 11 opens all 10 direct links and checks each lands signed in with the password gone from the address bar (11 passed in one run); the four apps type-check.
- **Limits:** the staff app's older `?tenant=&as=` shortcut still exists beside this one (it needs the unsigned dev token and is not used by the launcher).

### DEV-102: fixes from a read-through of the day's code (FIX)

A review of the day's changes, by reading only, found these. Fixed:
- **Removing an insurance leaked its details (privacy, DEV-096):** the "remove insurance" answer returned the insurer, plan, dates and last four digits to staff even when the patient had not shared it. Staff now get only the id and status; the patient, and staff for a shared insurance, still get the full answer. Three new tests.
- **Every "me" call decrypted every display name in the customer:** one person's name is now read on its own (`display_name_of`, and the name-check state for one person). Cheaper, same answers.
- **The forecast could call a day "usual" from almost no data:** a usual day now needs at least 10 past bookings as well as 14 days of history (`enough_history`, one unit test).
- **The direct-login link left the password in the address bar if someone was already signed in:** the apps now remove those parameters when a session exists (development only).
- **The recovery drill left its scratch database behind if it stopped halfway:** it now always cleans up.
Not fixed, by decision: **AI permits and name checks are managed by an administrator of ANY site and apply to the whole customer** (needs the lead: DEV-094, DEV-095; the register entries now say so); the doctor name-check note is free text and nothing can reliably tell whether it holds patient details.
- **Checked (once):** the 6 affected backend test files (111 passed), ruff and mypy clean, all four apps type-check, robots 9 and 11 run once. The full suite was not rerun.

### DEV-103: the hazard register, seeded from the specification (ADD)

- **Why:** the schema (file 05, `safety.hazard`) and its own note say safety tables are needed before any clinical capability is switched on, even in the first phases. We had an incident log but no hazard register, and the safety-officer login had nothing to decide.
- **What:** a new `safety` module (`backend/modules/safety`, migration safety 0001, row-level security on). The register is seeded, on first use, with the 20 product hazards H01 to H20 and the 16 AI hazards HAI-01 to HAI-16 from the schema, in two separate libraries. The platform app has a **Hazards** page. A safety officer **assesses** a hazard (severity, probability, how it was judged, the remaining risk). A **different** safety officer **verifies or rejects** it (a rejection needs a reason). Only a verified hazard can have its remaining risk **accepted**, by someone other than the assessor, and **never when the remaining risk is high**. Assessing again clears an earlier review. Retiring needs a reason and is final. Every step is in an append-only history (the database refuses edits and deletes) and in the audit log.
- **Not in the documents, so assumed (please confirm, INFERRED):** the scales (severity and probability 1 to 5; remaining risk low, medium or high); the rule that high remaining risk cannot be accepted; that all actions are done by safety officers (R12) only, with support (R11) able to read; and that "independent" means a different person (two safety officers are needed; `rao@zoiko.example` was added to the demo logins).
- **Not built from the same schema section:** `safety.control` (the controls that reduce each hazard), `intended_purpose_statement`, `qualification_dossier` and the other safety tables; linking a hazard to the code or tests that control it; review dates and expiry; a register per customer (this one is Zoiko's own, in the platform tenant).
- **Checked (kept small):** 20 new tests (51 with the grants tests) run once and passed; two rules broken once each (assessor reviews own work; high risk accepted) and both caught; ruff, mypy and import rules clean; the four apps type-check and the platform app builds; browser robot 12 passed twice (it is safe to repeat; it leaves H20 open with a browser-test note). The full suite and the other robots were not rerun.
- **Limit:** the seeded titles are short names from the schema; the longer descriptions, exposure paths and affected groups are for the safety officers to fill in. Nothing here is a clinical safety case, and no clinical person has reviewed these scales.

### DEV-104: conformance audit against the original documents, and what it fixed (FIX + CORRECTION)

- **What was done:** four independent read-only reviews of the code against the 27 original Word documents, then my own check of the main claims. The full findings, with spec references and who must decide, are in `docs/CONFORMANCE-AUDIT.md`. Nothing was run for the audit; it is a reading audit, not a security or clinical review.
- **Corrections to my own earlier entries:** (1) **DEV-093 was wrong** to say the documents are silent on where a change review leads: GHE-23 says CHANGE_REVIEW goes to VALIDATION if the change is material, or to AUTHORIZED if approved as not material. The code now follows that, old sign-offs are cleared when a change review starts, and fresh sign-offs are needed to approve it (2 new tests, plus the earlier AI tests all pass). (2) **DEV-014 was wrong** to imply none of the incident severity scales has definitions: GHE-20 defines SEV-0 to SEV-3 (still open: we use low, medium, high). (3) **DEV-095/DEV-096 wording:** the "Verified" mark and the "In force" label overclaimed; they now read "Name checked" and "Dates current" (the API field names are unchanged).
- **Fixed (spec clear, no decision needed):** AI model and prompt fingerprints are now compared with the permit (1 new test); roles R05, R06, R07 lose their blanket read of every patient; support loses read of message content (hard prohibition); referral acceptance, booking request, insurance, "recommended", compliance, messages and referral wording made honest; skip link, visible focus, reduced-motion and forced-colours rules in all four apps; stale comments corrected.
- **Not fixed and why:** seven privacy and safety gaps (staff see all patients of a customer; care links not tied to a site; guardian access has no scope; reschedule and cancel skip the spec's pending states; referral has no named owner; purpose is cosmetic; roles are not checked against customer type) each need a business decision or a data-model change. They are in the audit document with size and owner, and in the lead note.
- **Checked (kept small):** AI, policy, platform, referral and prohibition tests run once (the policy consistency test caught a contradiction I introduced and I removed it; then 64 passed); ruff and mypy clean; all four apps type-check and the staff and patient apps build; robots 1, 8 and the accessibility scan (7 tests) passed with the new wording. The full backend suite and the other robots were not rerun for this.

### DEV-105: employer and payer roles fit only employer and payer logins (TEMPORARY, from audit item 7)

- **What was done:** `assign_role` now refuses (policy denied) to give R08 (employer sponsor) to anyone but an employer login, R07 (payer) to anyone but a payer login, and any other role to an employer or payer login. This backs product prohibition 1 (nothing individual reaches an employer) without needing a table of roles per customer type.
- **Why this smaller rule:** the full table (which roles fit a clinic, payer, employer, partner or platform customer) is the lead's decision, and the existing tests and the developer console put such roles inside clinic-type customers on purpose, so a strict table would be a guess. This rule needs no guess: the actor kinds already exist.
- **Still open:** the customer-type table (audit item 7). Replace this check with it when the lead answers.
- **Checked:** one new test (clinic login refused R07 and R08; employer and payer logins refused clinic roles; the right pairs accepted); trust, auth, devconsole, team and onboarding tests run once (101 passed); lint and types clean. Note for running tests in the container: its environment forces the dev settings, so pass `--ds=config.settings.test`.

### DEV-106: a doctor's care link is tied to the clinic site (TEMPORARY, from audit item 2)

- **What was done:** a care link now records the site (organization) where the visit happened (`CareRelationship.organization_ref`, migration `0013`, written by hand: one added column with an empty default). A link with a site counts only while the doctor still holds a care role (R03 or R09) at that site; when the role ends or the doctor moves, the patients disappear at once, even inside the 30 days. This applies everywhere links are read: the access rule, "my patients" and the care team. Links made before this change have no site and keep working as before.
- **Kept as it was, still the lead's decision:** the 30-day tail after the visit (our own number; GHE-06 AT-20 gives none). It is now one named constant, `CARE_LINK_AFTER_VISIT`.
- **Checked:** with Docker on, the new test, the hand-written migration (`makemigrations --check` finds nothing to add), lint and types pass. Clinician, people, policy, referral and prohibition tests ran once: 65 passed, and the 5 failures were fixed. One new test was wrong (a doctor with no care role is refused with 403, not shown an empty list). Four policy tests failed because of DEV-105, which I had not run them against: their helper now makes employer and payer logins of the right kind, and builds the deliberate mixed-role case directly so the policy engine is still tested for it.

### DEV-107: clinic staff reach only patients connected to their own site (TEMPORARY, from audit item 1)

- **What was done:** a new table (`trust.PersonSite`, migration `0014`, with row-level security) records which patient is connected to which clinic site. A connection is made when the patient books, is referred there, joins its waiting list, writes to it, a family-member request goes to it, or a doctor there gets a care link. When a decision is about staff (an organization rule) and names a patient, the policy engine now also requires that connection at the staff member's own site; otherwise it answers "relationship not verified" (403). Migration `0015` connected every existing patient to the sites they already deal with, so nothing disappears for today's data.
- **The definition is my proposal, not the documents':** GHE-06 and the roles matrix say "minimal" without defining it. I chose "has a booking, referral, waiting-list entry, message, family request or care link at this site". Replace it with the lead's definition when it arrives (audit item 1). A patient who has only signed up, or only added insurance, is invisible to staff until they do one of those things on purpose.
- **Effects to know:** a closed record (for example a rejected family request) can no longer be reached by staff at all, so a second decision on it now answers 403 instead of 409; one messaging test needed the patient linked to the other site to keep testing the domain's own check.
- **Checked:** 5 new tests (`test_site_patients.py`) and a break-check (rule switched off: the first test fails; restored). Policy, people, clinician, staff API, scheduling, referral, waiting list, messaging, coverage sharing, reports, prohibitions, platform, grants, row-level security and family tests ran once (after fixing 28 tests that assumed staff could reach an unconnected patient; the fixes are in setup, never in what the rule allows). Robots 01, 02 and 09 passed. Lint, types and import rules are clean. The remaining test files were not run.

### DEV-108: a patient's cancel or move of a confirmed appointment waits for the clinic (TEMPORARY, from audit item 4)

- **What was done:** GHE-14 WF-13 and tests T-26 and T-27 say a confirmed appointment must not be released until the source acknowledges the cancel, and a failed reschedule must keep the original. The documents describe outside booking systems; here the clinic is the source. So: a patient (or guardian) who cancels a CONFIRMED appointment only asks (`pending_change = "cancel"`); it stays confirmed, on the doctor's schedule, with its time held, until clinic staff confirm the cancellation (staff use the same cancel action; the patient's reason is kept). A patient who moves a confirmed appointment makes a new request and the original stays (`pending_change = "rebook"`); when the clinic confirms the new one the original is let go and its time freed; if the clinic cancels the new request, or the patient withdraws it, the original just stops waiting. Moving a waiting request again still replaces it and keeps pointing at the original. New history steps: `cancel_requested`, `change_requested`, `change_withdrawn`.
- **Unchanged on purpose:** cancelling a request that was never confirmed is immediate; so is anything the clinic does itself (cancel, or its own move of a confirmed appointment); so is a cancel of an appointment that has already started.
- **My choices where the documents are silent (please confirm):** the clinic answers a cancel request by using the ordinary cancel action (no separate "acknowledge" step or deadline); a patient cannot take back a cancel request; only one change can wait at a time (a second one answers 409); there is no automatic expiry if the clinic never answers, and the original simply stays; no separate notice yet tells staff that a cancel was requested (it shows on their appointments list as "Patient asked to cancel").
- **Checked:** 12 new tests (`test_pending_changes.py`) and 12 existing tests updated where they assumed an immediate patient cancel or move; booking, reschedule, history, reminders, providers, waiting list, work queue and history, calendar, today, reports, clinician, staff API, scheduling, API and e-mail notice tests ran once and pass. Robots 01 to 04 pass (the cleanup helper now also lets the clinic answer). Lint, types and both app type-checks are clean. The patient and staff screens show the waiting state; the old line "your current time is released as soon as you choose a new one" is gone.

### DEV-109: referrals have a named owner and fallback, and acceptance is a doctor's (TEMPORARY, from audit item 5)

- **What was done:** GHE-14 WF-16/17 and tests T-38 to T-41 say: receipt is not acceptance; a qualified receiving clinician decides; with no answer the referral escalates to a named clinical owner and is never closed automatically; a decline leaves the obligation with the sender. Built: each clinic site has a **referral inbox** (`ReferralInbox`, migration `0002`, with row-level security) naming an **owner** and an optional **fallback**, both doctors (R03) at that site, set only by the clinic administrator (R13). Receiving staff (R04, R13) can only **mark a referral received** (`acknowledged_at`; the state stays "sent"). Only the named owner or the fallback can **accept, ask for more or decline**; reception staff and the administrator can no longer. The referral gives the owner and fallback a care link of the "referral" kind, tied to the site, so they can read the patient; it ends when the referral is declined, and for everyone but the acceptor when it is accepted. A decline leaves responsibility with the sender; an accept moves it to the accepting doctor. A referral unanswered for 24 hours is flagged **escalated** (shown to staff, the doctor and the fallback) and stays open. Changing the owner moves waiting referrals to the new one. Screens: staff "Who answers referrals" and "Mark received"; the doctor app gets a "Referrals for you to answer" list with Accept, Ask for more, Decline.
- **My choices where the documents are silent (please confirm):** one owner and at most one fallback per site; the 24 hours (our own number, like the work queue's); escalation only flags and shows, it does not message anyone or change who may answer (the fallback may answer at any time); with no owner named nobody can accept (strict, so a new clinic must name one first); the care link has no end date other than the decision. Not built: the inbox "needs clarification" thread and attachments, receiving-clinician signature evidence, a separate partner SLA policy, e-mail or notice to the fallback.
- **Effects to know:** a closed referral can no longer be reached by the doctor (a second decision answers 403, not 409); the dev "Demo Clinic" has no owner until its administrator names one on the Referrals page.
- **Checked:** 14 new tests (`test_referral_inbox.py`), and the referral, attention, work queue, work history and reports tests updated where a receptionist used to decide (now the named doctor does): 111 passed in one run. The tests found one real bug (the new "responsible" field was not saved on a decision), fixed. Lint, types, import rules, both app type-checks and robots 03 and 06 are clean.

### DEV-110: a guardian's access has scopes, and records stay closed (TEMPORARY, from audit item 3)

- **What was done:** GHE-06 section 06, screen W05 and test AT-18 say a proxy's scope is the minimum necessary, chosen per grant (appointments, messages, billing, records "BLOCK"), and a request outside the scope is denied field by field. Before, every approved guardian could read everything the guardian role lists. Now each grant carries `rights` (migration `0016`). Clinic staff **choose the scopes when they approve** (at least one; the screen starts with only "appointments" ticked; medical records are not on the list). The policy engine passes the kind of data being asked for and the trust module checks the grant lists it: booking and workflow need "appointments", messages need "messages", referrals need "referrals", insurance needs "insurance", and **diagnostics, medication and billing need "records", which cannot be granted at all yet**. The dependent's own name needs no scope. A guardian's own record is not affected. The guardian sees in words what they were allowed; staff see the scopes on the request.
- **My choices where the documents are silent (please confirm):** the four scopes and what each covers; "records" blocked for everyone until the lead defines market and evidence rules; the default tick of "appointments" only; existing grants were given every scope except records so nothing breaks today; the internal primitive `approve_proxy_grant` defaults to all four scopes for trusted callers (the screen never does). Not built: changing the scopes of an approved grant (revoke and ask again), field-level hiding inside a scope, age or capacity triggers (AT-16), proof evidence for the legal relationship (AT-15), and a guardian's view that previews what they can see.
- **Checked:** 7 new tests (`test_guardian_scope.py`); family, people and policy tests updated for the new approve input and run once: 75 passed. A break-check (scope passing switched off) made 3 of the new tests fail, then was restored. Lint, types, import rules, both app type-checks and robot 06 are clean.

### DEV-111: a person can state why they are acting, and "continuity of care" is read only (TEMPORARY, from audit item 6)

- **What was done:** GHE-06 asks every request to carry a purpose ("why") that is checked against the role. Before, the purpose came only from the role (a doctor was always "direct care"), nobody stated a reason, and "continuity of care" was never used. Now a request may carry `X-Zoiko-Purpose`. It is only a claim: the policy engine still refuses it unless a role the person holds may act under it (a patient claiming direct care, or reception staff claiming it, see nothing; a doctor claiming "operations" sees nothing). A malformed value is ignored. The purpose is recorded in every access decision and shows to the patient in words in "who looked at me" ("to keep your care going"). **"Continuity of care" is read only** (`READ_ONLY_PURPOSES`): under it a doctor can read earlier care but cannot refer, book or decide. The doctor app has a selector at the top ("To treat my patients" or "To follow up earlier care (read only)"); the choice is sent with every request and kept for the visit only.
- **My choices where the documents are silent (please confirm):** the two purposes a doctor can choose; that continuity is read only (the documents name the purposes but do not say what each allows); the default stays "direct care" when nothing is stated; the choice is per visit, not per patient; no free-text reason and no extra step-up for a record the doctor has never treated (GHE-06 "lawful authority"). Not built: a stated reason per patient opened, review of unusual access, and purposes for staff beyond the single one their role allows.
- **Checked:** 7 new tests (`test_purpose.py`); policy, prohibition, clinician and referral tests ran once: 62 passed. Lint, types, the doctor app type-check and robots 03 and 06 are clean.

### DEV-112: sign-in pages follow the owner's Zoiko Access design (DESIGN)

- **What was done:** the four sign-in pages (patient, staff, doctor, platform) share one frame, built after the owner's design image for Zoiko Access (an earlier image that was for a different product, "Zoikorum", was used first and then replaced; no Zoikorum wording remains). Deep indigo and purple brand panel with the text "ZOIKO ACCESS" wordmark, a headline with a highlighted middle ("Your gateway to a healthier, smarter tomorrow."), a subtitle, four ringed rows with a title and a line, three small cards (Care, Appointments, Health) and a bottom strip; a white card with Login, Register and Reset password tabs (patient app only, the one with those flows), the wordmark, "Welcome back!", the four outside sign-in buttons, email and password with Show, "Remember me" and "Forgot password?" on one row, "Log In", "New to Zoiko Access? Register", and a footer. The purple belongs to these pages only. The form area is the page's `main` landmark. The button now reads "Log In" and the robots' helper was updated.
- **Not copied from the image, or changed (it would mislead or invent):** the doctor photograph and the phone and laptop pictures (image files that were not supplied; they can be dropped in as assets); working Microsoft, Google, Apple and company sign-in (none exists: the four buttons are shown switched off with "Single sign-in is not set up yet"; the Apple and company icons are simple stand-ins, not the real logos); **"Remember me for 30 days" is shown switched off** (today a login lasts 8 hours and is forgotten when the tab closes; a 30-day login needs a decision on lifetime and storage); Privacy, Terms, Accessibility and Help are shown as plain text, not links (those pages do not exist yet); the line "© 2026 Zoiko Tech Inc." is the owner's. Two of the owner's feature lines were softened because nothing backs them yet: "Trusted and compliant" became "Private by design" (no compliance review has been done) and "Better outcomes, insights for healthier lives" became "Clear insights: see your care and who has looked at it" (nothing measures outcomes).
- **Open for the product owner:** (the signed-in screens now follow the purple: DEV-124). Supply the photo and device pictures if wanted. Decide the "remember me" lifetime.
- **Checked:** type-check of all four apps; screenshots of the patient and staff pages against the design; an accessibility scan of all four pages and the patient's Register and Reset tabs found nothing (colour contrast included); robots 01, 02, 03, 05, 10 and 11 (21 tests) pass.

### DEV-113: message states: who opened a message, unread per person, and a fingerprint of each email (FIX, from the audit's messages item)

- **What was done:** GHE-16 keeps delivery, secure viewing and clinical review as separate states, treats an open as optional best-effort evidence that is never a clinician's acknowledgment, and says provider acceptance is not delivery. Built for our in-app messages: a record (`MessageView`, migration `0003`, row-level security, **append-only by database trigger**) that a signed-in person opened a message written by the other side, one row per login and message. A message now says, to the side that wrote it, when the other side first opened it ("Opened by the clinic 14:05. That means a person opened it, not that it has been answered", or "Sent. The clinic has not opened it yet"); nobody is told which person opened it. **Unread is per person** (`unread_for_me`): one staff member's reply or opening no longer clears it for another. The clinic-wide waiting count that drives the work queue and reports is unchanged: it still clears when the clinic answers. For email, the queue now keeps a SHA-256 fingerprint of subject and body (`content_digest`, foundation migration `0003`) after the body, which can hold a one-time link, is wiped; and "sent" is documented as "accepted by the mail server", not delivered or read.
- **My choices where the documents are silent (please confirm):** an opening is recorded only when someone opens the thread in the app (not on a reply, an export or a list); the replier's own messages never count as seen by themselves; a guardian and the patient count as the same side. Not built: separate delivery-attempt and receipt tables for email (only the attempt counter and last error class exist), provider receipts, patient-visible "delivered" for each email, quiet hours and channel preferences, and the message "quarantine" and escalation steps.
- **Checked:** 10 new tests (`test_message_states.py`); lint, types, import rules, and both app type-checks are clean. **Not run:** the existing messaging, export, grants, row-level-security, mail, work-queue and attention tests, because a wider run was stopped; the append-only list in `foundation/dbgrants.py` gained `messaging_messageview`, so the grants and isolation tests are the ones to run first.

### DEV-114: the audit record says who, why, which rules and which build, inside the hash (FIX, from the audit's audit-record item)

- **What was done:** the specification's audit event (GHE-10) lists actor kind, purpose, session, source service, build and policy fingerprints; we stored only actor, action, object, outcome, reason and request id. Now each audit row also carries: `actor_kind` (patient, clinician, facility user...), `purpose_code` (the reason the person stated or their role's default, DEV-111), `session_ref` (a 16-character fingerprint of the sign-in token, never the token), `source_service`, `build_digest` (from the new `ZOIKO_BUILD` setting), and `policy_digest` (a fingerprint of the access rules in force, written on every access decision so a reviewer can tell exactly which rules decided it). The person's details are attached only to events that person caused; an event written for someone else, or by a system job, carries none. **They are inside the tamper-evident hash**: rows carry a `hash_version` (1 = the original layout, which older rows keep and still verify; 2 = also covers the six new fields), so changing any of them is detected like any other edit. Production now refuses to start while `ZOIKO_BUILD` is empty or "dev".
- **Not built (still the audit's gap list):** organization on each row, a separate "step-up" result (the three outcomes remain allowed, denied, failed), signed checkpoints over ranges, opening an incident automatically on a broken chain, and a policy digest on non-access events (it is empty there on purpose).
- **Checked:** 10 new tests (`test_audit_who.py`) with the existing audit tests (25 passed), and the release-check tests (74 passed, 1 skipped as before); lint, types and import rules are clean. The wider suite was not rerun.

### DEV-115: a service reaches patients only after request, second-person review and publishing (FIX, from the audit's catalog item)

- **What was done:** GHE-14 WF-04 gives a listing the path DRAFT, EVIDENCE_PENDING, REVIEWED, PUBLISHED, says a provider "may request listing but cannot self-award verified status", and says a regulated listing needs a second person; an unpublished or withdrawn listing must not take new bookings or referrals (WF-02, T-60). Before, any service was bookable the moment staff made it. Now a service made in the app **starts as a draft** (`Service.listing_state`, migration `0003`; the clinic's own on/off switch `status` stays separate). Reception or an administrator **asks for a listing** with an evidence reference (5 to 200 characters, a reference such as a registration number, never patient details); a clinic administrator (R13) **who did not ask** reviews it or sends it back with a reason; a clinic administrator who did not ask **publishes** it. An administrator can **withdraw** a listing with a reason (new bookings and referrals stop; existing bookings stay) and a withdrawn service can **start again** from draft. Patients see, book, join a waiting list for, and are referred to only services that are **active and published**: the patient list, the category menu, booking, referral issue and waiting-list join all check it. Every step is audited. Services that already existed were set to published by the migration, so nothing disappears today. The staff Services page shows each service's state with the next step for that person.
- **My choices where the documents are silent (please confirm):** "regulated" is treated as always true, so a second person is always needed (a clinic with one administrator cannot publish a service alone; they ask another administrator or Zoiko to add one); the independent reviewer is another administrator of the same clinic (platform staff cannot read a customer's data, so they cannot be the verifier); evidence is a text reference only (no file upload or registry check); the states UNVERIFIED and REVIEW REQUIRED, scheduled re-verification and expiry are not built (a withdrawn listing is "suspended"); the development console and test fixtures create services already published.
- **Checked:** 12 new tests (`test_listing_states.py`); the 56 existing tests whose setup makes a service through the app (waitlist, referral, referral inbox, work queue, work history, attention, reports, profile, directory) and one API test were fixed with a set-up helper that publishes (`publish_service` in `tests/conftest.py`) and the whole group, with API, reschedule, team, late, my-data and scheduling tests, then ran once: 263 passed; the API file reran after its last fix: 17 passed. Lint, types, import rules and the staff app type-check are clean; robots 01 and 06 pass. The full suite was not rerun.

### DEV-116: three events the specification names are now emitted (FIX, from the audit's events item)

- **What was done:** GHE-06's event list names `delegation.revoked.v1` ("grant ceased to authorize further use"), `professional.privilege.revoked.v1` ("credential or affiliation no longer valid") and `access.denied.v1` ("policy refused a requested action; no patient-identifying event"). None was emitted. Now: ending a guardian's or caregiver's access emits `delegation.revoked.v1` once (grant and delegate references only; repeating the revoke emits nothing); ending a doctor's or care partner's role at a site (R03, R09) emits `professional.privilege.revoked.v1` once (assignment, login, role code and site references); and a refusal that a person actually hit, the explicit authorization of a request, emits `access.denied.v1` carrying only the operation, the purpose and the reason, never who asked or about whom. The quiet checks that filter a list (a "no" means "leave that one out") do not emit, so a list page does not flood the queue; they are still recorded as access decisions as before.
- **Not built:** nothing consumes these events yet (the specification says downstream consumers re-check on delivery: for example, a referral inbox whose named doctor loses the role should be flagged for a fallback, a screen could show the denial); `patient.link.*` and `identity.subject.proofed.v1` events need patient matching and identity proofing, which do not exist.
- **Checked:** 5 new tests (`test_spec_events.py`); the policy, family, people, trust, prohibition, outbox and team tests ran once: 134 passed. Lint, types and import rules are clean.

### DEV-117: the referral inbox reacts when its named doctor leaves the site (FIX, uses DEV-116)

- **What was done:** GHE-06 says that when a professional privilege is revoked, service actions are revoked and a clinical fallback is required. The referral inbox (DEV-109) now consumes `professional.privilege.revoked.v1`. If the doctor who lost the doctor role at a site was that site's named owner, the fallback becomes the owner; if there was no fallback, nobody is named (the staff Referrals page already says "Nobody is named yet" and no referral can be accepted until someone is). If it was the fallback, the fallback is cleared. Referrals already waiting move to the new owner, the leaver's access given by those referrals ends, and the change is audited as the system's own act (`referral.inbox_changed`, reason `role_ended`). A doctor who has the role again by the time the event arrives is left alone (the event is out of date), and a doctor who was never named changes nothing.
- **My choices where the documents are silent (please confirm):** the fallback is promoted automatically (rather than leaving the inbox unnamed for an administrator to decide); nobody is told by message that the inbox changed (the page shows it and the audit records it); only the doctor role (R03) counts, not home-care partners.
- **Checked:** 8 new tests (`test_referral_privilege.py`); the referral, referral inbox, dispatch, events, team and trust tests ran once: 89 passed. Lint, types and import rules are clean.

### DEV-118: incidents use GHE-20's SEV-0 to SEV-3 scale (TEMPORARY, from the audit's incident item and DEV-014)

- **What was done:** the documents give three different severity scales (GHE-09, GHE-18 and GHE-20) and our log used the provisional words low, medium and high. GHE-20 is the only document that says what each level means: SEV-0 immediate patient safety, a large unlawful disclosure or a systemic compromise; SEV-1 a major regional loss or a critical workflow failure; SEV-2 a partial service degradation; SEV-3 a minor operational issue (proposed internal classes that do not replace jurisdiction-specific notifiable-incident definitions). The incident log now uses those four levels (`sev0` to `sev3`), the form shows each with its meaning, and the platform overview counts open SEV-0 and SEV-1 incidents as the serious ones (the key keeps its old name `high_incidents`). The migration maps existing incidents: high becomes SEV-1, medium SEV-2, low SEV-3; none becomes SEV-0, because nothing old was recorded as patient safety or a disclosure (it can be raised by hand); the old words are now refused.
- **Still open (DEV-014):** which scale the owners choose, an on-call or notification process, and the legal notifiable-incident rules. The incident log is still a hand-written note that raises no alarm.
- **Checked:** the incident, platform-work and platform tests ran once (75 passed, labels and one SEV-0 case updated); lint, types, import rules and the platform app type-check are clean; robot 06 passes.

### DEV-119: guardian links use the specification's eight statuses (FIX, from the audit's status-words item)

- **What was done:** the specification's relationship-grant status list is PROPOSED, PROOF_REQUIRED, APPROVAL_PENDING, ACTIVE, REJECTED, SUSPENDED, REVOKED, EXPIRED (GHE-06, enums); we had proposed, active and revoked, and a refused request was stored as "revoked". Now: staff can **ask for proof** (a new request becomes PROOF_REQUIRED) and **mark it received** (APPROVAL_PENDING, ready to decide); approving works from any waiting state, so the steps are optional; a refused request is **REJECTED**, not revoked; staff can **pause** an active link with a reason (SUSPENDED; it authorizes nothing, the guardian is told it is paused, and it can be resumed unless it has run out); an active link past its end date reads as **EXPIRED** (worked out when read, not stored). All three waiting states give no access and count as "waiting" everywhere (the staff queue, the patient's list, the per-person limit). The staff page shows each request's state with its next step, plus a card of approved links with Pause and Resume; the patient's page explains each state in words. Pausing announces `delegation.revoked.v1` once (the grant ceased to authorize); resuming announces nothing. This also fixed a mistake in DEV-116: a request that was never active (refused or withdrawn) used to announce a revoked grant; now only a link that had been in use does.
- **My choices where the documents are silent (please confirm):** the new waiting steps carry no note or document (proof is checked at the desk, as before); a suspension needs a reason of 3 to 200 characters, kept in the audit; no second person is needed to approve, pause or resume; expiry is not announced as an event and nothing sweeps expired links (they simply stop working).
- **Checked:** 10 new tests (`test_grant_states.py`); the family, guardian scope, people, events and policy tests ran once with them: 90 passed. Lint, types, import rules, both app type-checks and robot 06 are clean.

### DEV-120: each clinic sets its own response target (FIX, from the audit's "our own 24 hours" note)

- **What was done:** the flat 24-hour target was one service-wide setting (`RESPONSE_TARGET_HOURS`) used in six places, and the specification says there is no universal timeout. Now each clinic has its own target (`Organization.response_target_hours`, migration `0019`; empty means the service default). Its administrator (R13) sets it on the Settings page, 1 to 168 hours, or goes back to the standard; the change is audited. It now decides what "late" means for that clinic everywhere: the late flag on bookings, the dashboard late counts, the daily late-work email, the due time of new work items (confirm a booking, answer a message, decide a referral) and when a waiting referral is flagged for escalation. The reminder lead time and the waiting-list offer time stay service-wide.
- **Not built:** a different target per kind of work, per service or per urgency (a referral marked urgent still waits the same time); a target per working day or opening hours; changing the due time of work that was already opened (only new work and the periodic sync use the new value).
- **Checked:** 15 new tests (`test_response_target.py`); the digest, late, settings, work queue, referral inbox and today tests ran once: 65 passed. Lint, types, import rules and the staff app type-check are clean. The page itself has not been opened in a browser.

### DEV-121: every email send attempt is kept, never overwritten (FIX, from the audit's messages item)

- **What was done:** GHE-16's DeliveryAttempt is an "immutable attempt history"; the mail queue kept only an attempts counter and the last error class, so an email that failed twice and then went through left no trace of the failures. Now each try writes one row (`EmailAttempt`, foundation migration `0004`, **append-only by database trigger**): which email, the attempt number, "accepted" or "failed", and the failure's class name. It holds no address, no text and no error message, and a repeat of the same attempt number (a crashed worker reporting twice) is ignored. "Accepted" means the mail server took it, not that anyone received or read it. The platform overview now shows how many send tries failed in the last 24 hours (and the stats count accepted tries too).
- **Not built:** delivery receipts (delivered, bounced, opened) because our mail server gives none; per-recipient or per-tenant counts (the table is cell-wide, like the queue); retry policy per kind of email; a screen listing the attempts of one email.
- **Checked:** 5 new tests added to `test_email.py` (history kept across failures, nothing personal stored, cannot be changed or removed, repeats ignored, 24-hour counts) and 2 existing assertions updated for the new stats keys; the mail, grants and platform tests ran once. Lint, types, import rules and the platform app type-check are clean.

### DEV-122: a command moves every encrypted value onto the current key (FIX, from the audit's encryption item)

- **What was done:** the encryption notes said a key can be rotated by adding a new one, but nothing re-encrypted old values, so an old key could never be retired. Now `python manage.py rotate_field_keys` (with `--dry-run` to count first and `--batch` for size) re-encrypts every stored value that still uses an old key: patient details (name, birth date, phone), staff display names, message subjects and bodies, and insurance member numbers, for every tenant. Each value keeps the same context binding (tenant, table, field, row), so a value that is in the wrong place or damaged cannot be read and is **counted and left exactly as it was**; nothing is deleted or guessed. It is safe to run twice or stop part-way (a value already on the current key is skipped; each tenant's tables change in one transaction). The command prints counts only, never a value. The steps are in `docs/DEPLOYMENT.md`. Each module registers its own tables with `foundation/rotation.py`, so a new encrypted column only needs a few lines.
- **Not built (still open):** where the master key lives (a managed key service: DEV-016), automatic or scheduled rotation, a periodic report of how many values are still on an old key, and encrypting the login and email columns (they are stored in the clear).
- **Checked:** 8 new tests (`test_key_rotation.py`: one value, wrong place refused, dry run changes nothing, every kind of value moves and the old key can then be retired with reads still working, a second run finds nothing, every tenant is rotated, a damaged value is left alone while the rest move, no readable text in the output); the crypto and release-check tests ran with them: 89 passed, 1 skipped as before. Lint, types and import rules are clean.

### DEV-123: the staff patient list no longer shows an identity mark nothing sets (FIX, from the audit)

- **What was done:** the staff patient list had an "Identity" column that read "unverified" for everyone, because no process ever sets a person's identity status. That suggested a check that does not exist. The column is removed from the screen; the stored field and the API value stay (it is always "unverified"), and the existing tests that read it still pass. GHE-06 says identity assurance is a per-market decision from an approved proofing provider and separate from the login, so building a "verified" state now would invent one. A desk check by clinic staff (like the doctor name check) is possible later, as a recorded fact and not an assurance level, once the owners choose.
- **Checked:** the staff app type-checks. No backend change.

### DEV-124: the signed-in screens use the sign-in design's indigo and purple (DESIGN)

- **What was done:** the owner's Zoiko Access design is indigo and purple (DEV-112 applied it to the sign-in pages only and left the question open). The four apps' brand colours now match: the active-menu and button colour, the soft highlight, the side menu and the logo tile move from blue to purple, in light and dark mode; neutrals (page, card, text, lines) and the green, amber and red status colours are unchanged. One existing dark-mode problem was fixed on the way: the patient app's notification badge was white on light red (contrast 2.2:1); it now uses the same deep red as the menu counters.
- **Checked:** type-check of all four apps; screenshots of the signed-in staff screen; the accessibility robot over every page of all four apps in light mode (11 robot tests with the booking, confirm and page-load robots, all pass); and a colour-contrast scan of the staff, patient and doctor dashboards in dark mode (the badge fault was found and fixed; the platform dashboard was not scanned in dark mode). The robots' API address is now set with `E2E_API` (default port 8000).

### DEV-125: an AI permit's tool lists are pinned by a fingerprint and checked on every run (FIX, from the audit's AI gate item)

- **What was done:** GHE-23 treats the model, prompt and tool policy as immutable versions and says a permit carries a tool-policy hash (INV-06, AIUsePermit). Our permit's notes said it "pins the tool list by fingerprint" but stored only plain lists, so a change to them would go unnoticed. Now a permit stores a SHA-256 fingerprint of its three tool lists (allowed, write, two-person; order does not matter) when it is made, and every run recomputes it from the stored lists: if they no longer match, the run is **rejected** with the flag `tool_policy_changed` and nothing is called. A real model may also declare the tool-policy fingerprint it runs (`register_provider(..., tool_digest=...)`) and is refused as `digest_mismatch` if it differs from the permit, like the model and prompt already were. Each run's evidence now records the tool fingerprint it ran under. Permits made before this got their fingerprint from their lists by the migration.
- **Still not built (the audit's AI list):** a step that removes or minimises personal details before the model is called (the spec has no list of what to remove, and a text scrubber would be a guess); a check that a permit's lane and level agree (the specification gives lanes as examples and levels separately, with no pairing table); and the use of "quarantined" for an empty answer (the spec gives it no such meaning).
- **Checked:** 5 new tests in `test_ai.py` (fingerprint recorded and order-independent, tampered lists stop the run, a provider with the wrong tool fingerprint is refused and only the right one is called, the evidence records it); the AI and AI-staff tests ran once: 53 passed. Lint, types and import rules are clean.

### DEV-126: patients can file formal data-rights requests; the clinic tracks them and an administrator closes them (TEMPORARY, built on a proposal)

- **What was done:** GHE-06 lists `policy.rights_case` (access, correction, erasure, portability, restriction, objection, consent withdrawal), identity verification and a closing authority, but gave no screens, states or deadlines. New module `modules/rights`: a patient files one request (note up to 500 characters, sealed with the field key and included in key rotation); the clinic's staff (R04, R13) start it and record the identity check; only a clinic administrator (R13) completes or declines it. Completing needs the identity check first; declining needs a reason of 3 to 300 characters that the patient sees. The patient can withdraw an open request. One open request per kind, at most 5 open at once. Filing links the patient to the clinic's site. Every step is audited without the wording of the request. New patient card (Privacy page) and staff page ("Data requests").
- **Proposed, not in the spec:** the five states (received, in progress, completed, declined, withdrawn), the limits, and the 3 to 300 reason length. No deadline is built in because it differs by country; one now comes from a signed country pack when the customer's country is set (DEV-133, open question for Legal, with DEV-013). Guardians cannot file for a dependant (it needs proof of authority we do not hold). Completing a request does not delete anything by itself; the actual erasure or export is still done by a person.
- **Also:** the staff dashboard's "waiting for you" list now counts open data requests (a number only; nothing is read) and links to the Data requests page; `test_attention.py` covers it (5 passed).
- **Checked:** 25 new tests in `test_rights.py` plus 65 neighbouring tests (policy, prohibitions, key rotation, database grants), 90 passed; ruff, mypy and the import contracts are clean; both web apps type-check.

### DEV-127: outbound signed webhooks for a clinic's partners (TEMPORARY, built on a proposal)

- **What was done:** GHE-13 (sections 07-08, WF-09, WF-10) describes signed webhooks, at-least-once delivery, retries with jitter, a dead-letter list, and subscriptions that go live only after the address is verified. It gives no numbers and no screens. New module `modules/integration`: a clinic administrator (R13 only) adds a public https address and picks event families (appointments, messages, waiting list, free times, family requests, family access, doctor status). The address is verified by a signed challenge it must echo. Each event then becomes a delivery of a small reference-only message, signed with HMAC-SHA256 over `time.delivery id.body` with that address's own sealed secret (the delivery id was added to what is signed in DEV-131, as GHE-13 requires) (`Zoiko-Signature: t=,kid=,v1=` and `Zoiko-Delivery-Id` headers). Redirects are never followed and an address that resolves to a private network is refused at send time. The administrator can pause, resume (only if verified), revoke (final), rotate the secret (shown once; the old one stops working) and send a parked delivery again. A new worker command `deliver_webhooks` (service `webhooks` in `docker-compose.yml`) sends what is due. New staff page "Integrations".
- **Proposed, not in the spec:** at most 10 live addresses and 10 event families each; 8 attempts, waits of 30 s doubling to 1 h with 0.5x-1.5x jitter; a 400-class answer (except 408, 425, 429) is final at once; 10 parked deliveries in a row pause the address; a 5 second timeout; only https, port 443. The event families are the ones the system already emits (access-denied events are never offered). Nothing is exactly once, as the spec says: a receiver must ignore a delivery id it has seen.
- **Not built:** inbound signed callbacks (WF-08), partner client credentials and rate limits, the OpenAPI/AsyncAPI documents and sample SDKs, certification, and any clinical payload (the spec says to send an event plus a retrieval reference, so only references are sent). The address check reads DNS just before sending; a hostile name server could still answer differently to the connection itself (a known limit of this simple guard).
- **Checked:** 37 new tests in `test_webhooks.py` (registering, who may use it, bad addresses and topics, the challenge, signature, only references sent, one delivery per event, retry with the same id, final refusals, giving up and sending again, pausing, revoking, secret rotation including the field-key move, separation between customers, audit without the address or secret), plus 65 neighbouring tests, 102 passed; ruff, mypy and the import contracts are clean; the staff app type-checks and the every-page and accessibility robots pass on it.

### DEV-128: country packs are recorded and reviewed, never made live (TEMPORARY, built on a proposal)

- **What was done:** GHE-04 defines a country capability pack as a signed, enforceable "authorization envelope" with a lifecycle DRAFT, VALIDATED, EXPERT_REVIEW, SIGNED, STAGED_IN_CELL, PREFLIGHT and CANARY, a local go-live gate, ACTIVE, then SUSPENDED or RETIRED, with independent approvals bound to the exact content, and it says a dashboard status is never evidence of a licence. New module `modules/jurisdiction` and a platform page "Country packs". A pack (country, service, revision) carries a typed manifest: data-request deadline in days, emergency number, default language, time zone, which capabilities it switches on, an evidence status per kind (legal, privacy assessment, security review, clinical; the documents themselves stay in the country's own vault) and a required review-by date. Unknown fields are refused. Its fingerprint (SHA-256 of the canonical content) changes with any edit. Only a draft can be edited. "Checked" needs nothing required to be missing. Two different people then approve the exact content (a support officer R11 for legal, a safety officer R12 for clinical; neither the author) and the second approval signs it. Sending it back clears the approvals. Either kind may suspend (with a reason); a suspended pack returns only as a new draft revision. Every step is audited. To let safety officers attest, R12 now has `attest` on `platform` and R11 has it too (nothing else changed in the rule table).
- **Proposed, not in the spec:** stand-ins for approvers (the spec names country legal counsel and a clinical lead; no such roles exist), the "approved on record" wording for SIGNED, the manifest fields and limits (days 1 to 365), the required review-by date, and that diagnostics, clinical AI and record exchange can only be off because they are not built.
- **Not built, on purpose:** everything from STAGED_IN_CELL onward. There is no way to make a pack live, and `active` is not even a status: staging in a cell, preflight, canary and the local go-live gate do not exist. There are no digital signatures or revocation epochs (the approvals are rows in our own database, not signatures by a certificate), no jurisdiction resolver that applies packs to requests at run time, and no link from a customer to a country. The data-request deadline is now applied to new data requests (DEV-133); nothing else in the product reads a pack to switch a feature on or off.
- **Checked:** 41 new tests in `test_packs.py` (content rules and refusals, the fingerprint, who may do what, order of steps, the two approvals and the author rule, send-back clearing approvals, suspend, new revision, retire, expiry display, no way to go live, audit trail) plus 157 neighbouring policy, prohibition, platform, release, incident and grant tests; ruff, mypy and the import contracts are clean; the platform app type-checks and the every-page and accessibility robots pass on it.

### DEV-129: "Remember me for 30 days" for patients only (TEMPORARY, built on a proposal)

- **What was done:** the sign-in screens showed a disabled "Remember me for 30 days" box because the length and the rules were never decided. A patient who ticks it now gets a 30-day session instead of the 8-hour one; the backend honours it only for a patient and only for a literal `true` (anything else, such as "yes" or 1, is treated as not asking). Staff, doctors and Zoiko's own staff always get the 8-hour session whatever they send, and their box stays switched off. The patient app keeps a remembered session in this device's long-term storage until it expires (and removes it once expired); an ordinary session stays in per-tab storage as before. A remembered login is recorded in the audit trail with the reason "remembered".
- **Why it is safe enough to build before a decision:** the session token already carries a counter that "Sign out" (which signs the patient out everywhere), a password change and a password reset all raise, so any remembered session stops working at once; nothing new had to be invented for ending it. The box says "use only your own device".
- **Proposed, not in the spec:** the 30-day length (the sign-in design shows it, the specification gives no number), patients only, and that "Sign out" ends every remembered device rather than just this one.
- **Not built:** a list of the patient's signed-in devices, asking for the password again before a sensitive action while on a remembered session, a shorter life on shared or public devices, and a refresh scheme (a remembered session simply ends at 30 days).
- **Checked:** 18 new tests in `test_remember.py` (30 days for a patient who asks, 8 hours otherwise, never for staff or doctors, only a plain `true` counts, expiry on the 30th day, sign-out, password change and audit entry end or record it, a wrong password with the box ticked is the same refusal) plus the 38 existing auth tests, all passing; ruff and mypy clean; all four apps type-check; new browser robot 14 (a ticked patient stays signed in on a device that kept only long-term storage and "Sign out" ends it, an unticked patient does not, staff cannot tick) and the accessibility scan of the sign-in pages pass.

### DEV-130: request measurements, two service-level indicators and a metrics endpoint (TEMPORARY, built on a proposal)

- **What was done:** GHE-18 (section 05, WF-19) wants SLIs measured on what people experience, not "the pod is up", with a safe aggregate that may leave a region, and it PROPOSES 99.9% monthly availability and p95 under 750 ms. New `foundation/metrics.py` and a middleware that counts and times every request by route (the URL pattern, for example `api/v1/bookings/<str:booking_id>/confirm`, never the real address; no tenant, person or query string; odd characters are replaced; at most 200 distinct routes, the rest are "other"). Two indicators: availability (share of requests that did not fail with a server error; a 4xx is a valid answer) and speed (share answered within 750 ms, target 95%), each with a burn rate (how many times faster than allowed the error budget is being used) over 5 and 60 minutes. Health probes and the metrics endpoint are not counted. `GET /metrics` gives the cumulative numbers in Prometheus text format; it is **off** unless `ZOIKO_METRICS_TOKEN` (24+ characters) is set, needs the exact bearer token, and answers 404 otherwise. Platform staff (R11, R12) also get `platform/slo` and a "Service levels" page showing the windows, the busiest routes and what the numbers do NOT tell you.
- **Proposed, not in the spec:** counting 4xx as good, the 750 ms "within" reading of p95 (a share rather than a percentile estimate), 5- and 60-minute windows, a 25-route summary, and a 24-character minimum for the token.
- **Not built, stated plainly:** the numbers live in the memory of one web process (several workers each report their own; a restart resets them), the longest window is one hour, so the 30-day budget, error-budget decisions, burn alerts and paging do not exist; there are no journey SLIs (a booking or handoff actually being correct), no clinical safety sentinel, no traces, no per-cell or per-partner split, no dependency map and no runbooks. A green number here says requests succeeded and were quick, nothing more.
- **Also fixed (found by the accessibility scan on the new page):** the main content area of all four apps could scroll without keyboard access when a page had nothing focusable in it; it is now a tab stop.
- **Checked:** 19 new tests in `test_metrics.py` (the two indicators and their burn rates, client errors not counted as failures, no verdict with no traffic, windows and the one-hour cap, health probes excluded, labels carry no references or odd characters, the route cap, buckets only grow, the endpoint is off without a token and needs the exact one, nothing personal in it, a real request is counted, who may see the platform view) plus 133 neighbouring health, error, settings, release-check and database-role tests (1 skipped as before); ruff, mypy and the import contracts are clean; the platform app type-checks; robots 6, 10, 13 and 14 pass on all four apps.

### DEV-131: partners can send us signed messages, which are checked and recorded only (TEMPORARY, built on a proposal)

- **What was done:** GHE-13 WF-08 (inbound partner webhook verification) and WF-04 (partner credentials). `POST /api/v1/partner-events` takes a partner's message with no sign-in: the signature is the credential. It is checked in a fixed order and stops at the first failure: body over 4 KB (413); malformed headers, a timestamp more than 5 minutes from now, a key that names no live partner of a live customer, or a bad signature (all the same 401, so nothing is learned about which part failed; the signature is checked in constant time over `time.delivery id.exact body`); a partner over its per-minute budget (429 with Retry-After); a repeated delivery id (the same content is accepted again without storing it twice, different content under the same id is refused 409); only then is the body parsed, and one of the wrong shape or an event kind the partner is not allowed to send is HELD (422, only its fingerprint and the reason are kept, not the content). An accepted message is stored (202). A clinic administrator adds partners (a secret shown once and stored sealed; a key id that names the customer, `pc.<customer id>.<random>`, so the signature can be checked inside that customer only), says which kinds each may send (they must start with `partner.`), and can suspend (refused at once, evidence kept), resume, revoke (final) or rotate the secret. New cards on the Integrations page list partners and what arrived.
- **Also changed (DEV-127):** the spec says the signature covers the timestamp AND the delivery id with the body. The outbound webhook signature left the delivery id out; it is now `time.delivery id.body` on both sides, and the tests were updated. Nothing had been deployed.
- **Proposed, not in the spec:** the 4 KB body limit, the 5-minute skew, 60 messages a minute per partner (fixed, not yet editable), at most 10 live partners and 10 allowed kinds each, the `partner.` prefix for inbound kinds, and rotation without an overlap window.
- **Not built, stated plainly:** the message does nothing: the spec sends a verified message on to the workflow engine for semantic checks, and that does not exist, so no booking, patient or clinical record is ever changed by an inbound message. No client certificates or proof of key possession, no sandbox/production split, no certification or dual approval, no dual-key overlap during rotation, no schema or profile versions per partner, no patient or order matching, no per-partner alerting for failed signatures (failures are not stored, to avoid a flood), no foreign-region check (there is one region). A valid signature proves who sent the bytes, not that a named licensed person attested anything.
- **Checked:** 36 new tests in `test_partner_events.py` (credential rules, sealing and the move to a new encryption key, who may manage, a good message kept, eleven different identity failures all the same 401 and nothing stored, the body not read before the signature is proved, oversize, repeats and a reused id, held messages for each wrong shape and for a disallowed kind, per-partner budgets, suspend, resume, revoke, rotate, separation between customers, audit without the secret) plus the 37 webhook tests and the neighbouring key-rotation, grant and policy tests, 96 passed with key rotation, grants and policy; ruff, mypy and the import contracts are clean; the staff app type-checks and the every-page and accessibility robots pass on it.

### DEV-132: a workflow engine kernel that moves only on evidence (TEMPORARY, built on a proposal)

- **What was done:** GHE-12 describes a durable, cell-local orchestration service: versioned definitions, instances with an accountable owner, transitions that need evidence, an independent health overlay, timers and escalations, and one tamper-evident history. New module `modules/orchestration` (separate from `modules/workflow`, the staff work queue, which it does not touch) and a staff page "Workflow engine".
  - **Definitions** are versioned and frozen once published; a change is a new version and running instances stay on theirs (WF-12). A path is the universal states in order; only the clinical-review and handoff states may be left out, everything else is mandatory (section 04). A timer policy must state its own minutes: there is no default (section 06). Only a clinic administrator (R13) writes them. A definition that traverses a clinical-review or handoff state cannot be published until `WORKFLOW_CLINICAL_ENABLED` is turned on (WFL-06: clinical pathways stay off).
  - **Instances** start `REQUESTED` with the request's origin as evidence, a published definition, a named real owner and a subject reference; one subject has one live workflow. A step moves only to the NEXT state of the definition, with evidence of the kind that edge needs (validation, acceptance attestation, work start, output reference, review attestation, handoff acceptance, closure evidence). Transport receipts, e-mail sent, read receipts, downloads, elapsed time, payment received, a silent partner and "notification delivered" are refused by name (the spec's "disallowed shortcuts"). Every move names the version it expects (compare-and-swap, a stale one is a conflict, never retried) and carries an idempotency key (the same request again returns the first answer). Only the accountable owner or an administrator may move it (DEV-135: but a review or a handoff only the owner).
  - **Health overlay** (clear, at risk, exception, reconciling) is separate and never moves the state; changing it needs a reason, and it cannot be cleared while an escalation still waits for a person.
  - **Block, cancel, close:** blocking needs a reason, evidence and a named incident owner and freezes the instance until that owner or an administrator lifts it with resolution evidence; cancelling needs a reason and authorisation evidence and is final. Closing needs the closure predicate (last step reached, no open exception or reconciling overlay, no escalation waiting) and stores a digest of the whole history. "Closed" is documented everywhere as not meaning recovered or treated.
  - **Timers and escalation:** entering a state starts the definition's timers and leaving it stops them. When one runs out (a worker job every 30 s, `orchestration.timers`) the engine checks the step is still the one watched, marks the instance at risk and opens an escalation for the named owner. Only a person recording that a human was reached and took ownership closes it; an unsuccessful try is counted and may hand it to a fallback person. Nothing automatic ever says anyone was contacted (WF-08).
  - **History:** every step (move, overlay, owner change, timer) is one chained, append-only row (the database refuses UPDATE and DELETE) with the actor, role, purpose, evidence, definition version, the policy digest and the access decision in force, written in the same transaction as the change. The page shows each history and whether the chain still checks out. Staff see a workbench of what needs a person.
- **Proposed, not in the spec:** the evidence kind names and the `ref` shape, owner-or-administrator as "the authoritative owner", the three timer kinds, the 30-second timer check, limits (6 timers, 8 evidence items, 300-character notes), clearing health needs a reason, and a block being lifted by its incident owner or an administrator.
- **Not built, stated plainly:** no durable engine vendor, so "durable" here means state, history and timers in our database with a worker (crash recovery works because everything is in the database, but there is no replay engine or worker versioning). No partner handoff with the four separate acknowledgements, no result review or amendment handling (WF-06), no outbox-driven external commands and no PENDING_RECONCILIATION against a source, no compensation (WF-11), no retry budgets or dead-letter handling for external calls (WF-10), no definition migration between versions (WF-12 option b), no per-country timer or deadline rules from a pack, no patient-facing status screen (WF-18), no operator console beyond viewing, recording an escalation and the API, and nothing yet starts a workflow from an inbound partner message (DEV-131) or from a booking. No clinical journey is enabled.
- **Checked:** 94 new tests in `test_orchestration.py` (definition rules, freezing and versions, retiring, who may write, bad paths and timer policies, starting, one live workflow per subject, the full path to a closure digest, every refused shortcut, evidence shape, no skipping or going back, stale versions, idempotency, owner-only moves, clinical paths, health overlay, closure blockers, block and resume, cancel, timers starting and stopping, a timer firing into an escalation for the owner, stale timers doing nothing, escalation outcomes, reassigning, the workbench, filters, the history refusing UPDATE and DELETE, what each step records, audit, separation between customers) plus 150 neighbouring grant, key-rotation, policy and work-queue tests; ruff, mypy and the import contracts are clean; the staff app type-checks and the every-page and accessibility robots pass on it twice.

### DEV-133: a customer's country, and the data-request deadline a signed pack gives it (TEMPORARY, built on a proposal)

- **What was done:** DEV-126 left data requests with no due date and DEV-128 left packs applying to nothing. This joins them. Zoiko support (R11) records which country a customer operates in (a two-letter ISO code, or empty to clear it) on the new Country card of the platform Settings page; it is audited in both the customer's and the platform's chain, and the platform's own tenant is refused. When a patient files a data request, the system looks for a SIGNED, unexpired, unsuspended country pack for that customer's country and, if one gives a data-request deadline, stamps `due_at` (now plus that many days) and `due_basis` (`pack@revision`) on the request. If several packs for the country disagree, the strictest (smallest) wins. The patient sees "The clinic should answer by <date>"; clinic staff see the date, "overdue" once it passes, and which pack it came from. Packs live in Zoiko's platform tenant, so the lookup reads them there before the customer's own transaction opens (switching tenants inside one would lose the first context).
- **Proposed, not in the spec:** the due date is fixed at filing and never recomputed, so a later pack revision, suspension or expiry changes only NEW requests (this follows GHE-12 WF-12, no implicit rebind); "one country per customer" (a customer with several countries, or a patient in another country than the clinic, is not handled); "strictest wins" for overlapping packs (the spec says overlapping rules resolve to deny).
- **Not built, stated plainly:** nothing reads any other pack setting (emergency number, language, time zone, which features are on) and nothing reminds or escalates when a request becomes overdue (the workflow engine, DEV-132, is not yet used by data requests); an overdue request is labelled and, since DEV-140, appears as late work in the clinic's queue. No legal deadline is checked: the number is whatever a signed pack says, and a pack is "approved on record" by two of our own staff, not a lawyer (DEV-128). A customer with no country, or a country with no signed pack, behaves exactly as before.
- **Checked:** 25 new tests in `test_country_deadline.py` (who may set it, the code format, clearing, platform tenant and unknown customer refused, audit in both chains without repeats, no deadline without a country or pack or while unsigned, the deadline and its source on patient and staff views, another country's pack ignored, strictest wins, a suspended or expired pack gives none, an earlier deadline never changes, the lookup itself) plus 158 neighbouring rights, pack, platform, onboarding, grant and key-rotation tests, 183 passed; ruff, mypy and the import contracts are clean; the platform, patient and staff apps type-check and robots 6, 10, 13 and 14 pass.

### DEV-134: the patient and platform apps say when what they show is old (FIX, from the audit's GHE-15 item)

- **What was done:** GHE-15 section 05 says a screen must not show stale data as current. The staff and doctor apps already kept the last good data on a failed refresh and said "The information below is old: it was last updated at <time>". The patient app (which refreshes every minute) and the platform app (which refreshes when opened or on "Refresh") did not: on a failed refresh they showed only the error. Both now remember when they last loaded successfully, keep showing that data, and add the same sentence with the time to the error. The error is announced to screen readers as an alert.
- **Not changed:** a screen that has never loaded successfully has nothing to call old, so it shows only the error. The patient app's individual pages (messages, family, referrals) load their own data and still show only their own errors.
- **Checked:** new browser robot 15 (the patient app, with the backend made unreachable after a successful load and a minute passing on a controlled clock, and the platform app, with its overview blocked and "Refresh" pressed, each show the old-information sentence and keep the old page) passed twice; both apps type-check; the every-page and accessibility robots pass on them.

### DEV-135: the workflow engine is checked against the specification's 60 acceptance tests, and three gaps closed (FIX)

- **What was done:** GHE-12 section 12 lists 60 executable acceptance tests (WF-T01 to WF-T60). They cannot be run as written (they need partners, country packs and regions that do not exist), so each was read against the engine and its own tests and recorded in `docs/WORKFLOW-TRACE.md`: **18 met, 18 partly, 24 not built.** The table says for every row why, and which of our tests proves it. It is the developer's reading, not an automatic result, and nobody else has reviewed it. Reading them found three clear gaps in the engine, now fixed:
  - **Rebuilding from history (WF-T36, WF-14):** the engine can rebuild an instance's state, health and version from its history alone and compare. Every step changes the version by exactly one, so the version must equal the number of steps. The history page shows the result.
  - **Freezing on disagreement (WF-T32, WF-T33):** a workflow whose state, health, version or history no longer agrees with itself is refused every change with "temporarily blocked" (HTTP 423) until a person looks. Before this it would have carried on over evidence nobody could trust.
  - **No attesting on someone's behalf (WF-T53):** an administrator could previously move a workflow into "reviewed by a clinician" or "next party accepted" for the responsible person. Those two moves now need the accountable owner. An administrator who needs to act must first reassign the workflow to themselves, which is a visible, recorded step. (This is stricter than the earlier rule that an administrator may move anything.)
- **Still open, from the table:** the 24 "not built" rows are mostly things the engine cannot invent: results and corrections from partners, patient matching, country packs applied at run time, regions and failover, locale text, retention holds and the release gate (GHE-19). The "partly" rows are listed with what is missing.
- **Checked:** 5 new tests in `test_orchestration.py` (replay agrees; a tampered state, health or version is found and every move, health change and reassignment is refused with 423; an administrator cannot enter a review or a handoff for the owner but can after reassigning) and the whole file passes, 99 tests; ruff and mypy are clean. The other suites were not rerun for this change, which touches only the workflow engine.

### DEV-136: the external-API and webhook work is checked against the specification's 64 acceptance cases (FIX)

- **What was done:** GHE-13 section 15 lists 64 executable cases (T-01 to T-64). They cannot be run as written (they need partners, certificates, sandboxes and regions that do not exist), so each was read against what exists (outbound webhooks DEV-127, partner credentials and signed inbound messages DEV-131, request measurements DEV-130, country packs DEV-128) and recorded in `docs/API-TRACE.md`: **9 met, 19 partly, 36 not built.** Each row says why and which of our tests proves it. It is the developer's reading, not an automatic result, and nobody else has reviewed it.
- **One claim made provable:** the table first read "a redirect is never followed" as met, but no test covered it, so it was marked partly until a test was written: a small local server answers with a redirect and the sender stops and reports it (`test_a_redirect_is_never_followed`). That row is now met.
- **What the table shows:** the signed-message mechanics (signature, timestamp, delivery id, repeats, retries, parking, suspension, private-network and redirect refusal) are largely met. The 36 not-built cases are mostly healthcare interoperability (FHIR, HL7, imaging, terminology), the published OpenAPI and AsyncAPI documents and SDKs, OAuth, and the partner onboarding, sandbox, certification and recertification lifecycle. None of those can be built without a partner, a standards decision and a named approver.
- **Checked:** the new redirect test passes with the rest of the webhook tests (38); ruff is clean. No application code changed.

### DEV-137: a go-live readiness register that records and evaluates, and never goes live (TEMPORARY, built on a proposal)

- **What was done:** GHE-20 describes gates G3 (production readiness) and G4 (country go-live), a release tuple, signed and expiring evidence bound to that tuple, vetoes, and a decision of NO_GO, G3_READY, G4_AUTHORIZED, then pilot and live. New module `modules/readiness` and a platform page "Go-live readiness". A release is a fixed tuple (name, build, cell, country, capabilities) with a SHA-256 fingerprint; a different tuple is a different release, so an approval can never be carried to another version or market. Each of six G3 requirements (signed build, security, privacy, requirements coverage, recovery exercised, operations staffed) and four G4 requirements (legal authority, clinical partner, clinical safety, operating entity) needs one signed attestation for that exact fingerprint, with an artefact id and an expiry date within a year; it stops counting when it expires. An eleventh G4 requirement, the country pack, is signed by nobody: it is checked against the signed country packs (DEV-128), and passes only when a signed, unexpired pack for the country switches on every capability of the release. Evidence and every change of decision are append-only (the database refuses UPDATE and DELETE). The decision is recomputed on read; a button records it (a decision row is added only when the decision or its blockers change).
- **Independence rules (proposed):** nobody signs a release they made; one person signs at most one requirement of a release; clinical requirements (clinical partner, clinical safety) need a safety officer (R12), the rest a support officer (R11), standing in for the security lead, privacy lead, SRE, legal and the operating entity until those roles exist. Any support or safety officer may veto a requirement; a veto cannot be undone and the answer is a new release. There are no waivers (the specification allows narrow ones with compensating controls; they are not modelled).
- **Not built, stated plainly:** there is no pilot or live state and nothing deploys, switches anything on, or stops a deployment: "authorised" is a recorded decision, not a licence and not an enforcement. No cohort control, rollback, canary or halt on a safety signal. Attestations are references to artefacts held elsewhere; nothing here checks a signature, a build digest, the requirements matrix (GHE-19) or a recovery drill. No dossier export, no immutable vault, no real approver roles or credentials.
- **Checked:** 41 new tests in `test_readiness.py` (tuple rules and the fingerprint, who may create, the right officer per requirement, author and one-person-one-requirement rules, artefact and expiry rules, G3 then G4 then pack, pack must cover every capability, other-country, unsigned and suspended packs ignored, vetoes standing, expiry and recording the decision, evidence for another fingerprint ignored, one release's signatures never counting for another, history only on change, append-only evidence and decisions, audit without free text) plus 93 neighbouring pack, grant and policy tests, 134 passed; ruff, mypy and the import contracts are clean; the platform app type-checks and the every-page and accessibility robots pass on it twice.

### DEV-138: a requirements matrix that records readings and will not call something met without a test (TEMPORARY, built on a proposal)

- **What was done:** GHE-19 calls for a traceability matrix from requirements to the tests and evidence that cover them. New module `modules/traceability` and a platform page "Requirements matrix". Each requirement has its specification, the specification's own id, a title, a standing (met, partly, not built) and evidence text. One rule keeps it honest: a requirement cannot be marked **met** unless its evidence names an automated test file (`test_...py`); partly and not built need only a reason. A support officer (R11) can add, import or update requirements (an import adds and updates, never deletes, and is all-or-nothing); platform staff (R11, R12) can read. A change is audited. The page shows, per specification, how many requirements are met, partly and not built, and lists them with filters. The 124 readings I wrote for the workflow engine (GHE-12, 60) and the external APIs (GHE-13, 64) are loaded from `modules/traceability/seed/` with `python manage.py load_traceability` or the page's button (safe to repeat).
- **Not built, stated plainly:** the matrix does not run any test or read any test result: "met" means someone named a test, not that it passed today. GHE-04, 06, 08, 12, 13, 16 and 18 are loaded (DEV-141, DEV-142); the other specifications' requirements are not extracted. The seed data and `docs/WORKFLOW-TRACE.md` and `docs/API-TRACE.md` come from the same generator and must be regenerated together. Nothing links the matrix to the go-live register's "requirements covered by tests" requirement (DEV-137): that stays a signed attestation. There is no hazard-to-requirement link and no per-country view.
- **Checked:** 22 new tests in `test_traceability.py` (met needs a named test, malformed rows, all-or-nothing batches, importing again, updates and audit only on a change, nothing deleted, who may write and read, summary and filters, the 124 recorded readings load and obey the same rule, the command is safe to repeat); ruff, mypy and the import contracts are clean; the platform app type-checks and the every-page and accessibility robots pass on it twice.

### DEV-139: a clinic's fees, invoices and credit notes, as records only (TEMPORARY, built on a proposal)

- **What was done:** GHE-17 describes a commercial layer and says plainly to buy funds, card and payout infrastructure from licensed partners and to build only the orchestration, financial evidence and reconciliation. New module `modules/billing`, a staff "Billing" page and a patient "Bills & Payments" page cover the small safe core of it. **Prices:** a clinic administrator (R13) sets the price of each service from a date (today or up to a year ahead, whole minor units, a three-letter currency); a new price is a new entry, so an invoice keeps the price it was made with. **Invoices:** staff (R04, R13) make an invoice for a patient of the clinic with one to ten lines, each a service of the clinic and a quantity up to 20; prices come only from the schedule (nobody types a price), there is no free-text line, so no clinical content can reach a bill, and an invoice has one currency. It starts as a draft, is issued, then marked paid with the reference of a payment the clinic took elsewhere, or cancelled. Only the administrator cancels (with a reason from a fixed list) and only an invoice with no credit note can be cancelled. **Credit notes:** only the administrator writes them, on an issued or paid invoice, with a reason from a fixed list, and never beyond what is left; a fully credited invoice cannot be marked paid. Numbers are per customer (INV-000001, CN-000001). Every step is one chained, append-only event and credit notes cannot be changed or removed (the database refuses UPDATE and DELETE). A patient sees their own issued, paid and cancelled invoices and never drafts; a guardian sees none (billing is a "records" class no guardian has been granted).
- **Proposed, not in the spec:** the roles (staff make and take payment, the administrator sets prices, cancels and credits), the fixed reason lists, the limits above, the 14-day default due period, and that "paid" is a clinic's own statement.
- **Not built, stated plainly:** no online payment of any kind, no card or bank detail, no payment provider, no receipts from one, no refunds executed (a credit note only records the reduction), no tax or VAT, no invoice PDF or number format per country, no insurer, payer or employer billing, no claims or remittance, no entitlements, no marketplace payouts, no disputes, no three-way reconciliation, no finance approval matrix, and nothing from the country pack. Money amounts are not in the audit trail; the amounts live on the invoice.
- **Checked:** 50 new tests in `test_billing.py` (who may set a price and how a price is validated, a future price shown as upcoming and not used, numbering, prices only from the schedule and no typed price, line and quantity rules, one currency, only staff and only for the clinic's own patients, a price change never touching an invoice already made, the draft to issued to paid path with harmless repeats, payment reference rules, cancelling by reason and by the administrator only, credit notes never below zero and not on a draft or cancelled invoice, a patient seeing only their own non-draft bills, separation between customers, the ledger chain, append-only events and credit notes, audit without amounts or references) plus the neighbouring policy and grant tests; ruff, mypy and the import contracts are clean; both apps type-check. **A bug found by these tests and fixed:** the staff screens looked patient names up (an access check) inside an open transaction, which the access check refuses; the lookups were moved out. Browser robot 16 passes (an administrator sets a price, staff make, issue and mark an invoice as paid, and the patient sees it as paid in their own app), and the every-page and accessibility robots pass on the staff and patient apps.

### DEV-140: an overdue data request now shows up as late work in the clinic's queue (FIX, closes a gap noted in DEV-133)

- **What was done:** DEV-133 stamped a due date on each data request but said only a label shows when it passes, because data requests were not in the staff work queue. They are now. Filing a data request, withdrawing it and closing it (completed or declined) each announce themselves with an event that carries only a reference to the request (`rights.requested.v1`, `rights.withdrawn.v1`, `rights.closed.v1`, written in the same transaction as the change). The work queue listens: a new request opens one "Answer a data request" item for the clinic, due on the date the request was given (from the signed country pack for the customer's country, DEV-133) or, when no pack gave one, on the clinic's own response target; withdrawing cancels the item and closing finishes it; starting the request or checking identity leaves it open. Once its date passes the queue marks it late, like the other kinds of work. The queue's ten-minute sync job also opens an item for any open data request that has none (an event lost, or a request that existed before this), so the queue cannot disagree with the requests. The item carries no word of the patient's request. The screen's "Open data requests" button goes to the Data requests page.
- **Also (same entry):** data requests past their date are now counted in the dashboard's "late" numbers and named, as a count only, in the daily email to verified clinic operations staff ("1 data request past the date to answer"). A request with no pack date is late after the clinic's own response target. 5 more tests cover this (the dashboard count, the no-date rule, ended or not-yet-due requests not counted, and the email holding a count only).
- **Not built:** no escalation, reminder to the patient or regulator notice when a request goes late; the email and the queue label are the only consequences. What a late request should trigger is a question for your lead (lead note, question 9).
- **Checked:** 12 new tests in `test_work_data_requests.py` (one item per request even if delivered twice, due on the clinic's own target without a pack and on the pack's date with one, the event carrying a reference only and the item none of the patient's words, withdrawing cancels, completing and declining finish, starting and checking identity leave it open, late once its date has passed, the sync job opens a missing item and ignores ended requests, another customer's staff and patients see none) plus the neighbouring work-queue, digest, attention and data-request tests, 54 passed for the last group and 127 for the first; ruff, mypy and the import contracts are clean; the staff app type-checks and the page-load, accessibility and data-request robots pass.

### DEV-141: the country-pack and cloud-operations work is checked against the specifications' acceptance cases (FIX)

- **What was done:** as for the workflow engine (DEV-135) and the external APIs (DEV-136), each acceptance case of GHE-04 (country packs, 36 cases) and GHE-18 (cloud foundation and operations, 80 cases) was read against what exists and recorded, in `docs/PACKS-TRACE.md` and `docs/OPERATIONS-TRACE.md`: **GHE-04: 5 met, 18 partly, 13 not built; GHE-18: 5 met, 18 partly, 57 not built.** Each row says why and which of our tests proves it. It is the developer's reading, not a run of those cases, and nobody else has reviewed it. All 116 readings are loaded into the requirements matrix (DEV-138), which now holds 240 (GHE-04 36, GHE-12 60, GHE-13 64, GHE-18 80) and still refuses to call anything "met" without naming a test file.
- **What the tables show:** packs are recorded, reviewed, approved on record, expiring, vetoable and applied to one setting, but there is no signed manifest, cell staging, preflight, run-time resolver or transfer control. The cloud-operations cases are mostly about infrastructure that does not exist (regional cells, infrastructure-as-code, a key service, backups and disaster recovery, a release pipeline, on-call and incident tooling), which needs a hosting decision and an operations team, not code.
- **Checked:** the matrix tests were updated for the larger set and pass (22); the seed data obeys the matrix's own rule; ruff is clean. No application code changed.

### DEV-142: the messages, identity and clinical-safety work is checked against the specifications' acceptance cases (FIX)

- **What was done:** as for DEV-135, DEV-136 and DEV-141, each acceptance case of GHE-16 (secure communications, 64), GHE-06 (identity, patient matching and access, 40) and GHE-08 (clinical safety, 54) was read against what exists and recorded in `docs/COMMS-TRACE.md`, `docs/IDENTITY-TRACE.md` and `docs/SAFETY-TRACE.md`: **GHE-16: 1 met, 28 partly, 35 not built; GHE-06: 7 met, 13 partly, 20 not built; GHE-08: 8 met, 19 partly, 27 not built.** Each row says why and which of our tests proves it; I checked the tests behind every "met" row exists and says what the row claims. It is the developer's reading, not a run of those cases, and nobody else has reviewed it. All 158 readings are loaded into the requirements matrix (DEV-138), which now holds 398 across seven specifications (GHE-04, 06, 08, 12, 13, 16, 18).
- **What the tables show:** identity and access is the best covered (guardian scopes, doctors tied to a site, staff reaching only their own site's patients, two-person suspension, role prohibitions); clinical safety is covered where it is about evidence rules (a delivery or a read receipt is never a clinical fact, a step cannot go back, AI cannot run without two-person approval, no one signs their own release, a veto stands). Communications is mostly not built because it needs real channels. Not built across all three: patient matching and merging, break-glass emergency access, single sign-in and licence checks, SMS, push and phone, message templates and approvals, languages and right-to-left, critical-result routing, result matching and correction handling, incident notices and postmarket follow-up. Those need an identity provider, a channel provider, a clinical owner and regulatory advice.
- **Checked:** the matrix tests were updated for the larger set and pass (22); the seed data obeys the matrix's rule (a "met" reading must name a test file); ruff is clean. No application code changed.

### DEV-143: an unresolved hazard holds a release back (FIX, from the clinical-safety comparison, GHE-08 AT42)

- **What was done:** DEV-142 found the hazard register and the go-live register (DEV-137) were not connected: a release could be "ready" while hazards were still open. The go-live register now also checks the hazard register itself, as a system-checked requirement beside the country pack (signed by nobody). It passes only when the register holds hazards and every one is accepted or retired; a hazard that is open, verified but not accepted, or rejected holds the release at "not ready", and an empty register is not a clean one. The requirement shows how many hazards are resolved ("12 of 36 resolved") and it cannot be signed or vetoed by hand. The platform page labels it.
- **Effect to know about:** a fresh install seeds 36 hazards (H01 to H20 and HAI-01 to HAI-16), all open, so no release can reach "ready" until each has been assessed, verified by a different person and accepted or retired. That is the intent (the specification: an unaccepted residual risk vetoes a live release) and is a deliberate burden, not a fault.
- **Not built:** this still records a decision and stops no real release; hazards are not linked to the build digest, controls or test runs; and which hazards must be resolved for which release or country is not modelled (all of them, always).
- **Checked:** 4 new tests in `test_readiness.py` (an empty register holds a release back with everything signed; each of open, verified and rejected holds it back; accepted and retired let it through and resolving the last one releases it; the requirement cannot be signed or vetoed), the earlier readiness tests now run against a settled register, plus the hazard tests, 67 passed; ruff, mypy and the import contracts are clean; the platform app type-checks and its page-load and accessibility robots pass. The comparison row for GHE-08 AT42 was updated.

### DEV-144: staff must say what proof they saw before approving a guardian (FIX, from the identity comparison, GHE-06 AT-15)

- **What was done:** approving a guardian already needed a tick saying staff had checked proof of identity and authority, but nothing recorded what that proof was. Approval now needs a kind of proof from a fixed list (birth record, adoption record, court order, power of attorney, carer registration, the patient's written consent, another document) and a short reference to where the clinic keeps it (4 to 64 plain characters, never the document). Both are stored on the grant and shown to staff on the approved link ("Proof seen: Court order (file-1042)"). The audit trail records the approval; the guardian sees the kind of proof but not the clinic's file reference. A rejected request records none. The staff screen asks for both before the Approve button works.
- **Proposed, not in the spec:** the list of kinds, and that any kind may be used with any relationship: matching a kind of proof to a relationship (for example a court order for a legal guardian) would be a legal rule that nobody here has set.
- **Not built:** nothing verifies the document, its date or its issuer; the reference is the clinic's word; and age thresholds for minors under a market rule (GHE-06 AT-16) are still not modelled.
- **Checked:** 11 new tests in `test_family.py` (approval refused without a kind or a reference, or with a made-up kind or a malformed reference, and nothing approved; the proof stored and visible to staff; the guardian sees the kind and not the file reference; the audit trail does not hold the reference; a rejected request records none) plus the neighbouring guardian-scope, grant-state and attention tests, 65 passed; ruff, mypy and the import contracts are clean; the staff app type-checks and its page-load and accessibility robots pass. The comparison row for GHE-06 AT-15 was updated.

### DEV-145: starting a workflow is idempotent, and a webhook that gave up is counted on the dashboard (FIX, from the acceptance-case comparisons)

- **What was done:** two small gaps found by the comparisons (DEV-135, DEV-136, DEV-142). **Starting a workflow** takes an optional idempotency key (8 to 64 plain characters). Asking again with the same key and the same request gives the first workflow and the same answer (marked `replayed`, status 200 instead of 201) and creates nothing; the same key with a different request (another subject or owner) is a conflict and creates nothing; without a key the old rule stands (one live workflow per subject). A fingerprint of the request is stored with the key. **Webhook deliveries that gave up:** the administrator's staff dashboard now carries a number for them and links to the Integrations page (a number for clinic administrators only; others see 0), so a partner that stopped receiving cannot go unnoticed.
- **Effect on the comparisons:** GHE-12 cases WF-T13 and WF-T14 move from partly to **met**, so the workflow engine stands at **20 met, 16 partly, 24 not built** (of 60). GHE-13 T-23 and GHE-16 TC43 stay partly with updated notes (no owner, policy or evidence is recorded on a given-up delivery, and no threshold raises an alert). The requirements matrix was reloaded.
- **Not built:** a staff screen that starts a workflow (the API does it); an alert when given-up deliveries pass a threshold.
- **Checked:** 5 new tests in `test_orchestration.py` (same key twice gives one workflow and the same answer; the same key with a different request is a conflict; a malformed key is refused and without a key the old rule holds; two keys for one subject cannot make two workflows; one customer's key does not collide with another's) and 1 in `test_webhooks.py` (the dashboard number, administrators only, back to zero after a delivery is sent again), plus the attention tests updated for the new number, 148 passed across the three files; ruff, mypy and the import contracts are clean; the staff app type-checks and its page-load and accessibility robots pass.

### DEV-146: a webhook delivery that gave up keeps its owner, the rules in force and a fingerprint of the message (FIX, GHE-13 T-23)

- **What was done:** the comparison (DEV-136) found that a delivery in the "gave up" list recorded neither who answers for it nor which access rules applied, which the specification asks for. Each delivery now stores, when it is queued: its owner (the person who registered the address), the fingerprint of the access rules in force (the policy digest) and a SHA-256 fingerprint of the exact message. They stay unchanged when a delivery gives up and when it is sent again. The Integrations page shows the owner's name and the start of the message fingerprint; the administrator's dashboard already counts given-up deliveries (DEV-145).
- **Effect on the comparison:** GHE-13 T-23 moves from partly to **met**; the external-API work stands at **10 met, 18 partly, 36 not built** (of 64).
- **Not built:** the full attempt-by-attempt history of a delivery (only the number of tries, the last answer and its error class are kept) and an alert when too many have given up.
- **Checked:** 2 new tests in `test_webhooks.py` (a delivery carries its owner, the policy digest and the right message fingerprint; all three are unchanged after it gives up and after it is sent again), plus the other webhook, attention and grant tests, 76 passed before the last fix and the two new tests rerun green; ruff, mypy and the import contracts are clean; the staff app type-checks and its page-load and accessibility robots pass. The requirements matrix was reloaded.

### DEV-147: an exception on a workflow cannot be cleared without evidence (FIX, GHE-12 WF-T54)

- **What was done:** the workflow comparison (DEV-135) found that clearing an "exception" or "reconciling" health state needed only a written reason, so an operator could dismiss a doubt (for example a patient-match question) on their own word. Clearing either now also needs evidence of the kind `exception_resolution` (a short reference to what resolved it); a missing, empty or wrong-kind evidence is refused and nothing changes. The evidence is stored on the history step. Clearing "at risk" (which a timer sets) and raising any health state need no evidence, as before.
- **Effect on the comparison:** WF-T54 moves from partly to **met**; the workflow engine stands at **21 met, 15 partly, 24 not built** (of 60).
- **Not built:** nothing checks that the referenced resolution is real or that someone other than the operator produced it; which kinds of exception need which evidence is not modelled.
- **Checked:** 4 new tests in `test_orchestration.py` (an exception and a reconciliation each refuse a clear on a reason alone, on the wrong kind and on empty evidence, and keep their state; with the right evidence it clears and the history shows what was given; "at risk" needs no evidence either way, nor does raising an exception) and one existing test updated to give evidence, all 108 tests in the file pass; ruff, mypy and the import contracts are clean. The requirements matrix was reloaded.

### DEV-148: sending a message twice posts it once; narrow screens reflow (FIX, GHE-16 TC17/TC18/TC33)

- **What was done:** starting a conversation and replying now accept an optional `Idempotency-Key`; the same key with the same words returns the same thread (200 instead of 201), the same key with different words is refused (409), a malformed key is refused (422), and no key behaves as before. The patient app sends one key per message and keeps it across a retry. Separately, a 320 pixel reflow pass: the patient menu and layout, topbars, tables (now keyboard-focusable scroll regions with a label), selects and checkboxes (at least 24 pixels) were fixed in all four apps.
- **Checked:** `test_message_idempotency.py` (9 tests) and browser robot 17, which opens every page of the four apps at 320 pixels and checks for sideways scrolling and the automated accessibility rules; a person on a real phone or magnified screen must still try it.
- **Not built:** keys are not shared across devices; the robot finds mechanical failures only.

### DEV-149: an unsupported API version gets a safe, guiding answer (GHE-13 T-05)

- **What was done:** any request under `/api/<version>/` that no route answers now returns the standard not-found body; for an unknown major version it also carries `X-Supported-Api-Versions: v1` and a `successor-version` link to `/api/v1/`. Nothing is echoed back, nothing redirects, and a known version with an unknown path stays an ordinary not-found.
- **Effect on the comparison:** T-05 moves from not built to **partly**; external API now 11 met, 18 partly, 35 not built (of 64).
- **Not built:** deprecation and sunset headers and a published version policy (only v1 exists).
- **Checked:** `test_api_versions.py` (5 tests).

### DEV-150: an OpenAPI 3.1 description of the live API, with a drift check (GHE-13 T-01, T-04, T-08)

- **What was done:** `api/openapi.py` builds the document from the real routes (so it cannot list one that does not exist) and `GET /api/v1/openapi.json` serves it without a login. `endpoint` now records its methods for this. A checked-in snapshot (`api/openapi.snapshot.json`) and a test fail when the API changes without the snapshot being refreshed (`ZOIKO_WRITE_OPENAPI=1`).
- **Effect on the comparison:** T-01 and T-04 move from not built to **partly**, T-08 to **met**; external API now 12 met, 20 partly, 32 not built (of 64).
- **Not built:** field-by-field request and response schemas (the views read plain JSON), examples, an external OpenAPI validator, telling a breaking change from an additive one, blocking a release.
- **Checked:** `test_openapi.py` (7 tests), ruff and mypy.

### DEV-151: a catalogue of published events and an AsyncAPI document (GHE-13 T-02)

- **What was done:** `foundation/event_catalog.py` lists the 18 events the product publishes (plus the verification ping sent straight to a partner), what each is about and which reference fields it carries, with a schema hash each. `GET /api/v1/asyncapi.json` serves the AsyncAPI 3.0 document built from it, with no login. A test reads the source and fails if code publishes an event that is not listed or the list names one nobody publishes; a checked-in snapshot shows any change (refresh with `ZOIKO_WRITE_OPENAPI=1`, which now refreshes both documents).
- **Effect on the comparison:** T-02 moves from not built to **partly**; external API now 12 met, 21 partly, 31 not built (of 64).
- **Not built:** an approved topic review, an external AsyncAPI validator, field types beyond "string", examples, and a check of the real payload against the listed fields at publish time.
- **Checked:** `test_event_catalog.py` (6 tests), ruff and mypy.

### DEV-152: a published event is checked against its catalogue entry (GHE-13 T-02, T-04 groundwork)

- **What was done:** `emit()` now refuses (OutboxError) an event whose subject, required fields or extra fields differ from its entry in `foundation/event_catalog.py`, so the AsyncAPI document cannot disagree with what is really sent. An event type the catalogue does not know is still allowed here; the source scan in `test_event_catalog.py` finds those.
- **Effect on the comparison:** none on the counts; it closes the "payload not checked at publish time" gap listed in DEV-151.
- **Checked:** the 15 suites that publish events (291 tests, run with `--ds=config.settings.test`) all pass, plus 2 new tests of the check itself.

### DEV-153: each workflow step publishes an event in its own transaction (GHE-12 WF-T43)

- **What was done:** every step of the workflow engine (move, overlay, owner, review, handoff, timers) now emits `workflow.changed.v1` through the outbox inside the same transaction, carrying only the instance reference, the kind of step, the state and the overlay, ordered per instance. The event is in the catalogue (DEV-151) and in the AsyncAPI snapshot.
- **Effect on the comparison:** WF-T43 moves from not built to **met**; the workflow engine stands at **23 met, 14 partly, 23 not built** (of 60).
- **Not built:** nothing consumes the event yet; partners cannot subscribe to it (it is not in a webhook family).
- **Checked:** 2 new tests in `test_orchestration.py` (one event per step with references only; a refused step leaves none), the whole of `test_orchestration.py` (117 with the catalogue tests) passes, ruff and mypy clean.

### DEV-154: a workflow whose owner has left is flagged, not silently stuck (GHE-12 WF-T42)

- **What was done:** `trust.inactive_actors()` lists a customer's suspended or ended logins. The workflow list marks a live workflow whose owner is one of them (`owner_inactive`), the exception workbench includes it, and the staff dashboard counts it (`workflows_without_owner`, with a line on the dashboard and a note on the workflow card). An administrator reassigns it with the existing reassign step.
- **Effect on the comparison:** WF-T42 moves from not built to **partly**; the workflow engine stands at **23 met, 15 partly, 22 not built** (of 60).
- **Not built:** automatic reassignment, an on-call rota, and a safety-relevant flag on a workflow (the specification names a designated on-call owner).
- **Checked:** 1 new test in `test_orchestration.py` (flag, workbench, dashboard count, reassign clears it), the two whole-dashboard comparisons in `test_attention.py` updated for the new number, both files pass, ruff, mypy and the operations type-check clean.

### DEV-155: the patient inbox announces new messages to a screen reader (GHE-16 TC33, TC34)

- **What was done:** the patient Messages page has a visually hidden polite live region ("You have 2 new messages." / "No new messages.") that follows the unread count, and its error line is now an alert. Browser robot 18 checks the region; robot 17 (DEV-148) already covers the inbox at 320 pixels and the keyboard menu.
- **Effect on the comparison:** TC33 stays **partly** (its proof is a browser robot and the matrix accepts Met only with a named backend test), its evidence now says robot 17 covers the inbox at 320 pixels; TC34 moves from not built to **partly**; secure communications now 3 met, 27 partly, 34 not built (of 64).
- **Not built:** a push or other notification channel, a real screen-reader test, and the same announcement in the staff and doctor inboxes.
- **Checked:** robot 18 passes; the patient type-check is clean.

### DEV-156: a workflow definition can require country-pack capabilities (TEMPORARY, GHE-12 WF-T01, WF-T03)

- **What was done:** a definition has `required_capabilities` (known country-pack capability names, each once; part of its fingerprint only when set; carried into a new version; changeable while a draft). Starting a workflow on such a definition needs every one of them switched on by a signed, unexpired, unsuspended pack for the customer's country (`jurisdiction.enabled_capabilities`, read in the platform tenant outside the customer's transaction, like the data-request deadline); otherwise the start is refused with 403 JURISDICTION_INACTIVE and no workflow is made. No answer means no. Running workflows are not stopped. A country in the request body is ignored. Migration `orchestration/0003_definition_capabilities`.
- **TEMPORARY:** the specification says a definition is bound to a country pack, but not how. This proposal (a list of required capabilities, a union over the signed packs of the country) is ours, for the lead to confirm: whether several packs add up or the strictest wins, and whether a running workflow should be paused when its pack is suspended (we leave it running).
- **Effect on the comparison:** WF-T01 and WF-T03 move to **met**; the workflow engine stands at **25 met, 15 partly, 20 not built** (of 60).
- **Not built:** pausing running workflows when a pack is suspended, a per-definition pack revision pin, and gating the other engine steps (only the start is gated).
- **Checked:** `test_workflow_packs.py` (17 tests), ruff, mypy, import-linter and `makemigrations --check` clean; the neighbouring suites (orchestration, OpenAPI, catalogue, packs, readiness) are rerun once.

### DEV-157: the staff inbox announces waiting conversations to a screen reader (GHE-16 TC34)

- **What was done:** the staff Messages page has the same hidden polite live region as the patient inbox (DEV-155) ("2 conversations with new messages." / "No conversations waiting."), and its error line is an alert. Robot 18 now checks both inboxes.
- **Effect on the comparison:** none on the counts (TC34 was already partly); it closes the "not in the staff inbox" gap named in DEV-155. The doctor app has no inbox yet.
- **Checked:** robot 18 (2 tests) passes; the operations type-check is clean.

### DEV-158: a partner app for the lab, pharmacy, home-care, payer and employer roles (TEMPORARY)

- **What was done:** the specification names 13 roles; R05, R06, R07, R08 and R09 had rules in the policy table but nowhere to sign in. A new app, `frontend/partners` (port 5177), serves them: sign-in (anyone whose account belongs elsewhere is pointed to their own app and given no session), an **Overview** that names the role, lists what it may reach (read from the same rules table the server enforces, `policy.role_capabilities`, never a second copy), what it never does (the specification's prohibitions), what is connected today and what waits for a decision; and, for R05, R06 and R09, **My services** (add a service, ask for a listing). R07 (payer) and R08 (employer) get the overview only. Behind it: `GET /api/v1/portal/overview`; Zoiko support can now onboard a customer of each kind (`kind`: provider, lab, pharmacy, homecare, payer, employer, developer), whose first user holds the one role of that kind and gets an invitation that opens the right app (`PARTNER_APP_URL`); the platform app's add-customer form has the choice; `scripts/seed_partners.py` makes one test customer per role. R10 (partner developer) already signs in to the staff console, where Integrations is the developer console: onboarding as `developer` gives that role.
- **TEMPORARY:** the specification names the portals but not how a partner, payer or employer is admitted, or who reviews a partner's service listing. We let R05, R06 and R09 ask for a listing; reviewing and publishing still need an organisation administrator, and a partner organisation has none, so its listing waits (the screen says so). The lead decides who reviews (Zoiko support, a second partner user, or an administrator role for partners). Update: DEV-159 lets a colleague of the same kind review it.
- **Not built:** anything that needs data that has no model yet: referrals, orders and results for labs and pharmacies (clinical record and exchange services), entitlement checks and claims for payers, programme counts for employers (no cohort or enrolment model; whatever is built must show counts only, GHE-17), team invitations for partner organisations, and the wider partner workspace in GHE-15.
- **Corrected earlier statement:** R10 can sign in (to the staff console); the earlier answer that it cannot was wrong. Seven roles had a place to sign in before this; now twelve do (R01 to R13), with R10 inside the staff console.
- **Checked:** `test_partner_portal.py` (25 tests: onboarding each kind, invitation to the right app and first sign-in, the overview from the real rules, partner services, payer and employer refused), `test_listing_states.py` still passes, ruff, mypy and import-linter clean; browser robot 19 (8 tests) and robot 17 now covers the partner app at 320 pixels; all five apps type-check.

### DEV-159: partner teams, employer programme counts, payer plans and cover checks (TEMPORARY)

- **What was done:** three of the four gaps left by DEV-158 are now real, on temporary proposals.
  - **Team.** A partner, payer or employer user adds colleagues of their own kind to their own organisation, suspends and reinstates them (never themselves) and sends an invitation again (`/portal/team`; `trust.invite_colleague`). The five roles now hold the `staff` right on their own organisation. A colleague of the same kind can review and publish a partner's service listing, never their own request, which also settles the open "who reviews a partner's listing" question for now.
  - **Employer programme.** A new module `modules/sponsor` holds the employer's enrolled people by an opaque reference (3 to 40 plain characters, never a name), added or withdrawn in batches of up to 200. The employer only ever reads counts, and a count of 1 up to one less than `SPONSOR_MIN_GROUP` (default 10) is hidden, so a small group cannot point at a person; zero is shown as zero. There is no endpoint that returns the references. A new policy resource class `program` is held only by the employer role; the specification's prohibitions on person, booking, referral and the rest still stand.
  - **Payer.** The same module holds plans (code, name, covered service categories, the patient's share) and members (the payer's own member number, shown shortened, with optional dates). A cover check answers covered, with the patient's share, or exactly why not: no such member, membership ended, outside the dates, plan switched off, or the kind of service is not in the plan. Each check is audited against the member record, without the member number.
  - **Screens** in the partner app: My team (everyone), Programme (employer), Plans and members with a Check cover form (payer). The overview now lists what is connected and says plainly what still is not. Migration `sponsor/0001_initial` (row-level security on all three tables).
- **TEMPORARY:** the specification names these portals but not their data or rules. The reference format, the minimum group size of 10, the plan shape (categories plus a share) and the check outcomes are ours, for the lead and for payer and employer owners to confirm. Counts are about enrolment only.
- **Not built, and why:** (1) **Labs and pharmacies: referrals, orders and results.** These must pass between two separate customers (a clinic and a lab) and no exchange between customers exists; the clinical record and partner-exchange services (GHE-07, GHE-22) are the specification's answer and need the lead's design before anything is built. (2) **Payer claims and a clinic asking the payer.** Same missing exchange. (3) **Employer counts about use of care** (visits, bookings): the same missing link between an employer's programme and clinics, and it must stay counts only.
- **Checked:** `test_sponsor.py` (41 tests: team, counts and suppression, plan and member rules, every check outcome, audit, isolation between customers), `test_partner_portal.py` updated, ruff, mypy, import-linter, `makemigrations --check`; browser robot 19 now has 11 tests, and the partner app type-checks. The dev database needed `manage.py migrate` and a backend restart.

### DEV-160: a running workflow stops when the pack that allowed it lapses (TEMPORARY, GHE-13 T-62)

- **What was done:** DEV-156 gated the start of a workflow on country-pack capabilities. The same check now applies to every forward step: if a signed, current pack no longer switches the definition's capabilities on (suspended, expired, withdrawn, or the customer's country changed), the step is refused with 403 JURISDICTION_INACTIVE and nothing moves. Cancelling and blocking stay possible, so a person can always close the work down safely, and a workflow that needs no pack is never touched. Overlay changes, reassignment, escalations and reading it are unaffected.
- **TEMPORARY:** the specification says suspension "stops new operations and invokes configured human fallback" but not which steps count as new or what the fallback is. Ours: forward steps stop, cancel and block remain, and the fallback is the existing cancel, block and escalation steps; nothing is reassigned or paused automatically.
- **Effect on the comparison:** T-62 moves from not built to **partly**; external API now 12 met, 22 partly, 30 not built (of 64).
- **Not built:** automatically assigning stopped work to a named person, and marking a stopped workflow as stopped in the list (a person finds out when a step is refused).
- **Checked:** 3 new tests in `test_workflow_packs.py` (suspended pack stops a step and nothing moves; cancel still works; a workflow with no pack need is untouched), the whole file (20 tests) passes, ruff and mypy clean.

### DEV-161: a home screen with real numbers for every role, and a real developer console for R10 (TEMPORARY)

- **What the check found:** going role by role through what each login sees first: the clinic roles (R01 to R04, R13), the platform roles (R11, R12) and the doctor already had working home screens. The partner-app roles (R05 to R09) only had a description of their role, with no numbers. R10 was worse: it signed in to the clinic staff console, where the dashboard and every integration page refused it (403), because the rules gave it only a `partner` right and the integration screens asked for `integration` and for the administrator role. DEV-158 said the Integrations page was R10's developer console; in practice it was not usable. That statement was wrong.
- **What was done:**
  - **Numbers.** `GET /portal/dashboard` returns numbers only for each kind of login, shown as cards at the top of the partner app's Overview: partners (services listed, waiting for a review and how many are for you to review, not yet listed, team), payers (plans on, members enrolled and ended), employers (people enrolled and withdrawn, small groups hidden), developers (API keys, webhooks, deliveries that gave up, delivered and retrying), and the team size for all.
  - **Developer console.** R10 now has its own area, `developer` (R10 is no longer in the clinic-console role set; a person who also holds R13 keeps the clinic console). R10 holds the `integration` and `staff` rights on its own organisation and may manage its own keys and webhooks (`MANAGING_ROLES` in the integration module); the integration endpoints accept the developer area. The partner app has API keys (add, suspend, resume, rotate the secret, revoke; the secret is shown once), Webhooks (add, verify, pause, resume, rotate, revoke, and the delivery log), API documents (links to the OpenAPI and AsyncAPI documents), My team, and the Overview. Onboarding as `developer` and the invitation now lead to the partner app.
  - **Fixes found on the way.** The team list and count are now limited to the organisation (they listed every login in the customer); partner event types must start with `partner.`, which the key form now says.
- **TEMPORARY:** what a partner developer may manage on its own, and the choice to give R10 the same key and webhook powers as an administrator, are ours for the lead to confirm.
- **Not built:** a sandbox with synthetic patients, partner certification, and onboarding checks for partners (GHE-13), so R10's console is a working key and webhook console, not the full certification journey.
- **Checked:** `test_partner_portal.py` 32 tests (dashboards for each kind, R10's area and rights, closed to other kinds), the suites that mention R10 or integrations (platform, team, suspensions, releases, incidents, customer sign-up, webhooks, partner events: 282 tests) all pass, ruff, mypy and import-linter clean; browser robot 19 has 20 tests (real numbers for each of the six kinds, the developer's key and secret, documents, webhooks) and robot 17 still passes for the partner app. The test developer login is created by `scripts/seed_partners.py`.

### DEV-162: a doctor reads and answers messages from their own patients (TEMPORARY, GHE-16)

- **What was done:** the doctor app's Messages screen was a "soon" placeholder. Now a doctor sees the conversations of patients they have an active care relationship with, in their own clinic only (`GET /clinician/messages`; each patient is checked by the policy engine, and a colleague with no relationship sees nothing), opens a thread and replies, with an Idempotency-Key so a double tap posts once and a polite live region that tells a screen reader how many conversations have new messages. R03 now counts as the clinic's side of a conversation (`messaging.STAFF_ROLES`), so a patient sees a doctor's reply as the clinic answering; the existing thread and reply endpoints serve doctors with the same per-patient check as before. A doctor cannot reply while following up read only (continuity of care), cannot open or answer a patient they do not care for, and cannot close a conversation (staff only).
- **TEMPORARY:** the specification gives clinicians secure messaging with patients but not whether a doctor answers as themselves or as the clinic, or how unread counts are shared. Ours: a doctor's reply is the clinic's side of the thread (the patient is shown "the clinic"), it clears the clinic's shared unread count like any staff reply, and a doctor's own "new" badge clears when they open the thread. Notes, orders and results stay not built.
- **Found on the way:** the first version listed a doctor's conversations through the patient helper (own record plus guardian grants), so a doctor saw none; fixed by using care relationships (`trust.care_patients`).
- **Also fixed (full-suite run):** 15 tests failed in the first full run, 14 because they sent real event names such as `booking.confirmed.v1` with made-up payloads that the publish-time catalogue check (DEV-152) rightly refuses (`test_dispatch`, `test_notifications`, `test_work_history`: now valid payloads) and 2 (`test_late`) because the "late" numbers gained a data-request count earlier today; the OpenAPI snapshot was refreshed for the new route. The product code needed no change for these.
- **Checked:** `test_doctor_messages.py` (10 tests), the messaging suites, OpenAPI and catalogue tests; the full backend suite before this change: 2,175 passed, 16 failed (explained above), now fixed; ruff, mypy and import-linter clean; browser robot 20 (a patient writes, the doctor reads and answers, the patient sees the clinic's reply) and robot 17 for the doctor app; the doctor app type-checks.

### DEV-163: a status exchange between a clinic and its partners, references only (TEMPORARY, GHE-13 T-57)

- **What was done:** customers are kept strictly apart, so a clinic could not send anything to a lab, pharmacy or home-care partner. A new module `modules/exchange` holds the one place they meet, in Zoiko's own platform space: one row per request with who it is from and to, the kind (laboratory or imaging order, pharmacy request, home-care referral), an opaque order number the clinic chooses, a short plain-words description, the urgency and its state. No patient name, no clinical text and no result is stored: a result stays with the partner and only its reference and the fact that it is ready travel. The clinic keeps its own patient link on the row for its own checks and it is never shown to the partner (the partner's view has no patient field). Each side reads only the rows that name it; anything else is "not found".
  - **Steps:** requested, accepted or declined (with a reason), in progress, result available (the partner gives its own reference), then reviewed by a clinician. The clinic may cancel until the result arrives. Repeating a step is harmless; skipping ahead is a conflict. **Delivery is never review:** only a doctor with a care relationship to that patient can mark a result reviewed (clinic staff and administrators cannot, the policy check is `attest:referral` for that patient). Only the partner role that handles the kind (R05 laboratory, R06 pharmacy, R09 home care) may answer it; a payer, an employer or a developer in the same customer may not.
  - **Screens:** the staff console has Partner requests (send, track, cancel); the partner app has Incoming requests (accept, decline with a reason, start, mark the result available) and a New requests number on its home; the doctor app has Partner results (a doctor reviews a ready result for their own patients). Each step is audited in the caller's own space and in the platform's.
  - **Also:** `GET /exchange/partners`, `/exchange/requests`, `/exchange/requests/<id>/<step>`, `/exchange/requests/<id>/history`, `/exchange/incoming` and its steps. Migration `exchange/0001_initial` (row-level security).
- **TEMPORARY:** the specification names partner exchange (GHE-07, GHE-22) but gives no design. This proposal (a broker holding references and status in the platform space, filtered by the caller's own customer) is ours. Your lead decides whether Zoiko may hold even this much about a clinic's requests, how a lab learns who a patient is, and what the patient agrees to share (consent, GHE-05). Nothing here lets a partner learn who a patient is.
- **Not built:** passing patient identity or any clinical content (needed for a lab to do real work), the patient's consent to share, a patient-facing status, payer claims and employer usage counts (they need the same exchange with their own rules), partner certification, and notifications when a step happens.
- **Checked:** `test_exchange.py` (28 tests: who may send, validation, each side sees only its own rows, the partner never gets the patient reference, nothing clinical is stored, ordered steps, role matches kind, only a doctor reviews, history, home numbers), ruff, mypy, import-linter, `makemigrations --check`; browser robot 21 (the whole journey through the staff console, partner app and doctor app) and robot 17 for the three apps with new pages; the three apps type-check. The dev database needed `manage.py migrate`.

### DEV-164: the patient sees where a request made for them stands (TEMPORARY, GHE-13 T-57)

- **What was done:** DEV-163 let the clinic, a doctor and the partner see a request's status; the patient could not. The patient app has **My Tests & Requests** (`GET /exchange/mine`): for the patient, or a guardian for the person they act for, what was asked, of whom and how far it has got (sent, accepted, in progress, result ready, reviewed by your doctor, not possible, cancelled). The words never overstate: a ready result is "ready, your doctor has not reviewed it yet, so please do not take it as medical advice", and only a doctor's review changes it to "reviewed". A patient is shown no order number, no partner reference and no reason text, and no result; staff, doctors and partners calling it get nothing back. Each request is shown only when the role table lets that patient read that kind of thing (laboratory orders as diagnostics, pharmacy requests as medication, home care as referral).
- **TEMPORARY:** what a patient may be told, and the wording, are ours for the lead and clinical safety to confirm (including whether a declined request should give any reason).
- **Effect on the comparison:** T-57 stays **partly** (the clinical hand-off acknowledgement is not built); its evidence now includes the patient-facing status.
- **Not built:** a notification to the patient when a request moves, showing the result itself, and the patient's consent to share.
- **Checked:** 4 new tests in `test_exchange.py` (the patient sees progress, never an order number, reference or reason, nobody else sees it, another clinic's patient sees nothing); the whole exchange file passes; ruff, mypy and import-linter clean; browser robot 21 now includes the patient seeing "Result ready" then "Reviewed by your doctor"; the patient app type-checks and passes the 320 pixel check.

### DEV-165: the clinic's dashboard counts partner results waiting for a doctor (TEMPORARY)

- **What was done:** a result a partner has marked available, and no doctor has reviewed yet, used to sit unnoticed until someone opened Partner requests. The staff dashboard now has an attention line, "N results from a partner waiting for a doctor to review" (`partner_results`), that links to Partner requests and goes back to zero when a doctor reviews. It reads the count from the exchange outside the clinic's own transaction and shows zero when there is no platform space.
- **TEMPORARY:** that clinic staff (not only doctors) see the count, and that it counts every waiting result in the clinic rather than a doctor's own patients, are our choices for the lead.
- **Not built:** the same number in the doctor app's menu or an email or push notice.
- **Checked:** 1 new test in `test_exchange.py` (0, still 0 until delivered, 1 when ready, 0 after review), the four whole-dashboard expectations in `test_attention.py` updated for the new number, both files pass; ruff, mypy and import-linter clean; the staff console type-checks; browser robot 21 still passes.

### DEV-166: the patient is told when a doctor has reviewed a result (TEMPORARY, GHE-13 T-57, GHE-16)

- **What was done:** a patient used to find out only by opening My Tests & Requests. When a doctor marks a partner's result as reviewed, the clinic's own space now publishes `exchange.reviewed.v1` (request, patient and kind references only, now in the event catalogue and the AsyncAPI snapshot) and the patient gets an in-app notification, "Your doctor reviewed a result", plus the usual email headline when they have turned email notices on ("Your doctor reviewed a result.", no detail). The wording comes from the event alone, so it says nothing about what the result was, and repeating the review never tells them twice. Nothing is announced when the review is refused, and a result merely being ready tells the patient nothing: delivery is not review.
- **TEMPORARY:** that only the review, not the result being ready, notifies the patient, and the wording, are ours for the lead and clinical safety to confirm.
- **Not built:** notifying the patient when a request is declined or cancelled, and a push or text notice.
- **Checked:** 2 new tests in `test_exchange.py` (told once on review, not before, not on a refused review, no label or order number in the notice), the exchange, event-catalogue and notification suites pass together (52 tests, plus the refreshed snapshot); ruff, mypy and import-linter clean; browser robot 21 now ends with the patient seeing the notification.

### DEV-167: every login opens on its own home screen, with one-click links and doctor menu counts (TEMPORARY)

- **What was done:** a check across all logins found each kind lands on a working home screen. Robot 22 signs in as 12 logins (patient, doctor, receptionist, clinic administrator, regional support, safety officer, lab, pharmacy, home care, payer, employer, developer) and fails if a home screen is missing or shows an error; it keeps a picture of each in `frontend/e2e/screens/` (not committed). `docs/LOGIN-LINKS.md` lists one-click sign-in links for the same 12 (test accounts only; the apps already accept `dev_org`, `dev_login` and `dev_pw` in development and clean the address at once), each checked to work. A receptionist test login (R04, `e2e.reception@example.org`) was missing and is now made by `scripts/seed_e2e.py`. The doctor app's menu now shows how many conversations have new messages and how many partner results are ready for review beside Messages and Partner results.
- **Not covered:** R02 (guardian), which needs a guardian login a clinic has approved for a patient, so it has no ready-made link.
- **Checked:** robot 22 (12 logins) passes; all 12 links signed in; the doctor app type-checks.

### DEV-168: a contract check between the five apps and the API (TEMPORARY, GHE-13 T-03)

- **What was done:** `scripts/consumer_contract.py` reads the five front-end apps' own source and lists every API call each makes (method and route) in `backend/api/consumer_contract.json`. `test_consumer_contract.py` fails if the API stops serving any of them, passes when routes are only added, and fails if the contract file is out of date with the apps (skipped where the front-end source is not visible, such as inside the container).
- **TEMPORARY:** the specification asks for consumer-driven contract tests but not their form. Ours covers our own apps, routes and methods only; which outside partners' contracts to include is for the lead.
- **Effect on the comparison:** T-03 moves from not built to **partly** (now 12 met, 24 partly, 28 not built).
- **Not built:** response field checks (the OpenAPI document does not describe bodies), calls built from a variable path, and partner contracts.
- **Checked:** the new test file (2 passed, 1 skipped in the container; the freshness check passes on the host), ruff clean; the full backend suite before this change passed (2236 passed, 1 skipped).

### DEV-169: open partner requests are held when a customer is suspended (TEMPORARY, GHE-13 T-39)

- **What was done:** when support approves suspending a customer, every request still open (sent, accepted or in progress) between it and another customer is put on hold, inside the same step. The other side sees it: the clinic gets an "on hold" tag, an explanation and a number on its home screen (staff dashboard `partner_on_hold`); the partner sees "on hold" and its Accept/Start/Result buttons go away, and the server refuses them. The clinic can cancel a held request; reinstating the customer releases the hold. Delivered, declined and cancelled requests are left alone. Each hold and release is on the request's history and in the audit chain. The wording never tells the other side that a suspension happened.
- **TEMPORARY:** the specification wants a person assigned to reconcile (T-39, T-55); here the clinic's staff see the count and decide. Whether a named owner, a time limit or an automatic cancel is wanted is for your lead. A held request that is already delivered still waits for a doctor's review as before.
- **Effect on the comparison:** T-39 moves from not built to **partly** (now 12 met, 25 partly, 27 not built).
- **Not built:** a named owner for each held request, disconnecting one connector (only whole customers can be suspended), and the same for webhooks and orders.
- **Checked:** 6 new tests in `test_exchange.py` (partner suspended, clinic suspended, cancel, reinstate, partner cannot move a held one, only open ones held and not twice); ruff, import-linter, `makemigrations` (new `exchange/0002_request_on_hold`); the staff and partner apps type-check.

### DEV-170: a held partner request has a named owner (TEMPORARY, GHE-13 T-39, T-55)

- **What was done:** DEV-169 held open requests when a customer is suspended but nobody was named. Now, when the partner is the one suspended, each held request is assigned to the person at the clinic who sent it. The request list shows "This one is yours to decide" or "<name> sent it and decides"; the staff home screen has a separate "yours to decide" number beside the clinic-wide one. Releasing the hold clears the owner. When the clinic itself is suspended there is no owner (nobody there can sign in).
- **TEMPORARY:** that the sender is the owner is ours; your lead may want a role (such as the administrator) or a rota instead, a time limit, or an escalation if the sender has left. T-39 stays **partly**.
- **Not built:** reassigning an owner, escalation, and a limit on how long a hold may wait.
- **Checked:** 1 new test in `test_exchange.py` (owner, colleague view, counts, release); with `test_attention.py` 47 passed; ruff clean; the staff app type-checks; new migration `exchange/0003_request_hold_owner`.

### DEV-171: cursor paging that re-checks rights on every page (TEMPORARY, GHE-13 T-07)

- **What was done:** a small helper (`foundation/pagination.py`) pages any list newest first with a signed cursor. The cursor is only a position (time and public id of the last row); it is signed so it cannot be forged or edited, tied to the login it was given to and to one list, and expires after 15 minutes. It carries no permission: each page is read afresh with the caller's rights checked then, so if a doctor's care link ends between two pages the next page comes back empty. Used first by the clinic's partner-request list: `GET /exchange/requests?limit=&cursor=` (limit 1 to 100) returns `requests` and `next_cursor`; with neither parameter the list behaves as before.
- **TEMPORARY:** the page size, the 15 minute life and the choice of lists are ours. T-07 moves from not built to **partly** (now 12 met, 26 partly, 26 not built).
- **Not built:** the other lists (they are still capped at a fixed number), paging in the front-end screens, and a stable result if rows are added during paging beyond newest-first order.
- **Checked:** `test_pagination.py` (6 tests: every row once in order, old shape unchanged, bad limit or forged cursor refused, another login's cursor refused, expiry, right taken away between pages); the OpenAPI snapshot is unchanged; ruff, mypy and import-linter clean.

### DEV-172: the partner's request list pages too (TEMPORARY, GHE-13 T-07)

- **What was done:** `GET /exchange/incoming?limit=&cursor=` now pages the partner's list the same way as DEV-171, with its own cursor (a cursor from the clinic's list is refused here). Without the parameters it behaves as before. T-07 stays **partly**: the other lists are still capped.
- **Checked:** one new test in `test_pagination.py` (7 in all) plus the OpenAPI test; 14 passed; ruff and mypy clean.

### DEV-173: a test that public ids never carry a patient identifier (GHE-13 T-06)

- **What was done:** no product change, a proof. `test_public_ids.py` checks that every public id column (more than 50 tables) uses only the random generator and cannot be edited, that the generator gives distinct, unrelated 22-character ids, and that after creating a patient with a distinctive identifier and login, no stored public id of that customer contains any part of it. T-06 moves from partly to **met** (now 13 met, 25 partly, 26 not built).
- **Limit:** it scans one customer's rows and the id columns; the order number a clinic types for a partner request is the clinic's own choice, not an id we generate.
- **Checked:** 3 tests passed; ruff clean.

### DEV-174: a partner has no secret until Zoiko has recorded three checks (TEMPORARY, GHE-13 T-43)

- **What was done:** a partner added by a clinic administrator or partner developer now starts **pending** with no secret. A Zoiko support person (R11) records an identity check, a legal check and a security check, each with a note of 3 to 300 characters (new platform page "Partner checks"). Only when all three are in can the clinic issue the secret (`issue-secret`), which is shown once and makes the partner active. A pending partner cannot be resumed, suspended into life or given a new secret; it can only be revoked. Support's checks are recorded in the customer's own tenant and audit chain (`integration.partner_check_*`, `integration.partner_secret_issued`). Partners that already existed keep the state they had.
- **TEMPORARY (please confirm):** that one support person may record each check, that the three checks are these three, and that the note is free text. Whether two people must agree (as for suspension, DEV-080) and what proof counts are open.
- **Not built:** no proof is attached or verified, no expiry or re-check on a change of profile (T-48), and no sandbox, certified or live stages (T-41, T-47).
- **Checked:** 6 new tests in `test_partner_events.py` (80 in that file and the portal tests passed with the helper that now issues a secret), neighbouring openapi, exchange, sponsor, suspension and contract tests pass (141 passed, 1 skipped), ruff, mypy, import rules and migrations clean, three apps type-check, robot 19 now goes through the checks, robots 6 and 10 pass with the new page. T-43 moves from not built to **partly** (now 13 met, 26 partly, 25 not built).

### DEV-175: the clinical switch is checked while a workflow runs, and deadlines are proven DST-safe (GHE-12 WF-T07, WF-T40)

- **What was done:** `WORKFLOW_CLINICAL_ENABLED` was only checked when a clinical definition was published. The engine now checks it on starting a workflow and on every forward step (`_clinical_must_be_on`); turning it off later stops new clinical workflows and stops existing ones moving forward, while cancelling and blocking stay possible so nothing is stranded. Ordinary workflows are untouched. A new test proves timers are an exact number of minutes added to a UTC instant at the four 2027 US and European clock changes.
- **Not built:** nothing checks a named approval, only the switch; calendar, working-day and per-country deadline rules are still not supported.
- **Checked:** 3 new tests in `test_orchestration.py` (115 in the file passed); ruff and mypy clean. WF-T07 and WF-T40 move from not built to **met** (workflow engine now 27 met, 15 partly, 18 not built of 60).

### DEV-176: an incident of unknown severity stays open until a safety officer assesses it (TEMPORARY, GHE-20 AT38)

- **What was done:** an incident can be logged with severity "unknown". It cannot be closed (422) until a safety officer (R12) gives it a level, SEV-0 to SEV-3, with a note of 3 to 300 characters. This can happen once, only while the incident is open and unknown. Who assessed it and the note are kept, and `incident.assess` is audited. The platform Incidents page offers "Assess this incident" to safety officers and hides "Close" until then. Migration `trust 0022`.
- **TEMPORARY (please confirm):** that a safety officer is the "clinician" the specification means, that one person can assess, and that nothing follows (no notice to affected providers, no time limit).
- **Checked:** 3 new tests in `test_incidents.py` (59 in the file passed); ruff, mypy, migrations clean; the platform app type-checks; the OpenAPI snapshot was refreshed. AT38 moves from not built to **partly** (safety now 8 met, 20 partly, 26 not built of 54).

### DEV-177: two revisions of one country pack can never both be signed (GHE-16 AT-16)

- **What was done:** the database now refuses a second signed revision of the same pack (a partial unique rule on customer and pack name where the status is signed, migration `jurisdiction 0002`). The normal path already retired the old revision when a suspended pack came back as a new draft, so this is the guard for two requests that race. The migration retires older signed duplicates in any old database, keeping the newest.
- **Not built:** there is still no separate activation step, and two different packs for one country are not checked against each other (for deadlines the strictest still wins).
- **Checked:** 1 new test in `test_packs.py` (43 in the file); ruff, mypy and migrations clean. AT-16 moves from not built to **partly**.

### DEV-178: a read-only preflight for a country pack (GHE-16 AT-14)

- **What was done:** `GET /platform/packs/<id>/preflight` (support and safety staff) lists what the pack still lacks, the capabilities signing would switch on, those already on today and those that would be new. It writes nothing; the only record is the platform's normal log of the access itself.
- **Not built:** it is a report, not a rehearsal of a real activation, because there is no activation step.
- **Checked:** 1 new test proving no pack, approval or pack audit row changes. AT-14 moves from not built to **partly** (country packs now 6 met, 19 partly, 11 not built of 36).

### DEV-179: report days on the clinic's own clock (FIX, closes the UTC note of DEV-091)

- **What was done:** the staff **Reports** page now counts days from midnight to midnight on the clinic's own clock instead of UTC. The clock is the time zone the clinic's places share (`catalog.organization_zone`); when its places use different zones, or it has none yet, there is no single clock and the report uses UTC and says why (`zone`, `zone_source`: places, mixed or none). "Bookings made each day" groups by that clock, the period is whole local days ending with the clinic's today, and the other blocks (referrals, waiting list, messages, attendance) use the same period. Week-day tables already used each booking's own clock and are unchanged.
- **Choice (differs from the plan we first wrote down):** no new setting and no migration. We first planned a time zone setting per clinic; the clinic's places already carry a zone, so we use that. A clinic that wants a different clock changes its place's zone. This also means there is nothing for the lead to configure.
- **Temporary rule to confirm (add to docs/LEAD-NOTE.md questions):** a clinic whose places are in different zones reports in UTC. If the lead wants a single reporting zone chosen by the clinic (or one report per place), that needs a setting after all.
- **Not built:** a per-clinic reporting zone setting; a report per place.
- **Checked:** new tests in `tests/test_reports_zone.py` (the zone and its source, the period is whole local days, a booking just after and just before the clinic's midnight lands on the right day, nothing older than the period, same-zone places, mixed zones and no places fall back to UTC, a UTC clinic as before, the other blocks still present, who may read, bad day counts); the existing report tests; typecheck of the operations app.

### DEV-180: duplicate matching, adjudication and identity proofing (ADD, GHE-06, TEMPORARY rule)

- **What was done:** records that might be one person are found without decrypting anything (keyed fingerprints of birth date and phone, per customer and per purpose: `foundation/crypto.blind_index`) and held as a **match case** (`MatchCase`, chained append-only `MatchDecision`). Nothing is merged automatically, and a confirmed link merges nothing. Rule: a name and birth date match, or a birth date and phone match, or a name and phone match. Slips (swapped date digits), twins (same birth date and family name) and shared phones are flagged. A case is **critical** (two different reviewers must agree) when flagged as twins or a slipped date, or when a patient has a linked doctor or guardian. A reviewer can ask for a recheck, confirm "same person", mark "different people" (remembered until the details change) or send a link back (split). Identity is **verified only by a recorded staff check** of an official document (`ProofingRecord`: type, outcome, validity, who and where; never the document or number); it lapses when the name or birth date change, on expiry or on withdrawal, and cannot be recorded while a case is open. Screens: staff **Duplicates**, an **Identity** card on each patient, and the patient's own profile (read only, never shows "under review"). Backend: `modules/trust/identity_*.py`, `api/identity.py`, migration `0021`, command `rebuild_match_keys`.
- **Temporary rules to confirm (add to docs/LEAD-NOTE.md questions):** which documents count as proof; the similarity thresholds; whether guardian or doctor links should always need two reviewers; who may confirm a merge; the three-year default validity of a check.
- **Not built:** an actual merge or unmerge of records (only the decision is recorded); matching across clinics beyond the shared fingerprints; fingerprint rotation when keys rotate beyond the rebuild command.
- **Checked:** 86 backend tests (rules and flows, including denials: patients, other clinics, self-confirmation); typecheck and build of the operations and patient apps.

### DEV-181: quiet hours for routine reminder emails (TEMPORARY, GHE-18 TC30)

- **What was done:** a patient can set quiet hours (a start, an end and a time zone) next to the email switch on the Notifications page. A routine reminder email queued inside the window is held until the window ends (`QueuedEmail.next_attempt_at`). The end is a wall-clock time in the patient's zone, so a clock change cannot put it on the wrong side. Start and end must differ; a window may cross midnight; they can be cleared; every change is audited. `GET/POST /my/email-notices` carries the new `quiet` field. Migration `comms 0003`.
- **TEMPORARY (please confirm):** that only the appointment reminder counts as routine, and that cancellations, moves, confirmations, clinic messages and reviewed results always go at once; and that the patient's own zone, not the clinic's or the country's rule, decides the window.
- **Not built:** SMS and push (only email exists), country quiet-hour rules, emergency-priority override rules beyond "not routine".
- **Checked:** 8 new tests in `test_email_notices.py` (set, read and clear; seven bad windows refused; only patients; the end across daylight-saving changes in March and October; a reminder held while a cancellation is not), 27 in the file passed; ruff, mypy, migrations clean; the patient app type-checks. TC30 moves from not built to **partly** (comms now 3 met, 28 partly, 33 not built of 64).

### DEV-182: turning emails off cancels update emails already waiting (GHE-18 TC37)

- **What was done:** when a patient switches email updates off, any `patient_update` email still queued for their login address is cancelled before the worker sends it: its state becomes **cancelled**, its text is wiped and its address masked, as after a send, and `comms.queued_emails_cancelled` is audited. Only emails still waiting are touched; one already being sent cannot be taken back, mail of other kinds (such as address confirmation) is kept, and other people's mail is untouched. New mail state `cancelled` (migration `foundation 0005`), `foundation.mail.cancel_queued`, and an internal `trust.login_email_of_actor` (never sent to a screen).
- **Not built:** there is only one channel (email), so switching between channels is not possible; a switch-off does not recall an email that has already been handed to the mail server.
- **Checked:** 3 new tests in `test_email_notices.py` (waiting mail cancelled and masked, other kinds and other people kept, nothing waiting is harmless); ruff, mypy, import rules and migrations clean. TC37 moves from not built to **partly** (comms now 3 met, 29 partly, 32 not built of 64).

### DEV-183: an open serious or unassessed incident holds a release back (TEMPORARY, GHE-20 readiness)

- **What was done:** the go-live readiness gate (G3) has a third requirement that nobody signs, checked by the system like the country pack and the hazard register: **no open SEV-0 or SEV-1 incident, and none of unknown severity** (DEV-176). Any one of them makes the decision NO GO with the blocker `g3.open_incidents:missing`; minor (SEV-2, SEV-3) or resolved incidents do not. An empty incident log is clean. The platform Readiness page shows the new row, and nobody can sign or stop it by hand.
- **TEMPORARY (please confirm):** that SEV-0 and SEV-1 are the "serious" levels, that an unassessed incident counts as serious until a safety officer rules otherwise, and that this is a hard hold with no waiver. The specification's narrow waivers with compensating controls are still not modelled.
- **Not built:** it looks at the hand-written incident log only, not at vulnerabilities, error budgets or monitoring (there is no monitoring stack beyond DEV-130).
- **Checked:** 8 new tests in `test_readiness.py` (three serious levels hold a release, four minor or resolved cases do not, it cannot be signed or stopped by hand) and one older test updated for the extra row; 55 in the file passed; ruff, mypy and import rules clean; the platform app type-checks.

### DEV-184: intended-purpose statements, approved before a capability can go live (TEMPORARY, GHE-08 AT01, AT05)

- **What was done:** a new record, `safety.IntendedPurpose`, says what one capability is for: the statement (20 to 500 characters), who uses it, and a class chosen from administrative, clinical support or regulated. There is no default class. It is versioned and never edited; a change is a new version, and approving it supersedes the old one. Support or safety staff may propose; only a safety officer who did not write it may approve; a regulated one needs a named legal manufacturer first (AT05); withdrawing needs a reason. The go-live readiness gate has a fourth system-checked requirement, `intended_purpose` (G4): every capability of a release needs an approved statement, or the release cannot be authorised. New platform page "Intended purposes". Migration `safety 0002` with row-level security.
- **TEMPORARY (please confirm):** the three classes; that support may propose and only safety approves; that this checks authorisation of a release (G4), not G3 readiness; and that one approved statement per capability is enough (no per-country or per-market statements).
- **Not built:** a country pack can still switch a capability on with no statement; the intended-users text is recorded but nothing enforces it (AT07); the legal manufacturer is free text with no register behind it; no reclassification review when a marketing claim changes (AT02).
- **Checked:** 9 new tests in `test_purposes.py` and 2 in `test_readiness.py` (the fixtures now approve every capability); 70 passed across both files; ruff, mypy, import rules and migrations clean; the platform app type-checks; the API snapshot was refreshed. AT01 and AT05 move from not built to **partly** (safety now 8 met, 22 partly, 24 not built of 54).

### DEV-185: the patient sees the local emergency number from an approved country pack (TEMPORARY, GHE-08 AT47)

- **What was done:** country packs already carried an `emergency_number` setting that nothing used. `GET /my/emergency` (patients only) returns the number stated by a SIGNED, unexpired pack for the country of the patient's clinic, and the patient app's Help page shows it under the existing "In an emergency" wording. If there is no country, no signed pack, a suspended or expired pack, a pack with no number, or packs that state different numbers, nothing is added: a number is never invented or guessed. The pack has already been approved by a legal and a clinical reviewer, so the number carries those two approvals.
- **TEMPORARY (please confirm):** that a number stated by the approved pack is enough (the clinical-safety review of emergency wording, decision 24, is still open for the surrounding text), and that disagreeing packs mean "show nothing".
- **Not built:** several numbers or alternatives per country (crisis lines, nearest hospital), per-language wording, and any check that a number works.
- **Checked:** 6 new tests in `test_emergency_number.py` (shown for a signed pack; none without a country, pack or for another country; stops when suspended; none when the pack states none; disagreeing packs give none while agreeing ones show it; patients only); ruff, mypy and import rules clean; the patient app type-checks; the API snapshot was refreshed. AT47 moves from not built to **partly** (safety now 8 met, 24 partly, 22 not built of 54).

### DEV-186: secrets are redacted from every log line (GHE-20 B-05)

- **What was done:** the console log handler now runs a filter (`foundation/log_redaction.py`) before any line is written. It replaces, with `[redacted]`, partner and webhook signing secrets (`pcsec_`, `whsec_`), bearer credentials in a header, the signature inside `Zoiko-Signature`, sealed field values (`zf1:...`) and the value after a word that names a secret (`password`, `secret`, `token`, `api_key`, `authorization`, including names like `client_secret`). It cleans the message, its arguments, exception text and stack text. It never drops a record and never raises: if it cannot check a line it withholds the text rather than risk printing it.
- **Not built:** there is no CI pipeline to scan, so "secret in CI output" is not covered; a secret of a shape the filter does not know would pass; no security incident is raised when something is redacted; the filter is on the console handler only (production log shipping is not set up).
- **Checked:** 22 new tests in `test_log_redaction.py` (eleven kinds of secret in different surroundings, six ordinary lines left alone, the words alone do not trigger it, message arguments, exception text, a bad format does not break logging, the handler is configured); ruff and mypy clean. B-05 moves from not built to **partly** (operations now 5 met, 19 partly, 56 not built of 80).

### DEV-187: a change of class in an intended purpose is reviewed by two people (TEMPORARY, GHE-08 AT02)

- **What was done:** when a new intended-purpose statement (DEV-184) gives a capability a different class from the one now approved, it is flagged as a reclassification and needs two different safety officers, neither of them its author, to review it. The first review keeps it a proposal (`reviews` 1 of 2, audited as `safety.purpose_first_review`); the second, by someone else, approves it and supersedes the old one, which stays in force until then. The same person cannot review twice. A first statement and a same-class rewording still need one approval. The platform page shows "changes the class" and the review count. Migration `safety 0003`.
- **TEMPORARY (please confirm):** that any change of class counts, whichever direction, and that two safety officers is the right bar.
- **Not built:** marketing or public claims are not recorded, so a changed claim triggers nothing unless a new statement is proposed; no time limit on a pending review.
- **Checked:** 4 new tests in `test_purposes.py` (two different officers needed; the author is neither reviewer; only a changed class is flagged; the first review is audited); 17 passed in the file; ruff, mypy and migrations clean; the platform app type-checks. AT02 moves from not built to **partly** (safety now 8 met, 25 partly, 21 not built of 54).

### DEV-188: a proof that a revoked role cannot move a workflow step (GHE-12 WF-T10)

- **What was done:** no product change, a test. After a staff member's role is ended, a step they could take a moment earlier is refused (403) and the workflow does not move, while an administrator still can. This shows that every step is checked against the roles held now.
- **Not built:** delegation (acting on someone else's behalf) does not exist, so a revoked delegation is not modelled.
- **Checked:** 1 new test in `test_orchestration.py`; ruff clean. WF-T10 moves from not built to **partly** (workflow engine now 27 met, 16 partly, 17 not built of 60).

### DEV-189: the requirements matrix seeds brought back in line with the trace documents

- **What was done:** the requirements matrix is loaded from `backend/modules/traceability/seed/*.json`, but every trace row moved since DEV-174 (and the identity, time-zone and pack work) had only been written into the `docs/*-TRACE.md` files, so the matrix on the platform "Requirements matrix" page was out of date. The 24 seed rows that differ were updated from the trace documents (status and evidence), and the matrix was reloaded in the development database. Per specification the counts are now GHE-04 6/19/11, GHE-06 7/17/16, GHE-08 8/25/21, GHE-12 27/16/17, GHE-13 13/26/25, GHE-16 3/30/31 and GHE-18 5/19/56 (met, partly, not built), 69 met, 152 partly and 177 not built of 398.
- **Not built:** nothing keeps the two in step automatically; a change to a trace document still needs the seed updated (the same script that did this can be repeated).
- **Checked:** the traceability tests (22) pass, including that every row marked met names a test.

### DEV-190: the release gate reads the requirements matrix (TEMPORARY, GHE-12 WF-T60)

- **What was done:** the go-live readiness gate (G4) has a fifth requirement that nobody signs, checked by the system: the requirements matrix must hold the clinical-safety requirements (GHE-08) and none of them may be marked **not built**. Any one makes the release stop short of AUTHORISED with the blocker `g4.clinical_safety_matrix:missing`; an empty matrix is not clean. Requirements from other specifications do not count here. The platform Readiness page shows the new row.
- **Effect today:** 21 of the 54 clinical-safety requirements are still not built, so no release can be authorised for any country. That is the honest state, and it will change only as those requirements are built.
- **TEMPORARY (please confirm):** that "not built" blocks and "partly built" does not (a person still signs the clinical safety case), and that GHE-08 is the specification meant.
- **Not built:** it reads the matrix's own readings, which a person keeps up to date (DEV-189), not live test results.
- **Checked:** 4 new tests in `test_readiness.py` and the fixtures now seed a clean matrix; the one older exact-count test was updated; 61 passed in the file; ruff, mypy and import rules clean; the platform app type-checks. WF-T60 moves from not built to **partly** (workflow engine now 27 met, 17 partly, 16 not built of 60).

### DEV-191: an incident touching patient safety cannot close until a safety officer records the hand-off (TEMPORARY, GHE-18 G-08)

- **What was done:** an incident can be logged as touching patient safety. It cannot be closed (422) until a safety officer (R12) records the hand-off or fallback that covers it, once, with a note of 3 to 300 characters (`incident.handoff` audited). While such an incident is open it also holds a release back, whatever its severity level (the open-incidents requirement of DEV-183). The platform Incidents page has the checkbox, a "safety impact" mark, and "Record the hand-off" for safety officers, and hides "Close" until then. Migration `trust 0024`. The 3-character minimum for notes is now enforced for incident assessments too (it was only non-empty).
- **TEMPORARY (please confirm):** that a person ticking the flag is how a safety item is identified, that a written note is enough hand-off evidence, and that only a safety officer records it.
- **Not built:** no on-call roster, escalation or status communication (the rest of the GHE-18 section G); no way for the system to spot a safety item on its own.
- **Checked:** 5 new tests in `test_incidents.py` and 1 in `test_readiness.py`; 64 incident tests passed; ruff, mypy, import rules and migrations clean; the platform app type-checks; the API snapshot was refreshed. G-08 moves from not built to **partly**, and AT-10 (packs) is recorded as **partly** from the pack tests that already existed.

### DEV-192: a lawful hold stops an erasure request being completed (TEMPORARY, GHE-12 WF-T35)

- **What was done:** a clinic administrator can record a **lawful hold** on an open data request (a legal duty to keep the data for now), with a reason of 3 to 300 characters, and lift it with a reason. While it stands, an erasure request cannot be completed (422); the clinic can decline it with a reason or lift the hold. Other kinds of request are unaffected. The staff Data requests page shows the hold and its reason and offers "Record a lawful hold" / "Lift the hold"; the patient is told only "some of this data is being kept for now because the law requires it", never why. `rights.hold_placed` and `rights.hold_lifted` are audited. Migration `rights 0003`.
- **TEMPORARY (please confirm):** that the hold belongs to one request rather than to a patient or customer, that only a clinic administrator may place or lift it, and the patient wording.
- **Not built:** holds on a whole patient or customer; retention periods and expiry; nothing is deleted by the product in any case, so "completing" an erasure is the clinic's own work.
- **Checked:** 6 new tests in `test_rights.py` (an erasure refused under a hold and declined instead; lifting lets it complete; other kinds unaffected; the patient never sees the reason; roles, reasons, repeats and closed cases; audited); 31 passed in the file; ruff, mypy, import rules and migrations clean; the staff and patient apps type-check; the API snapshot was refreshed. WF-T35 moves from not built to **partly** (workflow engine now 27 met, 18 partly, 15 not built of 60).

### DEV-193: suspending a customer with patients mid-journey needs a continuity plan (TEMPORARY, GHE-18 H-05)

- **What was done:** when support asks to suspend a customer, the platform counts its open referrals (inside the customer) and its open partner requests (in the shared space). If there are any, the request needs a continuity plan of 20 to 1000 characters saying who looks after those patients; without one it is refused (422). The plan and the count are stored on the request and shown on the platform Suspensions page to the second person who approves it. Reinstating never needs a plan. Migration `trust 0025`.
- **TEMPORARY (please confirm):** what counts as "in the middle of something" (open referrals and open partner requests only, not upcoming appointments or open messages) and the 20-character minimum.
- **Not built:** nothing checks the plan is carried out; there is no contract-end step separate from suspension; upcoming appointments are not counted.
- **Checked:** 3 new tests in `test_suspensions.py` (a plan needed with an open referral and stored with the count; none needed with nothing open; none for reinstating); 53 in the file; ruff, mypy, import rules and migrations clean; the platform app type-checks. H-05 moves from not built to **partly** (operations now 5 met, 21 partly, 54 not built of 80).

### DEV-194: text messages through Twilio, built only from approved templates (TEMPORARY, GHE-16 TC05, TC49)

- **What was done:** a text-message channel. `foundation/texts.py` queues a text in the change's own transaction (`QueuedText`, migration `foundation 0006`) and the worker sends due texts every 30 seconds. A text can only be built from an approved template: "There is an update for you on Zoiko Access. Sign in to see it." or a numeric code. Only the named values are allowed, each checked against a strict pattern; an unknown template, an extra or missing value, a value of the wrong shape, or a number not in international form is refused. So a care detail cannot be put into a text at all. Sending goes through Twilio's REST API when `TEXT_PROVIDER=twilio` and its account values are set (never logged). `console` is a development stand-in that logs only a masked number. The default sends nothing and lets texts wait. After sending, or after giving up, the text is wiped and the number masked. A patient who has email updates on can also tick "Also send me a text message" (migration `comms 0004`): they then get the generic text for the same events, held by quiet hours like the email.
- **TEMPORARY (please confirm):** Twilio as the provider (chosen 2026-11-16, DEV-195); that only the patient's own number, written with + and the country code, is ever texted; the two templates and their wording.
- **Not built:** the number is not verified by sending a code (the code template exists for that, but there is no verification flow yet); no delivery receipts from Twilio; no push notifications; no per-country sender or wording.
- **Checked:** 20 new tests in `test_texts.py` (only approved wording; eight shapes refused; must be queued inside the change; sending wipes and masks; no provider means nothing sent; retries and giving up; the exact Twilio call without the token in the clear; Twilio without account values does not send; the patient gets only the generic text, and none without asking or with a local number); ruff, mypy, import rules and migrations clean; the patient app type-checks. TC05 and TC49 move from not built to **partly** (comms now 3 met, 32 partly, 29 not built of 64).

### DEV-195: hosting, text provider and first market chosen (to be confirmed by the lead)

- **Recorded on 2026-11-16 at the developer's request:** hosting on **Google Cloud**; text messages through **Twilio**; first market **United Kingdom**. These answer parts of DEV-016 (cloud provider) and DEV-011 (first market). The lead and owners named in `docs/LEAD-NOTE.md` still need to confirm them, along with the legal, privacy and clinical-safety questions that come with a UK launch. Nothing is deployed, nothing is charged, and no account exists yet.

### DEV-210: a country pack is signed when approved, and the signature is checked on every read (TEMPORARY, GHE-16 AT-10)

- **What was done:** when the second approval lands, the server signs the pack (Ed25519, adapted from the `maruthi` branch's `packs/signing.py`). The signature covers the pack's name, country, service, revision, the hash of its exact rules, its customer and cell, and the key id (`modules/jurisdiction/signing.py`, migration `jurisdiction 0003`). Every place that uses a signed pack checks the signature first: the data-request deadline, the emergency number, the capabilities a workflow needs, and the release gate's pack check. A row whose rules were changed in the database, one marked "signed" by hand, one carrying another pack's signature, or one signed with another key counts for nothing (fail closed), and the platform Packs page shows "Signature does not match". Suspending or retiring removes the signature, so flipping the status back does nothing. Packs already signed before this change were signed once, as they stood, by the migration.
- **TEMPORARY (please confirm), decision 4 (keys):** the private key is the setting `ZOIKO_PACK_SIGNING_KEY`, held by the server, not by a separate governance service. In development, with no key set, one is derived from the Django secret key, and the release check refuses to start production that way. One key signs and checks: there is no list of older trusted keys, so changing the key makes every signed pack count for nothing until it is approved again.
- **Not built:** a separate signing service or hardware key, key rotation with overlap, and signing of the status changes after signing (suspension clears the signature instead).
- **Checked:** 13 new tests in `test_pack_signing.py` and 1 in `test_release_check.py`; 179 passed across the packs, emergency-number, country-deadline, workflow-packs and release-check files; ruff, mypy and import rules clean; the platform app type-checks. AT-10 moves from partly to **met** (packs now 7 met, 20 partly, 9 not built of 36).

### DEV-211: one workflow engine and one country-pack system: keep `orchestration` and `jurisdiction`, retire the `maruthi` branch's (DECISION)

- **What was decided:** the `maruthi` branch has its own workflow engine (inside `modules/workflow`, with journeys J1 to J3 written as JSON) and its own country packs (`modules/packs`). This branch already has `modules/orchestration` (DEV-132) and `modules/jurisdiction` (DEV-128). We keep this branch's two and do not bring the other two over.
- **Why:** `orchestration` was checked against the specification's 60 acceptance tests (DEV-135), checks the clinical switch while running and keeps deadlines safe across clock changes (DEV-175), and refuses to invent deadlines. The `maruthi` journeys hardcode them (for example 1,440 minutes to acknowledge a referral). `jurisdiction` is already used by the data-request deadline, the emergency number, workflow capabilities and the release gate, and has the two-person review. The one thing `packs` had that `jurisdiction` lacked, cryptographic signing, was brought over as DEV-210.
- **Still to bring over from `maruthi`, onto this branch's modules:** the referral and waiting-list journeys (as `orchestration` definitions whose deadlines come from each clinic's own settings, not from the code), partner booking (`bookingflow`), the connector framework and the public developer API. Each will be its own entry.

### DEV-196: production settings, a production image and the Google Cloud setup (TEMPORARY, GHE-18)

- **What was done:** `config/settings/production.py` (DEBUG and the development sign-in off; HTTPS redirect, secure cookies, one year of HSTS, no framing; the health probes are not redirected). `backend/Dockerfile.production` (runtime dependencies only, gunicorn, production settings, a non-root user) with `requirements/production.txt` (gunicorn). `deploy/gcp/` holds Terraform for London (`europe-west2`): a private network; Cloud SQL PostgreSQL 16 with no public address, high availability, encrypted connections only, daily backups kept 30 times and 7 days of point-in-time recovery in the same region; Secret Manager replicated only in London, generating the Django key, the field-encryption key, both database passwords and the metrics token; Artifact Registry; the web service on Cloud Run with ready and live checks; a migration job that runs as the table owner while the app never does; the worker as a Cloud Run job started every minute by Cloud Scheduler (`relay_outbox --once` then `deliver_webhooks --once`); an uptime check with an e-mail alert. The step-by-step guide is in `docs/DEPLOYMENT-GCP.md`.
- **Checked:** `terraform validate` passes (Terraform 1.9 in Docker, google ~> 6.0, random ~> 3.6); 2 tests of the production settings pass. **Not run:** `terraform plan` or `apply` against a real project; building the production image (the clean build fails on network time-outs here, A7).
- **TEMPORARY (please confirm):** the machine sizes, backup counts and the one-minute worker schedule are starting points to measure, not decisions.
- **Not built:** front-end hosting, a mail provider, a scheduled logical export and a timed restore on Cloud SQL, a second region, Cloud Armor, cost budgets, and a pipeline with signed images. D-08 moves from not built to **partly**.

### DEV-212: frozen event contract, one release identity, and migrations that only add (GHE-20 F-03, F-04, F-06)

- **What was done:** (1) `foundation/contracts.py` says which event changes would break a consumer still on the last release: an event removed; a field removed, added (every schema refuses unknown fields), retyped or no longer always present; a changed subject. The last release's events are frozen in `foundation/released_events.json` by `manage.py freeze_event_contract <release>`, which refuses to freeze over a breaking change. A test compares today's catalogue with the frozen one, so CI fails before a breaking change ships. The baseline is frozen as `2026.11.16-baseline`. (2) `GET /api/v1/version` (no login, no data about people) returns the build, the cell, and fingerprints of the API, the events and the migration set, joined into one `release_id`. Two servers with the same build label but different code are different releases (`api/release.py`). (3) A test fails when any migration drops or renames a column or table, or runs SQL that drops, renames, truncates or deletes, and when a data step has no way back. (4) `identity.subject.proofed.v1` (from DEV-180) was published but missing from the event catalogue. It is now listed, carrying references and status words only.
- **Not built:** a release pipeline, canary or rollout that would read the release id or stop on these checks. The API side already had its guard (`api/consumer_contract.json`: every call an app makes must still be served).
- **Checked:** 16 new tests in `test_contracts.py`; the OpenAPI and AsyncAPI snapshots refreshed (the OpenAPI one also took in routes added by other work today); 31 passed across the contract, event-catalogue and OpenAPI files; ruff, mypy and import rules clean. F-03 moves to **met**, F-04 and F-06 to **partly** (operations now 6 met, 24 partly, 50 not built of 80).

### DEV-197: the five apps on Cloud Storage and CDN behind one HTTPS load balancer (TEMPORARY)

- **What was done:** `deploy/gcp/frontend.tf` adds a bucket for each app (patient, staff, doctor, platform, partners) served through Cloud CDN at `<app>.<domain>`, and one global HTTPS load balancer with a Google-managed certificate. On every app host it sends `/api/*`, `/healthz` and `/readyz` to the Cloud Run web service, because the apps call the API at a relative `/api/v1`. `api.<domain>` goes to the web service too, and http redirects to https. The web service now accepts traffic only through the load balancer, `DJANGO_ALLOWED_HOSTS` lists every host, and the patient app address in e-mails follows the domain. The guide has the build-and-upload and DNS steps.
- **Checked:** `terraform validate` passes with these resources; all five apps build for production (`npm run build`), and the development sign-in is not in any build. **Not run:** a plan or apply against a real project.
- **TEMPORARY (please confirm):** the host names (`patient.`, `staff.`, `doctor.`, `platform.`, `partners.`, `api.`) and serving the apps from public buckets (they hold no data).
- **Not built:** Cloud Armor rules, a content security policy header on the apps, and cache invalidation on release (Cloud CDN keeps old files until they expire).

### DEV-214: an identifier catalogue, checked against every table and event (ADD)

- **What was done:** `foundation/identifiers.py` lists every kind of identifier the product uses (internal ids, public ids, the `*_ref` references between modules, request numbers, keys and tokens): what it names, its format (checked by `check()` where the format is fixed), its scope (cell, customer or global), whether it may leave the cell in an event or a partner message, and whether it is built from or reveals personal data. `tests/test_identifiers.py` walks every model and every catalogued event: a new identifier field that is not listed fails, a listed kind no table uses fails, every reference in an event must be a kind allowed out, and the fingerprints of a birth date and a phone number (used to find duplicate records) may never appear in an event.
- **Found, not changed (each needs an owner's decision or its own entry):** (1) a payer's member number for a person is stored in plain text (`sponsor.PlanMember.member_id`), while the same kind of number is encrypted in `coverage`; (2) the clinic's own order number sent to partners (`exchange.ExchangeRequest.subject_token`) accepts any short code, so nothing stops a clinic putting a hospital or NHS number there; (3) data-request numbers (`DSR-` plus the upper-cased start of a public id) can collide, because upper-casing merges different ids; (4) the partner key id given to partners contains the customer's public id; (5) the same reference is stored at different widths in different tables (for example `actor_ref` is 22 characters in six tables and 64 in seven).
- **Checked:** 24 tests in `test_identifiers.py`; ruff, mypy and import rules clean.

### DEV-198: a phone number is proved by a texted code before any text goes to it (TEMPORARY)

- **What was done:** a patient asks for a code (`POST /my/phone-check`). A six-digit code is texted to the number on their own profile, which must start with + and the country code, using the approved "code" template (DEV-194). They type it back (`POST /my/phone-check/confirm`). Only a verified number receives the update texts, and changing the profile number ends the verification. Neither the code nor the number is stored, only keyed fingerprints (`foundation.crypto.blind_index`). A code lasts 10 minutes and allows 5 tries; every wrong try is counted and kept (the refusal is raised after the transaction commits); at most 3 codes are sent an hour. Sending, wrong tries and success are audited. The patient Notifications page has "Text me a code" and the code box. New `PhoneCheck` model and two fields on the e-mail preference (migration `comms 0005`, row-level security on the new table).
- **TEMPORARY (please confirm):** the 10-minute life, 5 tries and 3 codes an hour; verifying again after an encryption-key rotation (the fingerprints use the current key).
- **Not built:** spotting a recycled number (a new owner of an old number) beyond the patient changing it; codes by voice call.
- **Checked:** 16 new tests in `test_phone_check.py` and the texting tests updated (36 passed across both files); ruff, mypy, import rules and migrations clean; the patient app type-checks.

### DEV-213: retention rules with no periods, and a report that only counts (TEMPORARY, decision 5, DEV-013)

- **What was done:** a new module, `modules/retention`. A clinic administrator proposes how long the clinic keeps one kind of data (a number of days, or no limit) with the basis for it, for example a law or policy. It counts only once a second, different administrator approves it. Approving supersedes the rule before; a proposal can be withdrawn; every step is audited. The product ships with no periods at all. Modules register the kinds of data they keep through `foundation/retention.py`: appointments (age from the appointment time) and closed message conversations (age from the last message). The rights module registers who is under a lawful hold (DEV-192). `GET /api/v1/staff/retention` reports, per kind of data, the rule in force, any proposal, and how many records are past the period, leaving out every patient under a hold. `POST` proposes, and `POST staff/retention/<rule>/approve|withdraw` decides (administrators only).
- **Nothing is deleted.** The product has no deletion path, and the report says so (`deletes_anything: false`). What to do with records past their period is decision 5.
- **TEMPORARY (please confirm):** clinic administrators set the periods (not Zoiko, not a legal role); two administrators are enough; a hold on any data request of a patient protects all of that patient's records, whatever the request's state; the counts cover the whole customer.
- **Not built:** other kinds of data (audit trails, referrals, data requests, billing) are not registered yet; no per-country default periods from a country pack. The staff app has a "Keeping records" page (propose, approve, withdraw, counts), which type-checks but has not been clicked through by a person.
- **Checked:** 16 new tests in `test_retention.py` (no periods by default; two people; administrators only; seven bad proposals; one open proposal; withdraw and supersede; counting past the period without deleting; a lawful hold leaves a patient out; audited; a kind of data cannot be registered twice); ruff and mypy clean.

### DEV-215: a visit with attendance on record cannot be cancelled (FIX, found by the cross-state tests)

- **What was found:** `tests/test_cross_state.py` (new: six state machines, each with a table of the steps allowed in each state; 100 forbidden pairs are tried and must be refused with nothing changed) showed that clinic staff could cancel a confirmed appointment after recording that the patient attended, or did not come. That rewrites what the clinic recorded about the visit.
- **What was done:** cancelling a booking whose attendance is recorded is refused (409), for every role. A past appointment with nothing recorded can still be cancelled to tidy it away. Attendance itself can still be corrected, as before.
- **Still allowed, for the lead to judge:** staff can confirm a request whose time has already passed.
- **Checked:** 3 new tests in `test_attendance.py`; the booking rows of `test_cross_state.py` gained an "attended" state; 75 passed across the attendance, booking-history and report files; ruff clean.

### DEV-199: Twilio delivery receipts for texts, signed and forward-only (GHE-16 TC21)

- **What was done:** when a text is sent through Twilio, Twilio's message id is kept (`QueuedText.provider_ref`) and Twilio is told where to send receipts (`TWILIO_STATUS_URL`, set by the Google Cloud setup to `https://api.<domain>/api/v1/webhooks/twilio/status`). That endpoint needs no sign-in: Twilio's signature (HMAC-SHA1 over the exact public address and the form fields, using the account's auth token) is the credential, checked in constant time before anything is used, and a wrong or missing one gets 403. A receipt only ever moves a text forward (queued, sending, sent, then delivered, undelivered or failed), so a late or repeated receipt changes nothing. An unknown message id or status gets a quiet 200, so guessing ids teaches nothing. Migration `foundation 0007`.
- **Not built:** nothing is shown on a screen yet (the status is recorded only); no alert when texts fail; e-mail has no receipts.
- **Checked:** 10 new tests in `test_text_receipts.py` (the id is kept; receipts recorded; late and repeated ones ignored; failures stay; three kinds of bad signature refused with nothing changed; no token means all refused; unknown ids and statuses ignored; the signature method matches Twilio's published one); the texting tests updated for Twilio's reply; ruff and mypy clean on these files; `terraform validate` passes. TC21 moves from not built to **partly**.

### DEV-216: a payer's member number is no longer stored in the clear (FIX, found by DEV-214)

- **What was done:** `sponsor.PlanMember` kept a payer's member number for a person in plain text. It is now sealed (`member_enc`, bound to its own row), found by a keyed fingerprint (`member_key`), and shown by its last four characters only (`member_tail`). The old column stays, empty, because columns are never dropped. Uniqueness moved to the fingerprint. Key rotation (`manage.py rotate_field_keys`) re-seals the numbers and rebuilds their fingerprints. Migration `sponsor 0002` seals every existing number, and stepping it back puts them back.
- **Also fixed:** data steps in migrations read the tables with no customer context. Row-level security is forced on the owner role too, so in production such a step could silently see no rows (in development migrations run as a superuser, which skips it). `foundation/rls.py` now has `for_each_tenant()`, which runs a data step once per customer with that customer's context set. This migration and the pack-signing one (DEV-210) use it. The older backfills (for example `trust 0015`) have already run and were left alone.
- **Not changed:** `sponsor.ProgramMember.member_ref` (an employer's own reference for a person) and the other DEV-214 findings.
- **Checked:** 1 new test in `test_sponsor.py` (nothing in the stored row contains the number; checking cover still works; still unique); 42 passed in the file; the dev database's 9 numbers are all sealed and none is left in the clear; the migration was stepped back and forward; ruff, mypy and migrations clean.

### DEV-217: partner connectors and bookings confirmed by the clinic's booking system (TEMPORARY, ported from `maruthi`, GHE-13, GHE-22)

- **What was done:** (1) `modules/connector` records each operation Zoiko asks a partner system to perform. It keeps a receipt apart from an outcome: pending, sent, accepted (a technical receipt), confirmed or rejected (the partner's word), unknown (asked again, never guessed), and dead (a person redrives or settles it). Its history is append-only and chained; requests carry references only; and it is idempotent per connector. A development-only pretend partner exists only when `CONNECTOR_SIMULATOR` is on (development and test settings only). (2) `modules/bookingflow` lets a clinic administrator choose a connector as the clinic's booking system (`trust 0026`). A booking then stays requested until the partner confirms it. A refusal cancels it. A receipt, an unknown answer, or a person settling the operation by hand changes nothing, and a late answer after the booking moved on is ignored. With a booking system chosen, staff can no longer confirm by hand (409). Endpoints: `staff/booking-system`, `bookings/<id>/ask-provider`, `bookings/<id>/provider-stage`, and `staff/connector` (list, history, redrive, resolve). Events: `connector.operation.{accepted,confirmed,rejected,unknown,dead}.v1`, carrying references only.
- **Staff screens:** a new "Partner systems" page in the staff app (choose the booking system; operations that need a person, with "Try again" and the two hand settlements; waiting; recent answers). On Appointments, a clinic with a booking system sees "Ask the booking system" instead of "Confirm", and no "Confirm all". Type-checked; not yet clicked through by a person.
- **Not ported (DEV-211):** maruthi's workflow engine and its journey definition for partner bookings, its country packs, and its console screens.
- **TEMPORARY (please confirm):** that a chosen booking system forbids confirming by hand; that the connector screens use the workflow permissions.
- **Known gaps:** a clinic-staff move of a confirmed booking at such a clinic is confirmed without asking the partner; a partner's confirmation is accepted even after the clinic switched systems; no real partner adapter exists (needs a partner, B2 part 05).
- **Checked:** 45 tests in `test_connector.py` and `test_bookingflow.py`; 130 passed across the scheduling, booking-history, reschedule, grants, RLS, contracts and consumer-contract files; the booking rows of `test_cross_state.py` classify the new steps; snapshots refreshed; ruff, mypy, import rules and migrations clean.

### DEV-200: a circuit breaker for the text provider (TEMPORARY, GHE-16 TC42)

- **What was done:** `foundation.models.ProviderCircuit` (migration `foundation 0008`) keeps a breaker per provider in the database, because the worker runs as a fresh job every minute. After 5 failures in a row the text breaker opens for 5 minutes. Nothing is sent while it is open, the texts already claimed in that batch go back to waiting without using up a try, and the next success closes it. The platform Service levels page now has a "Text messages" card showing the provider, the breaker, failures in a row, how often it has opened, and counts of waiting, sent and given-up texts and of delivery receipts (counts only, never a number or a text).
- **TEMPORARY (please confirm):** 5 failures and a 5-minute pause.
- **Not built:** no alert when it opens; no second provider to fail over to; e-mail has no breaker (it backs off per message).
- **Note on DEV-177:** its migration's one-off clean-up reads rows under row-level security, so on a real server (not a superuser) it sees nothing. That is harmless there, because a new database has no duplicate signed packs to clean up.
- **Checked:** 5 new tests in `test_text_breaker.py`, with the texting, receipt and database-grant tests (68 passed); ruff and mypy clean; the platform app type-checks. TC42 moves from not built to **partly**.

### DEV-201: a backup-error alert, and two safety rows recorded from existing evidence

- **What was done:** `deploy/gcp/monitoring.tf` adds an alert that e-mails the on-call address (at most once an hour) when Cloud SQL logs an error about a backup of this instance; `terraform validate` passes. The log filter has to be checked against a real instance's logs, and a backup that never runs at all is not detected by it. D-01 moves to **partly**.
- **Recorded, no code change:** AT33 (a stale policy cache must deny) is **partly**: there is no cache, and every decision reads the roles held at that moment (tests already show an ended role refused at once). AT43 (nothing national invented on screen) is **partly**: the emergency number and deadlines appear only from a signed pack, and "Verified" only after a recorded check (existing tests and robot 8).

### DEV-218: data-request numbers are random, unambiguous and unique (FIX, found by DEV-214)

- **What was found:** a request number was `DSR-` plus the upper-cased first 8 characters of a public id. Upper-casing merges different ids, so two requests could share a number, and the number could contain `-` or `_`.
- **What was done:** a new number is `DSR-` plus 8 random characters from Crockford's alphabet (no I, L, O or U), drawn again on a clash. The database refuses a second request with the same number within a customer. Migration `rights 0004` gives a fresh number to any later request that already shared one; the oldest keeps its number.
- **Checked:** 1 new test in `test_rights.py`; 72 passed across the rights, identifiers and contracts files; ruff and mypy clean.

### DEV-219: a payment-provider interface and a pretend provider, switched off (TEMPORARY, B3, DEV-139)

- **What was done:** `modules/billing/payments.py` defines what a payment provider must do (start a payment; say how it stands: pending, succeeded, failed or unknown) and a registry of providers. A **pretend provider** exists for development and tests only (`BILLING_PRETEND_PROVIDER`, on in dev and test settings only, refused otherwise). It succeeds, except for amounts ending in 13 minor units, which fail. Payments are off unless `BILLING_PAYMENT_PROVIDER` names a registered provider; with it empty (the default) starting a payment is refused (422). A patient starts a payment for their own issued invoice with an idempotency key. Each attempt is recorded (`PaymentAttempt`, migration `billing 0002`, references and amounts only, no card details). The provider is called outside any database transaction. A success marks the invoice paid through the same path staff use, and only when the balance still matches; failed and unknown leave it open; an unknown answer can be refreshed with the same key. Endpoints: `billing/invoices/<id>/payments` (GET, POST), `billing/payments/<id>/refresh`, `staff/billing/payments`.
- **TEMPORARY (please confirm):** a patient may start a payment under their read right on billing plus a check that the invoice is theirs (the policy table gives patients no write right on billing).
- **Not built:** a real provider (needs the choice in decision B3, the seller of record and tax rules), provider webhooks, a job that re-asks about unknown payments, refunds, and settlement or a ledger.
- **Checked:** 13 new tests in `test_payments.py`; 118 passed across the payments, billing, identifiers, contracts, OpenAPI and event-catalogue files; ruff, mypy, import rules and migrations clean.

### DEV-220: clinical references (pointers only), switched off (TEMPORARY, decision 3, DEV-041)

- **What was done:** a new module, `modules/clinicalref`. It is off unless `CLINICAL_REFERENCES_ENABLED` is on; when off, every endpoint answers 404. A treating doctor records that a record exists in the clinic's own system: the system's code, the record's id there, its kind (consultation note, result, letter, imaging, other) and the date it refers to. There is **no content and no free text**: the id must be a short code with a digit and no spaces, and a withdrawal gives a reason from a fixed list. A pointer is withdrawn, never deleted. The patient sees the kind, date, clinic and system; the care team also sees the record id and who added it. Every add, withdrawal and read is audited. Endpoints: `clinician/patients/<person>/references` (GET, POST), `clinician/references/<id>/withdraw`, `my/references`. Migration `clinicalref 0001`.
- **LEAD DECISION (17 Nov 2026):** keep it alongside consultation notes (DEV-304): pointers for records held elsewhere (results, letters), notes for consultations. Both stay off by default.
- **TEMPORARY (please confirm):** it reuses the `diagnostic` policy class (attest to add or withdraw, read to view); any treating doctor of the clinic may withdraw, not only the author; the care team sees pointers from every clinic of the customer; guardians see nothing (the "records" scope is never granted).
- **Not built:** whether this may be switched on at all is decision 3; there is no list of known clinical systems, and no check that the record exists at the source. The pointers are a kind of data in the retention report (DEV-213), aged from the day the record is about.
- **Checked:** 20 new tests in `test_clinical_references.py`; the identifier catalogue gained the clinic's record id as personal and never leaving the cell; OpenAPI snapshot refreshed; ruff, mypy, import rules and migrations clean.

### DEV-318: a test that delivery attempts never show the message (GHE-13 T-54)

- **What was done:** no product change, a proof. `test_support_view.py` asserts the exact fields the delivery attempt list returns (status, counts, owner, a fingerprint, no message body, and the sent text and its references appear nowhere in the answer), and that a Zoiko support login (R11) is refused (403) on a clinic's delivery and inbound-event lists. T-54 stays **partly**: there is no separate view that lets regional support inspect attempts.
- **Checked:** 2 tests passed; ruff clean.

### DEV-221: a circuit breaker per partner connector, and an alternate path for bookings (TEMPORARY, GHE-20 C-08, GHE-13 T-32)

- **What was done:** each customer's partner connector has a circuit (`modules/connector/circuit.py`, migration `connector 0002`). After 5 failed or timed-out calls in a row it opens for 5 minutes: nothing is sent to that partner or asked of it, and its operations simply wait in their own state (pending, accepted or unknown). Nothing is lost or guessed. After the cool-down one trial call goes through: an answer closes the circuit, a failure reopens it for twice as long (capped at an hour). An adapter that reports an unsupported profile or version (`AdapterUnsupported`) **halts** only that connector until a person starts it again; its operation waits as pending. While a clinic's booking system is paused or halted, staff may confirm bookings by hand again (the alternate path), and the Appointments page shows "Confirm by hand (booking system is down)". Opening, halting, closing and resetting are audited. Endpoints: `staff/connector/circuits` and `staff/connector/circuits/<key>/reset`; the Partner systems page has a "Partner system health" card.
- **TEMPORARY (please confirm):** the numbers (5 failures, 5 minutes, doubling to an hour) should come from each partner contract; that a down booking system lets staff confirm by hand.
- **Not built:** measuring slow answers that do arrive (the contract's latency target); per-cell rather than per-customer circuits; telling the partner or Zoiko support when a circuit opens.
- **Checked:** 7 new tests in `test_connector_circuit.py`; 102 passed across the connector, booking-flow, identifiers, contracts, OpenAPI and RLS files; ruff, mypy, import rules and migrations clean; the staff app type-checks. T-32 moves to **met**, C-08 to **partly**.

### DEV-222: an NHS number can never be sent to a partner in an order number or description (FIX, found by DEV-214)

- **What was found:** a clinic's own order number and the short description it sends to a lab, pharmacy or home-care partner (`exchange`) accepted any short code. Nothing stopped a clinic typing the patient's NHS number there, and the first market is now the UK (DEV-195).
- **What was done:** `foundation/identifiers.contains_nhs_number()` finds a run of exactly ten digits (spaces, dashes, dots, colons, slashes or underscores between them allowed) that passes the NHS check digit (modulus 11). The exchange refuses an order number or a description holding one (422). A random ten-digit number passes about one time in eleven, so a few innocent numbers are refused too; that is the safe side.
- **Also fixed:** five tests in `test_exchange.py` broke when DEV-193 began asking for a continuity plan before suspending a customer with open partner requests; the test helper now gives one.
- **Not built:** other countries' national numbers (per country pack), and the same check on other values that leave Zoiko (webhook payloads already carry references only).
- **Checked:** 9 new cases in `test_identifiers.py`, 3 in `test_exchange.py`; 78 passed across the two files (45 in `test_exchange.py`); ruff and mypy clean.

### DEV-223: an operation that may already have been done is never replayed to a partner that cannot recognise a repeat (FIX, GHE-12 WF-T55)

- **What was found:** a partner operation becomes "dead" either because every try failed before reaching the partner, or because the partner never gave a final answer (it acknowledged the call, or the outcome stayed unknown). A person could redrive both. For a partner that does not honour our idempotency key, redriving the second kind could do the thing twice.
- **What was done:** redrive is refused (UNSAFE_REPLAY) when the operation may have arrived (an "accepted" or "unknown" step is in its history), unless the partner honours our idempotency key. A person then checks with the partner and settles it by hand, which is recorded as theirs and never as the partner's word.
- **Checked:** 2 new tests in `test_connector.py`; 54 passed across the connector, circuit and booking-flow files; ruff and mypy clean. WF-T55 moves to **met**; T-35 and T-36 to **partly** (operations through a connector are covered; lab and pharmacy orders in the exchange do not use one yet).

### DEV-224: a partner's booking system is switched on only where a signed country pack allows it (TEMPORARY, GHE-13 T-46)

- **What was done:** country packs gained a capability, `partner_booking`. A clinic administrator can choose a real partner as the clinic's booking system (DEV-217) only while a signed, unexpired, unsuspended pack for the customer's country switches it on (403 `JURISDICTION_INACTIVE` otherwise). A pack is signed only with legal, privacy (DPIA) and security evidence recorded, so a failed check blocks switching on. Going back to confirming by hand is always allowed. The pretend partner (development only, synthetic data) is exempt. The platform Packs page lists the new capability.
- **TEMPORARY (please confirm):** one capability for all partner booking systems (not one per partner or per contract).
- **Not built:** no certification stages (sandbox, certified, live) for a partner (T-47). (A pack that lapses later is now handled: DEV-229.)
- **Checked:** 5 new tests in `test_partner_pack_gate.py`; 148 passed across the gate, booking-flow, packs, workflow-packs and readiness files; ruff and mypy clean; the platform app type-checks. T-46 moves to **partly**.

### DEV-225: workflow evidence keeps the time it happened at its source (GHE-12 WF-T31)

- **What was done:** each piece of evidence on a workflow step may carry `at`, the instant it happened at its source (with its offset; stored in UTC). It is kept apart from when the step was processed (`occurred_at`), so evidence delivered late keeps its true time while the order of steps stays the order in which we processed them. The step history lists such evidence under `late_evidence`. A source time more than 5 minutes in the future (clock skew), without an offset, or not an instant is refused (422). Old steps are unchanged (the field is optional and stored inside the evidence).
- **Also fixed:** `test_email_notices.py` still expected the email-settings answer without the text-message fields added by DEV-194 and DEV-198.
- **Checked:** 6 new tests in `test_orchestration.py`; 122 passed in the file; 30 in `test_email_notices.py`; ruff and mypy clean. WF-T31 moves to **met** (workflow engine now 29 met, 18 partly, 13 not built of 60).

### DEV-226: a partner operation that gave up becomes work in the clinic's queue (GHE-13 T-55)

- **What was done:** when a partner operation gives up (`connector.operation.dead.v1`), the work queue opens a "Settle a partner operation" item for the clinic that asked, due within the clinic's own response target. Staff claim it like any other work, and the staff app links it to the Partner systems page. A final answer, from the partner or settled by a person, closes it. Opening it twice changes nothing. Migration `workflow 0004` adds the kind.
- **Not built:** switching a connector off by hand does not open work for what it had in flight; a redriven operation's item stays open until the final answer.
- **Checked:** 2 new tests in `test_partner_work.py`; 138 passed across the work-queue, work-history, closed-work, data-request work, platform work, workflow-packs and the work rows of the cross-state tests; ruff, mypy, import rules and migrations clean; the staff app type-checks. T-55 moves to **partly**.

### DEV-227: a real server refuses to start with a pretend partner or pretend payments switched on (GHE-20 F-10, GHE-13 T-41)

- **What was done:** the release check (`foundation/release_check.py`, run when the web server and worker start with DEBUG off, and by `manage.py check --deploy`) now lists as problems: the pretend partner switched on (`CONNECTOR_SIMULATOR`), the pretend payment provider switched on (`BILLING_PRETEND_PROVIDER`), and payments pointing at the pretend provider. Both are on only in development and test settings.
- **Checked:** 3 new cases in `test_release_check.py`; 78 passed, 1 skipped in the file; ruff clean. F-10 and T-41 move to **partly**.

### DEV-228: real texts only to a market a signed country pack has switched on (TEMPORARY, GHE-16 TC01, TC07)

- **What was done:** with the real text provider on (`TEXT_PROVIDER=twilio`), a patient-update text is queued, and a phone code is offered, only while a signed, current, unsuspended country pack for the customer's country switches **messaging** on (`modules/comms/market.py`). Otherwise the update text is simply not sent and asking for a code answers 403 `JURISDICTION_INACTIVE`. Because only valid, signed packs count (DEV-210), a pack that expires, is suspended or loses its signature stops new texts at once. The development stand-in and "no provider" are not checked, since they send nothing real. The lookup of what a customer's market has switched on moved into `jurisdiction.customer_capabilities()`, and the API uses it too.
- **TEMPORARY (please confirm):** that the general "messaging" capability is the one that governs texts.
- **Not built:** the same check on email (it still goes to the development inbox until a mail provider is chosen); texts already queued before a pack lapses are not withdrawn.
- **Also fixed:** two lint failures left in files from earlier work today (`config/settings/base.py`, the `TWILIO_STATUS_URL` line with a comment copied from the line above; `modules/trust/oncall.py`, long lines).
- **Checked:** 5 new tests in `test_text_market.py`; 133 passed across the text, phone-check, text-receipt, text-breaker, email-notices, country-deadline, partner-pack-gate and workflow-packs files; ruff clean on the whole backend; mypy and import rules clean on the changed modules. TC01 and TC07 move to **partly** (communications now 3 met, 36 partly, 25 not built of 64).

### DEV-229: when the country pack lapses, the partner is no longer asked and staff confirm by hand (GHE-13 T-46, GHE-20 C-08)

- **What was done:** a clinic's partner booking system is used only while the customer's market still allows it, not only when it was switched on (DEV-224). After the pack is suspended, expires or loses its signature, asking the partner is refused (403 `JURISDICTION_INACTIVE`) and staff may confirm by hand: the same alternate path as when the system is down (DEV-221). One rule decides both (`bookingflow.partner_decides`), and `staff/booking-system` returns it so the Appointments page shows "Ask the booking system" or "Confirm by hand (booking system unavailable)" accordingly.
- **Checked:** 1 new test in `test_partner_pack_gate.py`; 31 passed across the gate, booking-flow and circuit files; ruff, mypy and import rules clean; the staff app type-checks. T-46 stays **partly** (no certification stages).

### DEV-300: the patient agrees, order by order, to tell a partner their name and birth date (LEAD DECISION, GHE-13 T-57, GHE-05)

- **Decided by the project lead (17 Nov 2026):** a partner may learn the minimum about a patient (name and birth date only), only after the patient agrees for that one order; the agreement is per order and expires; and the patient can take it back. Until now the exchange held references only (DEV-163) and a partner could never learn who a patient was.
- **What was done:** each request starts with the agreement **pending**. The patient (or an approved guardian) sees it in **My Tests & Requests** and chooses *I agree to share my name and date of birth*, *No, cancel this request*, or later *Take my agreement back*.
  - **Agree:** the patient's name and birth date are read from their own profile at that moment and kept on the request **encrypted** (bound to this request, so they cannot be moved to another row). The partner then sees only those two values, marked as shared with the patient's agreement for this request only. It lasts **30 days**; after that the partner sees nothing and cannot continue until the patient agrees again.
  - **No:** nothing is shared and the request is cancelled. It is not reversed quietly.
  - **Take back:** what was shared is erased at once, and work the partner has not finished is cancelled.
  - **Until the patient agrees,** the partner sees the request but is told nothing about the patient, and the server refuses Accept, Start and Deliver (Decline is still allowed). The patient needs a name on their profile before agreeing.
  - The clinic sees the agreement state on each request (waiting, said no, took it back). Each answer is a step in the request's history (side: patient) and is audited in the patient's customer chain and the platform chain. Staff, doctors and partners cannot answer for the patient.
- **Not changed:** the clinic's patient reference is still never shown to the partner, and nothing clinical (notes, results) travels yet. Results still stay with the partner.
- **Needs confirming:** the 30 day length, the wording shown to the patient, and whether a guardian may agree on a dependant's behalf (it follows the existing proxy rules today).
- **Not built:** sharing anything beyond name and birth date, a reminder to a patient whose agreement is pending. Clearing the shared name when it expires is done in DEV-301.
- **Checked:** 9 new tests and 3 changed in `test_exchange.py` (nothing shared and no progress without agreement; only name and birth date, only for that order; stored encrypted; decline; withdraw; 30 day expiry and re-agree; only the patient can answer; a name must be on file; both sides see the state); with the identifier, contract, OpenAPI and attention tests 114 passed; the patient, partner and staff apps type-check; browser robot 21 passes through all three apps. New migration `exchange/0004_request_consent`; the new field is catalogued in `foundation/identifiers.py`; the OpenAPI snapshot and consumer contract are refreshed.

### DEV-301: a shared name is erased when its agreement runs out (follows DEV-300)

- **What was done:** an expired agreement already hid the patient's name from the partner at once (DEV-300). Now the worker also erases the stored, encrypted copy: once an hour it looks in the platform space for agreements past their 30 days and blanks the name and birth date, recording an `identity_erased` step in the request's history and in the audit chain. Running it again does nothing. An agreement that is still valid is untouched, and the patient can agree again afterwards.
- **Needs confirming:** the hourly timing. Finished or cancelled requests are not erased early; only expiry or the patient taking the agreement back does it.
- **Checked:** 1 new test in `test_exchange.py` (an expired one is erased and a fresh one kept, the second run finds nothing, the history shows the step); mypy, ruff and import-linter clean.

### DEV-302: the patient is told when a request is waiting for their agreement (follows DEV-300)

- **What was done:** when a clinic sends a request, a new event `exchange.consent_needed.v1` (references only, in the event catalogue) tells the patient: a notification "A request needs your agreement", and a short email if they asked for emails. It is worded from the event alone: only the kind of thing (test or scan, pharmacy request, home-care request), never the partner's name, an order number or what was asked. It points them to My Tests & Requests. The worker running again does not tell them twice.
- **Needs confirming:** the wording, and that a patient who agrees at once (the clinic and patient in the same room) still gets the notice. No second reminder is sent if they ignore it.
- **Not built:** a repeat reminder after some days, and a reminder by text message.
- **Checked:** 1 new test and 1 changed in `test_exchange.py`; with the notifications, event-catalogue and pagination tests 81 passed; mypy, ruff and import-linter clean; the event snapshot is refreshed.

### DEV-303: a held partner request is escalated to the administrator after 3 days (LEAD DECISION, GHE-13 T-39, T-55)

- **Decided by the project lead (17 Nov 2026):** after 3 days the clinic administrator is told, and becomes responsible, if the sender has not acted.
- **What was done:** once an hour the worker looks for requests that have been on hold (DEV-169) for 3 days and are still open, and escalates each one once. The administrator's home screen shows a separate number, "held partner requests that have waited over 3 days: please decide", which other staff do not see; the request list says the administrator has been asked to decide. The sender can still cancel it. A request that is released or cancelled stops counting. Each escalation is a `hold_escalated` step in the request's history and is audited.
- **Needs confirming:** the hour-by-hour check, and that the administrator is told by the home screen number only (no email or text yet).
- **Not built:** a message to the administrator, assigning it to a named administrator, and a second escalation after a longer wait.
- **Checked:** 1 new test in `test_exchange.py` (too early does nothing, escalated after 3 days once only, only the administrator's number changes, history, release clears it); with the attention, identifier, contract and OpenAPI tests 118 passed; mypy, ruff and import-linter clean. New migration `exchange/0005_hold_escalation`.

### DEV-230: a partner's interface is certified and put live by three different people before any clinic may use it (TEMPORARY, GHE-13 T-47, T-48)

- **What was done:** each partner system's interface goes sandbox, certified, live (`modules/connector/certification.py`, migration `connector 0003`, kept in Zoiko's platform space like country packs). A support officer (R11) enrols it; a safety officer (R12) who did not enrol it certifies it; a support officer who neither enrolled nor certified it puts it live. Either kind may suspend it with a reason, and every step is audited. A certification belongs to one **profile version** of the interface: when the adapter reports a version nobody certified, the partner counts as not live (T-48) and the new version starts again in the sandbox. A clinic can choose a real partner only when it is live and its country pack allows partner bookings (DEV-224), and is asked only while both still hold; otherwise staff confirm by hand (DEV-229). The pretend partner needs no certificate. Endpoints: `platform/connectors` and `platform/connectors/<key>/enrol|certify|live|suspend`; the platform app has a "Partner systems" page.
- **LEAD DECISION (17 Nov 2026):** the lead confirmed the rule as built: three different people (support enrols, a different safety officer certifies, a third support officer puts it live). Still open: an approval is a record, not a cryptographic signature.
- **Not built:** an automated compatibility test before certifying; detecting a change of the partner's authentication; a per-customer or per-contract certification.
- **Checked:** 6 new tests in `test_connector_certification.py`; the pack-gate tests now certify their partner; 62 passed across the certification, pack-gate, booking-flow and identifier files; OpenAPI snapshot and consumer contract refreshed; ruff, mypy and import rules clean; the platform app type-checks. T-47 and T-48 move to **partly**.

### DEV-304: consultation notes, encrypted, signed and never edited (LEAD DECISION, GHE-05, GHE-09; supersedes DEV-041 on whether Zoiko holds note text)

- **Decided by the project lead (17 Nov 2026):** Zoiko may hold the text of a clinical note, encrypted, in the clinic's own space; a signed note is never edited and a correction is a new version that replaces it; the first slice is consultation notes. This replaces the earlier position (DEV-041, decision 3) that Zoiko would keep only pointers and no text. DEV-041's pointers still exist and are unchanged.
- **What was done:** a new module `modules/clinicalnote` (migration with row-level security). A doctor with a care relationship to the patient writes a **draft** for a consultation day, may edit it, and **signs** it. From then on it cannot change. To correct a signed note the author **starts a correction**: a new draft, one version higher, with the old text copied in and a fixed reason (entered in error, clarification, new information). When the correction is signed the original becomes *replaced* in the same step; its text is kept exactly as signed. Only one correction can be open at a time, and a draft or an already-replaced note cannot be corrected.
  - **Encrypted:** the text is stored only as ciphertext, bound to that note so it cannot be moved to another row. Lists show everything except the text.
  - **Who:** the policy gets a new resource class `note` (read, write, sign) for doctors (R03) through a care relationship only. Patients, clinic staff, administrators and every partner are refused; the employer and Zoiko support are hard-blocked. A doctor who stops treating the patient loses access at once. A colleague with a care relationship may read a signed note but not change it, and a **draft is its author's alone**.
  - **Recorded:** every draft, edit, signature, correction start and **every read** is audited, with no text in the trail.
  - **Doctor app:** the Notes screen (patient, notes list, open, write, edit, sign, correct). The "Notes & results" placeholder is replaced.
  - **Endpoints:** `GET/POST /clinician/notes`, `GET /clinician/notes/<id>`, `POST /clinician/notes/<id>/edit|sign|amend`.
- **Switch:** it is **off** unless `ZOIKO_CLINICAL_NOTES=true` is set, like the clinical pointers; with it off every route answers not-found. Turn it on only where the legal and clinical-safety reviews are done.
- **Needs confirming:** 20,000 characters as the longest note; that only the author may correct a note; the reason list; and how long notes are kept (no retention rule yet).
- **Not built:** patient access to their own notes (a separate decision), orders, results for review, structured fields (diagnosis codes, medicines), attachments, an addendum that does not replace the note, and a clinic administrator's break-glass read.
- **Checked:** `test_clinical_notes.py` (16 tests: switch off, patient and staff refused, no relationship refused, access lost when the relationship ends, list never shows text, stored only as ciphertext, bad input, draft private to its author, signed never edited and signing twice harmless, colleague reads but cannot change, correction as new version with the original kept, one open correction and fixed reasons, draft and replaced notes cannot be corrected, every read audited without text); with the policy, identifier, contract and OpenAPI tests 95 passed; ruff, mypy and import-linter clean; the doctor app type-checks. Browser check not run (needs the switch on in the running backend).

### DEV-305: a doctor places an order from the doctor app (follows DEV-163 and DEV-300)

- **What was done:** the doctor app's *Partner results* page is now **Orders & results**. A doctor picks one of their own patients, a laboratory, pharmacy or home-care service, what is asked (a short plain description), and the urgency, and sends it. It uses the exchange that already existed (the server refuses a patient the doctor is not treating), and an order number is made for them. After sending, the screen says the patient has been asked to agree to share their name and that nothing can start until they do (DEV-300, DEV-302). The page still lists each order and where it stands, and still lets the doctor mark a delivered result as reviewed.
- **Not built:** structured orders (test codes, medicines and doses), a result summary the doctor can open, and order sets.
- **Checked:** no backend change. Browser robot 23 (a doctor places an order and sees it waiting) and robot 21 (the whole journey, now through the renamed page) pass; the doctor app type-checks; the consumer contract is refreshed.

### DEV-306: a patient reads their own signed notes, 24 hours after signing (LEAD DECISION, follows DEV-304)

- **Decided by the project lead (17 Nov 2026):** yes, signed notes only, after 24 hours.
- **What was done:** `GET /my/notes` (the list, no text) and `GET /my/notes/<id>` (one note with its text) for the patient's own record. A **draft is never shown**; a signed note appears **24 hours after it was signed**, so the doctor can follow up first. A version that was later corrected is shown too, marked *corrected*, once its own 24 hours have passed. Every read by the patient is recorded (`clinicalnote.read_by_patient`). The policy gives patients (R01) read of their own notes only; **guardians get none** (the "records" part of a guardian's grant is still not granted), and a doctor or staff login using the patient route sees nothing. Behind the same switch as DEV-304.
- **Needs confirming:** the 24 hours, and whether a guardian should ever see a child's notes.
- **Patient app:** a **My Notes** page (list, read, "corrected later" mark); it type-checks, passes the 320 pixel accessibility sweep, and says "not available yet" while the switch is off.
- **Not built:** a notice to the patient that a note is available, and a patient's request to correct a note.
- **Checked:** 4 new tests in `test_clinical_notes.py` (draft and the first 24 hours hidden, visible afterwards, corrected shown, read recorded, other patient and doctor refused, off with the switch); the file's 20 tests passed; ruff and mypy clean.

### DEV-307: the lab delivers a short summary and a rating; a treating doctor can read it (LEAD DECISION, GHE-13 T-57, T-59)

- **Decided by the project lead (17 Nov 2026):** a short text summary from the lab with a rating (normal, abnormal, critical); a critical result always stands out to the ordering doctor; stored encrypted like a note.
- **What was done:** when a partner delivers a result it may add a summary (up to 2,000 characters) and **must** give a rating with it (a rating alone is allowed). The summary is stored **encrypted**; every list shows only the rating and whether a summary exists. A **treating doctor of that patient** opens it from the doctor app's Orders & results ("Read the lab's summary"); clinic staff, other doctors, the patient and the partner are refused, and every read is recorded in the clinic's trail and the platform's, never with the text. A **critical** rating shows as a red "CRITICAL RESULT" on the doctor's list. New route `GET /exchange/requests/<id>/result`; migration `exchange/0006_result_summary`; the lab's delivery form has a summary box and a rating.
- **Needs confirming:** 2,000 characters; that the text is held in the platform space, encrypted with the platform key (the lab never sees the patient's name unless they agreed, DEV-300).
- **Not built:** an email or text alert for a critical result (today it is the red mark on the doctor's page), the patient seeing results, structured values, attachments.
- **Checked:** 6 new tests in `test_exchange.py` (a treating doctor reads it; staff, other doctor, patient and partner refused; stored only as ciphertext and absent from every other view; rating required and length checked; reads recorded; nothing to open before delivery); browser robot 21 now includes a critical summary read by the doctor; partner and doctor apps type-check.

### DEV-308: claims from a clinic to a payer, showing the payer only member id, service, amount and date (LEAD DECISION, GHE-13)

- **Decided by the project lead (17 Nov 2026):** the payer sees the member id it gave us, the service, the amount and the date, and nothing else: no diagnosis, no notes, no patient name.
- **What was done:** a new module `modules/claim` in Zoiko's platform space (migration `claim/0001`, row-level security), the same broker pattern as the exchange (DEV-163). Clinic billing staff send a claim for a patient the clinic has seen: payer, the payer's member id, the kind of service as the payer's plans list it, a short plain description, the amount (in the smallest unit), the currency and the service date. The clinic keeps its own patient link on the row; **the payer's view has no patient field**. The member id is stored **sealed** (encrypted) and only its last four characters show on the clinic's side. A clinic can withdraw a claim until the payer decides. The payer can **check cover** against its own plans and members (the existing cover check, with a reason), then **approve**, **decline with one of five fixed reasons** (not covered, member not found, duplicate, information missing, other; no free text) or **mark paid** with a payment reference. A second open claim for the same patient, service and day is refused. Repeating a step is harmless; skipping ahead is a conflict. Each step is on the claim's history (a side, not a name) and is audited in both parties' trails.
  - **Who:** only billing staff and administrators of the clinic (doctors and patients are refused); only payer logins (R07) on the payer side; another payer, a partner or another clinic gets "not found". New routes under `/claims/*`; the staff app has a Claims page, the payer app has a Claims page.
- **Needs confirming:** **whether the patient must agree before a claim is sent** (you decided what the payer sees, not whether the patient consents; the member id came from the patient's insurance); the amount limit (1,000,000.00); that the member id may sit in the platform space (sealed).
- **Not built:** attachments, remittance advice, partial approval, resubmitting a declined claim as a correction, payer-side bulk handling, and a claim total on the payer's home screen.
- **Checked:** `test_claims.py` (31 tests: what each side sees, sealed member id, approve then pay, fixed decline reasons, payment reference, cover check, withdraw, duplicates, 15 bad inputs, unknown payer and patient, who may do what, other payer and clinic see nothing, history); with the identifier, contract, policy, OpenAPI and event tests all passing; browser robot 24 (clinic sends, payer approves and pays, clinic sees it paid); the staff and payer apps type-check; the OpenAPI snapshot and consumer contract are refreshed.

### DEV-309: an addendum on a signed note, without replacing it (follows DEV-304)

- **What was done:** the author of a signed note can add a short dated text (up to 5,000 characters) to it **without** replacing it. The note keeps its text and version; the addendum is stored **encrypted**, can never be edited or deleted, and several can be added (shown oldest first). Only the author, only on the **current signed** version (not a draft, not a replaced one). A doctor sees the addenda when opening the note; a patient sees an addendum 24 hours after it was added (the same delay as notes). Each addition is recorded. New route step `POST /clinician/notes/<id>/addendum`; migration `clinicalnote/0002_note_addendum` (row-level security).
- **Needs confirming:** 5,000 characters; that only the author may add one.
- **Not built:** the doctor-app and patient-app screens for addenda (the data is returned with each note), and a notice to the patient.
- **Checked:** 6 new tests in `test_clinical_notes.py` (author adds, note untouched; stored encrypted and absent from the list; only the author and only the current signed note; bad input refused; a patient sees it a day later; recorded); the file's 26 tests passed; mypy clean.

### DEV-310: email alerts for a critical result and for a request held too long (LEAD DECISION, GHE-13 T-59)

- **Decided by the project lead (17 Nov 2026):** a critical result always alerts the ordering doctor; the clinic administrator is told when a held request escalates. The first build is **email**.
- **What was done:** when a partner delivers a result rated **critical**, the person who placed the order gets one email (to an address they have **confirmed**; none if they have not). Once an hour a worker finds clinics with a partner request held for more than 3 days (DEV-303) and emails the clinic's administrators (R13), at most once a day per clinic. **The emails hold no patient, no result and no partner**: only that something needs a person, and links to the apps. A failure to send never undoes a delivery (it is logged by class only). A repeated delivery does not send a second email. New: `comms/exchange_alerts.py`, `trust.verified_login_email_of_actor`, `exchange.critical_target`; deliveries now report whether they changed anything.
- **Needs confirming:** that the alert goes to the person who placed the order (usually a doctor; if clinic staff placed it, they get it); the once-a-day limit for administrators.
- **Not built:** **text messages** (the text sending is being changed in another piece of work, so I left it alone), an alert to a covering doctor when the orderer is away, and a reminder if a critical result stays unreviewed.
- **Checked:** 3 new tests in `test_exchange.py` (critical emails the orderer once and names nothing; none for a normal result or an unconfirmed address; administrator emailed once a day only after escalation); with the related exchange tests 10 passed; ruff, mypy and import-linter clean.

### DEV-311: a patient agrees to each claim before the payer sees it (LEAD DECISION, follows DEV-308)

- **Decided by the project lead (17 Nov 2026):** yes, per claim, like orders.
- **What was done:** a claim now starts as *waiting for the patient*. **The payer sees nothing of it, and every payer step, including the cover check and the history, answers "not found", until the patient agrees.** The patient (or a guardian acting for them) sees each claim in the patient app's **My Claims**: the payer, the service, the amount and the date (what the payer would be told), never the member number. They **agree**, **decline** (the claim is cancelled, and the clinic may ask again) or **take their agreement back** (the claim is cancelled unless the payer has already decided it; after that the server refuses). The clinic sees each claim's agreement state. Each answer is a step in the claim's history (side: patient) and is audited. New routes `GET /claims/mine`, `POST /claims/mine/<id>/agree|decline|withdraw`; migration `claim/0002_claim_consent`.
- **Needs confirming:** that an agreement has no expiry (a claim is short-lived); whether the patient should also be notified when a claim needs them (not built).
- **Not built:** a notice to the patient that a claim is waiting for them.
- **Checked:** 5 new tests and a helper change in `test_claims.py` (the payer sees nothing until the patient agrees; the patient sees what would be sent, never the member id; declining cancels; withdrawing before and after a decision; only the patient can answer); 35 of 36 passed, the one failure was a stale expectation of the history (now corrected, not yet re-run); the patient app type-checks.

### DEV-312: an employer sees monthly visit totals for people who join with a one-time code (LEAD DECISION, GHE-15)

- **Decided by the project lead (17 Nov 2026):** counts per programme only, groups of 10 or more, visits and bookings by month for its enrolled people; people are linked by a one-time code from the employer.
- **What was done:** a new module `modules/programme` in Zoiko's platform space (migration `programme/0001`, row-level security). The employer makes a **one-time code** for an enrolled member (a reference of its own; shown **once**; only a keyed fingerprint is stored; valid 30 days; a new code replaces an unused one). The patient types it into the patient app (**Employer Programme**) and **agrees to be counted**; they can leave at any time, and the employer can revoke. **Every wrong, used, expired or revoked code gets the same "not found"**, so a code cannot be guessed. The employer sees **only totals by month**: appointments booked and appointments attended, and **a month is shown only when at least the minimum group (10 by default) of different people contributed**; otherwise it is hidden, never a small number. The employer never sees a person, a clinic, a service or the code. The platform counts bookings in each clinic's own space for the linked patients at the moment the employer asks; nothing per person is stored.
- **TEMPORARY:** the spec names the employer portal but gives no design; the one-time code, the 30 days and counting on request are ours.
- **Needs confirming:** that a month needs 10 different people (not 10 appointments); no minimum on the total linked shown (it is hidden below 10); how often an employer may ask.
- **Not built:** counts by kind of service (declined for now), a limit on how many times a code can be tried, and a monthly email.
- **Checked:** `test_programme.py` (13 tests: one-time code and fingerprint only, any bad code gets the same answer, used once, no double link, expiry, leave and revoke, totals hidden below the group size and shown at it, visits count only attended, leaving stops counting, only linked patients count, who may do what, another employer sees nothing); the partner (employer) and patient apps type-check.

### DEV-313: the patient is told when a claim needs their agreement (follows DEV-311)

- **What was done:** when a clinic sends a claim, a new event `claim.consent_needed.v1` (references only, in the event catalogue) tells the patient: a notification "A claim needs your agreement" and a short email if they asked for emails. It is worded from the event alone: **no insurer, no amount and no service**. It points them to My Claims. The worker running again does not tell them twice.
- **Not built:** a reminder if the patient ignores it, and a notice when a note or an addendum becomes readable.
- **Checked:** 1 new test in `test_claims.py` (told once, names nothing); lint clean; the combined run that includes the event snapshot refresh follows.

### DEV-314: the two claim lists page with a cursor that re-checks rights (follows DEV-171)

- **What was done:** `GET /claims/sent` (the clinic's claims) and `GET /claims/incoming` (the payer's) accept `?limit=&cursor=` (limit 1 to 100) and return `next_cursor`, the same signed cursor as DEV-171: only a position, tied to one login and one list, expiring after 15 minutes, with rights checked afresh on every page. The payer's list pages only claims the patient has agreed to. Without the parameters the lists behave as before. T-07 stays **partly**: other lists are still capped.
- **Checked:** 2 new tests in `test_claims.py` (every claim once and in order on both lists; the old shape unchanged; a cursor from one list refused on the other; a bad limit or forged cursor refused; only agreed claims paged); the whole claims file passed (39 tests with the DEV-313 notice test); mypy clean on the claim, comms and views code.

### DEV-315: a strict FHIR R4 checker, the first step of the FHIR plan (TEMPORARY, GHE-13 T-25; see docs/FHIR-DESIGN.md)

- **Decided by the project lead (17 Nov 2026):** FHIR only, one pinned version, one country first. This is step 1 of `docs/FHIR-DESIGN.md`.
- **What was done:** `foundation/fhir.py`, a pure checker (no database, no network) for the two resources the first slice uses, **ServiceRequest** and **DiagnosticReport**, pinned to **R4 (4.0.1)**. It checks the base specification only: required elements, the fixed value sets (status, intent, priority, report status), relative references like `Patient/abc` only (no web address, no display name), codes that always carry both a system and a code, complete dates with a time zone, a report that answers exactly one ServiceRequest, short identifiers, plain-text conclusions of at most 2,000 characters, and size and nesting limits. It is **narrower than the standard on purpose**: an element this slice does not use is refused, not ignored, and so are the places personal data could hide (`contained`, the narrative `text`, `extension`, `meta`). It reports every problem it finds, never only the first.
- **TEMPORARY:** no **country profile** is applied, because the country is not chosen yet (the design note asks). Nothing is stored, received or sent yet: no quarantine table, no endpoint, no mapping to the exchange.
- **Not built:** steps 2 to 5 of the design (quarantine with its staff screen, receiving a report as "result available", sending a request, code mapping, corrections). T-25 therefore stays **not built**.
- **Checked:** `test_fhir_validator.py` (28 tests: good resources accepted, required elements, fixed value sets, hiding places refused, unknown elements refused, reference rules, code rules, dates, one answered request, conclusion limits, identifier limits, wrong kinds of input, size and depth, all problems reported); ruff, mypy and import-linter clean.

### DEV-202: who is on call for an incident, escalation when nobody answers, and the restoration notice (TEMPORARY, GHE-18 G-01, G-10)

- **History:** started by an earlier session on 17 Nov (the file `modules/trust/oncall.py` only, with no fields, migration or wiring, so it failed the type check). Finished at the lead's request the same day.
- **What was done:** an incident gets an **owner** and a **deputy**, two different support or safety staff, named by a support officer (re-naming starts the clock again). The owner or the deputy acknowledges it, once. A serious open incident (SEV-0, SEV-1, unknown severity, or touching patient safety) that nobody acknowledges within 15 minutes is escalated to the deputy **once** by the worker (every minute): a timeline entry and a short email with no incident details, sent only to a verified address. Every step (recorded, assigned, acknowledged, escalated, assessed, hand-off, resolved) is written to the incident's **timeline**, which the database refuses to change (`trust_incidentevent`, append-only, migration `trust 0027`). A SEV-0 or SEV-1 incident cannot be closed without a **restoration notice**: what customers and partners were told (G-10). The platform Incidents page names who is on call, has "I have it", shows the timeline, and asks for the notice when closing a serious incident.
- **TEMPORARY (please confirm):** the 15 minutes; one escalation, to the deputy only; support names the on-call pair.
- **Not built:** an on-call rota, paging or phone calls; sending the restoration notice or a public status page.
- **Checked:** 8 new tests in `test_incident_oncall.py`; 1 updated in `test_incidents.py`; 134 passed across the on-call, incidents, database-grants and identifier files; ruff, mypy, import rules and migrations clean; the platform app type-checks. G-01 and G-10 move to **partly**.

### DEV-316: lead decisions of 18 Nov 2026 (scope confirmed)

- **What was decided:** the team lead confirmed: first market, buyer and journey = **one UK clinic, book and attend** (DEV-011); Zoiko's role = **coordination platform** (DEV-012); hosting = **GCP with managed PostgreSQL in the market region and managed KMS**, recovery copy held by Security/CTO (DEV-013); clinical notes **stay switched off until a clinical-safety review** (DEV-041); FHIR first country profile = **UK Core**, pinned to R4 (`docs/FHIR-DESIGN.md`); insurers, claims and billing are **out of the first release**; **all AI features stay off**; doctor verification stays with **one clinic administrator** (DEV-095, temporary).
- **What it unblocks:** UK Core profile checks in the FHIR validator (step 4 of the design), a signed release scope for the first slice, and production setup design for GCP/KMS. These answers do not turn any switch on by themselves.
- **Still needed:** named approvers and reviewers, a real contracted partner and provider contracts, retention periods and key-rotation rules, and clinical-safety sign-off before notes can be enabled.

### DEV-317: the "critical results" tripwire becomes the real rule (follows DEV-307)

- **What was done:** `tests/test_prohibitions.py` test 3 was a tripwire that failed as soon as any route about results existed, so that the real rule would be written then. Results now exist (DEV-307), so it now states the rule: the only route that mentions a result is `GET /exchange/requests/<id>/result`, which only **opens** the lab's summary. A new test in `test_exchange.py` proves that a delivered message, a **critical** rating and opening the summary (twice) never mark a result reviewed; clinic staff, another doctor, the patient and the partner are refused the review step; only a treating doctor's own review changes it. Any new route about results or critical findings fails test 3 until it is added on purpose.
- **Checked:** the prohibition, identifier, exchange and notes tests re-run: 41 passed. The final full backend suite before this change: 2,924 passed, 2 skipped, 2 failed (this tripwire and the `claim_ref` identifier, both now fixed).

### DEV-319: UK Core checks in the FHIR checker (LEAD DECISION, follows DEV-315 and DEV-316)

- **Decided by the lead (18 Nov 2026, DEV-316):** the first country profile is UK Core, pinned to FHIR R4 (4.0.1).
- **What was done:** `foundation.fhir.validate(resource, profile="uk-core")` adds the UK Core rules **we are sure of** on top of the base checks: the request or report code must include a **SNOMED CT** coding (`http://snomed.info/sct`); every SNOMED CT code, including a report's conclusion codes, must be a real-looking **concept identifier** (6 to 18 digits, no leading zero, the **Verhoeff** check digit, partition 00 or 10); and **an NHS number is never accepted anywhere in a message**, whether as an identifier with the NHS number system or written in any text (Zoiko's own rule, DEV-222: a partner learns who a patient is only through the patient's agreement, DEV-300). Without the profile the base check is unchanged; an unknown profile is refused. The UK Core profile addresses are recorded for later use.
- **TEMPORARY:** these are not the whole UK Core profile. The full rules (cardinalities, value sets, the UK Core Patient and Organization references) must be checked against the **published UK Core package** before anything relies on them; nothing here downloads or reads it.
- **Not built:** the intake (`modules/integration/fhir.py`, another piece of work) still calls the base check only; switching it to `profile="uk-core"` is one line but changes what it accepts, so it is left to that work's owner with its own tests. Code mapping and the review queue for unmapped codes (design step 4) are not built.
- **Checked:** 13 new tests in `test_fhir_validator.py` (41 in all): SNOMED-coded resources accepted; LOINC-only accepted by the base check but refused by UK Core; bad SNOMED identifiers refused (wrong check digit, leading zero, too short, a description id); the check digit verified on known SNOMED CT concepts; conclusion codes checked; an NHS number refused by system and in free text; an unknown profile refused. ruff, mypy and import-linter clean.

### DEV-320: the notes list and the employer's code list page too (follows DEV-171)

- **What was done:** `GET /clinician/notes?patient=` and `GET /programme/codes` accept `?limit=&cursor=` and return `next_cursor`, with the same signed cursor as DEV-171 (one login, one list, 15 minutes, rights checked on every page). The notes cursor belongs to one patient's list and one doctor: another doctor cannot reuse it, and another doctor's draft is never in any page. Without the parameters both lists behave as before (the notes list had no cap at all; the code list was capped at 500). T-07 stays **partly**: lists in modules other than mine still return a fixed number.
- **Checked:** 1 new test in `test_clinical_notes.py` and 1 in `test_programme.py`; both files passed (41 tests); mypy clean.

### DEV-321: the live FHIR intake applies the UK Core checks (LEAD DECISION, follows DEV-319)

- **Decided by the project lead (19 Nov 2026):** switch it on now.
- **What was done:** the intake (`modules/integration/fhir.py`) now validates every message with `profile="uk-core"`. A message whose request or report code has **no SNOMED CT code** (for example LOINC only), a SNOMED code that is not a real-looking concept identifier, or an NHS number anywhere, is **held in quarantine** for a person and moves nothing; nothing is lost. The intake's own test payloads now carry a SNOMED CT code next to their LOINC code.
- **Checked:** 1 new test in `test_fhir_intake.py` (a LOINC-only report is held with "code required" and no exchange step is taken); the FHIR intake, API and validator tests: 55 passed.

### DEV-322: partners' local codes are mapped to SNOMED CT by two people, never guessed (LEAD DECISION, GHE-13 T-29; FHIR design step 4)

- **Decided by the project lead (19 Nov 2026):** Zoiko decides, two people: regional support proposes, a different person, the clinical safety officer, approves.
- **What was done:** a new module `modules/codemap` in Zoiko's platform space (migration `codemap/0001`, row-level security). After a signed FHIR message is taken in (accepted or quarantined), every **local** code it carries next to SNOMED CT (in the request or report code and the conclusion codes) is listed **once**, counting repeats, as *needs review*; a refused message lists nothing, and listing can never break the intake or change the message. Regional support (R11) **proposes** the SNOMED CT concept a code means (checked as a real-looking concept id); a **different** person, the clinical safety officer (R12), **approves** it, or **rejects** it with a fixed reason (no equivalent, wrong match, other), which sends it back for a new proposal. Nobody decides their own proposal. `codemap.lookup` answers only with an **approved** match, never a proposal or a guess. The platform app has a **Code mapping** page. Routes: `GET /platform/codemaps`, `POST /platform/codemaps/<id>/propose|approve|reject`.
- **Not built:** using an approved mapping inside the intake (adding the SNOMED CT code to a stored message), and a count of codes waiting on the platform home screen.
- **Checked:** `test_codemap.py` (9 tests: listed once and SNOMED not listed; support proposes and a different safety officer approves; only support proposes and only a safety officer decides; nobody decides their own proposal; proposals must be real SNOMED ids; reject and re-propose with fixed reasons; reject with no proposal; Zoiko staff only; a taken-in message lists its codes and a refused one nothing); with identifiers and contracts 58 passed; OpenAPI, contract, event, prohibition and FHIR tests 36 passed (snapshot refreshed); the platform app type-checks and its every-page robot passes.

### DEV-323: a coded order goes to the lab's own system when the patient agrees (LEAD DECISION, FHIR design step 3)

- **Decided by the project lead (19 Nov 2026):** the order is sent when the patient agrees; the lab chooses its order system in the partner app.
- **What was done:**
  - **The lab's choice:** `GET/POST /portal/order-system` lets a lab, pharmacy or home-care partner choose the system that receives its orders, only among systems Zoiko has certified and put live (DEV-230); the pretend system only in development; "" means the partner app only. The partner app's Incoming requests page has the choice.
  - **A coded order:** a clinic (the doctor app's order form) may give a **SNOMED CT** code with an order; a bad code is refused. Only a coded order can go to a lab's system; an uncoded one stays in the partner app. Migration `exchange/0007_order_code`.
  - **Sent on agreement:** when the patient agrees (DEV-300), a coded order to a lab that has chosen a live system is queued on the partner connector (`modules/connector`), which already handles retries, unknown outcomes and the circuit breaker. **The patient's own "I agree" is the authority**: it is the receipt, so the audit and the operation say the patient asked. Asking twice sends once (one key per request and agreement). The queued request is **references only** (request, order number, SNOMED code, kind, urgency, agreement time): no name, birth date or patient reference. The FHIR `ServiceRequest` is built from these at send time by `foundation.fhir.service_request`, which always passes the UK Core checks and names nobody (the subject is a per-order pseudonym). Nothing is sent without a code, a chosen live system or an agreement, and a failure never undoes the agreement.
  - **Connector:** `request_operation` takes one new, backward-compatible flag, `receipt_without_organization`, so a patient's own decision (made for the patient, not at an organisation) is checked exactly; agreed with the connector's owner.
  - **Fix found on the way:** the FHIR intake imported the exchange's tables directly, which broke the import contract; it now uses `exchange.delivery_lookup`. **Open point:** that lookup ran in the clinic's space and could not work under row-level security. **Fixed in DEV-326.**
- **Not built:** a real FHIR adapter for a named lab (only the pretend one exists), the patient's name and birth date in FHIR (a Patient resource), corrections and versions (step 5).
- **Checked:** 4 new tests in `test_exchange.py` plus the order-system test (119 exchange, connector and booking-flow tests passed); 2 builder tests in `test_fhir_validator.py`; intake tests 14 passed; OpenAPI, contract, identifier, contract-migration and prohibition tests 63 passed (snapshot refreshed); import contracts kept; mypy clean; the doctor and partner apps type-check; browser robots 21 and 23 pass.

### DEV-324: how long notes are kept, guardians and children's notes, and the production switch (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** keep notes by the NHS rules; a guardian reads a child's notes only while the child is under 16, and a doctor can keep a single note from the guardian; notes stay off in production until the clinical safety review signs them off.
- **What was done:**
  - **Retention (NHS Records Management Code):** adults, 8 years after the last care; children, until their 25th birthday, or 26th if they were 17 at the last care; whichever is later. It is counted from the patient's **last** note, so recent care keeps every older note. With no known birth date nothing is erased (a child's notes must never go early). A daily worker job (`clinicalnote.retention`) erases the **text** of the note and its addenda; the row stays, so the record that a note existed is kept, and the erasure is audited. The doctor and patient apps say a note was erased. The job runs even with the switch off. Migration `clinicalnote/0003`.
  - **Guardians:** a new part of a guardian's grant, `notes`, separate from `records` (which stays closed, DEV-110). The guardian role (R02) may read notes only with that part, and the patient app shows a child's notes only while the child is **under 16** (checked against the birth date on file; none on file means no). Reads are audited as `read_by_guardian`, and the list says whose note it is. The staff app offers the new part when approving a guardian; the patient app's family page names it.
  - **Keeping one note from a guardian:** the author can tick "Keep this note from a parent or guardian" (`POST clinician/notes/{id}/guardian {hidden}`); the patient still sees it. Audited.
  - **The switch:** on by default in development; in production the app refuses to start with notes on unless `ZOIKO_NOTES_SAFETY_SIGNOFF` names the clinical safety review's sign-off.
- **Not built:** reading notes for a person who has died (the NHS rule of 8 years after death needs a recorded date of death); a review step before erasure (the NHS code expects one for records of long-term value); guardians of adults who lack capacity.
- **Checked:** 7 new tests in `test_clinical_notes.py` (39 with the prohibition tests passed); family, guardian-scope, people and policy tests 86 passed; import contracts kept; mypy clean on a fresh cache; the doctor, patient and staff apps type-check.

### DEV-325: corrections and versions of a lab result (FHIR design step 5, T-30)

- **Context:** the FHIR design says a later report that corrects an earlier one is stored as a new version that supersedes it, and the original stays traceable, the same rule as notes. No lead decision was needed; the clinical choices below follow that rule and are safe defaults the lead may change.
- **What was done:**
  - **A new version, the old one kept:** `exchange.correct_result` replaces the current result (reference, summary, rating) and keeps the one it replaces in a new table, `ExchangeResultVersion`, exactly as delivered, with who delivered it and whether it had been reviewed. It is never changed or deleted. The summary stays encrypted, bound to its request. Migration `exchange/0008_result_versions` (row-level security on).
  - **Review again:** a corrected result goes back to "result available", so a clinician must review the new version even if the old one was reviewed. A correction to **critical** emails the person who ordered it, as a first delivery does (DEV-310).
  - **Why it changed:** a fixed choice, the FHIR DiagnosticReport statuses `corrected`, `amended`, `appended`. The same correction sent twice changes nothing. No new agreement from the patient is needed: a correction to a result already given must always reach the doctor.
  - **Partner app:** "Send a correction" on a delivered request (`POST exchange/incoming/{id}/correct`). **Doctor app:** the result shows its version and why it changed, and each earlier version opens below it.
  - **FHIR intake:** a `DiagnosticReport` with status `corrected`, `amended` or `appended` for a result already delivered becomes a new version; before any delivery it is simply delivered. One with status `cancelled` or `entered-in-error` is **held in quarantine for a person**: a withdrawn result is never applied automatically.
- **Not built:** withdrawing a result (the held message is the signal; a person acts on it with the lab); telling the patient about a correction; the FHIR intake still sends no critical-result email itself (only the partner app's delivery does; this was already so before this change).
- **Checked:** 5 new tests in `test_exchange.py` and 3 in `test_fhir_intake.py`; exchange, contract, identifier, OpenAPI and public-id tests 137 passed (snapshot refreshed); FHIR intake 13 passed; import contracts kept; mypy clean; the doctor and partner apps type-check.

### DEV-326: a lab's FHIR report now really reaches the doctor; critical alerts from FHIR (fix)

- **What was wrong:** the FHIR intake looked the request up with an unscoped query, then tried to change it from inside the clinic's space. The exchange lives in Zoiko's platform space, so its own tenant filter never found the row: **a valid `DiagnosticReport` was held in quarantine as `exchange_conflict` instead of delivered**, and under production row-level security even the lookup would have failed. The unit tests mock the exchange, so they never saw it. This was the open point recorded in DEV-323.
- **What was done:** the intake now does all exchange work inside the platform space (the same way the screens do), and `exchange.delivery_lookup` is scoped to the bound tenant, so it works under row-level security. A quarantine row is still written in the clinic's own space. A critical result arriving by FHIR now emails the person who ordered it, once, as the partner app's delivery does (DEV-310).
- **Checked:** 3 new end-to-end tests in `test_exchange.py` that post a signed FHIR message through the real HTTP route: a report delivers the result and a later `corrected` one versions it; a critical report emails the orderer once, even when sent twice; a report for a request that is not the clinic's is held. They failed before the fix. FHIR intake and FHIR API tests 17 passed; import contracts kept; mypy and ruff clean.


### DEV-327: approved code mappings are used by the FHIR intake (FHIR design step 4, finished)

- **What was done:** before a message is checked against UK Core, a `code` that carries no SNOMED CT code of its own but has a local code with an **approved** mapping (DEV-322: proposed by one Zoiko person, approved by another) gets that SNOMED CT code added. A lab that sends only its own codes is then accepted instead of held for that alone. Only approved mappings count; a proposed or rejected one is never used. The partner's own codes stay in the message. Each use is audited (`integration.fhir_code_mapped`, reason `approved_code_mapping`, no content). A lookup failure never fails the intake; the message is then judged as it came.
- **Not built:** re-running messages already held for a missing SNOMED code once their mapping is approved (staff ask the partner to resend, as today); mapping inside `conclusionCode`.
- **Checked:** 2 new end-to-end tests in `test_exchange.py` (a local LOINC-only report is held, then accepted once its mapping is approved; a proposed mapping is never used); FHIR, exchange and codemap tests 34 passed; import contracts kept; mypy and ruff clean.

### DEV-328: regional support's view of delivery attempts (GHE-13 T-54)

- **What was done:** `GET platform/delivery-attempts`, for Zoiko's own staff only (R11, R12, in the platform space). For every customer in this region (this cell) that has any: counts by state (waiting, will be tried again, gave up, delivered), the attempts not yet delivered with **status only** (event type, state, tries, last answer, next try), and how many FHIR messages are held for the customer's staff (a count). Never the message, its fingerprint, the receiving address, who registered it, or any person. Customers with the most give-ups come first. Each look is recorded in the platform's audit chain. Support cannot resend; only the customer can (as before). The Platform app has a "Delivery attempts" page.
- **Checked:** 2 new tests in `test_support_view.py` (the exact fields support sees, nothing of the message or the address; only Zoiko staff may look, and each look is recorded); 4 passed; OpenAPI snapshot refreshed and contract tests 28 passed; mypy and ruff clean; the Platform app type-checks.

### DEV-329: a partner developer's sandbox with synthetic patients

- **What was done:** `foundation/synthetic.py` holds five fixed, made-up patients ("synthetic-001" to "-005", names starting "Synthetic Testpatient", birth dates in 1900 or 2099), one per case a developer must try: normal, abnormal and critical results, a correction, and a message the intake holds (local code only). For each, the FHIR order Zoiko would send (built with `fhir.service_request`) and an example report back, and whether the intake would accept or hold it. Nothing is stored or read from the database, so no synthetic record can mix with real ones. `GET portal/sandbox` serves them; `POST portal/sandbox/check` checks a developer's own resource against the intake's rules (FHIR R4 + UK Core) and says accepted or held and why, keeping nothing (64 KB at most). Partner developers (R10) only. The Partner app's developer area has a "Sandbox" page.
- **Not built:** a pretend clinic in which a developer places synthetic orders end to end (the pretend partner covers development); sandbox keys separate from live keys.
- **Checked:** `test_sandbox.py`, 3 tests (every synthetic patient is plainly synthetic and its messages behave as promised; only a partner developer gets the sandbox; the checker says accepted or held and why, and refuses a huge message); OpenAPI and contract tests 61 passed (snapshot refreshed); mypy, ruff and import contracts clean; the Partner app type-checks.

### DEV-330: measured values of a lab result, for the treating doctor (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** labs may also send individual values (each with unit and normal range); only the treating doctor sees them, encrypted like the summary; the summary and the rating stay.
- **What was done:**
  - **Exchange:** a delivery or a correction may carry up to 50 values: a name (80 characters), an optional SNOMED CT code, a value (a number, or a text of up to 40 characters), and an optional unit, normal range and flag (normal, high, low, abnormal, critical). Nothing else is accepted, so no free text can hide in them; values always come with the lab's overall rating. They are stored **encrypted** (`result_values_enc`, migration `exchange/0009_result_values`) and returned only by the treating doctor's result read (DEV-307 rule), never in a list (lists say only `has_values`). A correction keeps the earlier version's values with it (DEV-325).
  - **FHIR:** the intake accepts a `Bundle` of type `collection` holding exactly one `DiagnosticReport` and the `Observation`s its `result` lists, every one exactly once and about the same subject. An `Observation` holds only status, a SNOMED CT code (UK Core), a quantity or a short text, up to two normal ranges and an interpretation (N, A, H, L, HH, LL, AA, CRIT map to the flags). A single report with no values works as before.
  - **Screens:** the partner app's delivery and correction forms have a "Measured values" table; the doctor app shows the values as a table with the normal range and flag, and each earlier version's values below it.
- **Not built:** showing values to the patient (the lead chose the doctor only); trends across results; approved code mappings inside a Bundle's entries (only a single report's own code is mapped, DEV-327).
- **Checked:** 3 validator tests, 4 exchange tests (only the treating doctor reads values; bad values refused; stored encrypted and kept with an earlier version; a lab's FHIR Bundle delivers its values end to end); exchange, FHIR, sandbox, OpenAPI, contract, identifier and public-id tests 210 passed before DEV-331, then the FHIR and exchange end-to-end tests again after it; mypy, ruff and import contracts clean; the doctor and partner apps type-check; browser robots 21 and 23 pass.

### DEV-331: Zoiko ids in FHIR messages (fix)

- **What was wrong:** a Zoiko id is URL-safe base64 and may contain "_", which a FHIR id may not. So, at random, about half of all orders had an id the FHIR rules refuse: the order Zoiko sends to a lab's own system (DEV-323) failed to build (silently, since a send failure never undoes the patient's agreement), and a lab's report pointing at such an order was held. The full exchange test run caught it as a test that failed only sometimes.
- **What was done:** `fhir.to_fhir_id` writes "_" as "." (allowed in FHIR, never in our ids) and `fhir.from_fhir_id` turns it back. The order we build uses it, and the intake turns the report's `basedOn` back into our id. A test converts 300 random ids both ways and checks every order built from them passes UK Core.
- **Partners must know:** in FHIR, our request ids appear with "." in place of "_"; a partner echoes them back unchanged.

### DEV-332: a patient sees a result's values a day after the doctor reviewed it (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** patients see their result values only after a doctor has reviewed the result, plus 24 hours (the same delay as notes); a critical result is never shown before review.
- **What was done:** `GET exchange/mine/{id}/values` returns the measured values (DEV-330) of one of the patient's own results once the CURRENT version is reviewed and 24 hours have passed; before that, or for anyone else, it is not found. A correction sends the result back to review, so its values wait again. The lab's summary text is not shown to the patient (it is written for clinicians). Every read is audited (`exchange.values_read_by_patient`). The patient's list says `values_ready`; the patient app shows "See the measured values" with a table of values, units and usual ranges. A guardian sees none (results are a "records" class, never granted, DEV-110).
- **Checked:** 3 new tests in `test_exchange.py` (values only a day after review and never before; a correction waits again; nobody else reads them); 22 related tests passed; the patient app type-checks.

### DEV-333: recording that a patient has died (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** a clinic administrator records the date of death with how the clinic knows; it closes the patient's bookings and reminders and starts the 8-year notes clock; audited, correctable by a second person.
- **What was done:** `POST people/{id}/death {died_on, source}` (clinic administrator, R13, for a patient connected to their site): the date (never in the future, not before 1900) and a fixed source (death certificate, hospital notice, family notice, other) are stored on the patient record (migration `trust/0028_person_death`). The patient's future bookings are cancelled with the new clinic reason "The patient has died", which also stops their reminders. **Nothing more is sent to the patient**: no notification, email or text (a family member might read "your appointment was cancelled"). Recording the same thing twice changes nothing; a different date is refused until it is withdrawn. `POST people/{id}/death/withdraw {reason}` (recorded in error, wrong patient) only by a **different** administrator; cancelled bookings are not restored. Both steps are audited. Notes are kept **8 years after death** (NHS rule), whatever the age. The staff app's patient details have a "Death" card.
- **Not built:** stopping the deceased patient's own login (it still signs in; a guardian's access is unchanged); closing waiting-list entries and open partner requests; telling the treating doctors.
- **Note for the other session:** this adds `trust` migration 0028; if you also add one, the numbers need merging.
- **Checked:** `test_death.py`, 5 tests (an administrator records it and the future booking is cancelled; only an administrator, with valid input; only a second administrator withdraws; the 8-year clock; no notice reaches the family); notification tests still pass (15 with these); mypy, ruff and import contracts clean; the staff app type-checks.

### DEV-334: a text to the doctor when a result they ordered is critical (LEAD DECISION: text messages next)

- **Decided by the project lead (19 Nov 2026):** text messages next. Most of texting already existed (DEV-194 Twilio and approved wording, DEV-198 phone codes, DEV-200 breaker, DEV-228 market switch, the `console` stand-in for development; patients already get reminders and updates by text when they turn texts on). The gap was the critical-result alert, which only emailed.
- **What was done:** a clinician (or other clinic staff) can give their own mobile number (`staff/alert-phone`), prove it with the same 6-digit code flow as patients, and turn on "text me when a result I ordered is critical" (only once proved). The number is stored **encrypted**, compared only by its keyed fingerprint, and shown masked. The critical alert (partner app or FHIR, DEV-310, DEV-326) now also queues a text from a new approved template, "A result needs your attention on Zoiko Access. Please sign in now.", never what the result is or whom it is about, and only where texts are switched on for the market (DEV-228). Migration `comms/0006_alert_phone`. The doctor app's "My account" page has an "Urgent alerts by text" card.
- **Not built:** texts for the 3-day hold escalation to administrators; push notifications; a real provider account (Twilio values are still to be supplied).
- **Checked:** `test_alert_phone.py`, 4 tests (prove the number, then the critical alert texts the fixed wording; no text unproved or unasked; stored encrypted, wrong code refused; patients have no alert number); the existing text, phone-check and text-market tests still pass (45 with these); OpenAPI snapshot refreshed and contract, identifier, public-id and prohibition tests 64 passed; no missing migrations; mypy, ruff and import contracts clean; the doctor app type-checks.

### DEV-335: a deceased patient's own login stops (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** when a death is recorded, the patient's own login can no longer sign in; reversed if the death is withdrawn. (Waiting lists, open lab requests and telling the doctors were not chosen.)
- **What was done:** sign-in, every signed session and the development sign-in refuse a login that is a patient's OWN login while that patient is recorded as having died (`trust.auth.login_of_deceased`), with the same answer as any failed sign-in (no hint why). Nothing about the login is changed, so withdrawing the death (DEV-333) lets it straight back in. Guardians and staff are unaffected.
- **Checked:** 1 new test in `test_death.py` (signed out after the record, staff unaffected, back after the withdrawal); the sign-in tests still pass (44 with the death tests).

### DEV-336: the 3-day hold escalation is also texted to administrators who asked (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** text too, with the same fixed wording style, once a day, only to administrators who turned it on.
- **What was done:** a clinic administrator (R13) who proved their own number (DEV-334) can turn on "text me once a day when partner requests have been on hold for more than 3 days". The hourly escalation job then queues one text a day per such administrator, from a new approved template, "Something at your clinic needs a decision on Zoiko Access. Please sign in.", never what or whom; only where texts are switched on for the market. The day last texted is kept (migration `comms/0007_hold_texts`), so a missing email address cannot make it repeat hourly. `trust.actors_with_role` lists who holds a role. The staff app's Settings page has the "Urgent alerts by text" card; the switch shows for administrators only.
- **Checked:** 1 new test in `test_alert_phone.py` (administrators only; once a day; never to one who did not ask; the fixed wording); escalation, text and alert tests 34 passed; OpenAPI snapshot refreshed and contract, identifier, alert and death tests 67 passed; no missing migrations; mypy, ruff and import contracts clean; the staff and doctor apps type-check.

### DEV-337: lists that stopped silently at 200 rows now page (follows DEV-171, DEV-314, DEV-320)

- **Why:** many lists returned only their newest 100 or 200 rows, so older invoices, payments, referrals and held messages simply disappeared from the screen with no sign that more existed.
- **What was done:** one shared helper, `foundation.pagination.PageRequest` with `apply()`, so a list function takes an optional page request. Without one it gives exactly what it gave before; with `?limit=` (1 to 100) and/or `?cursor=` it gives one page, newest first, and `next_cursor` (null at the end). The cursor is the same signed one as DEV-171: tied to the login and the list, expires after 15 minutes, carries no permission. Lists now paging: invoices and payments (staff), webhook deliveries, inbound events and held FHIR messages (staff), the doctor's sent referrals and referrals to answer, a patient's referrals, a patient's own lab requests, claims and insurance cover. The staff Billing page now loads 50 invoices at a time with "Show older invoices".
- **Also (20 Nov):** "Show older" buttons on the staff app's held FHIR messages and webhook deliveries.
- **Not built:** "show more" buttons on the remaining screens (they still ask for the whole list, as before); a patient's requests list filters rows the login may not see after the page is read, so a page can be shorter than the limit.
- **Checked:** `test_paging_lists.py`, 3 tests (held FHIR messages page to the end with nothing twice and old screens still get everything; a cursor works only for its own list and login; webhook deliveries page); the existing billing, payments, claims, coverage, referral, FHIR API, webhook and pagination tests; mypy, ruff and import contracts clean; the staff app type-checks.

### DEV-338: held messages are tried again once a code is approved; mappings inside a Bundle (FHIR design step 4)

- **What was done:** approved code mappings (DEV-327) now apply to every report and value inside a `Bundle` too, not only a single report's own code. A held FHIR message can be **tried again**: by clinic staff ("Try again" in the staff app, `POST staff/fhir/quarantine/{id}/retry`) or by an hourly job (`integration.fhir_retry`) for messages held over a code. A retry takes the message in exactly as if it had just arrived (mappings, UK Core, matching the order, delivery, critical alert); if it passes, the held row becomes **"taken in after a retry"** (`released`, migration `integration/0006`), audited, with the note "approved code mapping"; if not, it stays held with its problems brought up to date. Nobody has to ask the partner to resend.
- **Also fixed:** local codes from the FHIR intake were never added to the two-person review list (only the older partner route did it); now every FHIR and HL7 message lists its local codes, including those inside a Bundle, but not the standard rating codes (N, A, CRIT).
- **Checked:** 3 end-to-end tests in `test_exchange.py` (the hourly retry takes a message in once its code is approved, once only; staff retry, a still-wrong message stays held, a decided one cannot be retried, reception may not; local codes inside a Bundle are mapped).

### DEV-339: a value over time for the treating doctor

- **What was done:** `GET exchange/requests/{id}/trend?key=` gives one measured value (by SNOMED CT code, or by name when it has none) across the patient's results at this clinic, oldest first, at most 100 points; only the current version of a corrected result counts. The same rule as reading a result: a treating doctor only, every look audited. In the doctor app, a test's name in the values table opens its history: a small line with the normal range shaded, and each date, value, flag and whether it was reviewed.
- **Checked:** 2 tests in `test_exchange.py` (oldest first, by code and by name, a correction replaces its point; only a treating doctor, and the key is required).

### DEV-340: HL7 v2 lab results (ORU^R01)

- **What was done:** `POST /api/v1/hl7` takes a signed HL7 v2 ORU^R01 message (the same signature and delivery id as FHIR). `modules/integration/hl7.py` reads it into the FHIR Bundle the intake already takes (a DiagnosticReport and its Observations, DEV-330), and from there it goes through exactly the same steps: UK Core, approved code mappings, matching the order (OBR-2 or ORC-2, our request id), delivery or held for a person, the critical alert, corrections (OBR-25 C), retries. Nothing about the patient is taken from the message: the **PID segment is ignored** (names, numbers, birth dates) and the report is about a per-order pseudonym. Read: OBR-4 the test, OBX-2 value type (NM a number, otherwise text), OBX-3 test (SCT = SNOMED CT, LN = LOINC, anything else a local code for review), OBX-5 value, OBX-6 unit, OBX-7 range "low-high", OBX-8 flag (HH, LL, AA critical), OBX-11 status, the NTE after OBR as the conclusion; the overall rating is the worst flag; HL7 escapes are read back. An unreadable message, or one that is not ORU^R01, is held with the reason. The developer sandbox's checker also reads HL7 v2.
- **Not built:** other HL7 message types (orders out, ADT); MLLP transport (messages come over HTTPS like FHIR); acknowledgements (ACK) in HL7 form (the answer is the same JSON receipt as FHIR).
- **Checked:** `test_hl7.py`, 4 tests (an ORU becomes a valid UK Core Bundle naming nobody, with values, ranges, flags and the worst rating; a correction and local codes; unreadable messages refused clearly; escapes); 2 end-to-end tests in `test_exchange.py` (a signed HL7 result reaches the doctor with its values, summary and critical email; an unreadable message is held and local codes go for review); 1 in `test_sandbox.py`; the exchange file 96 passed; OpenAPI snapshot refreshed; contract and identifier tests passed; mypy, ruff and import contracts clean.
- **Was open, now found and fixed (DEV-341):** a test of DEV-323 failed once in a combined run; the cause was a real bug, not the test.

### DEV-341: an order to a lab with several sites was sent only some of the time (fix)

- **What was wrong:** when a patient agreed, the order went to the lab's chosen system by looking at the lab's "first" organisation. The database returns a customer's organisations in no fixed order, so for a lab with more than one site (as the test lab has) the order was sent only when the site that made the choice happened to come first; otherwise nothing was sent and nothing said so (a send failure never undoes the agreement). It showed up as a test that failed once in a combined run.
- **What was done:** the choice is now read across **all** the lab's organisations: exactly one chosen system sends the order; two sites that chose **different** systems send nothing rather than guess (logged; the lab still has the order in the partner app). The clinic's own organisation on the queued operation is now picked in a fixed order too. A search found no other place that picks "the first organisation" without an order.
- **Checked:** 2 new tests in `test_exchange.py` (the order is sent whichever site chose the system; two different choices send nothing and the agreement stands); the order tests passed three times in a row; ruff and mypy clean.

### DEV-342: the UK Core rules checked against the published release (fhir.r4.ukcore.stu2 2.0.2)

- **Why:** DEV-319 applied only the UK Core rules we were sure of and said the full rules must be checked against the published package before anything goes live.
- **What was done:** downloaded the official UK Core package `fhir.r4.ukcore.stu2` version **2.0.2** from the public FHIR package registry (checksum sha1 `c18ff745a590bcac42dcbe0041714570ee433c00`, the same as the registry lists) and read what its lab profiles add to plain FHIR: `UKCoreDiagnosticReportLab` 2.0.0, `UKCoreObservationLab` 2.0.0 and `UKCoreServiceRequest` 2.5.0.
  - **Found and fixed:** both lab profiles **require a category** (a report: v2-0074 `LAB`; a value: observation-category `laboratory`), but our checker refused `category` as an unknown element, so **every message from a lab that follows UK Core would have been held**. `category` is now accepted (1 to 5 codes) on ServiceRequest, DiagnosticReport and Observation, and under UK Core a lab report and each lab value must carry the lab category. Our own builders add it: the HL7 v2 reader (DEV-340) and the sandbox examples (DEV-329).
  - **Confirmed:** `subject` is required on the lab report (we already required it); the other profile changes are "must support" or preferred code lists, not rules that refuse a message.
  - **Recorded as Zoiko's own, not UK Core's:** UK Core only *prefers* SNOMED CT for the report, value and request codes; requiring it is the lead's stricter rule (DEV-321), now said so in the code.
- **Not done:** the package itself is not kept in the repository (it is public and versioned; the version and checksum above are the record); a validator that runs the complete StructureDefinitions (slicing, every invariant) instead of our hand-written subset.
- **Checked:** 2 new tests in `test_fhir_validator.py` (a report with the lab category is accepted, without it held under UK Core but not plain FHIR, a radiology category held; each value needs the laboratory category); every hand-built test message now carries the category, as a UK Core lab system's would; FHIR, HL7, sandbox and code-mapping tests 81 passed, and the exchange FHIR tests 65 passed; ruff clean.

### DEV-343: when a death is recorded, waiting lists close and open lab requests stop (LEAD DECISION)

- **Decided by the project lead (20 Nov 2026):** also close waiting lists and open lab requests (telling the treating doctors and push notifications were not chosen).
- **What was done:** recording a death (DEV-333) now also closes every open waiting-list entry of the patient (reason "the patient has died", migration `waitlist/0002`), and cancels the clinic's partner requests for them that are not yet delivered, erasing any name already shared with the lab; a delivered result stays as it is. Both are audited. The answer and the staff app's Death card say how many appointments, lab requests and waiting lists were closed. If the lab part cannot run (the platform space unreachable), the death record still stands and the failure is logged.
- **Checked:** 1 new test in `test_death.py` (two open requests cancelled with the shared name erased, the delivered one kept, the waiting-list entry closed "died"); the death tests now run with Zoiko's platform space, as a real system has; 7 passed.

### DEV-344: coded diagnoses on a visit note (LEAD DECISION)

- **Decided by the project lead (20 Nov 2026):** diagnoses only, coded (SNOMED CT), encrypted, signed like notes; no prescribing.
- **What was done:** a visit note may carry up to 10 diagnoses, each a valid SNOMED CT concept, its words (up to 120 characters) and a status (confirmed, provisional, ruled out); nothing else is accepted. They are stored **encrypted** with the note (migration `clinicalnote/0004`), changed only while it is a draft (an edit without diagnoses keeps them), signed with it, copied into a correction, erased with the text at the end of retention (DEV-324), and never shown in a list. The doctor app's draft has a "Diagnoses" editor and a signed note shows them; the patient sees them with the note after the same 24 hours (DEV-306), in plain words ("not yet confirmed", "ruled out"). Behind the notes switch like notes. No prescribing (drug safety and e-prescribing rules need their own review).
- **Checked:** 2 new tests in `test_clinical_notes.py` (carried, kept on edit, fixed once signed, copied on correction, shown to the patient; stored encrypted and every bad shape refused); 36 passed.

### DEV-345: the lab's PDF report, for the treating doctor, virus-checked (LEAD DECISION)

- **Decided by the project lead (20 Nov 2026):** a lab may attach its PDF report to a result; only the treating doctor opens it; encrypted, size-limited, virus-scanned before anyone opens it.
- **What was done:** `POST exchange/incoming/{id}/attachment?filename=` (the lab that handles the request, on a delivered result): a PDF only, checked by its content (`%PDF-` and `%%EOF`), at most 5 MB (read with that cap, not Django's general one) and 5 per result, and refused if it holds active content (scripts, launch or open actions, embedded files, rich media, XFA). Stored **encrypted** in the platform space with its size and SHA-256, tied to the result version (`ResultAttachment`, migration `exchange/0010`, row-level security on). A **virus scan** (`foundation/scanner.py`) runs at once if a scanner is set up and every minute for files still waiting: ClamAV in production (`ATTACHMENT_SCANNER=clamav`, `CLAMAV_HOST`), a development stand-in that finds the EICAR test file; with no scanner, files wait and can never be opened; an unreachable scanner never counts as clean; an infected file's content is deleted. The treating doctor downloads a clean file only (`GET exchange/requests/{id}/attachments/{att}`, sent as a download, `nosniff`, `no-store`), every opening audited; clinic staff, other doctors and the patient cannot. The partner app has "Attach the PDF report" on a delivered request; the doctor app lists the files with "Download" once checked.
- **Not built:** a ClamAV service in the deployment (only the setting and client); PDFs inside a FHIR DiagnosticReport (`presentedForm`) or HL7 (OBX ED); files on notes; the patient seeing the PDF.
- **Checked:** 3 new tests in `test_exchange.py` (attach and download by the treating doctor only; a virus is never opened and its content not kept; nothing opens before the scan, then the worker scans it; only a safe PDF of a sensible size on a delivered result, a 3 MB file accepted, over 5 MB and the sixth refused); exchange, notes, death, waiting-list, OpenAPI, contract, identifier and public-id tests 222 passed (snapshot refreshed); no missing migrations; the doctor and partner apps type-check.

### DEV-346: lead decisions of 20 Nov 2026 (scope of the first release)

- **Decided by the project lead (20 Nov 2026):**
  - **Guardians of adults** who cannot decide for themselves: only with legal proof, a registered Lasting Power of Attorney for health and welfare or a court-appointed deputy; the clinic checks the document, a second staff member approves, reviewed every year.
  - **Region:** the UK only for now; the design stays ready for more cells.
  - **Claims:** the payer records payment advice (amount paid, date, its reference) on a paid claim; no documents on claims yet.
  - **Lab PDFs:** the treating doctor only, as now; no files on notes.
  - **Prescribing:** no; doctors prescribe in their own certified system.
  - **Imaging:** reports only, through the same order-and-report flow as labs; no images (DICOM) stored.
  - **AI:** none in the first release (stays off).
  - **Billing:** keep it simple: invoices and credit notes, no tax; payments taken elsewhere and recorded.
  - **Marketplace:** a patient books only with their own clinic; no search across clinics yet.
  - **Online payment by patients:** no; clinics record payments taken elsewhere.
  - **Email provider:** SendGrid.
  - **PDFs inside lab messages** (FHIR `presentedForm`, HL7 embedded PDF): yes, with the same rules and virus check as uploads.
- **What it unblocks:** adult proxies, claim payment advice, imaging reports, the SendGrid adapter and PDFs in lab messages are built next (DEV-347 onwards). Everything else in the list above is a decision NOT to build now.

### DEV-347: payment advice on a paid claim (LEAD DECISION, DEV-346)

- **What was done:** when the payer marks a claim paid it may also say **how much it paid** (in minor units; at most the amount claimed, never negative; the full amount when not given) and **on which day** (not in the future; today when not given), next to its payment reference (migration `claim/0003`). The clinic's claims list shows them, saying when less was paid than claimed. The partner app's pay form has the two fields.
- **Checked:** 2 new tests in `test_claims.py` (recorded and seen by the clinic; defaults, and every bad value refused); 41 passed.

### DEV-348: imaging reports through the lab flow (LEAD DECISION, DEV-346)

- **What was done:** a "laboratory or imaging" order already went to the "laboratory or imaging" partner role; but the UK Core check (DEV-342) demanded the LAB category, so an **imaging report (category RAD) would have been held**. Now a report may say LAB or RAD and a value "laboratory" or "imaging". The HL7 v2 reader marks a report as imaging when OBR-24 names an imaging section (RAD, CT, MR, US, NM, MG and kin). No images (DICOM) are taken in.
- **Checked:** the validator test updated (RAD accepted, another category held); 1 new HL7 test; 54 passed.

### DEV-349: the lab's PDF inside its FHIR or HL7 message (LEAD DECISION, DEV-346)

- **What was done:** a DiagnosticReport may carry up to 5 PDFs in `presentedForm` (contentType `application/pdf`, base64 data, an optional title; checked to be a PDF of at most 5 MB); an HL7 OBX of type ED (`^application^pdf^Base64^...`) becomes the same thing instead of a value. After the result is delivered, each PDF goes through **exactly the upload path** (DEV-345): safety checks, encryption, virus scan, treating doctor only. A PDF that is refused does not undo the result; the answer says how many were attached and refused, and a refusal is audited. The message size limit is now 7.5 MB so a 5 MB PDF fits (read with that cap, not Django's general one); the checker still holds the rest of the message to 256 KB, measured without the PDF data.
- **Checked:** 1 new validator test, 2 end-to-end tests (a FHIR report with a 3 MB PDF and an unsafe one: one attached, one refused; an HL7 result with its PDF, not counted as a value); FHIR and HL7 suites 83 passed.

### DEV-350: email through SendGrid (LEAD DECISION, DEV-346)

- **What was done:** `foundation/sendgrid_backend.py`, a Django email backend that sends through SendGrid's web API over HTTPS (not SMTP, so it works from Cloud Run). Switched on with `MAIL_PROVIDER=sendgrid` and `SENDGRID_API_KEY` (from Secret Manager; never logged, only in the Authorization header); `SENDGRID_API_HOST` allows the EU host and must be https. Open and click tracking are switched off (no tracking links in clinical mail). The queue, retries, masking and wiping (foundation/mail.py) are unchanged; a failure raises so the queue tries again. Development keeps the local mail inbox.
- **Not built:** SendGrid delivery receipts (its event webhook).
- **Checked:** `test_sendgrid.py`, 2 tests (the exact request, no tracking, the key only in the header; failures raise, no key or a non-https host refused); with the existing email tests 56 passed.

### DEV-351: the virus scanner and SendGrid in the deployment

- **What was done:** **Google Cloud** (`deploy/gcp/scanner.tf`): ClamAV runs on a small private VM in the cell's own network (Cloud Run cannot serve clamd's TCP protocol): Container-Optimised OS with Shielded VM, no public address, a service account with no permissions beyond logging, and a firewall that lets only the app's subnet reach port 3310. Every container gets `ATTACHMENT_SCANNER=clamav` and `CLAMAV_HOST` (the VM's private address); `MAIL_PROVIDER=sendgrid`, and the `sendgrid-api-key` secret (filled in by a person, attached once `manual_secrets_ready` is true). **Locally:** an optional `clamav` service in docker-compose (`--profile scan`); development otherwise keeps the stand-in scanner.
- **Checked:** `terraform fmt -check` and `terraform validate` (official Terraform 1.9.8 image): "The configuration is valid"; `docker compose config` accepts the compose file.

### DEV-352: an adult's attorney or deputy (LEAD DECISION, DEV-346)

- **What was done:** two new relationships for an ADULT (18 or over) who cannot decide for themselves: **attorney** under a registered Lasting Power of Attorney for health and welfare, and **court-appointed deputy**. The clinic approves only with exactly that document (`lpa_health_welfare` or `court_order`); the staff member who marks the document received is recorded (migration `trust/0029`) and **a different** staff member must approve; the link lasts **at most a year** (a year by default) and is renewed by a **yearly review** (`POST staff/family-requests/{id}/review {still_in_force: true}`), also for one that just ran out. `trust.adult_reviews_due` counts those due within 30 days. The patient app offers the two relationships with an explanation; the staff app names the document needed, the two-person rule, and has the review button.
- **Since decided and built (DEV-353):** an adult's attorney or deputy may read the person's notes with the notes part of the grant.
- **Checked:** 3 new tests in `test_family.py` (the right document, checked by one and approved by another, at most a year; no skipping the check or running past a year, a deputy with a court order; adults only, yearly review, a parent's link has none); family and guardian-scope tests 53 passed; OpenAPI snapshot refreshed; contract, identifier, public-id, prohibition and sandbox tests 68 passed; no missing migrations; mypy, ruff and import contracts clean; the patient and staff apps type-check.

### DEV-353: an adult's attorney or deputy may read the person's notes (LEAD DECISION)

- **Decided by the project lead (20 Nov 2026):** yes, but only with the "notes" permission ticked when staff approve; the same 24-hour delay; a doctor can still keep a single note from them.
- **What was done:** the patient app's notes now also open to a login acting for an adult as **attorney** (health and welfare LPA) or **court deputy** under an active, unexpired link (`trust.adult_proxy_persons`), when the grant includes "notes" (the policy engine requires that part, DEV-324). Everything else is as for a guardian: signed notes only, after 24 hours, never one its author kept from guardians, every read audited as a guardian read. A **carer** of an adult never reads notes, even with "notes" ticked. The staff and patient apps describe the "notes" permission accordingly.
- **Checked:** 2 new tests in `test_clinical_notes.py` (an attorney with "notes" reads them and a hidden note stays hidden; a deputy without "notes", or a carer with it, reads nothing); 6 related passed; ruff and mypy clean; the staff and patient apps type-check.

### DEV-354: SendGrid delivery receipts (follows DEV-350)

- **What was done:** each email now carries our own id to SendGrid (`custom_args`, an id and nothing personal), and `POST /api/v1/webhooks/sendgrid/events` takes SendGrid's Event Webhook back. No sign-in: SendGrid's **ECDSA signature** (P-256, SHA-256, over timestamp and body) is the credential, checked with the account's public key (`SENDGRID_WEBHOOK_PUBLIC_KEY`) before the body is read; no key, a timestamp more than 10 minutes off, or a bad signature is refused (401). Only our id and the outcome are used (delivered, bounced, dropped, deferred; opens and clicks are ignored); addresses and everything else in the post are never stored. The outcome and its time are kept on the queued email (migration `foundation/0009`); a final outcome (delivered, bounced, dropped) is never replaced by a later "deferred". The platform's mail numbers now count receipts. The Google Cloud settings take the public key as a plain variable.
- **Checked:** 3 new tests in `test_sendgrid.py` (a signed receipt is recorded and a final one never undone; unknown events and ids ignored; unsigned, stale, tampered or keyless posts refused; the API call carries our id); with the email tests 29 passed; `terraform validate` valid and `fmt -check` clean.

### DEV-355: "show older" on the doctor's referral lists; the full UK Core validator not built (follows DEV-337, DEV-342)

- **What was done:** the doctor app's two referral lists (referrals sent, referrals to answer) load 50 at a time with "Show older referrals"; the newest page still refreshes every 15 seconds, and older pages already loaded stay, without repeats.
- **Also:** the patient app's "My Tests & Requests" loads 50 at a time with "Show older requests". Left as they are, on purpose: the patient's referrals, insurance and claims (loaded with the app's start, and small for any one person), and the staff payments list (the staff app has no screen that shows it).
- **Decided not to build (engineering):** a second, complete UK Core validator. Reading the published lab profiles (DEV-342) showed that the only rules that can refuse a message are the category (enforced, DEV-342, DEV-348) and the subject (enforced); the rest is "must support" or base FHIR, where our checker is already stricter (a fixed list of allowed elements). The remaining assurance should come from the **official HL7 FHIR validator** run against the first partner lab's real sample messages, during that partner's certification (DEV-230).
- **Checked:** the doctor app type-checks; OpenAPI snapshot refreshed and contract, identifier, public-id, paging and referral tests 79 passed; no missing migrations; mypy, ruff and import contracts clean.

### DEV-356: the browser robots, all 89, after two days of changes

- **What was found:** a full run of the 25 robot files (89 tests, one at a time, against the running apps) gave 85 passed, 4 failed. Robots 13 (data rights) and 14 (remember me) passed when run again: they failed only while the whole backend test suite was running at the same time and slowed everything. Robots 05 and 19 failed again, both because **earlier robot runs had left data behind**, not because of a fault in the product:
  - **05 (suspending a customer):** the test clinic had open lab requests left by other robots, so the product rightly asked for a **continuity plan** (who looks after those patients) before a suspension; the robot never filled it in. It now always writes one (accepted, and harmless, when none is needed).
  - **19 (a partner developer's key):** a partner may hold at most **10 live keys**; earlier runs had left exactly 10 test keys, so the robot could not add one. The robot now revokes the key it makes at the end, and the 10 leftover "Robot ERP" test keys in the local development database were revoked.
- **Checked:** robots 05 and 19 re-run: 21 passed; robots 13 and 14 passed on their own.
- **The whole backend suite, once:** 3,097 passed, 2 skipped, 1 failed (2 h 40 min). The one failure, `test_platform_work.py::test_a_closed_incident_is_no_longer_counted`, was a **stale test**: closing a SEV-0 or SEV-1 incident has since needed a restoration notice (DEV-202, with its own test), and this older test never sent one, nor checked that the close succeeded, so the refusal looked like "still open". The test now sends the notice and checks the close worked; its file passes (10). With that, the whole backend suite is green.

### DEV-357: "Book again" and an easier way to pick a time (patient app)

- **What was done:** on My Appointments, each past or cancelled appointment has **"Book again"**, and a waiting-list entry whose time has opened up has **"Book this now"**; both open Find Healthcare with that service already chosen and its free times shown. If the service is no longer offered, the patient is told and can search instead. Find Healthcare shows the first **5 days** of free times, with "Show more days" for the rest. Choosing a time scrolls the confirm box into view and moves focus to it; each time button says its full date, time and doctor to screen readers and whether it is chosen. After a request is sent, a link goes to the patient's reminder settings.
- **Not changed:** booking rules, the API and the waiting list itself; this is screen-only.
- **Checked:** the patient app type-checks.

### DEV-358: the clean production image, built and run end to end (backlog A7)

- **What was done:** the production image (`backend/Dockerfile.production`, DEV-196) was built with `--no-cache --pull` (5.5 minutes, no time-outs this time) and then taken through `docs/DEPLOYMENT.md` steps 1 to 5 against a throwaway PostgreSQL 16: `create_db_roles.sql`, every migration as the owner role on an empty database, `db_grants --apply` then `--check` ("exactly as listed"), `check --deploy` with no `zoiko.E` errors, and the image's own gunicorn command as the restricted app role. `/healthz` and `/readyz` answered 200, an unsigned API call 401, and plain HTTP was redirected (301) to HTTPS.
- **Found and fixed:**
  - **No `.dockerignore`:** `COPY . .` put the developer's local Windows `.venv` (197 MB) and tool caches into the image; `/app` was 234 MB. `backend/.dockerignore` now leaves out virtual environments, caches, compiled files, `.env` files and keys; `/app` is 15 MB. Development is unaffected (compose mounts `./backend` over `/app`). No `.env` or key file had been copied.
  - **The frame header was never sent:** production set `X_FRAME_OPTIONS = "DENY"`, but Django's `XFrameOptionsMiddleware` was not in the middleware list, so the setting did nothing (`check --deploy` warning W002). Production now adds it right after `SecurityMiddleware`; responses carry `X-Frame-Options: DENY`. A test keeps it there.
- **Left as they are, on purpose:** `check --deploy` still shows two warnings. W003 (no CSRF middleware) does not apply: the API signs in with bearer tokens only, with no sessions or cookies. W021 (HSTS preload) is a domain owner's choice, not ours.
- **The guards behaved as designed along the way:** the app refused to start with the development secret key, the placeholder database password, only local allowed hosts, and a superuser database login (row-level security would be skipped).
- **Checked:** production-settings tests 3 passed; ruff and mypy clean; the development image (`backend/Dockerfile`) also builds with the new `.dockerignore` (`/app` 15 MB, test tools present).

### DEV-359: the fresh-clone check (backlog A9); the webhook sender now guards its start and waits for the database

- **What was done:** the repository was cloned into an empty folder (with the uncommitted DEV-357 and DEV-358 changes on top) and started exactly as `README.md` says: `cp .env.example .env`, a new field key made with the command in that file, `docker compose up --build` (on other ports, under its own project name, so the developer's own stack was untouched). Every migration ran on the empty database, `/healthz` and `/readyz` answered, and the worker, webhook sender and mail inbox came up.
- **Found and fixed:** on that first start the **webhook sender** (`deliver_webhooks`) crashed with a traceback ("relation trust_tenant does not exist") because it started while the migrations were still running; Docker's restart brought it back later. Looking at why showed a second, more important gap: unlike the web server and the outbox worker (DEV-083), it **never ran the start-up guard**, so a webhook sender started on its own (as `docs/DEPLOYMENT.md` tells a non-Google-Cloud deployment to do) would have run with development settings or a database login that skips row-level security, without refusing. On Google Cloud it was covered only by accident: the job runs it after `relay_outbox --once &&`. It now works like the worker: the same guard before its first pass (a refusal stops it with a clear error), a wait-and-retry while the database is not ready (logging the error class only, never its text), and a clean stop on SIGTERM. A fresh start after the change: no tracebacks, the sender waits, then runs.
- **The apps:** each of the four apps was installed as `frontend/README.md` says (`npm install`), then type-checked and built for production: all four pass. **Lock files added** for the patient, platform and doctor apps (`frontend/{patient,platform,clinician}/package-lock.json`): they had none, so only their direct packages were pinned and every fresh install could pick different versions of the packages underneath (the staff console, partner portal and browser robots already had one). The new files come from that clean install, which built; every package resolves from the public npm registry. A plain `npm ci` now works for all of them.
- **Seen, not changed:** `docker-compose.yml` names the image `zoiko-backend:dev`, so a second checkout built on the same machine replaces the first one's image under that name (harmless while both hold the same code). `mypy .` reports 86 errors, all in test files and all already there before this change (the code outside `tests/` is clean, 447 files); earlier "mypy clean" notes meant the files changed.
- **Checked:** 2 new tests in `test_db_role.py` (the sender refuses when the guard refuses and sends nothing; a "not migrated yet" error is retried and its text is not logged); with the webhook tests 63 passed; ruff clean; import contracts kept; no missing migrations.

### DEV-360: CI now checks the five web apps, and type-checks and migration-checks more of the backend

- **What was done:** `.github/workflows/ci.yml` had one job, the backend. It now has a second job, **apps**, that runs for each of the five web apps (staff console, patient, platform, doctor, partner portal): `npm ci` (installs exactly what the lock file says, which works for all five since DEV-359 added the missing lock files), `npm run typecheck`, then a production build (`vite build`). One app failing does not hide the others. Before this, nothing outside a developer's own machine checked that the apps type-check or build.
- **The backend job also:** type-checks `api` and `devconsole` (they were left out; both were already clean; since DEV-361 it type-checks everything, tests included), and fails when a model change has no migration (`makemigrations --check`, with the test settings).
- **Left as it is, on purpose:** the browser robots are not in CI: they need the whole stack and seeded data running.
- **Checked:** `actionlint` 1.7.7 (the GitHub Actions linter) finds nothing; each app installed with `npm ci`, type-checked and built from a clean clone; `mypy foundation modules config api devconsole`: no issues in 446 files; `makemigrations --check` in a Linux container against PostgreSQL 16 set up as in CI: "No changes detected". The workflow has not run on GitHub yet: it runs on the next push.

### DEV-361: the tests type-check too; seven test files that could not run on Python 3.10 fixed

- **What was found:** `mypy .` reported 86 errors, all in `tests/`, which CI never type-checked. Most were harmless (a value that may be empty used without checking first), but **19 were real**: seven test files used `datetime.UTC`, which exists only from Python 3.11. The project deliberately stays compatible with 3.10 (`pyproject.toml`: the developer's own machine runs 3.10.0; Docker and CI run 3.12), so those seven files crashed on import when run locally and passed only inside Docker.
- **What was done:** the seven files now use `foundation.timeutil.UTC`, the project's own 3.10-safe constant that the other tests already use. The rest: a check that a value is there before it is used (`first()`, `re.search`, optional dates), the logins some tests keep on the shared test helpers declared on the helper classes (as the existing ones already were), typed request headers, and two loops over mixed bad inputs given a type. No test changed what it checks. CI now type-checks the whole backend, tests included (`mypy .`).
- **Also:** two tests wrote HL7's encoding characters `^~\&` in a plain string (`test_exchange.py`, `test_sandbox.py`); Python keeps the backslash today but warns (`SyntaxWarning: invalid escape sequence`), and a later Python will refuse it. Both are now raw strings: the same characters, no warning.
- **Checked:** `mypy .`: no issues in 612 files; ruff clean; import contracts kept; the 27 changed test files run once in the Linux image against PostgreSQL 16 set up as in CI: **778 passed** (39 minutes).

### DEV-362: the browser robots run in CI; each checkout gets its own Docker images; the launcher page takes other ports and has the partner logins

- **Robots in CI:** a third CI job, **robots**, does what `frontend/e2e/README.md` describes by hand: copies `.env.example` with a throwaway field key made for that run, starts the development stack, runs the five seed scripts (demo clinic, administrators, platform logins, E2E clinic, partners), installs and starts the five apps on their usual ports, installs Chromium and runs every robot. On a failure it keeps the screenshots, traces and every app and container log for 7 days. Development settings only; nothing real is used. In CI only, a failed robot is tried once more and, if it then passes, is reported as **flaky**, not passed (`playwright.config.ts`); on a developer's machine a failure stays a failure.
- **Why the retry:** a full local run (95 robot tests, 15 minutes) gave 92 passed and 3 failed: robots 05 (suspension), 13 (data rights) and 15 (stale data). Run again on their own, all three passed (4 of 4). Robot 13 failed the same way under load on 19 November (DEV-356). The first failures' screenshots were replaced by the re-run, so the exact errors were not kept.
- **Docker images per checkout:** `docker-compose.yml` no longer names the image `zoiko-backend:dev`; Compose names it after the checkout (`zoikoaccess-backend`, `-worker`, `-webhooks`), so a second checkout on the same machine can no longer replace the first one's image (seen in DEV-359). The worker and webhook sender build the same Dockerfile; the build cache made all three builds take 20 seconds.
- **The launcher page** (`scripts/dev_links.py`): an app on another port is set with the same variables the robots use (`E2E_STAFF` and the others), for when another project holds 5173; and the partner portal with its six logins (lab, pharmacy, home care, payer, employer, partner developer) is now on it: 17 one-click logins in all.
- **Checked:** `actionlint` finds nothing in the workflow; robot 11 opened all 17 one-click logins, each signed in with the password gone from the address bar (18 passed); the full robot run above; `CI=1 npx playwright test --list` loads the CI configuration (95 tests). The robots job has not yet run on GitHub: it runs on the next push.

### DEV-363: the first dependency audit; Vite 5.4.11 to 6.4.6 in the five apps, Playwright 1.49.1 to 1.65.1 for the robots

- **What was found:** `npm audit`, run for the first time, flagged every app and the robots. All of it is in **development tools**, not in what a user receives (a production build is static files):
  - **Vite 5.4.11 and its esbuild** (all five apps): flaws in the development server, for example a web page open in the same browser could read files from `npm run dev`, and several `server.fs.deny` bypasses, some on Windows only; one high (a launch-editor check bypassable on Windows). The 5.x line was not fully fixed: Vite 5.4.21 still had them (they cover every Vite up to 6.4.3).
  - **Playwright 1.49.1** (robots, high): it downloaded browsers without checking the TLS certificate, a supply-chain risk on every CI run.
- **What was done:** Vite **6.4.6** in all five apps (the oldest line that clears everything; npm's own suggestion, Vite 8, is a larger step than needed), which brings esbuild 0.25.12; the React plugin (4.3.4) already supports Vite 6, and the shared Vite settings use nothing Vite 6 changed. Playwright **1.65.1** for the robots. Exact versions, in `package.json` and the lock files.
- **Checked:** `npm audit`: 0 vulnerabilities in all six folders; each app type-checks and builds; the five apps started on Vite 6.4.6 and robots 06 (every page of every app, crashes and server errors) and 11 (every one-click login) passed: 22 of 22.
- **Learned on the way:** stopping an app's `npm run dev` from a tool can leave Vite itself running and holding the port, so a new copy refuses to start (`--strictPort` did its job) and anything tested meanwhile reaches the OLD copy. The first robot run after the upgrade did exactly that and was discarded; the old processes were stopped and the run repeated.

### DEV-364: the Python audit; `cryptography` 45.0.7 to 50.0.2, pip in the images to 26.x

- **What was found:** `pip-audit`, run for the first time on the backend image, found two packages with known flaws. **`cryptography` 45.0.7** is a runtime library here: it encrypts patient details at rest (`foundation/crypto.py`), checks SendGrid's signed receipts (DEV-354) and signs country packs. One advisory applies directly: before 46.0.5, loading an elliptic-curve public key did not check that the key is valid, and the SendGrid check loads exactly such a key. The wheels before 48.0.1 also bundled a vulnerable OpenSSL; the rest (certificate-chain checks, PKCS#7, a buffer over-read with unusual buffers) touch code we do not use. **pip 25.0.1** (the installer in the image) had flaws of its own.
- **What was done:** `requirements/base.txt` now asks for `cryptography>=50.0.2,<51` (the requirement was `>=43,<46`, which could not take the fix); 50.x still supports Python 3.9 and later, so the 3.10 machines are fine. Both Dockerfiles upgrade pip (`>=26.2,<27`) before installing anything. The parts we use (AES-GCM, HKDF, EC and Ed25519 keys, signature checks) did not change.
- **Checked:** `pip-audit` on the rebuilt image: no known vulnerabilities (cryptography 50.0.2, pip 26.3). On 50.0.2: encryption, key rotation, SendGrid, pack signing and insurance tests 67 passed. Data encrypted under 45.0.7 in the local development database still opens: robots 06 and 11 (every page of every app, every one-click login) 22 passed, and the backend log shows no decryption error. (A first, wider test run on the new image was stopped at 51 per cent by a time limit while the machine ran three test runs; nothing had failed.)

### DEV-365: merging a confirmed duplicate patient record, and undoing it (ported from the maruthi branch, with additions)

- **What was done:** maruthi's identity merge (`82d4824`) brought onto this branch's modules. After reviewers confirm two records are the same person (DEV-180, two reviewers where critical), clinic staff may **merge** them as a separate step, naming which survives (otherwise the older one). Nothing is deleted: the ended record is kept with a pointer to the survivor, and a journal lists every row that moved, so **unmerge** moves back exactly those rows and the case returns to review. Bookings, waiting-list entries, referrals, message threads, notifications and insurance policies move; the clinic connection moves, and the login if only the ended record had one (two records that both have a login are not merged). Access never moves: guardian, attorney and doctor-care grants stay on the ended record and must be approved again. Nobody merges a case about themselves or someone they act for; a merged link cannot be split until it is undone. Staff screen: "Possible duplicates" gets "Merge the two records" and "Undo the merge", with what moved and what did not. Migration `trust/0030` (row-level security on both new tables).
- **Added on this branch, beyond maruthi:**
  - **Clinical records never move** (TEMPORARY, for clinical safety to confirm): clinical notes and clinical references, like bills, claims, data requests, lab exchanges, programme links and insurance-sharing choices, stay on the ended record and are **counted** ("not moved") in the merge result and on the screen. Whether a doctor's notes should follow a merged patient is a clinical-safety decision, not ours.
  - **A record with a death recorded is not merged** (DEV-333).
  - **Every table with a patient reference must say whether it moves**: a test fails if a new one is not classified, so a merge can never silently skip a table.
  - **A gap closed on the way:** the identity-matching events `patient.link.review_required.v1` and `patient.link.corrected.v1` had been published since DEV-180 but were missing from the frozen event catalogue (the type was built with an f-string, which the catalogue check cannot see). The names are now written out in full, and all four `patient.link.*` events (with `merged` and `unmerged`) are catalogued. Adding events is allowed by the frozen contract.
  - The four new reference fields are in the identifier catalogue; the OpenAPI and AsyncAPI snapshots are refreshed.
- **Not ported from maruthi, on purpose:** its wording and code that depend on its retired engine and packs (DEV-211).
- **Checked:** `test_identity_merge.py` (maruthi's tests and 4 new ones: death refused, kept rows counted and left, every patient table classified, clinical records never moved) with the identity, contract, identifier, database-rights, death and OpenAPI tests: 205 passed, then the identifier, OpenAPI and event-catalogue tests 48 passed after the last fixes; no missing migrations; ruff, mypy (616 files) and import contracts clean; the staff console type-checks; migration applied to the local database and robot 06 (every staff page) passed.

### DEV-366: waiting-list priority and each clinic's own offer window (ported from the maruthi branch, with a change)

- **What was done:** from maruthi's `2bc904e`, onto this branch's waiting list (which already offered freed-up times and expired unused offers). **Priority:** clinic staff set a waiting patient to routine, priority or urgent (`POST staff/waitlist/{id}/priority`); a freed-up time goes to the most urgent first, then to whoever joined first, and the staff list shows each person's place in that same order. Only staff may do it (a patient or guardian cannot rank themselves), only for an entry still waiting or offered, and every change is audited. **A patient never sees where they are ranked.** **Offer window:** each clinic's administrator sets how many hours (1 to 168) a patient has to book an offered time before it goes to the next person, or goes back to the service standard (`staff/settings`, `waitlist_offer_hours`); unused offers now expire on each clinic's own window. Staff screens: "Set priority" on the Waiting list, and an "offer window" card in Settings next to the response target (one card, reused). Migration `waitlist/0003` (row-level security on the new rule table).
- **Changed from maruthi, on purpose:** the reason for a priority is **a code from a fixed list** (clinical urgency, the clinic cancelled their earlier appointment, a long wait, access needs, other), **not free text**. What staff would naturally type ("chest pain") is health information, and this product keeps that only encrypted (DEV-024) or as codes (as for billing reasons and identity-case notes). Maruthi's priority-change event is left out: nobody outside the clinic needs it, and the audit trail already records each change.
- **Checked:** `test_waitlist_rules.py` (maruthi's tests, adapted to the codes: an urgent person is offered first, equal levels keep their order, the staff list shows offer order, words instead of a code refused, patients and other clinics refused, closed entries refused, repeats harmless, audited and the patient not told; the offer window set, reset, refused for non-administrators and bad values, and used for expiry) with the waiting-list, OpenAPI (snapshot refreshed), identifier, settings, reports, death and merge tests: 132 passed; no missing migrations; ruff, mypy (618 files) and import contracts clean; the staff console type-checks; robots 06 (every page) and 10 (accessibility scan of every page) passed, 9 of 9.

### DEV-367: deadlines count only a clinic's opening hours, everywhere (ported from the maruthi branch, and widened)

- **What was done:** `foundation/business_time.py` from maruthi's `2bc904e` (count a number of OPEN minutes forward, skipping nights, closed days and listed holidays, on the clinic's own clock), plus `subtract_business_minutes` (the same backwards). A clinic administrator sets the clinic's working days, opening and closing times and holidays (`GET/POST staff/business-hours`, other staff may read, patients may not; audited; migration `trust/0031`); Settings has an "Opening hours" card, which warns when the clinic's places use different time zones.
- **Wider than maruthi, on purpose:** maruthi used the hours for referral escalation and its own (retired, DEV-211) journey engine. Here EVERY place that decides "late" now asks one of two functions in `catalog` (which owns the clinic's clock): `response_due` (a deadline) and `late_cutoff` (the line for counting late work in the database), plus `is_late`. They are used by referral escalation, the "waiting too long" flag on bookings, the work queue's due times (both the event subscribers and the catch-up job), the dashboard's late counts and the daily late-work email, so all of a clinic's deadlines agree. With no hours set, everything is exactly as before; hours that can no longer be used fall back to every hour rather than stopping deadlines.
- **Not stretched:** a data request's legal deadline from a signed country pack stays in calendar days.
- **Fixed on the way:** the dashboard's late-bookings count counted the bookings of ALL of a customer's clinics on one clinic's dashboard (its messages and data-requests counts were already per clinic); it is now that clinic's own.
- **Checked:** `test_business_time.py` (maruthi's 32 arithmetic tests and 4 new ones for counting back, including 500 random round trips across a year with both UK clock changes) and `test_business_hours.py` (the screen's rules from maruthi; referral escalation by open hours; the late line agrees with `is_late` either side of it; no hours means no change; the late count follows the clinic's line; unusable stored hours fall back); with the attendance, attention, country-deadline, digest, late, messaging, referral, response-target, settings, staff-API, today, work-queue, OpenAPI and identifier tests: 353 passed, then the two new tests that had wrong assumptions (one about a closed clinic's deadline, one passing a whole slot instead of its id) fixed and passed; ruff, mypy (624 files) and import contracts clean; robots 06 and 10 passed.

### DEV-368: an insurance status page for clinic staff (ported from the maruthi branch, with a fix)

- **What was done:** maruthi's "Billing & Claims overview" (`0629359`) as a staff **Insurance status** page (`GET staff/insurance-status`, `api/insurance.py`; this branch already has its own Billing and Claims pages). For each of the clinic's own patients (DEV-107: the new `trust.people_at_site`, the same rule as `person_at_site`, for many at once): insured, ending within 30 days, no insurance in force, or **not shared**. A patient who has not shared their insurance with staff (DEV-096) shows only that, never whether they have any; member numbers only as their last four characters. An "Ask before the visit" list names the patients with a visit still to come whose insurance is missing, ending soon or not shared.
- **Fixed from maruthi:** it found "a visit still to come" by listing the clinic's bookings, capped at 200 and sorted OLDEST first, so in a busy clinic every upcoming visit could fall outside the list and nobody would be flagged. `scheduling.patients_with_upcoming_visits` now asks the database directly.
- **Checked:** `test_insurance_status.py` (maruthi's 15 tests on the new address, and 1 new one: a past visit is not upcoming) with the insurance tests: 42 passed; the OpenAPI snapshot refreshed, adding only `/staff/insurance-status`; the staff console type-checks; robots 06 (every page, including the new one) and 10 (accessibility) passed.

### DEV-369: an HL7 v2 result with a missing or unknown status is refused, no longer taken as "final" (safety fix)

- **What was found:** the design-document audit (GHE-22 AT-015, GHE-08 H03/T03, GHE-07 I-04) found that `modules/integration/hl7.py` read the report status (OBR-25) and each value's status (OBX-11) with a default of "final": a missing or unrecognised code became a finished result. A preliminary or unknown result could then reach the treating doctor as final.
- **What was done:** a missing or unknown status now raises the reader's own error (`Hl7Error`), so the message is **held** for a person exactly like any other unreadable HL7 message (DEV-340); every known code (F, C, A, P, X, W, R, I, any case) reads as before.
- **Found by the same audit, fixed as DEV-370:** a FHIR report marked preliminary was delivered like a final one.
- **Checked:** `test_hl7.py` 12 passed (new: unknown and missing report status refused, unknown and missing value status refused, every known status still reads); the HL7 and sandbox end-to-end tests 7 passed.

### DEV-370: a preliminary lab result is shown labelled but can never be marked reviewed (TEMPORARY: for the clinical safety lead to confirm)

- **What was found:** the design-document audit (GHE-08 AT14 and H03/T03, GHE-07 I-04) found that a FHIR DiagnosticReport marked `preliminary`, `registered` or `partial` was delivered exactly like a final one, so a doctor could mark it reviewed and, a day later, the patient would see it as a finished result (DEV-332).
- **Decided (by the user, 23 Nov 2026), with the trade-off stated:** holding a preliminary result for a person would be simpler, but a dangerous preliminary value would then wait in a queue instead of alerting the doctor. So a preliminary result is **delivered, labelled, and its critical alert goes out at once**, but it **cannot be marked reviewed** until the lab sends the final one; because patients see values only after a review, it never reaches the patient as finished. To be confirmed by the clinical safety lead.
- **What was done:** `ExchangeRequest.result_preliminary` and `ExchangeResultVersion.preliminary` (migration `exchange/0011`). The intake marks `registered`, `partial` and `preliminary` (FHIR) and, through the HL7 reader, `P`, `R` and `I` as preliminary. The doctor's review step refuses a preliminary result (409, field `preliminary`). The next report replaces a preliminary one as a new version through the correction path (DEV-325): the final one with the new reason "final", a newer preliminary one as "amended", still preliminary; every earlier version is kept with its own preliminary mark. A report with status `unknown` or none is held for a person (as DEV-369 does for HL7). The doctor app shows "PRELIMINARY: not final" and explains why it cannot be reviewed yet.
- **Checked:** 5 new end-to-end tests in `test_exchange.py` (a preliminary report is shown, labelled, cannot be reviewed and is not shown to the patient; partial then preliminary then final become versions 1 to 3 and the final can be reviewed; a preliminary critical value still alerts at once; unknown and missing status held); with the FHIR API, FHIR intake (two exact-argument checks updated) and HL7 tests: 61 passed, then the intake file 13 passed; robots 21 (partner exchange), 23 (doctor order) and 06 passed, 7 of 7; ruff, mypy (625 files) and import contracts clean; no missing migrations; the doctor app type-checks.

### DEV-371: supply-chain checks in CI: secret scan, dependency audits, a software bill of materials

- **Why:** three of the design-document audits (GHE-09 SDLC-01/04/06, GHE-18 B-02 to B-04, GHE-19 V-H02/H03) found no supply-chain checks in CI; the dependency audits of DEV-363 and DEV-364 were done by hand.
- **What was done:** a new CI job, **security**: (1) a **secret scan of every commit** (gitleaks 8.18.4, the whole history, so a secret removed later still counts); (2) **Python dependencies** checked against known flaws (`pip-audit`, all three requirement files); (3) the **browser robots' npm packages** audited; (4) a **software bill of materials** in CycloneDX, kept 90 days with each run: the backend's from a clean install of exactly the production requirements (with versions), and one per app from its lock file (`npm sbom`). The **apps** job now also fails on any npm package with a known high or critical flaw (`npm audit --audit-level=high`). Code scanning for Python was already there: ruff's "S" rules are Bandit's security checks.
- **Five findings, checked by hand and excused one by one:** gitleaks flagged five values, all deliberate fakes in tests (three that must look real for the production start-up check, one for the log-redaction filter, one dummy partner secret). They are listed in `.gitleaksignore` by commit, file, rule and line, not by folder, so a new secret anywhere, tests included, still fails.
- **Not done, needs something outside the code:** signing images and build provenance (needs the container registry of a deployed environment, GO-LIVE-CHECKLIST), and an admission rule that runs only signed images (Cloud Run, once applied).
- **Checked:** gitleaks over all 42 commits: no leaks once the five are listed; the working-tree scan found only the same five and third-party files in a local `.venv` (not in git). In a clean Python 3.12 container: `pip-audit` no known vulnerabilities; the backend SBOM lists 13 installed packages with versions. `npm audit`: 0 for the robots and the apps; the patient app's SBOM lists 122 components. `actionlint` finds nothing. The job runs on GitHub with the next push.

### DEV-372: patient longitudinal result trends and sparkline visualization (follows DEV-330, DEV-332, DEV-339)

- **Why:** `docs/HANDOVER.md` explicitly noted that while doctors could see measured values and historical trends across results (DEV-330, DEV-339), patients could previously view only single-result values with no historical trend context across their care journey.
- **What was done:** `exchange.patient_value_trend` in `modules/exchange/services.py` and endpoint `GET /api/v1/exchange/mine/<request_id>/trend?key=<key>` (`views.exchange_mine_trend`). It returns historical points for a test (matched by SNOMED code or case-insensitive name) across the patient's results at the clinic, oldest first. **Clinical safety & privacy protections:** it strictly queries only results where `_patient_may_see_values` is true (i.e. reviewed by a doctor, 24-hour review embargo has elapsed, and not preliminary); unreviewed, in-embargo, or preliminary results are omitted; audited as `exchange.patient_trend_read`.
- **Frontend (Patient app):** updated `frontend/patient/src/pages/MyRequests.tsx` with an accessible `Sparkline` component and "Trend" toggle buttons on numeric values in the measured values table, showing the date, value, unit, and result label over time with normal range bounds.
- **Checked:** 4 new tests in `backend/tests/test_patient_trend.py` covering embargo filtering, preliminary exclusion, case-insensitive name matching, key validation, and API authentication; OpenAPI snapshot refreshed; consumer contracts verified (52 patient routes); patient frontend type-checks cleanly (`npx tsc --noEmit`).
- **Follow-up (24 Nov, found when the end-to-end tests were run):** (1) the end-to-end test asked for the trend by the name "Haemoglobin" of a value that has a SNOMED CT code, and expected 135 where its data says 128; a value with a code is matched by its code (by name only when it has none, as for the doctor's trend, DEV-339), so the test now asks by code, expects 128, and also checks a value without a code by name. (2) The endpoint accepted a result the patient may not see yet as its starting point (the points were still filtered, so nothing leaked); it now answers "not found" for it, as the patient's own values endpoint does. (3) Eleven style findings (line length, an unused import and variable) that CI would have failed on were fixed. End-to-end trend test and the 4 unit tests pass.

### DEV-373: a doctor's review names the version of the result they read

- **Why:** the design-document audit (GHE-08 AT11, AT18, AT19, AT27) found the review was not tied to what the doctor read: a doctor could open version 1, a correction (version 2) could arrive meanwhile, and their "I have reviewed this" would be recorded against version 2, which they never saw.
- **What was done:** `POST exchange/requests/{id}/review` now requires `{"version": n}`, the version on the doctor's screen (missing or not a whole number above 0: 422); any version but the current one is refused (409, field `version`). The version reviewed is kept on the request (`reviewed_version`, migration `exchange/0012`) and cleared when a correction comes in. The doctor app sends the version it shows (the one opened, else the one in the list) and, on a refusal, says the result changed or is not final yet and to read the current one. The "live credential" part of the audit item was already met: every review re-runs the access policy at that moment (the doctor role and an active care relationship), so a doctor whose access ended cannot review.
- **Not done (needs a decision):** a signed reviewer attestation and a check against a professional register (the licence source is open, DEV-016 and question 25).
- **Checked:** 2 new tests in `test_exchange.py` (a review must name a version, and a wrong one is refused; a correction arriving while the doctor reads cannot be reviewed unseen, and the evidence names version 2); every existing review in the tests now names its version; the exchange, FHIR intake and patient-trend tests: 127 passed, the one failure being DEV-372's test above, then fixed; robots 23 (a doctor orders and reviews in the real app) and 21 passed; ruff, mypy (627 files) and import contracts clean; the doctor app type-checks.

### DEV-374: patient online bill payment and payment history (follows DEV-139)

- **Why:** `docs/HANDOVER.md` and `frontend/patient/src/pages/Bills.tsx` previously stated: *"You cannot pay here: the clinic takes payment and marks the bill as paid."* While the backend payment engine (`modules.billing.payments` and `views.my_invoice_payments`) was built in DEV-139, the patient frontend lacked interactive checkout, payment status refresh, and payment attempt history.
- **What was done:**
  - **Patient App (`frontend/patient/src/pages/Bills.tsx`):**
    - Enabled interactive **"Pay <amount>"** button for issued invoices with an outstanding balance.
    - Added automated client-side idempotency key generation (`pay-<invoice>-<timestamp>`), calling `POST /billing/invoices/<id>/payments`.
    - Integrated real-time payment attempt outcome handling: instantaneous invoice resolution to "Paid" upon payment success, or clear actionable error messaging when declined.
    - Added a collapsible **Payment history** drawer per invoice displaying past attempts (`amount`, `provider`, `status`, and `provider_ref`) with a **Check status** button calling `POST /billing/payments/<id>/refresh` for pending/unknown states.
  - **API Client (`frontend/patient/src/api.ts`):** Exported `PaymentAttempt` interface and methods `getInvoicePayments`, `payInvoice`, and `refreshPayment`.
  - **Settings (`backend/config/settings/dev.py`):** Enabled default `BILLING_PAYMENT_PROVIDER = env("BILLING_PAYMENT_PROVIDER", "pretend")` in development so local dev environments can test online checkout with the deterministic pretend provider without manual configuration.
- **Checked:**
  - Consumer contracts verified: patient routes increased from 52 to 55 (`python scripts/consumer_contract.py --check` clean).
  - TypeScript compilation in `frontend/patient` verified: `npx tsc --noEmit` clean (0 errors).
  - Backend payment test suite verified: all 13 tests in `tests/test_payments.py` passed in Docker with test settings.
  - OpenAPI snapshot refreshed and verified (`pytest backend/tests/test_openapi.py`: 7 passed).

### DEV-376: consultation notes: clinical document and media attachments (follows DEV-304, DEV-345)

- **Why:** `docs/HANDOVER.md` under "What is not built (Clinical)" listed "attachments". Clinicians writing consultation notes need to attach relevant clinical documents (PDF referral letters, imaging summaries) and clinical media (PNG/JPEG ECG traces, wound photos) during visit consultations, sealed upon signing, encrypted at rest, virus-scanned, and made visible to patients after the 24-hour review embargo.
- **What was done:**
  - **Database & Model (`modules/clinicalnote/models.py`, migration `0006_noteattachment`):** Added `NoteAttachment(CellScopedModel)` with `filename`, `content_type`, `size`, `sha256`, `content_enc` (encrypted base64 ciphertext), `scan_state` (`pending`, `clean`, `infected`), `scanned_at`, and `uploaded_by_ref`.
  - **Security, Validation & Virus Scanning (`modules/clinicalnote/services.py`):**
    - File validation (`_detect_type`): validates file magic bytes, allowing only PDF (with `_ACTIVE_PDF` protection against active JS/launch actions), PNG, and JPEG. Size capped at 10 MB (`MAX_ATTACHMENT_BYTES`). Max 5 attachments per note (`MAX_ATTACHMENTS = 5`).
    - Virus scanning (`_apply_scan`): automatically checks uploads using `scanner.scan(data)`. Infected files are immediately stripped of ciphertext (`content_enc = ""`) and blocked from opening.
    - Context-bound envelope encryption: files are encrypted with context `f"note:{note.public_id}:attachment:{a.public_id}"`. Plaintext is never stored in DB or logged.
    - Sealing upon signing: attachments can only be added or removed while the note is in `DRAFT` state. Attempting to add or delete attachments from a signed note returns 409 CONFLICT_VERSION.
    - Preservation across note corrections (`amend`): clean attachments are automatically decrypted and re-sealed into the new correction version.
    - Patient embargo (`patient_open_attachment`): patients and guardians can only download attachments after the 24-hour review embargo has elapsed, and only if clean.
    - NHS retention erasure: all `content_enc` are cleared to `""` when the retention period expires.
  - **Background Worker (`jobs.py`, `apps.py`):** Registered periodic job `clinicalnote.scan_attachments` every 60 seconds to scan any pending attachments.
  - **API Endpoints (`backend/api/views.py`, `backend/api/urls.py`):**
    - `POST /api/v1/clinician/notes/<note_id>/attachments`: doctor uploads attachment to draft note.
    - `GET /api/v1/clinician/notes/<note_id>/attachments/<attachment_id>`: download attachment for clinician (clean scan only).
    - `DELETE /api/v1/clinician/notes/<note_id>/attachments/<attachment_id>`: delete attachment from draft note.
    - `GET /api/v1/my/notes/<note_id>/attachments/<attachment_id>`: patient/guardian downloads attachment after 24h review embargo.
  - **Clinician Frontend (`frontend/clinician`):**
    - `types.ts`: added `NoteAttachment` interface and `attachments?: NoteAttachment[]` on `Note`.
    - `api.ts`: exported `uploadNoteAttachment`, `deleteNoteAttachment`, and `downloadNoteAttachment`.
    - `pages/Notes.tsx`: added `AttachmentsEditor` for drafts (upload/remove) and `AttachmentsList` for signed/view mode (download).
  - **Patient Frontend (`frontend/patient`):**
    - `api.ts`: added `MyNoteAttachment` interface, `attachments?: MyNoteAttachment[]` on `MyNote`, and `downloadMyNoteAttachment`.
    - `pages/MyNotes.tsx`: displays attached documents and media with download buttons once the 24-hour review embargo has elapsed.
- **Checked:**
  - 42 tests in `backend/tests/test_clinical_notes.py` passed in Docker (100% success).
  - Both `frontend/clinician` and `frontend/patient` type-check cleanly (`npx tsc --noEmit`: 0 errors).
  - Consumer contracts verified: clinician routes 35, patient routes 55 (`python scripts/consumer_contract.py --check` clean).
  - OpenAPI snapshot refreshed and verified (`pytest backend/tests/test_openapi.py`: 7 passed).

### DEV-375: clinical notes: structured active medications and dosages (follows DEV-304, DEV-344)

- **Why:** `docs/HANDOVER.md` under "What is not built (Clinical)" listed "diagnosis and medicine fields". Following DEV-344 (which added coded diagnoses), consultation notes needed structured active medications and dosages (`medications`) recorded by doctors during visits, sealed upon signing, encrypted at rest, and made visible to patients after the 24-hour review embargo. Prescribing/e-prescribing is strictly excluded.
- **What was done:**
  - **Database & Model (`modules/clinicalnote/models.py`, migration `0005_medications`):** Added `medications_enc = models.TextField(blank=True, default="")` to `ClinicalNote`.
  - **Security & Clinical Safety Service (`modules/clinicalnote/services.py`):**
    - `MAX_MEDICATIONS = 10`, `MEDICATION_STATUS = ("active", "suspended", "stopped")`.
    - Implemented `_clean_medications(value)`: strictly validates dm+d / SNOMED CT concept IDs using `foundation.fhir.sctid_ok` (Verhoeff check digit), enforces 1-120 char name, 0-120 char dose, fixed status enum, forbids duplicate concept codes and unrecognized properties.
    - Context-bound envelope encryption: `_seal_medications(note, items)` encrypts with context `f"note:{note.public_id}:medications"`. Plaintext is never stored in DB or logged.
    - Sealing upon signing, automatic preservation across note amendments (`amend`), and immutable audit trail.
    - Patient embargo (`_patient_sees`): medications are only returned to the patient after the 24-hour clinician review embargo has passed.
    - Retention expiration (`erase_expired`): clears `medications_enc = ""` along with body and diagnoses once the NHS retention period ends.
  - **API Views (`backend/api/views.py`):** `clinician_notes` (POST draft) and `clinician_note_step` (POST edit) now accept `medications` and forward to `create_draft` and `edit_draft`.
  - **Clinician Frontend (`frontend/clinician`):**
    - `types.ts`: added `Medication` interface (`code`, `name`, `dose`, `status`) and `medications?: Medication[]` on `Note`.
    - `api.ts`: updated `createNote` and `editNote` with optional `medications`.
    - `pages/Notes.tsx`: added `MedicationsEditor` for drafts and `MedicationsList` for signed/view mode.
  - **Patient Frontend (`frontend/patient`):**
    - `api.ts`: added `MyMedication` interface and `medications?: MyMedication[]` on `MyNote`.
    - `pages/MyNotes.tsx`: displays active medications with dosage and status pills (`active`, `paused / on hold`, `stopped`).
- **Checked:**
  - 40 tests in `backend/tests/test_clinical_notes.py` passed with 100% success (including validation of dm+d concept IDs, max 10, status enum, encryption at rest, amendment propagation, patient embargo, and retention erasure).
  - Both `frontend/clinician` and `frontend/patient` type-check cleanly (`npx tsc --noEmit`: 0 errors).
  - Consumer contracts verified (`python scripts/consumer_contract.py --check` clean).
  - OpenAPI snapshot refreshed and verified (`pytest backend/tests/test_openapi.py`: 7 passed).

### DEV-376: consultation notes: clinical document and media attachments (follows DEV-304, DEV-345)

- **Why:** `docs/HANDOVER.md` under "What is not built (Clinical)" listed "attachments". Clinicians writing consultation notes need to attach relevant clinical documents (PDF referral letters, imaging summaries) and clinical media (PNG/JPEG ECG traces, wound photos) during visit consultations, sealed upon signing, encrypted at rest, virus-scanned, and made visible to patients after the 24-hour review embargo.
- **What was done:**
  - **Database & Model (`modules/clinicalnote/models.py`, migration `0006_noteattachment`):** Added `NoteAttachment(CellScopedModel)` with `filename`, `content_type`, `size`, `sha256`, `content_enc` (encrypted base64 ciphertext), `scan_state` (`pending`, `clean`, `infected`), `scanned_at`, and `uploaded_by_ref`.
  - **Security, Validation & Virus Scanning (`modules/clinicalnote/services.py`):**
    - File validation (`_detect_type`): validates file magic bytes, allowing only PDF (with `_ACTIVE_PDF` protection against active JS/launch actions), PNG, and JPEG. Size capped at 10 MB (`MAX_ATTACHMENT_BYTES`). Max 5 attachments per note (`MAX_ATTACHMENTS = 5`).
    - Virus scanning (`_apply_scan`): automatically checks uploads using `scanner.scan(data)`. Infected files are immediately stripped of ciphertext (`content_enc = ""`) and blocked from opening.
    - Context-bound envelope encryption: files are encrypted with context `f"note:{note.public_id}:attachment:{a.public_id}"`. Plaintext is never stored in DB or logged.
    - Sealing upon signing: attachments can only be added or removed while the note is in `DRAFT` state. Attempting to add or delete attachments from a signed note returns 409 CONFLICT_VERSION.
    - Preservation across note corrections (`amend`): clean attachments are automatically decrypted and re-sealed into the new correction version.
    - Patient embargo (`patient_open_attachment`): patients and guardians can only download attachments after the 24-hour review embargo has elapsed, and only if clean.
    - NHS retention erasure: all `content_enc` are cleared to `""` when the retention period expires.
  - **Background Worker (`jobs.py`, `apps.py`):** Registered periodic job `clinicalnote.scan_attachments` every 60 seconds to scan any pending attachments.
  - **API Endpoints (`backend/api/views.py`, `backend/api/urls.py`):**
    - `POST /api/v1/clinician/notes/<note_id>/attachments`: doctor uploads attachment to draft note.
    - `GET /api/v1/clinician/notes/<note_id>/attachments/<attachment_id>`: download attachment for clinician (clean scan only).
    - `DELETE /api/v1/clinician/notes/<note_id>/attachments/<attachment_id>`: delete attachment from draft note.
    - `GET /api/v1/my/notes/<note_id>/attachments/<attachment_id>`: patient/guardian downloads attachment after 24h review embargo.
  - **Clinician Frontend (`frontend/clinician`):**
    - `types.ts`: added `NoteAttachment` interface and `attachments?: NoteAttachment[]` on `Note`.
    - `api.ts`: exported `uploadNoteAttachment`, `deleteNoteAttachment`, and `downloadNoteAttachment`.
    - `pages/Notes.tsx`: added `AttachmentsEditor` for drafts (upload/remove) and `AttachmentsList` for signed/view mode (download).
  - **Patient Frontend (`frontend/patient`):**
    - `api.ts`: added `MyNoteAttachment` interface, `attachments?: MyNoteAttachment[]` on `MyNote`, and `downloadMyNoteAttachment`.
    - `pages/MyNotes.tsx`: displays attached documents and media with download buttons once the 24-hour review embargo has elapsed.
- **Checked:**
  - 42 tests in `backend/tests/test_clinical_notes.py` passed in Docker (100% success).
  - Both `frontend/clinician` and `frontend/patient` type-check cleanly (`npx tsc --noEmit`: 0 errors).
  - Consumer contracts verified: clinician routes 35, patient routes 55 (`python scripts/consumer_contract.py --check` clean).
  - OpenAPI snapshot refreshed and verified (`pytest backend/tests/test_openapi.py`: 7 passed).

### DEV-377: clinical notes NHS 8-years-after-death retention rule & AHRA 1990 proxy termination

- **Context & Requirement:**
  - In `docs/HANDOVER.md`, the final remaining item under "What is not built (Clinical)" was `"the NHS '8 years after death' retention rule"`.
  - Under the NHS Records Management Code of Practice 2021 and English law (Access to Health Records Act 1990, Mental Capacity Act 2005, Powers of Attorney Act 1971):
    - Deceased patient notes must be retained for at least 8 years following death (or conclusion of care, whichever is later).
    - Digital proxy access (parental guardian or Lasting Power of Attorney / Court Deputy) in patient portals terminates immediately upon patient death. Post-death records requests must be processed via formal legal representative procedures under AHRA 1990, not via living consumer app access.
- **What was done:**
  - **Retention Rules (`modules.clinicalnote.services`):**
    - `keep_until(last_care, birth_date, died_on)`: works out the retention erasure date as `max(_plus_years(death, 8), _plus_years(last_care, 8))` for deceased patients, ensuring care concluding after recorded death or prior to death is safely retained for the full 8-year statutory window.
    - `erase_expired()` / `clinicalnote.retention` daily worker job: erases `body_enc`, `diagnoses_enc`, `medications_enc`, and attachment `content_enc` for deceased patients whose 8-year post-death period has elapsed. Audit event `clinicalnote.erased_retention` recorded.
  - **AHRA 1990 Proxy Termination Guardrails (`backend/api/views._note_people`):**
    - `_note_people(auth, notes)`: checks `trust.death_dates(people)` and removes deceased patients from the active patient/proxy grant set.
    - Proxies and guardians can no longer see deceased patient notes in `GET /api/v1/my/notes` or fetch individual notes (`GET /api/v1/my/notes/<id>`) and attachments (`GET /api/v1/my/notes/<id>/attachments/<id>`), returning 404 NOT_FOUND.
    - When death is withdrawn by a second administrator (`POST /api/v1/people/<id>/death/withdraw`), proxy access is automatically restored.
    - Clinicians retain read access (`GET /api/v1/clinician/notes/<id>`) for post-mortem reviews, inquests, and clinical audits throughout the 8-year retention window.
- **Checked:**
  - Added unit and integration tests to `backend/tests/test_clinical_notes.py`:
    - `test_retention_erases_notes_8_years_after_death`: validates complete erasure of body, addenda, medications, and attachments after 8 years post-death.
    - `test_recent_death_keeps_notes_until_8_years_elapse`: validates retention preservation for recent deaths.
    - `test_guardian_access_terminates_on_patient_death_and_restores_on_withdrawal`: validates immediate proxy cutoff on death and restoration on withdrawal.
  - All 52 tests in `tests/test_clinical_notes.py` and `tests/test_death.py` passed in Docker (100% success).
  - Consumer contracts verified: `python scripts/consumer_contract.py --check` clean.
  - OpenAPI snapshot verified: `pytest tests/test_openapi.py` (7 passed).

### DEV-378: insurance claim supporting document attachments & remittance advice (follows DEV-308, DEV-347)

- **Context & Requirement:**
  - In `docs/HANDOVER.md` under "What is not built (Money and cover)", the remaining item was `"claim attachments and remittance advice"`.
  - Clinics submitting claims frequently need to attach itemized bills, physician referral notes, and diagnostic test reports (PDF, PNG, JPEG up to 10 MB each, maximum 3 attachments per claim) to satisfy private health insurance adjudication requirements.
  - Adjudicating payers need to view and download supporting documents once patient consent is granted, and provide structured remittance advice (copay deductions, contractual adjustments, deductible breakdown up to 500 characters) when approving or paying claims.
  - Sensitive files must be envelope-encrypted (`claim:<claim_id>:attachment:<att_id>`), scanned with ClamAV / pretend scanner, sanitized against PDF exploits (`/JavaScript`, `/Launch`, etc.), and protected by PostgreSQL row-level security (`EnableRLS`).
- **What was done:**
  - **Data Model (`modules/claim/models.py`, migration `claim.0004`):**
    - Added `remittance_advice = models.CharField(max_length=500, blank=True, default="")` to `Claim`.
    - Added `ClaimScanState` enum (`pending`, `clean`, `infected`).
    - Added `ClaimAttachment(CellScopedModel)` with `filename`, `content_type`, `size`, `sha256`, `content_enc`, `scan_state`, `scanned_at`, `uploaded_by_side`, `uploaded_by_ref`. Applied `EnableRLS('claim_claimattachment')`.
  - **Service Layer (`modules/claim/services.py`, `api.py`):**
    - Implemented `add_attachment`, `remove_attachment`, `open_attachment`, `scan_pending_attachments`, `_detect_type` (magic bytes verification, max 10 MB size, active PDF regex filtering), and `_apply_scan` with `foundation.scanner.scan`.
    - Attachments can only be added or deleted while the claim is in `submitted` state (immutable post-decision).
    - Payers can only access attachments after patient consent is `granted`; prior to consent, returns 404 NOT_FOUND to preserve absolute patient privacy.
    - Updated `payer_step` for `step="pay"` to validate and record `remittance_advice` (up to 500 characters).
  - **API Routing & Views (`api/urls.py`, `api/views.py`):**
    - `POST /api/v1/claims/sent/<claim_id>/attachments`: clinic binary upload with `filename` query parameter.
    - `GET, DELETE /api/v1/claims/sent/<claim_id>/attachments/<attachment_id>`: clinic download or delete.
    - `GET /api/v1/claims/incoming/<claim_id>/attachments/<attachment_id>`: payer download (consent-gated).
    - `POST /api/v1/claims/incoming/<claim_id>/pay`: accepts and stores `remittance_advice`.
  - **Frontend UI (`frontend/operations`, `frontend/partners`):**
    - Operations Claims page: supporting document upload widget, delete button, clean download link, and remittance advice callout.
    - Partners Claims page: supporting document viewer and download widget for consented claims, and remittance advice input on payment action.
- **Checked:**
  - Added unit and integration tests in `backend/tests/test_claims.py`:
    - `test_clinic_uploads_and_downloads_supporting_attachments`: verifies upload of PDF, PNG, and JPEG, metadata list, downloading original bytes, 3-attachment limit (409), deletion, and immutability after approval.
    - `test_attachment_validation_and_security`: verifies rejection of missing filename (422), fake MIME types (422), active PDF exploits like `/JavaScript` and `/Launch` (422), files > 10 MB (422), and EICAR infected files (quarantined, opening refused with 422).
    - `test_payer_can_only_download_attachments_after_patient_consent`: verifies payer receives 404 before consent, can inspect and download clean attachments after consent, and unauthorized callers are rejected.
    - `test_payer_remittance_advice_and_clinic_visibility`: verifies payer recording remittance advice on payment, 500-char length validation, and clinic viewing the remittance advice.
  - All 45 tests in `backend/tests/test_claims.py` passed in Docker (`45 passed in 187.44s`).
  - Frontend TypeScript type checks: both `frontend/operations` and `frontend/partners` passed cleanly (`tsc --noEmit`).
  - Consumer contracts verified: `python scripts/consumer_contract.py` clean.
  - OpenAPI snapshot verified: `pytest tests/test_openapi.py` (7 passed).

### DEV-380: two-step sign-in for staff, with a re-check before risky actions (GHE-02)
(Numbered 380, not 378, because another session was using the numbers after 377 at the time.)

- **Why:** the design-document audit found every staff, doctor and Zoiko-staff login protected by a password alone (GHE-02, 36%): a password stolen by phishing or reuse opened the whole clinic. The error catalogue already had `STEP_UP_REQUIRED`, but nothing used it.
- **What was done:**
  - **The factor.** An authenticator app (RFC 6238: 30-second, 6-digit, SHA-1 codes, as every common app uses), plus ten one-time recovery codes for a lost phone (`modules/trust/two_step.py`). The secret is stored ENCRYPTED, bound to the login, and is covered by `rotate_field_keys`. Recovery codes are kept only as keyed hashes (a copy of the database alone cannot test guesses). A code is accepted 30 seconds either side of its own, and only once (no replay).
  - **Sign-in.** With it on, the right password gives no session, only a 5-minute ticket (a different signing key: a ticket is never a session). `POST auth/login/second-step {ticket, code}` gives the session.
  - **Lockout.** Wrong codes count towards the same lockout as wrong passwords (5, then 15 minutes). **The counter is reset only by a right code, never by the right password**: otherwise a stolen password would buy endless guesses.
  - **Turning it on and off.** Setting it up needs the current password, then a first code. Turning it off needs the password AND a code. Either ends every other session and emails a notice to a verified address, and so does a spent recovery code.
  - **The customer's rule.** The clinic administrator (R13) may require it for every staff login (`Tenant.staff_two_step_required`, `staff/two-step-rule`). They must have it on themselves first. While it is required, staff cannot turn theirs off, and a staff login without it gets a session that can only set it up: every other endpoint answers `STEP_UP_REQUIRED` with the field `two_step_set_up`. Patients and family members are never required.
  - **Re-check before risky actions.** Each session records when its code was proved. Inviting staff, suspending or restoring them, merging or unmerging patient records, and dropping the clinic's two-step rule ask for the code again when the last one is over 15 minutes old (`STEP_UP_REQUIRED`, field `two_step`; then `POST auth/two-step/recheck`). The apps show a small code prompt and retry by themselves. Logins without two-step are not re-checked.
  - **Screens.**
    - Staff console, doctor app and platform console: a code step after the password, the required set-up straight after sign-in, and a "Two-step sign-in" card on My account / Settings. The card shows the setup key, an `otpauth://` link, the recovery codes once and the codes left, and has buttons for new codes and turning it off.
    - Staff console Settings: the clinic's "Two-step sign-in for all staff" rule, with how many staff logins have not set it up.
  - **Migration** `trust/0032` (added columns only).
- **Proposals, not decided:**
  - The 15-minute re-check window and the list of risky actions.
  - The 5-minute ticket.
  - Whether Zoiko's own platform tenant should be required before go-live. Recommended yes: a release check could then insist on it.
  - Whether patients should be offered it. The backend already allows it; the patient app has no screen.
- **Not done:**
  - A QR code on the set-up screen (needs a QR library: the key and link are shown instead).
  - Passkeys or WebAuthn.
  - An administrator resetting a staff member's lost two-step (today: their recovery codes, or support).
  - The partner portal (its logins are partner users, left for its own item).
  - Single sign-on (Google) logins: they bring their own provider's second step.
- **Checked:**
  - New `tests/test_two_step.py`: 21 passed, mostly refusals. A replayed code; old and future codes; the counter not reset by the password; forged, expired and signed-out tickets; a session used as a ticket and a ticket as a session. Set-up only while required; the administrator needing it first; no turning off while required; patients never required; the re-check after 15 minutes and before inviting staff, and none without two-step. The secret and codes are never stored plainly or audited.
  - Existing tests: sign-in, password change, identifiers, merge, key rotation, team and OpenAPI (snapshot refreshed), 139 passed. A first combined run showed database errors in the team and key-rotation tests from a parallel run on the shared test database; both files then passed in full.
  - Ruff and mypy are clean on the changed files; no missing migrations; the three apps type-check.
  - Live check against the running server with the demo administrator: on, sign-in with a code, replay refused, off with a recovery code, then the password alone again.

### DEV-381: short-term support access, approved by the customer (GHE-05 W10, GHE-09 T04, GHE-15 W06)

- **Why:** Zoiko support had no way to look inside a customer to troubleshoot, only platform-wide counts. The design documents ask for exactly one way in: "no standing PHI access; a session that is expiring, auditable and revocable". It is requested against a ticket, approved locally, time-limited (10–30 minutes as an example), behind two-step sign-in, restricted to a list of views, recorded in full, and expired grants are "denied and logged". `policy/rules.py` had noted this as "not built".
- **What was done:**
  - **The request.** Support (R11 in Zoiko's platform space) asks one customer for access (`POST platform/support-access`): a ticket number, a reason (10–300 characters, shown to the customer), which views, and 10, 20 or 30 minutes. They must have two-step sign-in on (DEV-380) and a recent code. Only one open request or grant per person per customer.
  - **Where it is kept.** The request is kept in the CUSTOMER's own data (`trust.SupportAccess`, migration `trust/0033`, row-level security). The customer's administrators get an email.
  - **The customer decides.** The administrator (R13) approves (re-asking for their code if they use two-step and it is stale) or refuses it in the staff console, Settings > Support access. The time starts at approval. An unanswered request lapses after 24 hours. Either side can end it at once.
  - **Looking.** One view per call (`GET platform/support-access/<customer>/<id>/<view>`), only while it is active, only views granted, only by the person who asked, and only with a code from the last 15 minutes. Each look is counted on the request and recorded in the customer's audit chain AND the platform's. **A refused look (before approval, after the end, outside the views, refused) is recorded first, then refused.**
  - **What the views show: setup and status, never patients.** The support role's hard prohibitions are not loosened.
    - `setup`: the clinics with their response targets, opening hours, booking system, waiting-list window and services; staff logins by kind, status and roles only (no login, name or address); how many have no two-step.
    - `activity`: the last 100 audit entries as action, record type, outcome and reason, without who or which record; booking and service counts; access checks in the last 7 days.
    - `deliveries`: the existing status-only delivery view (DEV-328).
  - **Screens.** Platform console "Support access": ask, see my requests with the time left, open a granted view, end or withdraw. Staff console Settings, "Support access" card: who asked, the ticket, why, what they would see, the number of looks, and Approve, Refuse and End now for the administrator.
  - **Catalogues.** `requester_ref` (a platform login) and `ticket_ref` (an external number) are added to the identifier catalogue.
- **Proposals, not decided:**
  - The 10, 20 and 30 minute lengths ("design examples pending risk review", GHE-05).
  - The 24-hour lapse of an unanswered request.
  - The three views and their exact fields.
  - That one customer administrator's approval is enough. The document's "dual approval" is read here as support plus the customer.
- **Not done (needs a decision or later work):**
  - Break-glass access to clinical data (a separate clinical approval, deliberately not opened).
  - Screen recording.
  - A cross-border transfer check by the support person's country (no country is recorded for platform staff yet).
  - A compliance review of grants after they end.
- **Checked:**
  - New `tests/test_support_access.py`: 25 passed, mostly refusals:
    - no two-step, no support role, a customer asking;
    - unusable requests (7 cases), an unknown customer or Zoiko itself, a second open request;
    - a look before approval or outside the views granted (each recorded), refused or lapsed requests, after the time ends (recorded), after the customer ends it;
    - another support person ending or using someone's grant, another customer seeing the request, a stale code;
    - no logins or ids of people in the views.
  - The identifier (33) and OpenAPI (7, snapshot refreshed) tests pass, and so do the two-step tests (21).
  - Ruff, mypy and import contracts are clean; both apps type-check.
  - Live check against the running server: support without two-step refused; with it, asked Demo Clinic; a look before approval refused; the clinic administrator saw the request and approved it; the setup view opened; a view outside the grant refused; support ended it; a look after the end refused; the clinic saw one look. The support login's two-step was switched off again afterwards.

### DEV-382: risk controls in the hazard register, each tied to the test that proves it (GHE-08 SAF-12 and W05, GHE-19)

- **Why:** the hazard register (DEV-103) had assessment, independent review and acceptance, but nothing recorded *what controls* each hazard. DEV-103 listed `safety.control` and "linking a hazard to the code or tests that control it" as not built. GHE-08 SAF-12: "All clinical-risk controls map to one hazard, measurable acceptance tests, a versioned release build and a named signatory." GHE-08 W05 and GHE-19 draw the chain hazard → control → code → test → pass evidence → sign-off, and GHE-19 says "No high-risk feature without mapped verified mitigation" and that a change "must reopen the affected links and prior signoffs". This was one of the lowest audit areas (GHE-16 35%).
- **What was done:**
  - **The record.** `safety.HazardControl` (migration `safety/0004`, row-level security). A control is numbered per customer (C-001, C-002 ...). It has a kind (preventive, detection, fallback or monitoring, the four GHE-08 section 05 names), what it does, where it lives (code, configuration or procedure) and the automated test that proves it, written `tests/test_x.py::test_y`. **The test must exist in this build** (the file and the `def`), or the control is refused.
  - **The independent check.** A DIFFERENT safety officer verifies a control. They must say what they checked, and the test must still exist. The build they checked is recorded (`ZOIKO_BUILD`). Controls can be withdrawn with a reason and stay on the record. Every step is audited.
  - **Acceptance now needs controls.** The remaining risk of a hazard is accepted only with at least one verified control and none still waiting (422, field `controls`). This is on top of DEV-103's independent review and "never high".
  - **Changes re-open sign-offs.** Proposing or withdrawing a control on a verified or accepted hazard sends it back to open, with its review cleared and a `controls_changed` step in its history.
  - **The trace** (`GET platform/hazard-trace`). Every hazard with its controls and whether each named test is still there, plus the gaps: hazards without a verified control, controls waiting for a check, named tests that have gone, and hazards accepted before this rule without a control. A test that is deleted or renamed shows at once.
  - **Platform console, Hazards page.** A "Hazard → control → test" summary of the gaps, and in each hazard a "Risk controls and their tests" section: the list with test found or missing, propose, verify and withdraw.
  - **Robot 12** now proposes a control, has the second officer verify it before accepting, and withdraws it when tidying up.
  - **Identifier catalogue.** A new kind `test_ref` with its pattern; `control_no` and `verified_by_ref` added.
- **Proposals, not decided (INFERRED, for the clinical safety lead):**
  - That one verified control is enough to accept, whatever the severity. GHE-08 also asks for a detected failure, a fallback, a responder and a monitoring signal per hazard: these are recorded as kinds, not yet required as a set.
  - That the named test only has to EXIST. Its result in the release's CI run is not yet linked (the go-live readiness area, GHE-19 `execution`).
  - That browser robots cannot be named (only backend tests can be checked from the server).
- **Not done:** linking each control to a requirement (the requirements matrix) and to a release's test run; per-control review dates; a "missing test" alarm outside the screen. Hazards already ACCEPTED before this rule stay accepted, and the trace counts them.
- **Checked:**
  - New `tests/test_hazard_controls.py`: 17 test cases, mostly refusals. A missing, malformed or path-escaping test; unusable kinds and texts; support adding or checking; a retired hazard; verifying your own control or without a note, or twice; acceptance with no verified control or with one still waiting; re-opening on propose and on withdraw; the trace and its gaps; a test that disappears; audit.
  - `test_hazards.py` updated (accepting now adds a checked control first): 37 passed together.
  - The identifier and OpenAPI (snapshot refreshed) tests pass, 40 in all.
  - Ruff, mypy and import contracts are clean; no missing migrations; the platform console type-checks.
  - Robot 12 passed twice in a row, so it is repeatable.

### DEV-383: country-pack capabilities checked on every customer endpoint, from one table (GHE-08 SAF-01, SAF-10; GHE-04, GHE-05)

- **Why:** a signed country pack switches named capabilities on for a market: provider directory, booking, messaging, referrals, waiting list. Until now only three things read them: workflow starts (DEV-156), partner booking systems (DEV-224) and real texts (DEV-228). The booking, message, referral, waiting-list and directory screens and APIs worked whatever the pack said. SAF-01 says no function activates for a market without a matching pack; SAF-10 says country and feature flags "fail closed". The audit counted this among the largest gaps (GHE-05 38%).
- **What was done:**
  - **One table** (`api/capability_gate.py`). `GATED` maps each API route to the capability it needs; `UNGATED` lists every other route with the reason it needs none. The categories are: own account and sign-in; rights and the own record; clinical records; clinic safety and administration; the clinic's team and settings; money; partners; public API descriptions; and lab results, held back for a decision (below).
  - **The check** runs in the shared `endpoint` wrapper after sign-in, so it covers every endpoint at once. Zoiko's own platform tenant is never gated.
  - **A new endpoint cannot slip past.** `test_capability_gate.py` walks every URL and fails when one is in neither table, or when the tables name a route that no longer exists. It caught two workflow routes on its first run.
  - **Three modes**, `ZOIKO_PACK_GATING`:
    - `enforce`: 403 `JURISDICTION_INACTIVE` naming the capability, reading and writing alike.
    - `report`: allow, and log one line naming only the route and the capability.
    - `off`.
    An unknown value counts as `enforce` (fail closed). The base settings default to `enforce`; development and test settings use `report`, because demo and test customers have no signed pack.
  - **The release check refuses a real server that does not enforce.**
  - **The apps.** `GET me` now returns `switched_off`: the capabilities the market has not switched on, empty unless enforcing. The staff console hides those menu items, and a direct visit shows "not switched on here". All five apps turn a 403 `JURISDICTION_INACTIVE` into one plain message (`shared/src/packMessage.ts`).
- **For the lead (TEMPORARY, please confirm):**
  - Which capability each screen needs. Staff setting up services and locations are gated by `provider_directory` like the patients looking them up.
  - That rights, records, billing, team and safety screens are never switched off by a market.
  - **Lab results and record exchange are NOT gated:** the pack names for them (`diagnostics`, `record_exchange`) are still marked "not built" in the pack rules, so gating them would switch them off for good. Decide, then mark them buildable and add their routes to the table.
  - Whether `report` is right for development.
- **Before go-live:** every customer's country must be set and a signed pack must cover what it uses. Otherwise, with `enforce`, its booking, messages, referrals, waiting list and directory are refused. That is the intended fail-closed behaviour, but it will look like an outage to a customer nobody prepared.
- **Not done:** the patient and doctor apps do not hide their menu items yet (they show the plain message instead); a platform view listing, per customer, what is on and off; gating inside background jobs (only the API is gated; texts already are, DEV-228).
- **Also fixed:**
  - 4 long lines in `api/views.py` and 1 in `api/urls.py` (clinical-note attachments, DEV-376), and an `env` lint warning in `config/settings/dev.py`, so CI's lint passes on those files.
  - 24 more lint errors remain in the clinical-notes files the other session is changing (`modules/clinicalnote`, `tests/test_clinical_notes.py`).
- **Checked:**
  - New `tests/test_capability_gate.py`, 16 cases:
    - table coverage both ways, and only known capabilities;
    - enforce refuses with no country or pack, for a pack of another country, and for writes too;
    - ungated screens keep working, a signed pack switches on exactly what it names, the platform console is never gated;
    - an unknown mode fails closed; report allows and logs only the route and the capability; off does nothing;
    - the release check needs enforce; what the apps are told.
  - The booking, booking-history, booking-flow, directory, message, referral, referral-inbox, waiting-list, text-market, partner-gate and workflow-pack suites, rerun once in report mode: 191 passed.
  - Ruff and mypy clean on the changed files; the five apps type-check.

### DEV-384: outgoing addresses approved by Zoiko before a clinic's data is sent there (GHE-09 SEC-07, GHE-13, GHE-22 AT-024)

- **Why:** a clinic administrator could register any public https address as a webhook receiver and, once it answered the challenge, every event went there. Only private networks were refused (DEV-127). GHE-09 SEC-07 forbids "unbounded internet egress into a healthcare cell"; GHE-13 asks for a "webhook endpoint allowlist" and a security review before a partner is enabled; GHE-22 AT-024: "Prevent connector from calling non-allowlisted egress host". The audit counted this in GHE-18 (38%).
- **What was done:**
  - **The allowlist.** An `EgressPermit` names one exact host name, for one customer and one purpose (`webhook`, or `connector` for partner systems). It is kept in Zoiko's platform tenant like the country packs (migration `integration/0007`, row-level security). There are no wildcards and no IP numbers.
  - **Asking.** Registering a webhook address asks for its permit automatically, once per customer and host. A refused or revoked one is asked again when the address is registered again. Zoiko's staff can also propose one, for example for a connector.
  - **Deciding.** On the platform console's new page **Outgoing addresses**, Zoiko support (R11) or safety (R12) approves, refuses or revokes. Refusing and revoking need a reason. **Nobody approves a permit they proposed themselves.** Approving re-asks for the two-step code when the last one is stale (DEV-380). Every step is in the platform's audit chain.
  - **Before every send.** The verification challenge and every delivery check the permit for that customer and host. Without an approved one nothing is sent:
    - the check of the address answers 403 `address_not_approved`;
    - a delivery becomes a dead letter `address_not_approved`. It does not count towards pausing the address, so the clinic can resend it after approval.
    - Revoking stops the next send at once.
  - **Modes**, `ZOIKO_EGRESS`: `enforce` (do not send), `report` (send, and log one line naming only the host and purpose) or `off`. An unknown value counts as `enforce`. Base settings default to `enforce`, development and tests to `report`. **The release check refuses a real server that does not enforce.**
  - **Email provider.** `SENDGRID_API_HOST` must be one of the provider's own hosts (`EGRESS_PROVIDER_HOSTS`), so a mistyped setting cannot send mail elsewhere. The text provider's address was already fixed in the code.
  - **The clinic's screen.** Staff console Integrations: each address shows "Waiting for Zoiko to approve this address" (or refused, revoked, or "cannot be approved" for an IP number), and a check of an unapproved address says why.
- **For the lead (TEMPORARY, please confirm):**
  - That Zoiko approves each clinic's webhook hosts (rather than the clinic alone).
  - That one Zoiko approval is enough for a clinic's own request: the clinic asking plus Zoiko approving makes two parties. Zoiko's own proposals need a second person.
  - That `report` is right for development.
- **Before go-live:** every clinic's existing webhook hosts must be approved, or their deliveries stop when `enforce` is on.
- **Not done:**
  - A network-level egress gateway or firewall (this is the application's own check; GHE-18's "no-default egress" network rule is for the cloud set-up).
  - Real partner connectors do not exist yet (only the simulator): when one is written, its adapter must call `egress.may_send(customer, url, "connector")` before any request. This is stated in `modules/integration/egress.py`.
  - Expiry dates on permits.
- **Checked:**
  - New `tests/test_egress.py`, 21 cases, mostly refusals:
    - registering asks once, and the clinic sees the request waiting;
    - nothing is sent to an unapproved address (the challenge or a delivery); a revoked one stops the next delivery and says why; one clinic's approval does not cover another;
    - refusing and revoking need a reason; nobody approves their own proposal; wildcards, IP numbers, `localhost`, empty and over-long host names are refused; clinics cannot see permits;
    - report sends and logs only the host and purpose; an unknown mode fails closed;
    - production must enforce; the email provider host must be known; the address shape rules still apply.
  - `test_webhooks.py`: 42 passed (63 with the new file). A raw IP address is registered as before and simply never asked for or approved.
  - The SendGrid, release-check, identifier and capability-gate tests pass (195 in that run with the above).
  - OpenAPI snapshot refreshed (7 passed). Mypy, import contracts and migrations are clean; ruff is clean on these files. The staff console and platform console type-check.

### DEV-385: a lab result is held while who it belongs to is in doubt: an open duplicate check, or the patient's dispute (GHE-06 I-05 and W04, GHE-07)

- **Why:** GHE-06 I-05 says an "ambiguous match, conflicting identifiers ... -> DENY / HOLD"; the patient portal must offer a "restricted match, ability to dispute" (W04). GHE-07 calls a wrong-patient delivery a zero-tolerance failure. Until now a result was shown to the patient (after review and 24 hours) and could be marked reviewed even while the patient was in an open duplicate-record case (DEV-365 merge work), and a patient had no way to say "this is not mine".
- **What was done:**
  - **Hold during a duplicate check.** While the patient is in a duplicate-record case still waiting for a decision (possible match, matched pending, split review):
    - the patient's list says the result is held "while your clinic checks that your records are not mixed up", with no values; its values and trend answer 404;
    - a doctor sees "On hold: possible duplicate record", and marking it reviewed is refused (409, field `identity_check_open`).
    - Deciding the case releases it at once.
    This is worked out live in the API from `trust.open_case_people` (`api/result_holds.py`), so nothing is copied or left behind.
  - **The patient disputes.**
    - `POST exchange/mine/<id>/dispute` with a reason CODE only: `not_me`, `wrong_test` or `wrong_values`. No free text, so nothing clinical is typed in. Allowed only once a result has arrived, by the patient or someone who may act for them for that kind of request, and only one open dispute at a time.
    - While open the result is HELD the same way: no values or trend for the patient (`_patient_may_see_values`), and review refused (field `dispute_open`).
  - **The treating doctor decides.** `POST exchange/requests/<id>/dispute` takes `confirmed` (it is theirs: released again, and the patient may dispute again later) or `not_theirs` (withheld from the patient for good; needs a note without patient details; review is refused for good, field `not_this_patient`; the doctor app says to report an incident and have the lab correct it). The decision is final.
  - **Recording.** Every step is in the request's history (`disputed`, `dispute_confirmed`, `dispute_not_theirs`) and in both audit chains.
  - **Migration** `exchange/0013_result_disputes` (added columns only).
  - **Patient app:** an "On hold" line with the reason in plain words, and "Something wrong with this result?" with the three reasons.
  - **Doctor app:** the two hold notices, and "It is theirs: release it" or "It is not theirs" with a short note.
- **For the clinical safety lead (TEMPORARY, please confirm):**
  - That review is BLOCKED (not only warned) during a duplicate check and an open dispute. This is the safe reading of "DENY / HOLD", but it can delay a review.
  - The three reason codes.
  - That "not theirs" is final and does not itself withdraw the result from the lab's record (the lab must send a correction, DEV-331).
  - That a guardian may dispute for the child.
- **Not done:**
  - Holding consultation notes and attachments during a duplicate check.
  - An automatic incident on "not theirs".
  - Telling the lab automatically.
  - Holding FHIR results that arrive for a patient in an open case (they are held on the patient's side by the rules above, but the arrival itself is not quarantined).
- **Checked:**
  - New `tests/test_result_holds.py`, 16 cases, mostly refusals:
    - during a case the patient sees "held", no values and no trend, and deciding releases it; review refused during a case; a decided case holds nothing;
    - a dispute holds at once; no review until decided; confirmed releases; not-theirs needs a note, is final and withheld;
    - only known reason codes (4 bad ones); nothing to dispute before a result; one open dispute at a time; staff and doctors cannot dispute; only a treating doctor decides;
    - history and audit.
  - The existing exchange, patient-trend, FHIR-intake, capability-gate, OpenAPI (snapshot refreshed), identity-merge and paging tests: 183 of 184 passed. The one failure was `test_patient_trend.py::test_exchange_mine_trend_api_view`, which builds a fake signed-in user from a MagicMock: since DEV-380 its `must_set_up_two_step` counted as "yes". The test now sets it, and stubs the new duplicate-check lookup; its 4 tests pass.
  - Ruff and mypy clean on the changed files; the patient and doctor apps type-check.

### DEV-386: every email and text is an approved template; unapproved wording is held (GHE-16 TemplateDefinition, WF-15, policy order)

- **Why:** GHE-16 asks for a TemplateDefinition per message (audience, class, "variable whitelist, PHI exposure allowance, safety owner approval, version") and a policy decision before every send (ALLOW / HOLD_FOR_REVIEW / DENY, "every decision versioned and traceable"). WF-15 is a template approval screen with privacy and clinical approvals and a diff of the wording. Texts already came from a fixed list (DEV-194), but the 13 emails were free text written in 13 places, and nobody approved any wording.
- **What was done:**
  - **The catalogue** (`foundation/message_templates.py`). Every email is a named template with fixed wording, a class (security notice, service update, clinical alert, staff admin), an audience and named gaps. Each gap has a strict shape: a link, a masked address, a clinic name, a number, a date, a fixed headline from the code. **Free text cannot get in**, and every template's health-information exposure is "none".
    - A template's VERSION is a fingerprint of its wording and gaps, so any change of words is a new version.
    - The wording of every existing email is unchanged.
    - The texts' own list (`foundation/texts.py`) is part of the same catalogue, with a class each.
  - **Queuing.** `queue_email(kind, to_address, values)` now takes only the template's values; a caller can no longer write a subject or a body. An unknown template, a missing or extra value, or a value of the wrong shape is refused. All 13 senders were changed. A test scans the code and fails if any `queue_email` names a template that is not in the catalogue.
  - **The decision before every send** (`foundation/template_policy.py`):
    - an approved version is sent;
    - an unapproved one is HELD (new mail and text state `held`), kept, and sent the moment that exact version is approved;
    - an unknown template or bad value is refused.
    Each queued message records its template and version. The platform's mail numbers count held messages.
  - **Approval.** A version is approved only when a safety officer (R12, "clinical") AND a different person for privacy (Zoiko support, R11) have each signed it off. Nobody can give both, and each signs only their own part. Each sign-off re-asks for the two-step code when stale (DEV-380) and is audited. Approvals hold the exact approved wording (`foundation.TemplateApproval`, migration `foundation/0010`). Like the mail queue, approvals are not row-level secured: every customer's sending reads them, and they hold no personal data.
  - **Platform console, "Message templates":** every email and text with its version, class, gaps, sign-offs and held count. It shows the wording, and for a changed template what changed since the last approved version (line by line). There are buttons to approve as clinical safety or as privacy.
  - **Modes,** `ZOIKO_TEMPLATE_GATING`: `enforce` (hold), `report` (send, and log one line naming only the channel, template and version) or `off`. An unknown value holds. Base settings `enforce`, development and tests `report`. **The release check refuses a real server that does not enforce.**
- **For the lead (TEMPORARY, please confirm):**
  - Who signs: a safety officer for clinical, Zoiko support standing in for privacy (no privacy officer role exists).
  - That security notices (password reset, verification) are held like the rest when unapproved. They are, so every template must be approved before go-live, or sign-in emails wait.
  - That held messages are sent late rather than dropped. A held one-time link may have expired by then.
- **Not done:**
  - Translations and reading-level checks (one language: English).
  - A sunset or retirement marker per version.
  - Per-country template sets (GHE-16: "country-approved template").
  - Push notifications.
  - The in-app notices (the notification list) are not templated; they hold the same fixed headlines.
- **Checked:**
  - New `tests/test_message_templates.py`, 20 cases:
    - every email kind used in the code is in the catalogue; new wording is a new version; no template carries health information;
    - an unapproved email is held and not sent; one sign-off is not enough; both approve it and the held message goes;
    - nobody gives both; each role signs only its part; no sign-off twice; new wording needs a new approval and shows the previous wording;
    - texts are held and released the same way;
    - the screen lists everything; customers cannot see it; sign-offs are audited;
    - report logs only the template and version; an unknown mode holds; production must enforce.
  - Mail tests updated to queue templates (`test_email.py` now refuses an unknown template, missing values, a bad link and an extra value), plus `test_email_notices.py`, `test_message_states.py` and `test_sendgrid.py`.
  - The sign-in, password, grants, digest, email, oncall, late, notifications, release, SendGrid, set-email, support-access, team, texts, two-step, OpenAPI (snapshot refreshed), identifier and capability-gate suites: 432 passed, 1 skipped; the one failure was the identifier catalogue, which now lists `template_key` (a new kind, checked against the template catalogue rather than by shape), `clinical_by_ref` and `privacy_by_ref`, and DEV-385's `dispute_by_ref` and `dispute_decided_by_ref` (33 identifier tests pass).
  - Ruff and mypy clean on the changed files; the platform console type-checks.

### DEV-387: rate limits per network address, per login and per customer, with safety-critical work protected (GHE-13 rate control, GHE-09 T11, OWASP API4)

- **Why:** GHE-13 asks for "rate control per partner, tenant, endpoint ... and risk tier; defined fairness for safety-dependent traffic; Retry-After or backoff", and a 429 "with bounded Retry-After". GHE-09 T11 names denial of service and cost exhaustion; OWASP API4 (unrestricted resource consumption) applies to every API. There were only scattered limits: the sign-in lockout, the sign-up flood brake, resend gaps and a few per-feature counts. One caller could send any number of requests.
- **What was done:**
  - **Counting** (`foundation/ratelimit.py`). Fixed one-minute windows, counted in the database (`foundation.RateWindow`, migration `foundation/0011`), the one store every server process shares: one atomic upsert per check. Keys are keyed fingerprints (HMAC under SECRET_KEY): **no network address or login is stored**. The worker forgets windows older than 10 minutes, and the app may delete this table's rows (`dbgrants` FULL_ACCESS).
  - **Per network address** (`RateLimitMiddleware`, before anything else): every `/api/` request counts towards `ip`. Sign-in, sign-up, password reset, the email check and the two-step second step also count towards the much smaller `ip_auth`. Health checks are never counted.
  - **Per signed-in login** (in the shared `endpoint` wrapper, after sign-in): `actor_read` for GET and `actor_write` for anything else; the write limit is smaller. Also **per customer**, `tenant`: all its logins together.
  - **Fairness for safety-critical work:** reviewing a result, reading it, deciding a dispute, clinical notes, the doctor's schedule and patients, and recording a death never count towards the customer-wide cap (`SAFETY_ROUTES`), only towards the login's own limits. A flood elsewhere in a clinic cannot block a doctor.
  - **When over a limit:** 429 `RATE_LIMITED` with `Retry-After` (the seconds left in the minute, 1 to 60). A refused caller keeps using up its window.
  - **Limits per minute** (`RATE_LIMITS`): ip 600, ip_auth 20, actor_read 300, actor_write 60, tenant 3000.
  - **Modes**, `ZOIKO_RATE_LIMITING`: `enforce`, `report` (allow, and log one line naming only the kind of limit) or `off`. Unknown counts as `enforce`. Base settings `enforce`; development `report` (the browser robots are fast); tests `off` except the rate-limit tests. **The release check refuses a real server that does not enforce.**
- **Proposals, not decided:** every number above; which routes are safety-critical; that a partner's own limits are the login and customer limits (no separate partner contract quotas yet).
- **Not done:**
  - Per-partner contract quotas and a platform view of who is being throttled (GHE-18 W-wireframe "PARTNER B THROTTLED").
  - Per-endpoint cost weights.
  - Behind a load balancer the real client address must be passed as REMOTE_ADDR (a proxy setting at deployment, noted in the middleware).
  - Counting in a faster store (Redis) if traffic grows: one database upsert per request is fine at this scale.
- **Checked:**
  - New `tests/test_rate_limits.py`, 16 cases:
    - sign-in from one address is limited with Retry-After while another address is unaffected; every API request counts towards the address limit; health checks never;
    - a login's own read limit while another login is unaffected; writing has a smaller limit than reading; one customer's share while another customer is unaffected; safety-critical work is not blocked by the customer cap; a new minute starts afresh;
    - no address or login stored; old windows forgotten;
    - report logs only the kind; off counts nothing; an unknown mode enforces; production must enforce.
  - The API-version, grants, errors, health, metrics, release-check, identifier and OpenAPI suites: 208 passed, 1 skipped.
  - Ruff, mypy, import contracts and migrations clean. The running development server still answers (version and readiness 200).

### DEV-388: a 30-day error budget with burn-rate alerts and runbooks, and releases held while it is used up (GHE-18 section 05 and error-budget policy, GHE-20)

- **Why:** GHE-18 defines availability over "a rolling 30-day window" and requires that the "error-budget policy must suspend risky releases when approved thresholds are exhausted, with a safety-critical override controlled by Clinical Safety/SRE". GHE-20 asks for operations runbooks. The service-level numbers (DEV-130) lived in ONE web process's memory, for one hour at most, reset on restart. There was no budget, no alert and no runbook.
- **What was done:**
  - **Counting that lasts** (`foundation.SloMinute`, migration `foundation/0012`). Every request is counted per minute in the database: total, server errors (5xx) and fast answers (within 750 ms). One upsert per request, from every web process. Counts only: no route, tenant, person or address. Health checks are excluded as before. Kept 35 days, then deleted by the worker. A failure to count never breaks the answer.
  - **The budgets** (`foundation/error_budget.py`): over 30 days, for availability (target 99.9%) and speed (95% within 750 ms), the failures the target allows, how much is used, and the state:
    - healthy;
    - warning (three quarters used);
    - exhausted;
    - not enough traffic (under 1000 requests: a few errors on a quiet day are not an outage).
  - **Burn-rate alerts**, the usual two-window pair: fast (the last hour at 14.4 times the allowed rate) and slow (6 hours at 6 times), plus "exhausted". Each alert names its runbook.
  - **Runbooks** (`docs/runbooks/`): server errors, slow responses, database unavailable, email not going out (including held templates, DEV-386), texts circuit open, partner deliveries stuck (including unapproved addresses, DEV-384), request flood (DEV-387), and error budget used up. Each has what to check, what to do, what never to do, and when it is done. A README has the rules for all of them.
  - **The release hold.** A used-up budget is a new system-checked G3 requirement in the go-live readiness register (`g3.error_budget:missing`), like hazards and incidents: every release waits.
  - **The override.** A **safety officer (R12)** may let ONE release go on, for at most 7 days, with a reason (a fix for the cause, never a feature). It is only possible while the budget is actually used up, never by the release's author, and asks for the two-step code again. It is shown on the release ("overridden by clinical safety until ..."), audited, and stops counting when it ends.
  - **Screens.** Platform console, Service levels: an "Error budget" card with both budgets, the burn rates, the alerts with their runbooks, and every runbook's name. Go-live readiness: the new row, and "Override the error-budget hold" for a safety officer.
  - **Setting.** `ZOIKO_SLO_RECORDING` (on by default, off in tests except these). **The release check refuses a real server with it off.**
- **Proposals, not decided:** the targets (still DEV-130's), the burn thresholds, the 1000-request minimum, the 7-day override limit, and that only a safety officer overrides (the spec says "Clinical Safety/SRE": there is no SRE role).
- **Not done:**
  - Alerts are shown on the page, not sent (no paging or email to on-call yet).
  - Budgets per customer or per capability.
  - A metrics store outside the database (this is enough at this scale).
  - Correctness indicators (whether a booking or handoff was actually right) are still not measured: the spec's clinical acknowledgement SLI needs its own evidence.
- **Checked:**
  - New `tests/test_error_budget.py`, 21 cases:
    - requests counted per minute, health checks not; server errors and slow answers counted, 4xx not; counting can be off but never on a real server;
    - healthy, warning, exhausted, latency, not enough traffic, old failures age out; a fast burn raises its alert with its runbook; old minutes forgotten; every runbook named exists (checked on the repository: all 8 are there); only Zoiko staff see it;
    - a used-up budget holds every release; a safety officer overrides one release with a reason; refused without its conditions (5 cases); no override while the budget is not used up; the override ends after its days.
  - The readiness, release-check, grants, metrics, health, errors, OpenAPI (snapshot refreshed), identifier and rate-limit suites: 278 passed, 1 skipped; the one failure was the readiness test that counts a new release's rows, which now has five system checks instead of four (updated, passes). Import contracts and migrations clean.
  - Ruff, mypy and import contracts clean; the platform console type-checks.

### DEV-389: report numbers need approved measure definitions, small numbers are suppressed, and each run is reproducible (GHE-10 sections 10 and 11, DAT-11)

- **Why:** GHE-10 says "No KPI may be displayed without an approved measure definition. Metrics are metadata plus computation, not labels pasted onto dashboards." It asks for "small-cell and differencing protection", and that "all report results are reproducible from versioned code, inputs, policies, periods, denominator logic, suppression rules and query evidence" (DAT-11). The clinic's Reports page showed raw counts: a "1" next to a doctor and a weekday can point at a person. Nothing defined what a number meant, and nothing recorded how a report was made. Reports and analytics was one of the thinnest areas in the audit.
- **What was done:**
  - **Measures** (`foundation/measures.py`). Every number on the report belongs to one of 10 measures: appointments booked, cancellation reasons, attendance, missed-appointment rate by doctor, hours to confirm, next week's forecast, referrals received, waiting list, patient messages, and hours to first reply. Each says what it counts, out of what, what it leaves out, which parts of the report it covers, and which code computes it. Its VERSION is a fingerprint of all that, so a change of definition OR of computing code is a new version.
  - **Approval.** Measures are approved like message templates (DEV-386): a safety officer AND, separately, privacy, on the same platform page ("Message templates" now also lists the 10 measures with their full definitions). `ZOIKO_MEASURE_GATING`: `enforce` (a part of the report whose measure version is not approved is withheld, and the report says which), `report` (shown, and logged) or `off`. Production must enforce (release check).
  - **Small numbers**, in every mode:
    - a count from 1 to 4 is not shown (`null`, shown as "fewer than 5"), while zero is shown;
    - in a group with a shown total (status, attendance, cancellation reasons, referral states, a doctor's visits), when exactly one number is hidden the smallest other non-zero one is hidden too, so it cannot be worked out by subtraction;
    - a missed-visit rate needs at least 5 attended-or-missed visits, and a median or average at least 5 cases.
    The threshold is `REPORT_SMALL_CELL_K` (5). **The release check refuses a real server below 5.** Only the tests of the counting itself set 1.
  - **Reproducible runs.** Each report run is audited (`report.run`): the period, the threshold, how many numbers were suppressed and withheld, a fingerprint of the measure versions, and a fingerprint of exactly what was shown. Never the numbers themselves. The report carries the same reference ("Report reference …").
  - **The staff Reports page and its CSV** show "fewer than 5" for hidden numbers and "Not shown: the measure … is not approved yet" for withheld parts. Charts treat hidden numbers as empty. A new card, "How these numbers are counted", lists every measure's definition and whether it is approved.
- **Proposals, not decided:** the 10 definitions, the threshold of 5, and that zero is shown.
- **Not done:**
  - Report exports to other parties (GHE-10 tier 2 and 3: purpose approval, recipients, expiry).
  - Population analytics.
  - A separate analytics store (reports still read the live tables).
  - Suppression of the forecast (averages of past weeks; covered by its measure's approval only).
- **Checked:**
  - New `tests/test_report_measures.py`, 16 cases:
    - counts 1 to 4 suppressed while zero is shown; differencing protection; rates and averages from fewer than 5 cases withheld; large numbers untouched;
    - every measure has a definition and version, and a change of code is a new version;
    - the report carries measures, the threshold and evidence, and the audited run holds no numbers;
    - unapproved measures withheld when enforced; an approved one shown; measures on the approval screen;
    - production must enforce; production never below 5 (4 cases).
  - The report, report-zone, forecast, cancel-reason, message-template and release-check suites: 165 passed, 1 skipped. Then 30 passed for report-zone and cancel-reasons once those counting tests set the threshold to 1, as `test_reports.py` does (they check exact small counts on purpose).
  - Ruff and mypy clean on the changed files; the staff console type-checks.
- **Seen in the other session's work, not changed here:** new claim-attachment routes and lines in `api/urls.py` and `api/views.py` are over the line length, and their routes are not yet in the feature-pack table (`api/capability_gate.py`), so `test_capability_gate` failed; the three routes were added to the table as billing and claims (never switched off by a market), and it passes.

### DEV-390: sixteen open decisions answered on 26 November 2026 (given by Venkatesh; for the lead to see)

Given in this session by Venkatesh, answering for the project. **Recorded so the lead and the named owners (clinical safety, privacy, security) can see them and change any.** Each was already built on a proposal; all sixteen confirm the proposal, and two needed a small addition (below).

| # | Decision | Answer | Was |
|---|---|---|---|
| 1 | DEV-370: preliminary lab results | Read and alerted, never marked reviewed; the patient waits for the final result | TEMPORARY, now confirmed |
| 2 | DEV-365: clinical notes on a record merge | Never moved by a merge | TEMPORARY, now confirmed |
| 3 | DEV-385: review during a duplicate check or a dispute | Blocked (not only warned) | TEMPORARY, now confirmed |
| 4 | DEV-382: controls needed to accept a hazard | At least one verified control, none waiting | proposal, now confirmed |
| 5 | DEV-380: re-check before risky actions | 15 minutes | proposal, now confirmed |
| 6 | DEV-380: Zoiko's own staff | **Must use two-step sign-in before go-live** | open: built now (below) |
| 7 | DEV-381: support access lengths | 10, 20 or 30 minutes | proposal, now confirmed |
| 8 | DEV-129: remember me | Patients may choose 30 days; staff always 8 hours | TEMPORARY, now confirmed |
| 9 | DEV-389: small numbers on reports | Hidden under 5 | proposal, now confirmed |
| 10 | DEV-384: webhook addresses | Zoiko approves each | TEMPORARY, now confirmed |
| 11 | DEV-386: unapproved security emails | Held like all others; every template approved before go-live | TEMPORARY, now confirmed |
| 12 | DEV-387: rate limits | ip 600, sign-in 20, login 300 reads / 60 changes, clinic 3000 per minute | proposal, now confirmed |
| 13 | DEV-106: doctor's care link after a visit | 30 days; ends at once if the doctor leaves the clinic | TEMPORARY, now confirmed |
| 14 | DEV-108: moving or cancelling a confirmed appointment | The original stays until the clinic answers; **the patient may take the request back** | open in part: built now (below) |
| 15 | DEV-109: unanswered referral | Flagged and sent to the fallback doctor after 24 hours (opening hours when set) | TEMPORARY, now confirmed |
| 16 | DEV-014: incident severity scale | SEV-0 to SEV-3; SEV-0 and SEV-1 hold every release | TEMPORARY, now confirmed |

- **Built for answer 6:** a new system-checked G3 requirement in the go-live readiness register, `zoiko_two_step`. A release is held until Zoiko's platform tenant requires two-step sign-in for every staff login (`Tenant.staff_two_step_required`, set by its administrator on the staff two-step rule, DEV-380). The readiness page lists it with the other system checks.
- **Built for answer 14:** `POST bookings/<id>/keep`. The patient (or guardian) takes back a request to cancel a confirmed appointment while it is still waiting. The appointment stays, the history shows "Change not made: this appointment stays" (`change_withdrawn`), and it is audited (`booking.cancel_request_withdrawn`). The clinic cannot do it for them (403); nothing waiting, or already cancelled, is refused (409). Taking back a request to MOVE already existed: cancelling the new requested time restores the original. Patient app: "Keep this appointment" on a pending cancel request. In the feature-pack table as booking.
- **Still open, not asked here** (they need the named owners, not a developer default): AI permits and any outside model; retention periods per country; the master key's recovery holder in practice; real partner, payer and email/text provider contracts; who signs releases in production with what credentials; translations; the clinical-safety review that switches clinical notes on.
- **Checked:**
  - New `tests/test_lead_decisions_2611.py`, 5 tests:
    - the patient takes back a cancel request and the appointment stays, with history;
    - nothing to take back, the clinic taking it back, and taking back after the clinic cancelled are all refused;
    - a release waits until Zoiko staff must use two-step.
  - `test_readiness.py`'s settled platform now requires Zoiko staff two-step, and its row count is six system checks. OpenAPI snapshot refreshed. The readiness, error-budget, capability-gate, booking-history, OpenAPI, two-step and cross-state suites: 261 passed, 1 skipped; two failures were old tests meeting the new rules and are fixed: `test_cross_state.py`'s booking table now lists the `keep` step (allowed in none of its states, so every pair answers 409, which needed `keep` to check "nothing waiting" before "not the patient"), and a readiness test on a bare platform now requires Zoiko staff two-step. Rerun: cross-state, these 5 and that readiness test, 124 passed.
  - The patient app type-checks.

### DEV-391: wind-up of leftover items from DEV-375..385 (27 November 2026)

- **Lint clean-up:** wrapped 41 long lines across `api/urls.py`, `api/views.py`, `modules/claim/`, `modules/clinicalnote/`, `tests/test_claims.py`, and `tests/test_clinical_notes.py` so `ruff check .` passes cleanly across the entire backend.
- **Consultation notes and attachments held during duplicate-record checks (DEV-385):**
  - `GET my/notes` marks notes with `"held": "identity_check"` when the patient has an open duplicate-record case; `GET my/notes/<id>` and `GET my/notes/<id>/attachments/<att_id>` return `404` until the case is decided.
  - `GET clinician/notes` and `GET clinician/notes/<id>` include `"identity_check_open"`, and `POST clinician/notes/<id>/sign` refuses (`409 CONFLICT_VERSION`, field `identity_check_open`) while a duplicate-record check is open.
  - Patient app (`MyNotes.tsx`) displays the plain-words hold notice and hides the Read button when held; Doctor app (`Notes.tsx`) displays the hold notice.
  - `POST exchange/requests/<id>/dispute` with `outcome="not_theirs"` now automatically opens an unassessed safety incident (`unknown` severity, `safety_impact=True`) in the platform tenant (`trust.record_system_incident`) with no patient details.
  - Added tests in `tests/test_result_holds.py` (`test_during_a_duplicate_check_consultation_notes_and_attachments_are_held`, `test_during_a_duplicate_check_a_doctor_cannot_sign_a_consultation_note`, and incident check in `test_not_theirs_withholds_it_for_good`).
- **Country-pack menu hiding and platform view (DEV-383):**
  - Patient app (`frontend/patient`) and Doctor app (`frontend/clinician`) now read `switched_off` from `GET /api/v1/me`, hide switched-off items in their navigation and quick search, and show a plain notice if opened directly.
  - `GET /api/v1/platform/overview` now includes `pack_gating` and per-customer `capabilities` (`on`, `off`), shown on the Platform console's Settings page under Country.
- **Partner portal, patient app, and admin reset for two-step sign-in (DEV-380):**
  - `frontend/partners` (`api.ts`, `SignIn.tsx`, `App.tsx`) now supports the second-step authenticator code, required set-up after sign-in, `recheckIfAsked`, and the "Two-step sign-in" card on My account.
  - `frontend/patient` (`api.ts`, `SignIn.tsx`, `Profile.tsx`) now supports optional two-step sign-in during login and the "Two-step sign-in" card on My Profile.
  - Added `POST staff/members/<member_id>/reset-two-step` (`trust.admin_reset_two_step`, `two_step.staff_member_reset_two_step`) so a clinic administrator (R13, with recent second-step recheck) can reset a staff member's lost two-step sign-in, revoking all sessions and emailing a notice; wired into `frontend/operations/src/pages/Team.tsx` and tested in `tests/test_two_step.py`.
- **FHIR quarantine on duplicate-check arrival (DEV-385):**
  - `exchange.delivery_lookup` now returns `person_ref`, and `modules/integration/fhir.py` (`_handle_diagnostic_report`) quarantines arriving DiagnosticReport/Bundle messages with `error="identity_check_open"` when the patient is in an open duplicate-record check (`trust.open_case_people`), verified in `tests/test_fhir_intake.py`.
- **Platform overview alarm for missing/unverified hazard controls (DEV-382):**
  - `GET /api/v1/platform/overview` includes `missing_control_tests` and `unverified_controls` in `work`; `frontend/platform/src/pages/Overview.tsx` surfaces them under "Needs attention" with links to Hazards.
- **Cursor pagination on messaging and waiting list endpoints (T-07):**
  - `GET messages/threads`, `GET clinician/messages`, and `GET waitlist` now accept optional `?limit=` and `?cursor=` via `foundation.pagination` (`next_cursor` returned when paged, existing shape preserved when omitted).
- **Rate-limit throttling visibility, broken-chain incident opening, and patient sign-in assistance:**
  - `foundation.ratelimit.throttled_summary` counts windows over limit (last 10 minutes, zero PII) and `GET /api/v1/platform/error-budget` + `frontend/platform/src/pages/ServiceLevels.tsx` display active throttling per limit kind (DEV-387).
  - `GET /api/v1/platform/overview` automatically opens an unassessed safety incident when any tenant reports a broken audit chain, avoiding duplicate open incidents (conformance audit DEV-114).
  - Patient sign-in (`frontend/patient/src/pages/SignIn.tsx`) now provides a "Get assistance" panel before sign-in (WF-03).

### DEV-392: the weekly summary email to a clinic's administrators (ported from the maruthi branch), under this branch's report and template rules

- **Why:** the maruthi branch had a weekly summary email for clinic administrators (bookings, visits, waiting list), one of the three items still to bring over. It sent raw counts in free text; this branch now requires approved wording (DEV-386) and small-number protection (DEV-389), so it is ported to those rules.
- **What was done:**
  - **The choice.** `comms.ReportSchedule` (migration `comms/0008`, row-level security), one row per clinic, **off** until the clinic administrator (R13) turns it on in the staff console's Settings ("Weekly summary email": on or off, and how many administrators with a verified address would receive it). `POST staff/settings {"weekly_report": true|false}`; anything else is 422, and only the administrator may change it (403). Turning it on does not touch the clinic's other settings. Audited (`comms.set_weekly_report`).
  - **The email** (`modules/comms/report_email.py`, hourly job `comms.weekly_report`). For each clinic that turned it on: the seven whole days before today on the clinic's own clock, to the VERIFIED addresses of its administrators, at most once per ISO week (the week is in the subject).
    - **Counts only:** bookings made (confirmed, cancelled), visits (attended, missed), the missed-visit rate, and the waiting list (joined, booked, waiting now).
    - **The Reports page's rules (DEV-389):** a count under 5 says "fewer than 5"; the rate is given only from 5 or more decided visits and never when a count is hidden; a part whose measure is not approved (when enforced) says "not shown (measure not approved)".
    - **Approved wording (DEV-386):** a new template `weekly_report` whose summary gap accepts only short count lines, so it is held until a safety officer and privacy approve it.
  - **Differences from maruthi:** maruthi's cancellation rate and utilisation measures are not on this branch, so the summary uses the measures that are.
- **Also fixed (the other session's newest work, so CI passes):**
  - a type error in the platform overview's broken-chain check (`rows` typed);
  - `foundation.ratelimit.throttled_summary` typed as a mapping of any values;
  - `tests/test_two_step.py`'s admin-reset test called its helper with `who=` instead of `login=` (it would have failed when run).
  - The whole backend's mypy is clean again (671 files).
- **Checked:**
  - New `tests/test_weekly_report.py`, 9 tests:
    - off until turned on; only the administrator, only true or false; the response target untouched;
    - one summary a week; counts only with small numbers hidden; an unverified administrator gets nothing;
    - unapproved measures say "not shown"; unapproved wording held; the summary lines hide small numbers and a rate from few cases.
  - The OpenAPI, identifier, message-template and late-digest suites: 68 passed. The repaired two-step reset and throttled-summary tests pass.
  - Ruff, mypy (whole backend), import contracts and migrations clean; the staff console type-checks.

### DEV-393: the public partner API, version 1, on this branch's partner keys (ported from the maruthi branch, GHE-13)

- **Why:** the maruthi branch had a public API for partners' own systems (`/api/public/v1/`: API keys with scopes, per-key rate limits, sandbox keys that see only synthetic data). This branch already had partner keys checked by Zoiko before use (DEV-131, T-43), webhooks, a developer console (DEV-161) and a synthetic-patient sandbox (DEV-329), but a key could only SEND signed events: a partner's system could not read anything. Per DEV-211, the port goes onto this branch's modules: maruthi's separate `developer` module and its key table are not brought over.
- **What was done:**
  - **Scopes and environment on each key** (`PartnerClient.scopes`, `.environment`, migration `integration/0008`). Scopes: `events:send` (what every key did) and `catalog:read`. Environment: `live` or `sandbox`. A key made before this, with no scopes recorded, keeps exactly what it did (`events:send`). A key without `events:send` can no longer send events (403). Unknown scopes or environments are refused (422). Chosen when the key is added, in the partner app's API keys page (default: sandbox, send events).
  - **The public API** (`api/public.py`, `api/public_urls.py`, mounted at `/api/public/v1/` before the catch-all for unsupported versions):
    - **Callers:** `Authorization: Bearer <key id>:<secret>` (`modules/integration/public_keys.py`). Only an ACTIVE key whose identity, legal and security checks Zoiko recorded and whose secret was issued. Anything else (pending, suspended, revoked, wrong secret, malformed, unknown customer) is the same 401. The key's last use is recorded.
    - `GET ping`: the key, its customer, environment, scopes and the API version.
    - `GET services` (scope `catalog:read`): the customer's published services (id, name, category, length, mode: no people, no references to anyone). A **sandbox key** gets only synthetic services ("sandbox-…"). A live key needs the customer's country pack to switch the provider directory on (DEV-383; refused with `JURISDICTION_INACTIVE` when enforced). Every read is audited in the customer's chain, with the key as actor.
    - `GET openapi.json`: the published contract, including the rate-limit rules and where events are sent.
    - Only GET (405 otherwise); answers are `no-store`.
  - **Each key's own limit:** its `rate_per_minute` (60 by default), counted per clock minute in the shared counter table (`foundation.ratelimit.count_against`, DEV-387's modes). `X-RateLimit-Limit`, `-Remaining` and `-Reset` on every answer. Over the limit: 429 with Retry-After, nothing done. Another key is unaffected.
  - **Partner app:** the key form has "What the key may do" and "Environment"; each key shows them. The API documents page explains the public API and links its contract.
- **Not ported or not done:**
  - maruthi's webhook management through the public API (webhooks stay in the partner app and staff console, behind people's sign-in and DEV-384's address approval).
  - Idempotency keys on public writes (there are no public writes yet).
  - Separate sandbox and live keys per partner organisation are by choice, not enforced.
- **Proposals, not decided:** the two scopes, the sandbox data, and that `catalog:read` exposes only published services.
- **Checked:**
  - New `tests/test_public_api.py`, 21 cases:
    - an active key says who it is; no key or malformed keys are refused alike (5 cases); a wrong secret and a key not yet checked are refused; a suspended key stops at once;
    - the catalogue needs its scope; a live key sees published services only and no people; a sandbox key only synthetic ones; reads are audited; the directory must be switched on for the country;
    - each key has its own limit with headers, and another key is unaffected; report mode allows and logs only the kind;
    - a read-only key cannot send events; unknown scopes and environments are refused (3 cases); older keys keep sending events; the contract is published and only GET is allowed.
  - The partner-events, partner-portal, FHIR API, identifier, OpenAPI (snapshot refreshed), rate-limit and API-version suites: 146 passed (older keys still send events as before).
  - Ruff, mypy (the whole backend, 676 files), import contracts and migrations clean; the partner app type-checks.

### DEV-394: the referral and waiting-list journeys on the workflow engine, with deadlines from each clinic's own settings (the last part ported from the maruthi branch)

- **Why:** the maruthi branch ran referrals and the waiting list as journeys on its own engine, with deadlines written into the code (1,440 minutes to acknowledge a referral, 4,320 to decide, 14 days of waiting, 3 days for an offer). DEV-211 retired that engine and said the journeys should come over as `orchestration` definitions whose deadlines come from each clinic's own settings. This is that last item.
- **What was done:**
  - **Timers can follow a clinic setting** (`modules/orchestration/definitions.py`, `engine.py`). A timer policy is either `{state, kind, after_minutes}` as before, or `{state, kind, after_setting, times}`:
    - `response_target`: the clinic's response target, counted in its opening hours when it has set them (`catalog.response_due`, DEV-367). `times` (1 to 10) adds it that many times over.
    - `offer_window`: the time the clinic gives a person to use an offered waiting-list time (`waitlist.offer_hours_for`, DEV-366), times `times`.
    - The deadline is worked out when the timer starts and copied onto it, so changing a setting later never moves a deadline already set (new steps use the new setting). There is still no default: an unknown setting, a multiple outside 1 to 10, or both minutes and a setting are refused (422). Older definitions keep their fingerprint.
    - Two new timer kinds: `clinic_response_overdue` and `offer_overdue`.
  - **Two standard journeys** (`TEMPLATES`): `referral-journey` (seen within the response target, decided within three times it: maruthi's ratio) and `waitlist-journey` (checked within the response target; an offered time used within the offer window). Both use the engine's universal path. `GET staff/workflows/definitions` lists them; `POST` with `{template}` adds one as a draft (clinic administrator only; once each). Publishing is the usual separate step.
  - **Operations app, Workflow engine page:** a "Standard journeys" card describes each journey's deadlines in words. An administrator can "Add and publish" each one (two audited steps); it shows "In use" after that.
- **Not ported or not done:**
  - **Journeys do not start by themselves** from referral or waiting-list events, as they did on maruthi. This engine requires a staff member, a named accountable person and request-origin evidence to start (GHE-12 acceptance tests, DEV-135); starting by "system" would break that. Staff start one on purpose, with the referral or entry reference. *(Decided on 27 November: they now start automatically, see DEV-395.)*
  - maruthi's "needs more information" state and 7-day deadline: the universal path has no such state. A "blocked" step with a named owner covers it.
  - The 14-day waiting deadline: no clinic setting exists for it, so it was not invented.
- **Proposals, not decided:** the two journeys' steps and timers, and "three times the response target" to decide a referral.
- **Checked:**
  - New `tests/test_standard_journeys.py`, 15 cases:
    - both journeys are offered, with deadlines from settings, not minutes; only an administrator adds one, once, and only a known one; nothing starts by itself;
    - a referral must be seen within the clinic's target (4 hours) and decided within three times it (12 hours); a changed setting does not move a deadline already set; the deadline counts only opening hours; an offered waiting-list time must be used within the clinic's window (6 hours); a missed deadline opens an escalation as usual;
    - setting-based timers must name a real setting and a sane multiple (7 cases).
  - With the workflow engine's own suite: 137 passed. OpenAPI snapshot refreshed (one summary line).
  - Ruff, mypy, import contracts clean (orchestration now reads `catalog` and `waitlist` through their public api only); the operations app type-checks.

### DEV-395: referrals and waiting-list entries start their journey by themselves (decided 27 November 2026)

- **Why:** DEV-394's open question. Venkatesh confirmed the suggestion on 27 November 2026: start automatically. A referral's journey belongs to the doctor the clinic named to answer referrals. A waiting-list journey belongs to the front desk; the clinic has no named desk person, so it goes to the administrator who published that journey, who can hand it on.
- **What was done:**
  - **A new event, `waitlist.joined.v1`** (references only: the entry and its state), published when a person joins. Added to the event catalogue; AsyncAPI snapshot refreshed.
  - **`orchestration.start_automatically`:** the engine starts a journey for the system, but only where the clinic **published** that journey. Everything else the engine insists on still holds. The referral or entry reference is the request-origin evidence. There must be a named accountable person; if there is none, nothing starts and none is invented. The clinical switch and the country pack still apply. The first step is recorded as "system" in the chain and the audit log (`orchestration.requested_automatically`). The same referral or entry never gets a second journey (start key `auto.<reference>`, plus the one-live-journey-per-subject rule).
  - **Subscribers** (`modules/orchestration/subscribers.py`): `referral.issued.v1` starts the referral journey if the referral is still unanswered. `waitlist.joined.v1` starts the waiting-list journey if the person is still waiting. They run in the event's tenant and read everything else from the source.
  - **Operations app:** the Standard journeys card says each new referral or entry starts one by itself.
- **Not done:** later steps do not move by themselves. A referral being acknowledged or decided, or an entry being offered or booked, is still entered on the journey by its accountable person with evidence: the engine never takes an event as proof. If deadlines are missed because of this, the escalation says so.
- **Proposal, not decided:** the administrator who published the journey is accountable for waiting-list journeys until a named front-desk role exists.
- **Checked:**
  - New `tests/test_journey_auto_start.py`, 6 cases: nothing starts where the clinic has not published the journey (referrals and waiting list); a referral starts its journey for the referral answerer, as "system", with the referral as evidence; without a named answerer, the administrator is accountable; the same referral never gets a second journey; joining the waiting list starts one for the administrator.
  - With the event catalogue, standard journeys, waiting-list, waiting-list rules and referral suites: 80 passed. Dispatch, outbox and partner booking: 55 passed.
  - Ruff, mypy and import contracts clean.

### DEV-396: the master key in AWS KMS, with two named holders of a sealed recovery copy (decided 27 November 2026)

- **Why:** decision 4 of the lead note. Venkatesh chose a managed cloud key service (AWS KMS) in the first market's region, with **two** named people each holding a sealed recovery copy. Losing the key without one makes every encrypted detail unreadable for ever.
- **What was done:**
  - **Key source** (`foundation/crypto.py`, `ZOIKO_KEY_SOURCE`): `env` (development, as before) or `aws_kms`.
    - With `aws_kms`, each `ZOIKO_FIELD_KEYS` entry is the key **encrypted by KMS** (`id:base64(CiphertextBlob)`), unwrapped by KMS when first needed and kept only in the process's memory.
    - A failure gives `CryptoError` with no detail, so nothing is readable and nothing leaks.
    - **The release check refuses any other source in production.**
  - **AWS without an SDK** (`foundation/aws.py`): Signature Version 4 over HTTPS, standard library only, https only. Credentials and region come only from the server's environment and are never logged. Checked against AWS's published example. SES and SNS use the same signer (DEV-400).
  - **Named people** (`modules/readiness/appointments.py`, model `NamedRole`, migration `readiness/0002`, row-level security):
    - A support officer names someone, never themselves; only that person confirms ("I hold the sealed copy"). Either the person or a support officer can withdraw it.
    - A key holder records the key id it holds and a short code for **where it is sealed**, never any key material.
    - Every step is audited.
  - **A new go-live hold, `key_recovery` (G3, checked by the system):** at least two different confirmed holders of the **current** key, still Zoiko staff. After a key change, the old holders stop counting.
  - **Platform app, Go-live readiness page:** a "Named people" card to name, confirm and withdraw.
- **Still needed from the named owners:** who the two holders are, the KMS key and region, and the sealed locations.
- **Checked:**
  - New `tests/test_named_roles.py`, 18 tests:
    - naming and confirming: only the person named confirms; only a support officer names, never themselves, and only staff of the right kind; one CTO and one lead at a time;
    - key holders: a holder states where the copy is sealed, for which key; a person can step down; going live needs two different confirmed holders of the current key; holders of an older key stop counting; no key material is ever listed;
    - the AWS signature matches AWS's published example; with KMS the keys are unwrapped once and kept in memory; when KMS fails, nothing is readable and nothing leaks.
  - The release check has a new test: the key service is required in production.

### DEV-397: production releases signed by the CTO and the Clinical safety lead; the deploy step refuses anything else (decided 27 November 2026)

- **Why:** the lead note's open point "who signs production releases". Venkatesh chose the CTO and the Clinical safety lead: two different people, never the author of the change, either able to veto. The deploy step must refuse a release that is not signed.
- **What was done:**
  - **Two new production requirements (G3):**
    - `cto_signoff`, signable only by the confirmed CTO (a support officer, R11);
    - `clinical_lead_signoff`, signable only by the confirmed Clinical safety lead (a safety officer, R12).
    
    Both are named and confirmed through DEV-396's register, one of each at a time. The existing rules still hold: one person signs one requirement, never on their own release, and any officer can veto. An unconfirmed or withdrawn signer cannot sign.
  - **The deploy gate, `python manage.py release_gate --release <name> --build <build> [--country XX]`:**
    - It passes only when the readiness register approves **this exact release and build** now. That is G3, or G4 when a country is given.
    - Otherwise it exits non-zero, naming what blocks it, and never who signed.
    - `docs/DEPLOYMENT.md` now runs it before `migrate`.
  - The platform app shows the new requirements in words.
- **Changed:** a release now needs eight production signatures, not six. The readiness tests name the signers and key holders in their set-up.
- **Checked:**
  - In `tests/test_named_roles.py`:
    - only the confirmed CTO and lead sign their requirements; an unconfirmed or withdrawn signer cannot; the CTO cannot sign a release they made; without both signatures a release is not ready; either signer can veto;
    - the deploy gate passes only an approved release for its own build, and refuses an unknown release, another build, an unsigned country or a veto.
  - `tests/test_readiness.py` was updated to eight G3 signatures and seven system checks.
  - Readiness and named roles: 80 passed. Readiness, error budget, decisions, database rights, OpenAPI and releases: passed after updating the counts.

### DEV-398: retention as a setting per customer, with suggested periods; records past a period anonymised only in batches two administrators approve (decided 27 November 2026)

- **Why:** decision 5. Venkatesh chose a per-customer setting starting from proposed periods for Legal to confirm: bookings and messages 8 years, the audit log 10 years, unused accounts 2 years after the last sign-in. Nothing is removed until a person approves each batch. Per-customer rules with two-administrator approval already existed (DEV-213); nothing was ever removed.
- **What was done:**
  - **Suggested periods** on each kind of data. They are shown as a suggestion with a "Use the suggestion" button, **never in force by themselves**. Two new kinds, counted only:
    - the audit log, a tamper-evident chain: removing old entries safely needs a sealed checkpoint first, which is not built;
    - unused accounts: closing an account is a person's decision with its own steps.
  - **Anonymised, never deleted** (`foundation.retention`: an optional eraser per kind, and the `ERASED` marker):
    - **Bookings** are detached from the patient and from who booked them. Times, statuses and their append-only step history stay whole.
    - **Closed conversations:** the subject and every message are replaced with an encrypted "Removed after the retention period." note, and the thread is detached from the patient. Open conversations are never touched.
    - Anonymised records are no longer counted as past their period.
  - **Batches** (`ErasureBatch`, migration `retention/0002`, row-level security):
    - One administrator prepares a batch. It needs a period in force and something due, and it fixes the cut-off and the count.
    - A **different** administrator approves it, and it runs at once.
    - One waiting batch per kind; a withdrawn batch never runs. A person placed under a lawful hold after preparation is still left out.
    - Every step is audited.
  - **Operations app, Keeping records page:** the suggestion, the batch, and approve or withdraw.
- **Still needed:** Legal's real periods.
- **Checked:**
  - New `tests/test_retention_batches.py`, 9 tests:
    - suggested periods shown and none in force; a batch needs a period in force and something due;
    - preparing changes nothing, and only a different administrator approves;
    - anonymised bookings keep their history and lose the patient; a lawful hold placed after preparation is respected;
    - closed conversations lose their text and open ones are untouched; one waiting batch per kind, and a withdrawn one never runs; counted-only kinds cannot be batched; only administrators, and every step audited.
  - With the existing retention, messaging and identifier suites: 83 passed.

### DEV-399: Claude drafts staff replies, with personal details removed, under a permit signed by a clinic administrator and a Zoiko officer; no clinical content (decided 27 November 2026)

- **Why:** the AI questions of the lead note. Venkatesh decided:
  - an outside model (Claude, from Anthropic) may be used **only to draft replies for staff**, with personal details removed first;
  - no clinical content;
  - a permit needs a clinic administrator **and** a Zoiko platform officer.
- **What was done:**
  - **Permit rules** (`modules/ai/permits.py`, field `zoiko_signer_ref`, migration `ai/0004`):
    - Authorizing needs at least one clinic signer and a Zoiko officer's signature: two different people, never the creator.
    - A change review clears both signatures.
    - Lane B (clinical content) is now refused like C and D, even with a named clinical owner.
    - A Zoiko officer signs from the platform app's new **AI permits** page (`platform/ai-permits`), which works inside that customer's records and is audited there.
  - **Claude** (`modules/ai/claude.py`):
    - Switched on with `AI_PROVIDER=anthropic`, using the official `anthropic` SDK. The key comes only from the server's environment.
    - Model `claude-opus-5-5` (`AI_MODEL`), with a fixed prompt: practical replies only, no medical advice, urgent messages pointed to the clinic or emergency services, placeholders kept.
    - Server-side fallback on a safety decline.
    - A failure or refusal gives an empty draft, never error text.
    - The permit pins this model and prompt by fingerprint, so changing either needs a new permit. Off, the fixed template answers as before.
  - **Removing personal details** (`modules/ai/redact.py`): the patient's and staff's names, email addresses, phone numbers, dates, long numbers, UK postcodes and links are replaced by placeholders before any text leaves. This is a safety net, not a guarantee, which is why only staff see and send.
  - **"Suggest a draft"** (`POST messages/threads/<id>/draft-reply`, staff only):
    - It drafts an answer to the patient's last message.
    - It sends nothing and stores no text, only fingerprints.
    - It is refused (403) without an authorized permit.
    - The operations app fills the reply box with the draft and says to read and change it before sending.
- **Still needed:** the Anthropic contract and region, and a privacy review of sending redacted text. The Docker image needs rebuilding to include the new `anthropic` requirement.
- **Checked:**
  - New `tests/test_ai_claude.py`, 10 tests:
    - personal details are replaced; Claude receives only the redacted text and the fixed prompt; a refusal or failure gives an empty draft;
    - switched on, the permit pins exactly this model and prompt;
    - no permit means no draft; with a permit staff get a draft and nothing is sent or stored; patients cannot ask; the provider sees only redacted text;
    - a Zoiko officer signs from the platform; a clinic login cannot.
  - `tests/test_ai.py` and `tests/test_ai_staff.py` were updated to the new signing rule. They also show that clinical content is now refused even with a clinical owner.
  - AI suites, identifiers and OpenAPI: 104 passed (one test's expected label fixed). AI, journeys and named roles: 74 passed.

### DEV-400: AWS SES for email, AWS SNS for texts, Stripe for payments and PagerDuty for alerts (decided 27 November 2026)

- **Why:** the providers question of the lead note. Venkatesh chose AWS SES, AWS SNS, Stripe and PagerDuty. Keys come only from the server's environment, and the development stand-ins stay the default.
- **What was done:**
  - **Email, SES** (`foundation/ses_backend.py`, `MAIL_PROVIDER=ses`): a Django email backend over the SES v2 API, signed with DEV-396's signer.
    - Plain text only, no tracking, and only our reference as a tag.
    - A failure raises, so the queue tries again.
    - SendGrid (DEV-350) stays available.
  - **Texts, SNS** (`foundation/texts.py`, `TEXT_PROVIDER=sns`): one transactional SMS per message, keeping SNS's message id. SNS is a real provider, so DEV-228's rule applies: texts go only where the customer's country pack switches messaging on.
  - **Payments, Stripe** (`modules/billing/stripe_provider.py`, `BILLING_PAYMENT_PROVIDER=stripe`, `STRIPE_SECRET_KEY`):
    - One Stripe Checkout session per payment. The patient pays on Stripe's own page, which the patient app opens, so card details never touch this product.
    - Stripe is told our invoice reference and the amount only, never a name.
    - Stripe's idempotency key means there is never a second charge.
    - Paid means succeeded, expired means failed, anything else is pending or unknown.
    - **Fixed on the way:** Stripe's session ids are about 66 characters, longer than the 64 the payment and invoice reference fields held. Both are now 128 (migration `billing/0003`), and `test_billing` was updated to the new limit.
  - **Alerts, PagerDuty** (`foundation/paging.py`, `PAGER_PROVIDER=pagerduty`, `PAGERDUTY_ROUTING_KEY`):
    - Every minute, the worker pages each error-budget alert with its runbook, using one dedup key per alert per day, and resolves it when it clears.
    - A serious incident nobody acknowledged in time pages too (DEV-202).
    - A page carries fixed wording and references only. In development nothing is sent.
  - **Release check:** production must page someone; texts must not go to the development console; Stripe needs its key.
  - The allowed provider hosts now include Stripe, PagerDuty and Anthropic. `.env.example` lists the new settings.
- **Still needed:** the AWS, Stripe and PagerDuty accounts and contracts. SES sending identity and SNS sender registration per country.
- **Checked:**
  - New `tests/test_providers.py`, 11 tests:
    - SES sends plain text with only a reference tag, and a failure raises;
    - SNS sends a transactional text and keeps its id, and the market rule applies to it;
    - Stripe is told references and an amount only and sends the patient to Stripe's page; a paid session marks the invoice paid; statuses are read carefully; there is no call without a key;
    - an error-budget alert pages once and resolves when it clears; nothing is paged in development; production must page someone.
  - With payments, texts, text markets, the release check, incident on-call and SendGrid: 145 passed after the reference fields were widened. `test_billing`: passed.

### DEV-401: the first partners are one laboratory and one pharmacy, live only after four recorded checks (decided 27 November 2026)

- **Why:** the partners question. Venkatesh chose one laboratory and one pharmacy first. Before going live, a Zoiko officer records identity, a signed contract, the security questionnaire and a passed sandbox test run. Three checks already existed (T-43: identity, legal, security).
- **What was done:**
  - **A fourth check, `sandbox_test`** ("Passed sandbox test run"), recorded by a Zoiko officer with a note. A partner's secret, and so going live, needs all four. "Legal" is now shown as **Signed contract** and "security" as **Security questionnaire**.
  - **Only some kinds go live** (`PARTNER_LIVE_KINDS`, a setting): laboratory (`partner.lab.`) and pharmacy (`partner.pharmacy.`), plus `partner.booking.`, which is a clinic's own booking-system connection rather than a care partner. Any other kind waits even with every check (403, field `partner_kind`).
  - The platform's Partner checks page shows the four checks with what to look at. The operations and partner apps wait for all four before offering the secret.
- **Checked:** new `tests/test_partner_checklist.py`, 4 tests (5 cases): three checks are not enough; a laboratory or a pharmacy can go live; other kinds wait; the list is a setting. With the partner events, partner portal and public API suites: 104 passed, after two tests were updated from three checks to four.

### DEV-402: the translation framework, English only for now (decided 27 November 2026)

- **Why:** the languages question. Venkatesh chose English only for now, with the framework built so languages can be added.
- **What was done:**
  - **`frontend/shared/src/i18n.ts`:**
    - `t(key, values)` with `{name}` placeholders; `formatDate` and `formatNumber` in the chosen language's style.
    - `pickLanguage` (browser languages, so "en-GB" matches "en") and `startLanguage`, which every app calls as it starts and which sets `<html lang>`.
    - The choice is remembered in the browser only.
    - Any missing translation falls back to English, never to a blank.
  - **`frontend/shared/src/locales/en.ts`:** the English source catalogue, typed. A key that does not exist is a type error, so nothing can go missing silently.
  - **First screens converted:** the patient sign-in, registration, two-step and password-reset screens, and the shared sign-in frame. The wording is unchanged.
  - **Adding a language:** write `locales/<code>.ts` and list it in `AVAILABLE`. Health wording needs an approved translator, and messages need template approval (DEV-386) in that language. Machine translation is not allowed for clinical text.
- **Not done:** the rest of the screens still hold their English text inline. They move into the catalogue as each screen is next touched. The backend's emails remain English (`LANGUAGE_CODE = "en"`).
- **Checked:** all five apps type-check.

### DEV-403: Stripe and SES tell us what happened (webhooks); the UK and AWS London first (decided 27 November 2026)

- **Why:** Venkatesh chose:
  - the **UK first**, so AWS **eu-west-2 (London)** for the master key, email and texts;
  - the suggested retention periods **stay suggestions** (no change: DEV-398 already works that way);
  - webhooks for **Stripe payments** and **SES email delivery**, so the system knows for certain what happened instead of only asking again.
- **What was done:**
  - **Region:** `AWS_REGION` defaults to `eu-west-2`. The server's environment can still say otherwise.
  - **Stripe** (`POST /api/v1/webhooks/stripe/events`, `STRIPE_WEBHOOK_SECRET`):
    - The `Stripe-Signature` header (HMAC-SHA256 over time and body) is checked first. Anything older than 5 minutes, unsigned or changed is refused (401).
    - Only checkout-session events are used, and from them **only the session id**. The outcome is then asked of Stripe again (`billing.refresh_by_provider_ref`, recorded as "system"), so a forged or replayed claim can never mark an invoice paid.
    - A session that is not ours is ignored.
  - **SES through SNS** (`POST /api/v1/webhooks/ses/events`, `SES_EVENTS_TOPIC_ARN`, `foundation/sns_events.py`):
    - Each message's signature is checked against AWS's certificate, fetched only from `https://sns.<region>.amazonaws.com/…pem`. Both signature versions are handled, and only our one topic is accepted.
    - The topic's subscription request is confirmed, with the same host rule.
    - Outcomes: delivered; a permanent bounce is bounced; a temporary bounce or a delay is deferred; a rejected email is dropped. Complaints and the rest are not used.
    - Only our email id (the `zoiko_ref` tag) and the outcome are kept, through the same `record_delivery` as SendGrid's receipts. A final outcome is never undone.
- **Checked:** new `tests/test_provider_webhooks.py`, 10 tests:
  - a signed Stripe event makes us ask Stripe and the invoice is paid; what the event claims is never taken as the outcome; unsigned, stale or changed events are refused; other events and other providers' payments are ignored;
  - a signed SES delivery is recorded from our topic only; a permanent bounce is a bounce and a temporary one a delay; another topic, a strange certificate host or a changed message is refused; the subscription is confirmed.
  
  All 10 passed. The OpenAPI snapshot was refreshed, and ruff and mypy (701 files) are clean.

### DEV-404: Pretend Clinic UK sends a partner developer synthetic orders, end to end (follows DEV-329)

- **Why:** the sandbox (DEV-329) let a developer check a message, but not live through a real order. A lab or pharmacy developer needs to receive an order, accept it, start it, deliver a result and see a doctor review it, without a real clinic and without anything reaching a live queue.
- **What was done:**
  - **Pretend Clinic UK** (`modules/exchange/sandbox_clinic.py`) sends the developer's own customer an order for one of the five synthetic patients, with consent already granted and the shared name and birth date sealed as for a real order. The order is a normal exchange request, so the partner works it through the same `exchange/incoming/<id>/<step>` steps as a real one, and gets the same FHIR `ServiceRequest`.
  - **Routes** (developer role R10 only): `GET` and `POST portal/sandbox/orders`, `POST portal/sandbox/orders/<id>/review` (the pretend doctor reviews a delivered result; refused with 409 before delivery) and `POST portal/sandbox/orders/<id>/cancel` (only while requested, accepted or in progress). A partner only ever sees its own sandbox orders.
  - The three routes are partner routes in the capability gate, and the partner app's Sandbox page can send, follow, review and cancel them.
- **Checked:** `tests/test_sandbox.py`, 5 new tests (9 in the file): an order is made with a synthetic patient and a valid FHIR order and shows in the partner's incoming list; a non-synthetic patient, unknown kind or urgency is refused, and so is a lab login; the full life (accept, start, deliver with a SNOMED-coded value, review); cancelling, after which the order cannot be accepted; one partner never sees another's orders. The developer and the lab work are separate logins, as in a real partner. All 9 passed, with the capability gate, OpenAPI and consumer contract tests. The OpenAPI snapshot and consumer contract were refreshed; ruff is clean and the partner app type-checks.

### DEV-405: prescriptions to the pharmacy the patient chose (LEAD DECISIONS, 30 November 2026)

> **Replaced on 1 December 2026 (DEV-421):** main (the maruthi branch) has its own prescriptions to pharmacies (DEV-385). In the merge the project lead chose main's; this branch's version (pharmacy nomination, copy with legal reference, item-by-item dispensing) was removed. Kept for the record.

- **Why:** DEV-401 made a pharmacy one of the first two partners, but a pharmacy request was only a label and a code, worked like a lab order. Venkatesh decided on 30 Nov 2026:
  - what Zoiko carries is a **copy**, never the legal prescription: the legal one stays in NHS EPS, on a signed paper form or as a private prescription, and is named by kind and reference;
  - **no Schedule 2 or 3 controlled drugs**;
  - the **patient nominates** the pharmacy.
- **What was done** (`modules/exchange/prescriptions.py`, `controlled_drugs.py`, `api/prescriptions.py`, migration `exchange.0014`):
  - **Nomination:** `GET exchange/pharmacies` lists active partners with a pharmacy operator (R06; `trust.partners_holding_role`). `GET`/`POST exchange/nomination` keeps one choice per patient per clinic, in the platform space next to the requests, keyed by the clinic's patient reference. Only the patient chooses: a guardian's rights over prescriptions wait on the guardian consent decision (backlog B6).
  - **The doctor sends** (`POST clinician/prescriptions`): a treating doctor (R03, now `write:medication` on their own patients) sends 1 to 4 items, each with a SNOMED CT / dm+d code, name, dose, directions, quantity, unit and optional days, plus the legal prescription's kind (`eps`, `paper`, `private`) and reference. Free fields refuse an NHS number (DEV-222). The items are encrypted. It goes to the nominated pharmacy, or waits with no pharmacy until the patient chooses one. It is refused while the patient is in an open duplicate-record check (DEV-385).
  - **Controlled drugs:** refused by substance name, word by word (Schedule 2 and 3 of the Misuse of Drugs Regulations 2001), and by any code in `CONTROLLED_DRUG_CODES`. **TEMPORARY:** the proper source is dm+d's controlled-drug category; the clinical safety lead should review the list.
  - **The patient agrees** (`exchange/mine/<id>/agree {pharmacy?}`): the same per-order agreement as a lab order (DEV-175). The patient may send this one prescription to another pharmacy, but only before agreeing, so no pharmacy has learned who they are. Agreeing with no pharmacy chosen and no nomination is refused (`pharmacy`).
  - **The pharmacy** (R06): reads the items once the patient agreed (`GET exchange/incoming/<id>/prescription`), accepts and starts as before, then reports each item exactly once (`POST exchange/incoming/<id>/dispense {dispense_ref, items}`):
    - supplied in full;
    - part supplied (a smaller amount) with a reason code;
    - not supplied, with a reason code;
    - optionally another product, named by code and name.
    The overall outcome is dispensed, partial or not dispensed; anything short of everything is flagged abnormal so it stands out to the clinic. That is the "result": the doctor reads it (`GET exchange/requests/<id>/prescription`) and reviews it with the normal review step. The patient sees their items and what was supplied (`GET exchange/mine/<id>/prescription`), without the legal reference.
  - **Apps:**
    - Doctor app: a "Send a prescription to the patient's pharmacy" form, and the prescription and what was supplied on each order.
    - Patient app: a "My pharmacy" card, a pharmacy choice when agreeing, and "See my prescription".
    - Partner app: a pharmacy panel for the items, the legal reference and the supply report.
- **Checked:** new `tests/test_prescriptions.py`, 8 tests:
  - only pharmacies can be chosen, and the desk cannot choose for the patient;
  - the whole way from nomination to the patient's view, with nothing shared before agreement;
  - a prescription with no pharmacy waits for the patient's choice;
  - the patient may switch pharmacy only before agreeing;
  - controlled drugs, uncoded items, too many items, bad legal references and national numbers are refused;
  - only a treating doctor prescribes;
  - the supply report's rules;
  - the controlled-drug word check.
  
  All 8 passed. With the exchange, policy, named-role, capability-gate, consumer-contract and OpenAPI suites: 175 passed, 1 skipped. The OpenAPI snapshot and consumer contract were refreshed; ruff is clean and the three apps type-check.

### DEV-406: 25,000 synthetic patients for the development database

- **Why:** the user asked for a realistic, large data set to develop and demonstrate against.
- **What was done:** `python -m devconsole.seed_synthetic` (backend). It runs only when DEBUG and DEV_AUTH_STUB are on, and only once per database. It loads:
  - one lab and two pharmacies;
  - five clinics, each with an administrator, a receptionist, 8 doctors, a London location and four published services;
  - 25,000 patients, each with a name, birth date and a phone from Ofcom's drama range, a site link and a treating doctor;
  - visits (confirmed, attended or no-show, and upcoming ones);
  - signed notes with SNOMED-coded diagnoses and medications;
  - lab orders with measured values, most of them reviewed;
  - prescriptions to the patient's nominated pharmacy, with supply reports.

  It uses the real module APIs and policy receipts, so everything is encrypted, audited and walled off as real data would be. Each clinic loads in its own process (about 3 patients a second each). Every customer name starts with "Synthetic"; every login is `@synthetic.example`, password `Synthetic-Pass-2026!`, and the logins are printed at the end.
- **Checked:**
  - a 300-patient trial in a scratch database: every customer's audit chain verified intact after the parallel load, including the shared platform chain;
  - ruff and mypy are clean.

### DEV-407: the standard journeys move on by themselves; the source module's record is the evidence (decided 30 November 2026)

- **Why:** DEV-395 left later steps to a person ("the engine never takes an event as proof"). Venkatesh decided on 30 Nov 2026 that the referral or waiting-list module's own record is the evidence.
- **What was done:**
  - **`orchestration.advance_automatically`.** It moves only forward along the path, entering each state in turn with its own evidence kind. The evidence is the source record, with the time it happened at the source. Each step is recorded as "system", and a repeat does nothing.
  - It never closes a journey: the accountable person does, under the closure predicate.
  - It never moves a blocked, broken or finished journey. It never moves a clinical path while the clinical switch is off, or a journey whose country pack no longer allows it. Timers keep running, so missed deadlines still escalate.
  - **New events:** `referral.acknowledged.v1`, and `waitlist.closed.v1` (with the reason, and the booking when it closed because of one). Both are in the event catalogue and the AsyncAPI snapshot. New events are not breaking changes, so the frozen release contract is unchanged.
  - **Subscribers:**
    - Referral journey:
      - acknowledged moves it to `validated`;
      - accepted moves it to `accepted` (through `validated` if it was never marked seen);
      - declined moves it to `cancelled`.
    - Waiting-list journey:
      - a time offered moves it to `accepted`;
      - booked moves it to `in_progress`, with the booking as evidence;
      - that booking attended moves it to `output_available` (found through the evidence);
      - left or died moves it to `cancelled`.
    - "More information needed" and a missed appointment move nothing.
  - **Operations app:** the Standard journeys card says so.
- **Not done:** a referral's booking has no link back to the referral, so the referral journey's "booked" and "seen by the clinic" steps stay with a person.
- **Checked:**
  - New `tests/test_journey_auto_steps.py`, 9 tests. All 9 passed.
  - With the event catalogue, contracts, auto-start, standard journeys, waiting list, referral, referral inbox and attendance suites: 111 passed.
  - Ruff, mypy and import contracts are clean, and the operations app type-checks.

### DEV-408: emails and texts in the recipient's language, English only for now (decided 30 November 2026)

- **Why:** Venkatesh chose to move the backend's messages into the translation framework first (DEV-402 covered the screens).
- **What was done:**
  - **`foundation/message_locales.py`:**
    - English stays the source, and its versions and approvals are unchanged.
    - A translation is its own template, `<key>:<language>`, with its own version. It is held until that exact wording is approved (DEV-386).
    - A translation is used only in a language in `AVAILABLE` (English only), and only when its gaps match English. Otherwise English is sent.
    - The approval catalogue lists every translation.
  - **`queue_email(..., language=)` and `queue_text(..., language=)`.** The patient's language comes from their record (`trust.preferred_language`) for:
    - patient updates (email and text);
    - verification;
    - password reset and password changed;
    - two-step and recovery-code emails.

    Staff are written to in English.
  - **Fix:** the administrator's two-step reset (DEV-391) sent "reset by an administrator" in a gap that only accepted "switched on/OFF". The email would have been refused, failing the reset for any staff member with a confirmed address. The gap now accepts it. **The `two_step_changed` template therefore has a new version that needs approving again.**
- **Not done:**
  - No second language is switched on.
  - English text inside gaps (headlines, digest lines) is not translated.
  - Patients cannot set their language from the app yet.
- **Checked:**
  - New `tests/test_message_locales.py`, 7 tests, using a test-only Welsh translation. With the message template suite: 27 passed.
  - Ruff, mypy and import contracts are clean.

### DEV-409: a referral's booking and visit move its journey too (follows DEV-407)

- **Why:** DEV-407 left the referral journey's "booked" and "seen by the clinic" steps to a person, because a booking has no link back to the referral.
- **What was done:**
  - The referral already names the patient and the service it sends them to. So when the receiving clinic **confirms** a booking of that service for that patient, **after** the referral was accepted, the referral journey moves to `in_progress` ("booked"), with the booking as evidence (`orchestration.referral_journey_bookings`, on `booking.confirmed.v1`).
  - When that booking is marked attended, the journey moves to `output_available` ("seen by the clinic"). This uses the same evidence lookup as the waiting list (DEV-407).
  - A booking made before the referral was accepted moves nothing.
- **Checked:** `tests/test_journey_auto_steps.py` now has 10 tests, and all passed. Ruff and mypy are clean.

### DEV-410: a patient chooses the language of their own emails and texts (follows DEV-408)

- **What was done:**
  - `GET`/`POST my/language` (patients only): the chosen language, and the languages messages can be sent in now, with their names.
  - Only a language in `AVAILABLE` is accepted; anything else is refused (422) rather than turned into English. It is the patient's own record only (a guardian does not choose for someone else), and the change is audited.
  - **Patient app, My Profile:** a "Language for emails and texts" card. With English only, it says so.
- **Checked:**
  - `tests/test_message_locales.py` now has 8 tests, and all passed.
  - Gate, consumer contract, OpenAPI and event catalogue: 33 passed, 1 skipped.
  - The patient app type-checks.

### DEV-411: AWS credentials from the task's own role on ECS; no long-lived AWS key

- **Why:** `foundation/aws.py` read credentials only from `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`. On ECS that would mean storing a long-lived key. The secure way is the task role, whose short-lived credentials come from the container credentials endpoint.
- **What was done:**
  - Fixed keys in the environment still come first.
  - Otherwise, with `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI` set, credentials come from `http://169.254.170.2<uri>`. They are cached until 5 minutes before they expire.
  - A bad address, a failed call or a missing field is an `AwsError` with no detail.
- **Checked:**
  - New `tests/test_aws_credentials.py`, 3 tests; with the provider suite, 14 passed.
  - Ruff and mypy are clean.

### DEV-412: the caller's real address behind our proxies (a production bug, found while planning AWS)

- **Why:** the rate limits per network address (DEV-387) used `REMOTE_ADDR`. Behind a load balancer that is the balancer's own address, so on a real server every caller would have shared one limit. Google Cloud had the same problem.
- **What was done:**
  - `ZOIKO_PROXY_HOPS`: 0 in development, 2 on AWS.
  - The caller is read that many entries from the right of `X-Forwarded-For`. Our own proxies append those entries, so a client cannot fake them; anything the client wrote is further left and ignored.
  - Too few entries means `REMOTE_ADDR` is used.
  - On AWS every request takes the same path (CloudFront, then the load balancer), so the count is always 2.
- **Checked:**
  - New `tests/test_client_address.py`, 3 tests.
  - With the rate-limit and release-check suites, the first run had 1 failure and 100 passes. The failing test was not named in the short output, and a second run had no failure: a flaky test, not reproduced and not caused by this change. Worth watching in CI.

### DEV-413: the AWS deployment (Terraform), validated, not applied (follows DEV-400, DEV-403)

- **Why:** AWS London was chosen on 27 November; the deployment code still targeted Google Cloud.
- **What was done:** `deploy/aws/` and `docs/DEPLOYMENT-AWS.md`.
  - **Network:** a VPC over two zones, with the app and database private and flow logs on.
  - **Database:** RDS PostgreSQL 16 with these settings: Multi-AZ; encrypted with our KMS key; TLS required; 30 days of backups with point-in-time recovery; deletion protection.
  - **Master key and secrets:** one KMS key, rotated yearly. The field key is never made by Terraform, so it is never in the state: a person makes it with `aws kms generate-data-key` and stores only the encrypted blob.
  - **Containers:** ECS Fargate runs the web service (two copies), the worker, the webhook sender and ClamAV, with a migration task. Each task has a role, never a key (DEV-411).
  - **Front door:** every name goes through CloudFront. The five apps' `/api/*` and `api.<domain>` go to the load balancer, which accepts only CloudFront and only with a secret header. WAF runs on CloudFront (blocks `/dev/` and `/metrics`, AWS managed rules, a per-address rate limit). Deep links load an app through a CloudFront Function only on the app behaviour, so the API's status codes are never rewritten.
  - **Email and texts:** SES with DKIM, MAIL FROM and DMARC, a TLS-required configuration set, and delivery events to one SNS topic that posts to the app. SNS SMS is transactional, with a spending cap, and off until `texts_on`.
  - **Alarms:** six CloudWatch alarms and a `/readyz` health check.
  - The Google Cloud guide is marked superseded; `deploy/gcp/` is kept until someone decides to remove it.
- **Checked:**
  - `terraform validate` passes (Terraform 1.9.8, aws ~> 5.0).
  - The deep-link function was checked with Node.
  - Not applied: a plan against a real account, reviewed by a second engineer, is still needed.

### DEV-414: the platform overview checks only new audit events; every chain is checked in full once a day (decided 30 November 2026)

- **Why:** the platform overview took about 22 seconds to load here (403,139 audit events across 25 customers). On every load it re-checked every customer's **whole** audit chain from the first event, so it would get slower for ever in production, and the browser robots timed out on it. Venkatesh chose a checkpoint with a daily full check, over keeping the full check on every load or a continuous background check.
- **What was done:**
  - **`AuditCheckpoint`** (one per customer, migration `evidence/0003`, row-level security): the newest event proven to fit the chain, with its fingerprint, and the result of the last full check.
  - **Screens** (`activity_summary` → `verify_since_checkpoint`):
    - First, the proven event is checked to be unchanged; then every event after it is checked.
    - The proven point moves only as far as was actually checked, so events written during a check wait for the next one.
    - A failed daily full check is reported as a failure on every screen until a full check passes again.
  - **The worker checks every customer's whole chain once a day** (`evidence.audit_full_check`) and keeps the result.
  - The overview also shows when the last full check ran (`chain_full_checked_at`).
- **The trade-off (chosen):**
  - A change to an event **older** than the proven point is found by the next daily full check, not on the next page load.
  - A change to the proven event itself, or to any newer event, is still found at once.
  - The first check of a customer still reads the whole chain, which is why the existing tamper test still passes.
- **Checked:**
  - New `tests/test_audit_checkpoint.py`, 6 tests:
    - later checks read only what is new;
    - a change to the proven point is caught at once, and so is a change to a new event;
    - a change to an older event is caught by the daily check and then shown everywhere;
    - one customer's changed log never marks another as broken;
    - the checkpoint moves only as far as was checked.
  - With `tests/test_platform.py` (including its tamper test): 15 passed.
  - Overview audit checks on this machine went from 19.05 s to 0.47 s on the next load. The platform's "stale data", narrow-screen and every-page robots now pass.
  - Ruff, mypy and import contracts are clean.
- **Fixed after CI (30 Nov):** the platform app asks for its overview twice as it opens. On an empty database (CI), both requests found no checkpoint and both tried to create one; the second was refused by the one-per-customer rule, so the overview failed and robot 06 saw an error. Now the second request uses the checkpoint the first made. A new test makes this race happen on purpose (16 passed). Robot 06 and the platform stale-data robot pass again on an emptied checkpoint table. Robot 16 waits up to 30 seconds for the service list on a cold start.
- **Also seen in the robot run, not changed here:**
  - The partner app's new Sandbox page (work in progress in another window) has a drop-down with no accessible name.
  - The staff console robots ran out of their 60-second budget on this machine; they pass on CI.

### DEV-415: emergency (break-glass) access to a record a doctor cannot normally see (LEAD DECISION, 30 November 2026: "yes, with safeguards")

> **Replaced on 1 December 2026 (DEV-421):** main has its own emergency access (DEV-379: a care link that ends by itself, reviewed by the clinic). The project lead chose main's in the merge; this version was removed. Kept for the record.

- **Why:** in an emergency a doctor may need a patient's record when there is no care relationship. Without a recorded, limited way in, the alternative is borrowing someone else's login.
- **What was done** (`modules/trust/emergency.py`, `api/emergency.py`):
  - **Who:** doctors only (R03), with a current professional registration (DEV-417) and two-step sign-in proved again just now.
  - **Which patient:** identified exactly by name and birth date, one match only. Zero or several matches are refused alike, so nothing is learnt from trying. Never a search.
  - **Why:** a reason from a fixed list (unconscious, urgent treatment, cannot consent, safeguarding); no free text about the patient.
  - **What it allows:** reading only, under the purpose `EMERGENCY_ACCESS`, which the policy rules accept only for an open session. A session lasts 60 minutes and the doctor can end it sooner.
  - **The patient is told:** a notification, an email if they asked for emails, and an entry in their privacy log.
  - **Review:** a clinic administrator (never the doctor) judges every use. One not reviewed within 72 hours shows as overdue; one judged not justified opens a safety incident for Zoiko.
  - **Where it is allowed:** only where the country pack allows it (capability `emergency_access`, switched off by default).
  - Routes: `clinician/emergency-access` (open, list, end) and `staff/emergency-access` (list, review).
- **Checked:** `tests/test_emergency_access.py`, 5 tests (two-step required; exact identification; read-only and only while open; the patient is told; every use reviewed and an unjustified one is an incident). The capability-gate test now lists `emergency_access` as off by default; the API and event snapshots include the new routes and `emergency.accessed.v1`; `access_ref` is in the identifier catalogue (fixed on 1 December after CI).

### DEV-417: professional registrations, recorded and expiring (LEAD DECISION, 30 November 2026: "record and expire")

> **Replaced on 1 December 2026 (DEV-421):** main has qualifications and privileges (DEV-357), checked at the time of each clinical act. The project lead chose main's in the merge; this version was removed. Kept for the record.

Written as DEV-414 in the code at first; that number was already the audit checkpoint, so it was renumbered on 1 December 2026.

- **What was done** (`modules/trust/registrations.py`, model `ProfessionalRegistration`):
  - A clinic administrator records a doctor's register and number, what they checked, and the date by which it must be checked again (at most five years ahead). The doctor sees it on their account page; the staff console shows it beside each doctor.
  - From that date, or once withdrawn, the registration is not current, and signing a consultation note, reviewing a result and sending a prescription are refused.
  - No register is looked up live; that needs an agreement with the regulator.
  - Setting `ZOIKO_REGISTRATION_CHECK`: `enforce` (refuse), `report` (allow and log one line) or `off`. Production must enforce; the release check refuses anything else. Development and tests use `report`.
- **TEMPORARY RULE** (as for name checks, DEV-095): one administrator is enough, never for themselves.
- **Checked:** `tests/test_registrations.py`, 5 tests.

### DEV-418: the first release is UK-only; patient data does not leave the UK (LEAD DECISION, 30 November 2026)

Written as DEV-416 in the code at first; renumbered on 1 December 2026, because DEV-416 is also the Who does what page (now DEV-419).

- **What was done** (`foundation/residency.py`):
  - One setting, `ZOIKO_DATA_COUNTRIES` (ISO codes, default `GB`). Every place a country or a destination is chosen asks `residency.allowed`.
  - Refused outside the list: a new customer, a country pack, and an outgoing (egress) destination.
  - `*` allows any country, for development and tests only; the release check refuses it on a real server.
  - The AWS deployment (`deploy/aws/variables.tf`) pins the UK.
- **Checked:** `tests/test_residency.py` (4 tests) and the UK-only test in `tests/test_egress.py`.

### DEV-419: "Who does what", one screen in the platform console (decided 29 November 2026)

Written as DEV-416 in the code at first; renumbered on 1 December 2026.

- **Why:** the platform serves many hospitals, so nobody's name can be written into the code. Responsibility has two levels that must never be mixed: Zoiko's own named people, once for the whole platform, and each hospital's own people, set up by that hospital.
- **What was done** (`api/responsibilities.py`, `GET platform/responsibilities`; platform app page "Who does what"):
  - **Zoiko:** the master-key recovery holders (2 needed, DEV-396), the CTO and the Clinical safety lead who sign releases (DEV-397), and how many support and safety officers there are. Gaps are listed in words.
  - **Each hospital:** how many administrators, receptionists and doctors it has, how many sites name nobody to answer referrals, which standard journeys it uses, and whether its staff must use two-step sign-in. Gaps are listed in words, for example "only one administrator", since several approvals need two.
  - Counts and role names only: never a patient, and never a hospital's staff by name. Zoiko staff only.
- **Checked:** `tests/test_responsibilities.py`, 5 tests.

### DEV-420: staff/platform i18n, immediate held-FHIR retry, sandbox key isolation, list paging, and faster Windows dev server (1 December 2026)

- **What was done:**
  - **Translation catalogue (`@shared/i18n`):** completed wiring across all remaining screens in `frontend/operations` and `frontend/platform` (preserving exact English strings for Playwright robots), adding `ops.*` and `plat.link.*` keys to `frontend/shared/src/locales/en.ts`.
  - **Immediate held-FHIR re-run:** exporting `retry_all_tenants` via `modules.integration.api` and calling it on `POST platform/codemaps/<id>/approve` so held LOINC/local-code reports release without waiting for the hourly job (`backend/api/views.py`, `frontend/platform/src/pages/CodeMaps.tsx`, `backend/tests/test_exchange.py`).
  - **Sandbox key isolation:** `modules.integration.inbound` separates the `MAX_CLIENTS` quota per environment (`live` vs `sandbox`), allows sandbox keys to test any event prefix after checks (`PARTNER_LIVE_KINDS` applies only to `live`), and refuses `sandbox` keys on live `/api/v1/partner-events` and `/api/v1/fhir` (`403 POLICY_DENIED`, `tests/test_public_api.py`).
  - **`"Show older"` paging:** shared `frontend/shared/src/paging.tsx` (`usePagedLoad`, `usePagedList`, `OlderButton`) wired across remaining paginated lists in `operations` (partner requests, claims, messages, waiting list, inbound partner events), `clinician` (messages, partner results), `partners` (incoming requests, incoming claims, webhook deliveries), and `patient` (messages, my notes, my claims).
  - **Local dev speed & docs:** `docker-compose.yml` defaults `runserver` with `--noreload` (`ZOIKO_RUNSERVER_FLAGS`) so `StatReloader` does not spin over Windows bind mounts (`docs/RUNNING-LOCALLY.md`), and `docs/HANDOVER.md` plus `docs/*-TRACE.md` were updated to 1 Dec 2026.

### DEV-421: venky merged with main (the maruthi branch); three features both had built, main's kept (decided 1 December 2026)

- **Why:** main gained 41 commits (pull request #3, the maruthi branch) while this branch was open, and both sides had built three of the same features. Pull request #5 could not be merged.
- **Decided by the project lead (Venkatesh), 1 December 2026:** keep main's version of each.
  - Emergency access: main's DEV-379 kept; this branch's DEV-415 removed.
  - Prescriptions to pharmacies: main's DEV-385 kept; this branch's DEV-405 removed (pharmacy nomination, the legal-reference copy and item-by-item dispensing, with their migrations, routes, screens and tests).
  - A doctor's professional credentials: main's qualifications and privileges (DEV-357) kept; this branch's registrations (DEV-417) and the `ZOIKO_REGISTRATION_CHECK` setting removed.
- **Kept from this branch:** UK-only residency (DEV-418), message languages (DEV-408, DEV-410), the standard journeys moving by themselves (DEV-407, DEV-409), Pretend Clinic UK sandbox orders (DEV-404), synthetic seed data (DEV-406, without prescriptions), the AWS deployment (DEV-411 to DEV-413), the audit checkpoint (DEV-414), Who does what (DEV-419), held messages released when a code mapping is approved, and the translation work.
- **How:**
  - Waiting-list entries now emit both main's events (`waitlist.left`, `waitlist.booked`, `waitlist.returned`) and this branch's `waitlist.closed`, which the journeys follow.
  - Where a screen had dense conflicts between this branch's translation and main's new features, main's file was taken whole: its English is unchanged, and those screens go through the translation catalogue again in a later change. Doctor app: Messages, My patients, Orders & results. Partner app: Requests, Claims. Patient app: Messages, My Tests & Requests. Staff console: Messages, Claims, Engine, Appointments, Family requests, Partner requests, Providers, Referrals, Waiting list. The "Show older" paging on those staff screens goes with them for now.
  - **Done on 2 December 2026:** each of those screens is again this branch's translated version (with its "Show older" paging), with main's few changes put back on top in the catalogue: message attachments and erased conversations, "Held elsewhere" records, withdrawn partner reports, the partner's preliminary flag, dispensing outcome and identity check, partial claim approval, step histories, workflow actions, the booking stage, prior authorisations, referral stages and journey step, come-of-age pauses, doctors' qualifications, and per-service offer times on the waiting list. The English is word for word main's; the partner app's paged request list (lost in the merge) is back.
  - The partner developer's certification page had lost its `@endpoint` line in the merge (so its login check); it was put back, which the OpenAPI test (at most 20 routes without a login) caught.
- **Checked:** Django checks, migrations, ruff, mypy, import contracts; all five apps type-check; the OpenAPI, event and consumer-contract snapshots refreshed; the backend tests for every area the merge touched (see the commit).

### DEV-422: UK Core conformance with the official HL7 validator (A9, 2 December 2026)

- **Why:** Zoiko's own FHIR checker (`foundation/fhir.py`) holds only the UK Core rules we are sure of, and said itself that the full profile still had to be confirmed against the published package. Nothing proved that what it lets through is real UK Core.
- **What:**
  - `foundation/synthetic.conformance_samples()`: every kind of FHIR message Zoiko sends or accepts (orders, lab reports with each kind of result, lab values, and a report with its values as a Bundle), made by the same code real messages use, with made-up patients only. Each kind has its profile in `CONFORMANCE_PROFILES`: UKCore-ServiceRequest, UKCore-DiagnosticReport-Lab, UKCore-Observation-Lab; a Bundle is checked against base FHIR R4.
  - `scripts/ukcore_conformance.py`: writes them and runs the official HL7 FHIR validator against the pinned package `fhir.r4.ukcore.stu2#2.0.2`; any error fails it. `--write` only writes the examples.
  - A new CI job, `ukcore`: Java 21 and the validator 6.3.4 (pinned), on every push.
  - `tests/test_ukcore_conformance.py`: Zoiko's own checks accept every example, every kind is covered, and no NHS number appears.
- **Not covered:** terminology. SNOMED CT UK codes need the NHS terminology server, which CI cannot reach, so the validator runs with `-tx n/a`: shapes, cardinality and fixed values are checked, the codes themselves are not.
- **Checked:** the new tests, ruff and mypy. The validator itself first runs in CI: if it reports an error, that is a real UK Core rule Zoiko's checker misses, and it gets fixed in the checker, not hidden.

### DEV-423: push notifications on a patient's own devices (A11, 2 December 2026)

- **Why:** patients heard about changes only by email, text or inside the app. A push reaches the phone or computer they already use, and costs nothing per message.
- **What:**
  - Standard Web Push: the browser, or the app added to a phone's home screen (Android; iPhone and iPad from iOS 16.4 once added to the home screen). `foundation/push.py` encrypts each message for the device (RFC 8291, so Google, Apple or Mozilla in between cannot read it) and signs each request with Zoiko's own key (VAPID, RFC 8292), using the `cryptography` library already in use: no new dependency.
  - **What a push says:** only the approved text wording "There is an update for you on Zoiko Access. Sign in to see it." (with its translations, under the same approval rule, DEV-386). Never what changed or about whom: a lock screen is as public as a text.
  - **When:** whenever the patient would get the short email about their own care (appointment confirmed, cancelled, moved, reminder; a message; a reviewed result; a request or claim waiting for their agreement), each of their devices also gets a push. A routine reminder waits out their quiet hours. Only the patient's own login: never guardians, never someone recorded as having died.
  - **Patient app, Notifications page:** "Turn on alerts on this device", the list of their devices, and "Turn off" for each. Shown only when the server has push set up.
  - **Storage:** each device in `comms_pushsubscription` (row-level secured; the push address and keys encrypted, the address compared only by a keyed fingerprint), ended and never deleted (turned off, replaced by another login on the same browser, or gone). The queue (`foundation_queuedpush`) holds an encrypted copy that is wiped once sent or given up; up to 5 tries with growing waits; a device the push service says is gone (404/410) is ended in its customer's space by the worker.
  - Only real push services are accepted as addresses (Google, Mozilla, Apple, Microsoft), https and no port, so a subscription can never make the worker call an address inside Zoiko's network.
  - Settings: `PUSH_PROVIDER` (`webpush`, `console`, or empty: off), `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`. `foundation.push.new_vapid_key()` makes a key.
  - API: `GET/POST /api/v1/my/push` (patients only).
- **Not yet:** pushes for staff and doctors (for example the urgent critical-result alert), which can use the same parts; and a push for the guardian of a child.
- **Checked:** 17 new tests (`tests/test_push.py`), including decrypting a message as a browser does and verifying the VAPID signature; the email-notice and database-grant tests; OpenAPI, capability gate and consumer contract refreshed; ruff, mypy, import contracts; the patient app type-checks. Not yet tried on a real phone: that needs a server with a VAPID key and https.

### DEV-424: what the official UK Core check found, fixed in Zoiko's own checker (2 December 2026)

- **Why:** the first run of the HL7 validator (DEV-422) found two things Zoiko's own checker let through, both errors against base FHIR R4 and UK Core 2.0.2.
- **1. "CRIT" is not an interpretation code.** HL7's `v3-ObservationInterpretation` has no `CRIT`; a critical value is `AA`, `HH` or `LL`. Zoiko's HL7 v2 converter wrote `CRIT` as the worst flag of a report, and the sandbox example used it. Now:
  - with the UK Core profile, a code in HL7's own interpretation system (on a report's `conclusionCode` or a value's `interpretation`) must be one of its R4 codes; a lab's OWN code system is still the lab's business, and is mapped as before;
  - the converter writes `AA`; the sandbox's critical example uses `AA`.
- **2. A Bundle entry needs a `fullUrl`.** Base FHIR requires it in a collection, and the references inside resolve against it. Zoiko's checker did the opposite: it refused any entry holding more than `resource`, so a lab sending a correct Bundle would have been held. Now:
  - an entry may hold `fullUrl` and `resource`; the fullUrl is an https address ending with the entry's own `<type>/<id>`, and all of a Bundle's entries share one base;
  - with the UK Core profile (the intake always uses it) the fullUrl is required. **A lab sending Bundles without it is now held**: this matches the standard, and there are no live labs yet;
  - `fhir.collection()` builds a Bundle with fullUrls; the HL7 v2 converter and the examples use it.
- **Left as warnings, on purpose:** no narrative `text` (Zoiko refuses it: free text could carry personal data); SNOMED CT and UCUM codes not checked (no NHS terminology server in CI); a value's performer and effective time, and a report's `issued` time, are recommended, not required.
- **Checked:** new tests for both rules; the validator, HL7 v2, intake, sandbox, FHIR API and exchange tests.

### DEV-425: push alerts for doctors and clinic staff (2 December 2026)

- **Why:** push (DEV-423) reached patients only. The two alerts that most need a person, a critical result and partner requests held too long, reached staff only by email or text.
- **What:**
  - **Critical result:** the doctor who placed the order also gets a push on each device they turned on, marked high priority, with the fixed text wording "A result needs your attention on Zoiko Access. Please sign in now." A push alone **never counts as reaching the doctor**: nothing confirms it was seen, so when no email and no text can reach them, clinic staff are still told to reach the doctor another way (DEV-381), exactly as before.
  - **Held partner requests:** each clinic administrator gets the fixed "Something at your clinic needs a decision" push, at most once a day per clinic (its own check, so a clinic whose administrators have no confirmed email is not pushed every hour).
  - `my/push` is open to every login: each turns push on for its own devices only.
  - One shared card (`@shared/PushCard`) in the patient app (Notifications), the doctor app (My account) and the staff console (Settings); the doctor app and the staff console have their own service worker, which opens the app when the alert is tapped. The patient app's own copy is replaced by the shared card.
- **Checked:** new tests (a doctor turns push on; a critical result pushes the urgent wording at high priority; a push alone still leaves the unreached mark for staff); the push, alert-phone, held-request escalation and urgent-failure tests; contract refreshed; all five apps type-check.

### DEV-426: push for a child's parent or guardian (2 December 2026)

- **Why:** a parent or guardian could be emailed about a young patient's appointments (with the patient's own agreement), but not pushed.
- **What:** when a young patient's appointment is confirmed, cancelled, moved or due, each parent or guardian now also gets the fixed "There is an update for you on Zoiko Access. Sign in to see it." push on the devices they turned on. The rules are the email's own:
  - only with the PATIENT's own yes in the consent register (`guardian_email`), never a guardian's;
  - only a parent or guardian (not any other carer) whose grant is active, approved, in date and still includes appointments; never after the patient has died;
  - only appointment changes; a routine reminder waits out the guardian's quiet hours.
  - The one difference: no confirmed email address is needed, because turning push on for a device is the guardian's own choice.
- `trust.guardian_logins()` gives those guardians' logins; `guardian_email_targets()` now uses the same grant rules (one place, `_guardian_grants`).
- **Checked:** four new tests (a push without an email address; none before the patient agrees; none when appointments were taken out of the grant; none for another kind of carer) and the existing guardian-email and push tests.

### DEV-427: every screen's words in the translation catalogue (3 December 2026)

- **Why:** `HANDOVER.md` listed "finishing `@shared/i18n` adoption on `frontend/partners`" as not built. A check of all five apps found 22 screens and 10 shared components still holding their English in code: Authorizations and Certification (partners); My Health Records, care cards, the doctor directory, who can see my information, the email-link pages and the language of emails and texts (patient); qualifications, emergency access, medicines, record references, handoffs and care plans (doctor app); booking stage, forecast, cross-organization matches, a doctor's credentials, ledger, safety cards, exceptions and workflow controls (staff console); and the shared attachments, booking and step histories, stage list, crash notice, quick search, qualifications, outside sign-ins, email-link pages and table.
- **What:** every one now reads its words through `t()`; about 820 keys added to `shared/src/locales/en.ts` (prefixes `part.auth`, `part.cert`, `msglang`, `care`, `docdir`, `rec`, `link`, `who`, `clin.cred|emerg|meds|refs|hand|plan`, `ops.stage|forecast|cross|pcred|ledger|safety|exc|wf`, `sh.*`). The English is word for word what was on screen before, so the robots' text checks still match; plurals that were built in code ("1 bill was", "3 bills were") are now two keys. `PRIVILEGE_STATE.text` in `@shared/Qualifications` is now a catalogue key (both callers show it with `t()`); the workflow controls reuse the engine page's state names (`ops.engine.state*`) instead of a second copy.
- **Not done:** a language other than English. The catalogue is ready for one; the words need a translator and a check.
- **Checked:** all five apps type-check; no duplicate keys in the catalogue. The robot suite was not run here (it needs the full stack).

### DEV-428: a confirmed phone or email that reaches the wrong person (3 December 2026)

- **Why:** GHE-16 TC15 (a recycled number: "destination invalidated and no automatic resend") and TC46 (a wrong-recipient report: "suspend the endpoint, preserve evidence, start the local incident process") were not built.
- **What:** `modules/comms/contact_problems.py`. Clinic staff (`POST /api/v1/people/<id>/contact-problems`, `write:person`) report a patient's confirmed phone or email as no longer theirs (`recycled`) or as having reached someone else (`wrong_recipient`, a note of 3 to 200 characters required); the patient may say their own number or address is no longer theirs (`POST /api/v1/my/contact-problem`, always `recycled`). Either way the address stops counting as confirmed (`phone_digest`/`phone_verified_at` cleared, or `trust.withdraw_email_verification`), every queued or held message to it is cancelled with its body wiped and address masked (`foundation.mail.cancel_all_to`, `foundation.texts.cancel_texts_to`), nothing is resent, and a `ContactProblem` row is written: RLS on, append-only (a trigger refuses update and delete), holding only a keyed fingerprint of the address. A wrong recipient also opens an unassessed safety incident on Zoiko's platform log with the clinic's name and no patient details. Staff see and file reports on the patient's page in the staff console; the patient app's Notifications page has "This number is no longer mine". Reporting when nothing is confirmed is refused (409).
- **Tests:** `tests/test_contact_problems.py` (11).
- **Also:** CI's pip-audit step retries up to three times: PyPI dropping the connection mid-audit failed the security job on 3 December with no finding. A real flaw fails every try, so the job still fails on it.

### DEV-429: a message the provider refuses is failed, not retried (3 December 2026)

- **Why:** GHE-16 TC23 ("provider rejects payload: dispatch failure plus safe exception; do not leak payload in logs"). Every send failure was treated as "try later": a message the provider refused for its content or number was sent again up to five times, and each refusal counted towards opening the text provider's breaker as if the provider were down.
- **What:** `foundation/texts.py` raises `TextRejected` when Twilio answers 400 or 422 or SNS answers 400 (only the status is kept: the answer may quote the message and is never read); `send_due_texts` fails such a text at once (`last_error = "rejected"`, body wiped, number masked), leaves the breaker alone, and logs a warning with only the masked number. `foundation/mail.py` does the same for a permanent SMTP refusal (a 5xx data error, or every recipient refused with 5xx), logging only the email's reference; a 4xx still retries. `mail_stats()` and `circuit_state()` count refusals (`rejected`), shown on the platform Overview and Service levels pages. Service levels' remaining English (burn rate, the introduction, the text counts) moved into the catalogue.
- **Tests:** `tests/test_provider_rejects.py` (7).

### DEV-430: clock changes, and every time on screen names its zone (3 December 2026)

- **Why:** GHE-16 TC40 ("timezone passes DST skip/repeat: correct computed deadlines and unambiguous displayed zone"). Deadlines are kept in UTC, and quiet hours already used the patient's own zone, but a window whose end fell inside the changing hour went wrong: on the night the clocks go back, a person in the repeated hour got a routine message during their quiet hours (the end was taken from the first pass, already past); on the night they go forward, the window ended 30 to 60 minutes late. Every time on screen was a bare `toLocaleString()`, with no zone.
- **What:** `modules/comms/services._wall_clock_end` picks the later of a repeated time when `now` is past the first, and the moment the clocks jump for a skipped one. `@shared/i18n` adds `formatWhen` (date and time) and `formatClock` (time of day), both in the chosen language and naming the zone (`timeZoneName: "short"`); all 35 bare date-time and time calls in 26 files of the five apps use them. Dates alone are left as they were: a day needs no zone.
- **Tests:** `tests/test_email_notices.py::test_a_window_ending_inside_the_hour_the_clocks_change_still_ends_correctly`; the five apps type-check.

### DEV-431: the English DEV-427 missed (3 December 2026)

- **Why:** DEV-427 said every screen's words were in the catalogue. A wider check on 3 December found screens it had not covered: the patient app's sign-in page and shell (menu, header, verify-email banner), and parts of staff Settings, Billing, Dashboard, Reports, a patient's insurance and "sent elsewhere", the shared sign-in shell, email and name cards, and lines on nine platform pages, the doctor app's switched-off notice and the partner home page.
- **What:** all moved into `shared/src/locales/en.ts`, word for word (new prefixes `pat.in`, `pat.nav`, `pat.shell`, `ops.set2`, `ops.pay`, `ops.dash2`, `ops.rep2`, `ops.sent`, `sh.auth`, plus keys under existing ones). The patient sign-in page's brand panel, tabs and menu use `translated()`. The five apps type-check. A scan for capitalised English in JSX finds none left; short words (a lone "Save") can still hide from that scan.

### DEV-432: a text whose send timed out is never sent twice (4 December 2026)

- **Why:** GHE-16 TC22 ("vendor times out then delivers previously submitted message: no duplicate delivery; the record matches what really happened"). A timeout was treated like any failure, so the text went back in the queue and was sent again, while the provider might already have taken the first copy and be delivering it: the person got it twice. And the late receipt for the first copy matched nothing, because Twilio's id comes in the answer that was lost.
- **What:**
  - `foundation/texts.py` raises `TextOutcomeUnknown` when the request went out but no answer came: Twilio's call timing out, or SNS answering "timed out" (`foundation/aws.py` now tells a timeout apart from "could not be reached"). A provider that could not be reached at all, or answered with an error, is unchanged: that text is safe to retry.
  - `send_due_texts` records such a text as sent but unconfirmed (`last_error = "unconfirmed"`, body wiped, number masked) and never sends it again. The missing answer counts against the provider's breaker.
  - Twilio's delivery-receipt address now carries `?ref=` with our own text's public id. A late receipt with no known Twilio id is matched by that ref, but only to a text still unconfirmed and with no id, and only once; from then on it matches by Twilio's id as before, and still only moves forward. The signature covers the ref (the receipt view checks it over `TWILIO_STATUS_URL` plus the query Twilio called), so a ref cannot be swapped.
  - `circuit_state()["unconfirmed"]` counts unconfirmed texts with no receipt yet; shown on the platform Service levels page.
- **Choice made:** a possible duplicate is avoided rather than a possible loss. Texts carry no care details and urgent results never count as reaching a doctor by a text alone (DEV-381), so a lost text is caught by escalation; a duplicate cannot be taken back.
- **Not built:** asking the provider afterwards whether it has the message (Twilio's message list); SNS has no receipts here, so an SNS text that timed out stays unconfirmed.
- **Tests:** `tests/test_text_timeouts.py` (8), with the receipt, refusal and breaker tests.

### DEV-433: unavailable field keys or KMS mark `/readyz` unavailable with no bypass (4 December 2026)

- **Why:** `OPERATIONS-TRACE.md` B-06 ("KMS key unavailable at application startup -> Cell health degraded; cannot decrypt; no bypass") and `COMMS-TRACE.md` TC44 ("Regional KMS unavailable -> Nothing reports it as degraded"). `foundation/crypto.py` already refused to decrypt with no fallback when KMS failed, but `/readyz` only checked `SELECT 1` on Postgres.
- **What:**
  - `foundation/crypto.py` adds `check_ready()` calling `current_key_id()`, validating `FIELD_KEYS`/`FIELD_KEY_ID` (and unwrapping via AWS KMS on startup / rotation when `FIELD_KEY_SOURCE=aws_kms`, cached per key string on success so load-balancer probes do not hit KMS repeatedly).
  - `foundation/health.py` calls `crypto.check_ready()` inside `readyz()`; any missing, malformed, or unreachable KMS key fails readiness with `503 {"status": "unavailable"}` and leaks zero error details.
- **Tests:** `tests/test_health_db.py` (KMS unavailability -> 503 + `CryptoError`, recovery -> 200 + decrypts, misconfigured keys -> 503), with `tests/test_crypto.py` and `tests/test_named_roles.py`.

### DEV-434: platform incident alerts on open text circuit breaker and webhook dead-letter threshold (4 December 2026)

- **Why:** `COMMS-TRACE.md` TC42 ("no alert is sent when the text circuit breaker opens") and TC43 ("there is no threshold that raises an alert on the webhook dead-letter queue").
- **What:**
  - `modules/trust/incidents.py` adds `open_platform_incident(...)` (exported via `modules/trust/api.py`), opening one unassessed platform incident while no open incident with the same title already exists (and no-oping if no active platform tenant exists).
  - `modules/comms/breaker_alerts.py` adds `send_texts_and_alert` / `check_text_breaker_alert` and registers it for the 30-second `comms.texts` periodic worker job (`modules/comms/apps.py`), raising `"Text provider circuit breaker open"` with counts/pause time only and no phone numbers.
  - `modules/integration/services.py` checks `gave_up_count() >= dlq_alert_threshold()` (`WEBHOOK_DLQ_ALERT_THRESHOLD`, default `5`) inside `deliver_all_tenants()`, raising `"Webhook dead-letter threshold exceeded (<tenant_public_id>)"` with counts only and no payloads or URLs.
- **Tests:** `tests/test_text_breaker.py` (breaker alert & deduplication, no phone numbers), `tests/test_webhooks.py` (below vs at threshold, deduplication, no payload/URL leak), plus `test_incidents.py` / `test_incident_oncall.py`.

### DEV-433: one notice to many patients, checked person by person (5 December 2026)

- **Why:** GHE-16 TC16 ("mass send with one unapproved recipient in batch: the unapproved recipient is excluded with a reason, the rest are sent, nothing leaks"). There was no way for a clinic to tell many patients the same thing (a closure, "please contact us", a change of services), so the case could not be tested at all.
- **What:**
  - `POST /staff/clinic-notices {notice, people}`, for the clinic's administrator (`write:staff`), gated with messaging. `GET` lists the notices on offer.
  - A notice is one of a fixed list in `modules/comms/clinic_notices.py` (`clinic_closed`, `contact_clinic`, `service_change`), never free text, so nothing about anyone's care can be put in it.
  - Each recipient is checked on its own: an active patient record of this customer (another customer's patient is simply not found), connected to this clinic, and not recorded as having died. One who fails is held back with a reason code (`not_found`, `not_this_clinic`, `deceased`), audited, and named back to the sender; the rest still get it. Only a malformed request (an unknown notice, no recipients, more than 500, a badly formed id) refuses the whole batch.
  - Each patient gets an in-app notice; their own email, text and push choices then apply as for any update, and like a reminder it waits out their quiet hours. The email says only "your clinic has posted a notice for you".
  - With an `Idempotency-Key`, a repeated click sends nothing twice; the staff screen sends one key per batch.
  - Staff app: a "Send a notice to many patients" card on Messages, for the administrator, with search, choose-all-shown, the patient's own wording as a preview, and the held-back list after sending.
- **Not built:** notices written by the clinic, scheduled sends, sending to a saved group, and per-recipient delivery status for the batch.
- **Tests:** `tests/test_clinic_notices.py` (14); OpenAPI snapshot refreshed; capability gate, consumer contract and email-notice tests; the staff app type-checks.

### DEV-434: recalling a notice after some of it has already gone out (5 December 2026)

- **Why:** GHE-16 TC24 ("attempt cancellation after irreversible external delivery: what can be stopped is stopped, what has been delivered is recorded as not recallable, nothing is hidden"). A clinic notice sent by mistake (DEV-433) could not be taken back at all, and there was no record of which emails, texts and pushes belonged to it.
- **What:**
  - `foundation/batches.py`: while a batch is sent, `tagged(batch_ref)` marks it, and `queue_email`, `queue_text` and `queue_push` stamp each row with `batch_ref` (a new column on the three queues). `recall(batch_ref)` cancels that batch's rows still queued or held (wiped and masked as after a send) and counts the ones sent or being sent.
  - `comms.NoticeBatch` (row-level secured) keeps each batch's counts; the in-app notices carry `batch_ref`.
  - `POST /staff/clinic-notices/<batch>/recall`, for the clinic's administrator: the in-app notices are removed (and how many had already been opened is counted), queued messages are stopped, and what had already left is counted as `already_out` and shown, never hidden. Once only (a second recall is 409); another clinic's batch is not found. Audited with the counts.
  - Staff app: the notice card lists recent batches with a Recall button, a warning before recalling, and afterwards says how many had already gone out and cannot be taken back, so the clinic can follow up.
- **Not built:** a correction notice sent automatically to those who already had it; recall of single messages outside a batch.
- **Tests:** `tests/test_clinic_notices.py` (7 more, 21 in all), with the identifier, capability gate, database grant and person-merge checks; OpenAPI snapshot refreshed; the staff app type-checks.

### DEV-435: marketing only with a yes, and a no stops it at once (5 December 2026)

- **Why:** GHE-16 TC51 ("patient withdraws optional marketing consent: marketing stops, including anything already queued; care messages continue"). There was no marketing at all and no choice to withdraw.
- **What:**
  - A consent purpose `clinic_news` ("Send me news and offers from my clinic"), off until the patient says yes (opt-in, as UK direct-marketing rules expect). It appears on the patient's privacy page with the other choices.
  - A clinic notice `clinic_news` ("News and offers from your clinic") is the only marketing a clinic can send. It reaches only patients who said yes; anyone else is held back with `no_marketing_consent`, like any other unapproved recipient (DEV-433).
  - Saying no (`POST /access/consent`) at once stops every marketing email, text and push still waiting for that patient (their confirmed address, their phone, their own devices; `foundation.batches.recall_to`) and removes their unread marketing notices from the app. Audited with the counts. Care notices and every other message are untouched; marketing that already went out stays recorded as sent.
- **Not built:** an unsubscribe link in the marketing email itself; marketing by guardians' consent.
- **Tests:** `tests/test_clinic_notices.py` (3 more, 24 in all) with the consent tests; the staff and patient apps type-check.

### DEV-436: someone who leaves the team holds no waiting work (7 December 2026)

- **Why:** GHE-16 TC11 ("change clinician team membership while a work item is pending: the item is re-routed to an eligible person or the team queue, never left with someone who can no longer act"). Switching a member off signed them out at once, but every work item they had taken stayed assigned to them (nobody else could take it: claiming someone else's item is refused), and a care handoff offered to them waited a full day before moving on.
- **What:**
  - `POST /staff/members/<id>/status` with `suspended` now also, in the same transaction, gives every open work item that person holds back to the clinic's shared queue (`workflow.release_all_held_by`: a "released" step in the item's history and an audit entry with reason `member_left`, both by the administrator), and moves each care handoff waiting for their answer on, as if they had declined (`workflow.handoffs.reroute_from`: to the fallback once, otherwise back to the sender, who sees it). The answer says how many (`released`, `rerouted`); the Team page shows it.
  - A handoff is never passed to a fallback who has already left the team, whether after a decline, a timeout or this: it goes back to the sender instead.
  - Switching the person back on gives nothing back automatically.
- **Not built:** care links and patients a departing doctor looks after are not moved (a clinic decision, through handoffs); the partner portal's team has no work items.
- **Tests:** `tests/test_member_left.py` (6), with the team, handoff and work-queue tests (55 in all); the staff app type-checks.

### DEV-437: a clinic's own legal hold keeps a patient's records (7 December 2026)

- **Why:** GHE-16 TC54 ("legal hold prevents immediate erasure"). A hold existed only on a data request (DEV-192, WF-T35), so a clinic under a legal duty to keep someone's records (a claim, an investigation, a regulator's request) had no way to record it unless the patient had asked for something.
- **What:**
  - New `rights.LegalHold` (RLS, append-only in spirit: lifting sets `ended_at`, the row stays). At most one standing hold per patient (a unique constraint); a second gives 409.
  - `GET/POST /people/<id>/legal-hold` and `POST /people/<id>/legal-hold/lift`: the clinic administrator (R13) only, with a reason or note of 3 to 300 characters, for a patient linked to the clinic. Audited as `rights.legal_hold_placed` and `rights.legal_hold_lifted`. The reason is for staff and is never shown to the patient.
  - While a hold stands, completing an erasure request is refused (as for a hold on the request), and the hold is a hold source for retention, so every batch leaves the patient's records alone, including a batch prepared before the hold.
  - In-app notices are now a retention kind ("notifications", suggested 2 years): past the period, their title and text are replaced and the patient is removed.
- **Not built:** a staff screen for placing a hold (API only for now); holds on a whole organisation or a date range.
- **Tests:** `tests/test_legal_hold.py` (9), with the retention, rights and registry tests (149 in all).

### DEV-438: a safety-critical journey runs only on an approved safety plan (7 December 2026)

- **Why:** GHE-16 TC32 ("safety plan absent or unapproved: the safety-critical workflow cannot activate or dispatch"). A journey with clinical steps needed only the clinical switch (WFL-06); nothing said who acts, and how, when something urgent goes wrong on it.
- **What:**
  - A workflow definition whose path has a clinical review or handoff step is safety-critical. It carries a safety plan (20 to 2,000 characters), written by an administrator and approved by a different one (`POST /staff/workflows/definitions/<id>/plan`, `/approve-plan`, `/withdraw-plan` with a reason).
  - Without an approved plan such a journey cannot be published, started by a person or automatically (DEV-395), or moved forward by a person or automatically; cancelling and blocking stay possible, so nothing is stranded. The check runs every time, like the clinical switch.
  - The plan is not part of the frozen content: rewriting it clears the approval, and withdrawing the approval stops new work at once. A new version copies the text, which must be approved again.
  - Writing, approving and withdrawing are audited (`orchestration.safety_plan_*`). The Workflows page shows the plan's state with Save, Approve and Withdraw.
- **Not built:** timers and escalations already running on a journey keep firing after a withdrawal (stopping an alert would be less safe); the plan is free text, not a structured contact list.
- **Tests:** `tests/test_safety_plan.py` (11), with the workflow engine, journey and pack tests (183 in all); the five apps type-check.

### DEV-439: accepting an invitation is its own page, in every staff and partner app (7 December 2026)

- **Why:** the URL path architecture (v1.0, section 13) lists `/auth/invite` ("accept invitation") apart from password reset. An invitation email opened the password-reset page, so a new person read "Choose a new password" and then "Password changed. You have been signed out everywhere". The partners app did not read the links in our emails at all: a lab, pharmacy, payer or employer user who was invited landed on the sign-in page with no way to choose a password.
- **What:** invitation emails now link to `/?action=invite&token=…` (the server step is unchanged: the token's purpose decides what it may do, and older `action=reset` invitation links still work). The shared link page welcomes the person, asks for "your password", says "You have joined" afterwards, and, if the link expired or was used, tells them to ask their administrator for a new one. The partners app now has the link page (invitations, resets and email checks), like the staff, doctor and platform apps.
- **Not built:** the address is still `/?action=invite`, not `/auth/invite`: the apps have no path routing yet (see the URL comparison). Patients are never invited, so the patient app is unchanged.
- **Tests:** the team, onboarding, partner portal, sponsor and email tests check the new link; the five apps type-check.

### DEV-440: see where you are signed in, and sign out one device (7 December 2026)

- **Why:** the URL path architecture (v1.0, section 13) lists `/account/security` as "security and sessions". A person could only sign out everywhere: they could not see which browsers and phones held a session, or sign out one they lost.
- **What:**
  - New `trust.SignInSession` (RLS): one row per sign-in (password, registration, the second step, an outside sign-in) with a short device label made from the browser ("Chrome on Windows"; never the full browser string or the address), when it started, when it was last used (written at most every 5 minutes), when it expires, and when and by whom it was ended.
  - The signed token carries the session's id; each request refuses a session that was ended. A token issued again on the same device (a new password, two-step switched on or off, the second step proved again) keeps the same session. Signing out everywhere still moves the epoch on, so every older session ends and drops off the list.
  - `GET /auth/sessions` (your own, with "this device") and `POST /auth/sessions/<id>/end` (your own only; audited as `auth.session_ended`). The shared security section shows "Where you are signed in" in all five apps, with Sign out beside every other device.
  - Tokens issued before this change carry no session: they keep working until they expire and are not listed.
- **Not built:** an administrator cannot see or end a team member's sessions (they can suspend the member, which signs them out); old session rows are not yet in the retention list.
- **Tests:** `tests/test_sign_in_sessions.py` (9), with the sign-in, password, two-step and registry tests.

### DEV-441: a patient's test results, each with where it came from (7 December 2026)

- **Why:** the URL path architecture (v1.0, section 14) lists `/portal/patient/results` ("diagnostic orders and results list") and `/portal/patient/results/{id}` ("authorized source-linked result detail"). Results were a card on the Records page and a line on My Tests & Requests; nothing showed one result with its source: who asked for it, which lab sent it, whether it was corrected, and who looked at it.
- **What:**
  - `GET /exchange/mine/<id>`: one of the patient's own requests with `ordered_by` (the clinic), `source` (the lab or service), every version received with how it came (a correction or an amendment, not final yet) and which is the latest, when it was reviewed and the reviewing doctor's name, and the measured values only when the patient may see them (a doctor reviewed this version a day ago, DEV-332; not while disputed or held for an identity check, DEV-385). The same checks as the values page; reading values here is audited the same way. Never the order number, the lab's reference or the doctor's summary.
  - The patient app has a new **Results** page: tests and scans, newest first, each opening a detail with "Where this result came from" as a timeline, the values table and "Something wrong with this result?".
- **Not built:** the address is still the app's own page, not `/portal/patient/results/{id}` (no path routing yet); the lab's PDF report is still for the clinic's doctors only (DEV-345).
- **Tests:** `tests/test_result_detail.py` (6), with the exchange tests; the patient app type-checks.

### DEV-442: a patient sees the approvals their clinic asked their insurer for (7 December 2026)

- **Why:** the URL path architecture (v1.0, section 14) lists `/portal/patient/authorizations` ("coverage and authorization status") and `/{id}` ("authorization detail"). Prior authorizations (DEV-384) were seen only by the clinic and the payer; the patient, whose care waited on the answer, saw nothing until a claim.
- **What:**
  - `GET /claims/authorizations/mine`: the approvals the clinic asked for the patient (or a person a guardian acts for, with `read:coverage` for that person, as for their claims): what for, which insurer, the member number's last four only, where it stands (waiting, insurer needs more and what, approved with the insurer's reference and end date, ended, not approved and the reason), when asked and decided.
  - `GET /claims/authorizations/mine/<id>`: the same, with the clinic that asked, the request number, and the claims that used the approval (what, when, how much, where each stands). Not found for anyone else.
  - My Claims in the patient app has a card "Approvals asked for you", each opening its details.
- **Not built:** the patient cannot ask for an approval or answer the insurer themselves (the clinic does both); no notice is sent when one is decided.
- **Tests:** `tests/test_my_authorizations.py` (5), with the claims tests; the patient app type-checks.

### DEV-443: a family member chooses whose account they are looking at (7 December 2026)

- **Why:** the URL path architecture (v1.0, section 14) lists `/portal/caregiver` ("caregiver context selection"). A parent or guardian saw their own and every child's bookings, results, claims and messages mixed together, and a booking with no person named was refused as ambiguous.
- **What:**
  - Every request may carry `X-Zoiko-Acting-For: <person id>`. It only ever NARROWS: `trust.reachable_persons` keeps that one person if the login may already act for them (otherwise nobody), and the policy's OWN and PROXY checks fail for any other person, so reading and changing alike stay inside the chosen account. A malformed value is ignored; nothing is granted by it. `/me` still lists everyone the login may act for (the choices).
  - A booking with no person named goes to the chosen person.
  - The patient app shows a "Showing: Everyone / Me / <child>" choice in the top bar when the login acts for more than one person, a notice while looking at someone else's account, and reloads every page for the choice. The choice lasts for the browser tab and is cleared at sign-out, or when the access ends.
- **Not built:** the address is not `/portal/caregiver`; the staff apps do not use this (staff reach patients through care relationships, not grants).
- **Tests:** `tests/test_acting_for.py` (5), with the family, people, policy and API tests; the patient app type-checks.

### DEV-444: an administrator sees what each role may do and changes a team member's roles (7 December 2026)

- **Why:** the URL path architecture (v1.0) lists `/portal/{role}/permissions`. The Team page could invite with one role and switch a person off or on. It could not show what a role allows, or change a person's roles afterwards.
- **What:**
  - `staff/directory` now gives each role this kind of organization can hand out with `can` (its areas, verbs and which records), read from `policy.role_capabilities`: the same rules the server decides with. It also gives `login_kind`. Only roles in `roles_allowed_here` are listed.
  - `POST staff/members/<id>/roles {role}` adds a role. `POST staff/members/<id>/roles/<code>/end {reason}` ends one; the reason must be 3 to 64 characters. Both need `write:staff` and a recent second step, and both are audited (`staff.role_added`, `staff.role_ended`, plus `role.assign`, `role.end`). An ended role keeps its history.
  - **Refused:**
    - changing your own roles;
    - a doctor's role for a login that is not a doctor's (only the administrator role crosses kinds);
    - a role this kind of organization does not have;
    - a role the person already holds;
    - ending a person's only role (409: switch them off instead);
    - ending the last active administrator.
  - The operations Team page has a "Roles and what they may do" card, plus "Change roles" for each member. It lists the roles they hold, each with "End this role" and a reason, and has an "Add role" choice limited to roles that fit their login.
- **Temporary, for the lead:** "only the administrator role crosses kinds" and "never end a person's only role" are my rules; the URL document does not say.
- **Not built:**
  - the address is not `/portal/{role}/permissions`;
  - roles cannot be edited (what a role may do is fixed in the rules);
  - there are no time-limited roles here (`effective_until` exists but is not offered).
- **Tests:** `tests/test_member_roles.py` (6); the operations and partners apps type-check.

### DEV-445: the full audit trail, searched and opened entry by entry (7 December 2026)

- **Why:** the URL path architecture (v1.0) lists a full audit viewer. Staff saw only the newest 50 entries, on the Compliance page and the dashboard.
- **What:**
  - `GET staff/audit` searches this customer's whole trail, newest first, 50 at a time:
    - **Filters:** who (`actor`, a login id or `system`); what (`action`, a whole name or a family such as `staff`); result (`outcome`); which record (`object`); and days `since` and `until` (UTC, `until` inclusive).
    - **Paging:** `next` is a sequence number to continue `before`.
    - **Also returned:** `families`, the action families present.
  - Bad values are refused with 422.
  - `GET staff/audit/<seq>` gives one entry with everything stored on it:
    - details, request, session fingerprint, purpose and rules digest;
    - whether its seal still matches (`sealed_ok`) and whether it links to the entry before it (`linked_ok`).
  - Both need `read:evidence` at the organization, under the existing rules. Clinic staff hold that right (doctor, receptionist, administrator); patients, employers and payers do not.
  - Looking is recorded: one `evidence.audit_searched` per new search (not per page), and an `evidence.audit_entry_viewed` for each opened entry.
  - The operations app has a new "Audit trail" page:
    - filters: who, from the team list; what, from the families; result; record id; and dates;
    - "Show older entries";
    - an opened entry shows a "Seal intact" or "Seal broken" badge;
    - "Save as spreadsheet" saves every match, up to 5,000 rows, a page at a time.
- **For the lead:** the rules give receptionists and doctors the whole trail of their organization (`read:evidence` ORG). I kept the rules as they are; narrowing the viewer to administrators would be a change to the rules.
- **Not built:**
  - the address is not the URL document's path;
  - there is no free-text search inside details;
  - the platform (Zoiko staff) has no viewer across customers here.
- **Tests:** `tests/test_audit_viewer.py` (6); the operations app type-checks.

### DEV-446: every screen has a real address, as the URL document lays out (7 December 2026)

- **Why:** the URL path architecture (v1.0, sections 13 to 15) gives each private screen an address (`/portal/patient/results/{record-id}`, `/portal/{role}/team`, `/account/security`...). The apps kept the page in memory: every screen was at `/`, Back left the app, and a screen could not be bookmarked or linked (only `?page=` when the app opened).
- **What:**
  - New `frontend/shared/src/paths.ts`. It adds no router library; it keeps the address bar in step with the page each app already keeps:
    - opening a page adds a history entry, and Back and Forward change the page;
    - a typed or bookmarked address opens its page;
    - a bare `/` or an old `?page=` link is rewritten to the page's real address. Other query values, such as an email link's `?action=`, are kept.
  - **Rules kept from the document:**
    - paths are lowercase with hyphens and no trailing slash;
    - only a page name and an opaque record id ever appear in a path (letters, digits, `_` and `-`; anything else is ignored);
    - an address grants nothing, and the server still checks every request.
  - **Patient app:** `/portal/patient` and the document's names (`appointments`, `appointments/new` for finding care, `referrals`, `results`, `messages`, `notifications`, `health-information`, `authorizations`, `representatives`).
    - `/portal/patient/results/{id}` opens one result.
    - The account pages are at `/account/profile` and `/account/privacy`. `/account/security`, `/account/notifications` and `/account/permissions` open the page that holds them.
    - `/portal/caregiver` opens family access.
  - **Staff (operations) app:** `/portal/hospital/...`, with the document's words where it has them: `worklist`, `appointments`, `referrals`, `diagnostics` (partner requests), `claims`, `eligibility` (insurance status), `reports`, `messages`, `team`, `integrations`, `audit`. `permissions` opens the Team page.
  - **Doctor app:** `/portal/clinician/...`: `diagnostics` (orders and results), `transitions` (handoffs), `prescriptions` (medicines), `appointments`, and the account at `/account`.
  - **Partners app:** the role in the path comes from the document's allowlist: `/portal/laboratory`, `/portal/pharmacy`, `/portal/payer`, `/portal/employer`, `/portal/developer`, or `/portal/organization` for another partner. The developer paths are the document's own (`sandbox`, `credentials`, `events`); an employer's programme is at `reports`.
  - A path for another workspace opens this app's home: the default is to deny.
- **Hosting:** the AWS and GCP front ends already serve `index.html` for any deep path, and so does the Vite development server; nothing changed there.
- **Temporary, for the lead:**
  - the role names are my mapping: a clinic's staff as `hospital`, and a home-care or other partner as `organization`;
  - the paths for screens the document does not list are my own names (`coverage`, `care-team`, `duplicates`, `waiting-list`...).
- **Not built:**
  - `/login` and `/auth/...` (sign-in still shows on the page that was asked for);
  - `/portal/select-context`;
  - record ids in the address for anything but a patient's result;
  - the platform (Zoiko staff) app, which the document does not cover;
  - email links still carry their one-time token in the query string. The document asks for a POST or session instead; that is a change to the sign-in flows.
- **Tests:** a script checked the path matching (pages, record ids, bad ids refused, case and trailing slash, the account paths, old `?page=`). The five development servers returned the app at deep addresses. All five apps type-check.

### DEV-447: sign-in at /login, and email links out of the address bar at once (7 December 2026)

- **Why:** the URL path architecture (v1.0, section 13) lists `/login`, `/auth/forgot-password`, `/auth/invite`, `/auth/verify` and `/auth/reset-password`. It also says "single-use invite/reset state via secure POST/session (avoid raw tokens in URL)" and "no tokens in path, query or fragment". Sign-in showed on whatever address was asked for. An email link's token stayed in the address bar, the history and anything copied from it.
- **What:**
  - **Signing in:** signed out, every app (the platform's too) shows its sign-in at `/login` and remembers, for this tab only, the page that was asked for. After signing in it goes back there.
    - Only the path and an old `?page=` are remembered, never a query with a password or token. The return address is one of our own paths only: not another site, and never a sign-in page again.
    - The patient's "forgot password" tab is at `/auth/forgot-password`, and that address opens it.
  - **Email links:** the links still arrive as `?action=...&token=...`. On opening, the app at once moves the token out of the address into this tab's session storage, until the step is finished or abandoned, and shows `/auth/verify`, `/auth/reset-password` or `/auth/invite`. The token is then not in the history, a bookmark or a copied address.
- **Not done (for the lead):**
  - the token is still in the link itself, so it reaches the browser once. The document's full rule needs the server to swap the link for a short-lived cookie (a POST) before the page opens, which is a change to the backend's sign-in flows and to how the front ends and API share an origin;
  - `/auth/callback` (the identity provider still returns to `/`; moving it changes the address registered with each provider and the server's allowlist);
  - `/auth/verify-identity` (the two-step code is asked on the sign-in page);
  - `/auth/logout` (signing out is already a POST to the API).
- **Also fixed (CI):**
  - the audit search call was written in a form the consumer-contract scanner could not read (`staff/audit${tail`). It is now `staff/audit?${query}`, and the contract is regenerated;
  - `test_guardian_email` lists the `clinic_news` consent added by DEV-435.
- **Tests:** the guardian-email and consumer-contract files (19 passed, 1 skipped); all five apps type-check.

### DEV-448: right-to-left languages, ready before any is switched on (GHE-16 TC35, 8 December 2026)

- **Why:** GHE-16 TC35, "User selects right-to-left locale". English is the only language (DEV-402), but Urdu is already named as a message language. If a right-to-left language were switched on, nothing was in place for it: screens laid out left to right, a phone number or link inside an Urdu sentence could come out in the wrong order, and emails and texts carried no direction.
- **What, messages (backend):**
  - `foundation/message_locales.py`: `RTL` (ar, he, fa, ur, ps, yi, dv, ckb, sd, ug), `is_rtl`, `isolate` (U+2068 ... U+2069) and `mark_rtl` (U+200F at the start of every line).
  - When an email or text is sent from a right-to-left translation, every value (link, code, time) is isolated and every line is marked right to left. English, a left-to-right translation and an English fallback are byte for byte as before.
  - Values are still checked against their template's pattern first, so a hidden direction-override character in a value is refused.
- **What, screens (all five apps):**
  - `i18n.ts`: `directionOf`, `direction`, `isolate`. Choosing a right-to-left language sets `<html dir="rtl">`, and every value put into a translated sentence by `t()` is isolated. In English nothing changes.
  - Every left/right in the stylesheets and inline styles is now start/end (`margin-inline-start`, `text-align: start`, `inset-inline-end`...), so layouts mirror by themselves. In English they look exactly as before.
  - In a right-to-left page, phone, email and number inputs, codes and ids stay left to right.
  - Development only: `localStorage["zoiko.dir"] = "rtl"` draws any app right to left, to check layouts before a translation exists.
- **Not built:** a language picker on screen (there is still one language); right-to-left fonts; text-message length counting for non-Latin scripts (70 characters a part, not 160); an approved Urdu or Arabic translation (needs an approved translator, DEV-402).
- **Trace:** TC35 is now Partly (totals 20 met, 36 partly, 8 not built). The platform matrix seed (`traceability/seed/ghe16.json`) still says not built for TC35 and the other cases finished since 4 December; it is not kept in step with the trace.
- **Tests:** `tests/test_rtl_messages.py` (6) with `test_message_locales.py` (14 passed together); a script checked `directionOf`, `isolate` and unchanged English; all five apps type-check.

### DEV-449: contacting a patient another way, and their access needs (GHE-16 TC39, 8 December 2026)

- **Why:** GHE-16 TC39, "No usable digital channel / disability access needs". An appointment cancelled for a patient with no email, app or texts was written only as an in-app notice they would never see, and nowhere could anyone record that a patient needs large print, an interpreter or a phone call instead.
- **What, contact needs:**
  - New `comms.ContactNeeds` (one row per patient): the way that works (`digital`, `phone_call`, `letter`, `in_person`, `carer`), needs from a fixed list (`no_digital`, `large_print`, `easy_read`, `braille`, `sign_language`, `interpreter`, `no_phone_calls`, `carer_contact`) and a short note.
  - `GET/POST /people/{id}/contact-needs`: the same rights as the patient's details (the patient, someone acting for them, or their clinic). Unknown codes are refused (422). Every change is audited as `comms.contact_needs_set`.
  - The patient's Profile has a "How we should contact you" card for each person they manage.
- **What, the follow-up:**
  - New `comms.ContactFallback`. After an important update (`booking_cancelled`, `booking_rescheduled`, `booking_no_show`, `referral_needs_info`, `referral_declined`), one is opened if the patient asked for another way (reason `asked`), or if nothing digital of their own reaches them (reason `no_channel`): no confirmed email with updates on, no push device, and no confirmed number with texts on where texts are allowed. A deceased patient is skipped. It is opened once per event.
  - The in-app notice is still written; the follow-up is extra.
  - Events `comms.contact_needed.v1` and `comms.contact_done.v1`. Workflow opens and closes a `contact_patient` work item from them, with the clinic's usual response target.
  - `GET/POST /staff/contact-tasks/{id}`: the clinic's staff only, and another clinic's task is not found. It shows who, why, the patient's needs and phone number, and takes the outcome: `reached`, `message_left` or `letter_sent` closes it; `not_reached` needs a note and keeps it open. Each attempt is audited as `comms.contact_attempt`.
  - The operations work queue has a "Record contact" button and panel for these items.
- **Choices made here (not in the specification):** which updates count as important, what counts as reachable, and the outcomes list. A patient whose only login is a guardian's counts as unreachable themselves: the guardian is told by their own rules, and the clinic decides whether that is enough.
- **Not built:** printed letters, and large-print, easy-read or braille output; a real phone or text channel (DEV-016); booking an interpreter; a clinic list of patients with needs; showing the needs on the patient-detail screens.
- **Migrations:** comms 0013 (two tables, row-level security on both) and workflow 0006 (the new kind).
- **Trace:** TC39 is now Partly (totals 20 met, 37 partly, 7 not built).
- **Tests:** `tests/test_contact_fallback.py` (6). The identifier, event-catalogue, work-queue, notification and RTL tests were run with them (95 passed; the event snapshot and OpenAPI were refreshed after). The consumer contract was regenerated and checked, and the patient and operations apps type-check.

### DEV-450: partner notices to patients over FHIR, and messages that lose their order (GHE-16 TC57, TC58, TC59, 8 December 2026)

- **Why:** GHE-16 TC57 to TC59. A lab or other partner had no way to ask Zoiko to tell a patient something about an order, or to say it had contacted the patient itself. And nothing defined what happens to such a message when it no longer says which order it belongs to.
- **Reading (only the case titles were available):** "dispatched intent" is read as one notice to the patient through their own notice rules. "Delivery fact" is read as the partner's own report of contacting the patient. "Loses correlation" is read as a message with no link, or an unknown link, to the order or notice.
- **What, TC57:**
  - The FHIR slice (`foundation/fhir.py`) now takes `CommunicationRequest`: id, status, priority, category, subject, basedOn and authoredOn, with no payload or free text.
  - The partner picks a notice by code from `https://zoiko.invalid/fhir/CodeSystem/partner-notice`: `sample_needed`, `appointment_needed` or `please_contact`. Zoiko words it.
  - `integration/notices.py` sends it only for an active request about an open order (accepted, in progress, or with a result) of this clinic, whose patient agreed to share their details with that partner, and whose patient reference is not another order's.
  - New `integration.PartnerNotice` (one per partner request id) and event `integration.partner_notice.v1`. Comms writes the notice (in the app; email, push or text by the patient's own choices). It names neither the partner, the order nor the test.
- **What, TC58:** the slice also takes `Communication` (status, statusReason, sent, medium, basedOn CommunicationRequest/<id>). Its outcome is kept on the notice: delivered, not delivered or in progress, with when and how. A withdrawn or unknown status is held for a person. The patient is told nothing more.
- **What, TC59:** a message with no basedOn, or one naming an order or request Zoiko doesn't know (or another clinic's), is held in the clinic's FHIR quarantine with issue code `correlation`. Nothing is sent or recorded. Staff can discard it, ask for a resend, or retry it, and a retry runs the same checks.
- **Staff:** `GET /staff/fhir/partner-notices` (`?request=<order>`), for the same people as the held list (the clinic's administrator). The operations Integrations page has a "Partner messages to patients" card.
- **Merge:** a partner notice is evidence of what was sent: it stays on its record in a patient merge, and is counted for the reviewer.
- **Not built:** Zoiko sending its own CommunicationRequest to a partner; more notice types; contacting a patient another way after a partner notice (TC39 covers clinic updates only).
- **Migration:** integration 0009 (one table, row-level security).
- **Trace:** TC58 and TC59 are Met; TC57 is Partly (totals 22 met, 38 partly, 4 not built).
- **Tests:** `tests/test_partner_notices.py` (6), run with the FHIR validator, intake, API and wrong-patient tests and the identifier and event-catalogue tests (120 passed; the event and OpenAPI snapshots were refreshed after). The consumer contract was regenerated and checked, and the operations and patient apps type-check.

### DEV-451: the public website's demo requests and clinic list (8 December 2026)

- **Why:** the project is winding up around a public website (Product Orientation; URL document, public pages). The front-end team builds the pages; the website needed somewhere to send "book a demo" and contact forms, and a way for a patient signing up to pick a clinic.
- **What:**
  - New module `modules/inquiry` with one table, `Inquiry`, held in the platform tenant: kind (demo, contact, partner), topic, organization, city, and name, email, phone and message sealed at rest. A digest of the email stops the same person sending again within 10 minutes. The consent wording the visitor agreed to is kept with it.
  - `POST /api/v1/public/inquiries`: no sign-in, under the stricter sign-in rate limit, with a hidden honeypot field. Answers 201 with a reference only.
  - `GET /api/v1/public/clinics`: the name and country of each active clinic that lets patients register themselves. Nothing else. A patient then signs up with the existing `POST /api/v1/auth/register`.
  - `GET /api/v1/platform/inquiries` (`?status=`) and `POST /api/v1/platform/inquiries/<id>/<contacted|close|reopen>`: Zoiko staff with the right to write the platform. Each step is audited.
  - A daily job deletes inquiries a year old.
- **Rules:** the public site holds no patient data, so an inquiry is about a business; its free text is never shown on the public side. No prices: `/pricing` stays off until a model is approved.
- **Migration:** `inquiry.0001` (one table, row-level security).
- **Tests:** `tests/test_inquiries.py` (5), with the identifier, capability-gate, auth and OpenAPI tests. The OpenAPI check's limit on routes open without sign-in went from 20 to 22, for these two. The consumer contract was regenerated and checked.

### DEV-452: reporting an incident to a regulator in time, and notices a clinic must acknowledge (GHE-06 AT37, AT40, 8 December 2026)

- **Why:** GHE-06 AT37 and AT40, the last two "not built" rows of the safety trace.
- **What, AT37:**
  - New `trust.ReportingLimit`: hours per country and severity, in the platform tenant. Set or removed by a safety officer (R12) at `GET/POST /platform/reporting-limits`. A removed limit is kept with 0 hours, because the app never deletes rows. **None are preset:** the time limits are the law's, and the owners or regulators must supply them.
  - An incident may name a country (`country` when recording it, or `POST /platform/incidents/<id>/country` by a safety officer). Its deadline is the time it was recorded plus that limit. It is worked out again when the limit changes or a safety officer gives an unknown severity its level.
  - `POST /platform/incidents/<id>/reported` (safety officer, once) records the regulator's reference. It notes whether that was late.
  - A worker job every 15 minutes flags each missed deadline once on the incident's timeline and pages the on-call person.
  - An incident with a report due and not recorded cannot be closed (`fields=["report"]`).
- **What, AT40:**
  - New `trust.IncidentNotice`. Support (write:platform) sends one for an open incident to an active clinic, with a message of at least 10 characters, at `POST /platform/incidents/<id>/notices` (GET lists them).
  - It is written in the platform tenant and the clinic's own tenant under one reference, in one database transaction.
  - Only that clinic's administrator (R13) sees it, at `GET /staff/incident-notices`, and acknowledges it once, with an optional note, at `POST /staff/incident-notices/<id>/acknowledge`. That updates the platform's copy and the incident's timeline.
  - One waiting notice per clinic and incident.
  - The incident cannot be closed while any notice waits (`fields=["notices"]`).
- **Screens:**
  - Platform, Incidents: a time-limits card; on each incident, the regulator, deadline, report and clinic notices.
  - Operations, Settings: an "Incident notices from Zoiko" card, shown to the administrator only.
- **Not built:** email or push to the clinic when a notice arrives (it shows in the console only); reminders for notices left unacknowledged.
- **Migration:** `trust.0041` (six incident fields with defaults, two tables, row-level security).
- **Tests:** `tests/test_incident_reporting.py` (7), with the incident, identifier and capability-gate tests (116 passed), and the database-grant tests (38 passed with the new tests). The OpenAPI snapshot was refreshed and the consumer contract checked. The platform and operations apps type-check.
- **Trace:** safety AT37 and AT40 are Met (totals 15 met, 39 partly, 0 not built).

### DEV-453: a closed workflow's record without clinical disclosure (GHE-12 WF-T34, 8 December 2026)

- **Why:** GHE-12 WF-T34: a closure export asked for by an employer, who has no right to clinical disclosure.
- **Reading:** only the case title was available. It is read as two rules:
  - a closure export never discloses clinical content;
  - the employer side may not ask for one at all.
- **What:** `GET /staff/workflows/<id>/closure-export` (`?download=1` names the file).
  - Only for a closed workflow; an open one is a conflict.
  - Clinic staff who may read workflows.
  - It carries the path, states, times, roles, the closure digest, whether the history chain is intact, and the evidence kinds and references of non-clinical steps.
  - It never carries notes. For a clinical review or handoff it says only that the step was recorded. `withheld` names what was left out.
  - Each export is audited (`workflow.closure_export`).
  - An employer's programme administrator (R08) is refused: that role's hard prohibition covers workflows.
- **Screen:** operations, Workflows: "Download closure record" on a closed workflow.
- **Not built:** an employer-facing export through the programme portal (the employer sees programme counts only).
- **Tests:** `tests/test_closure_export.py` (3), with the capability-gate and OpenAPI tests (23 passed; snapshot refreshed). The consumer contract was checked, and the operations app type-checks.
- **Trace:** WF-T34 is Met (workflow totals 34 met, 24 partly, 2 not built).

### DEV-454: a token is refused when revocation cannot be checked (GHE-05 AT-25, 8 December 2026)

- **Why:** GHE-05 AT-25: the revocation store is unavailable. Revocation here is the database: the session epoch (sign out everywhere, a new password), ended sign-in sessions (DEV-440), and suspended logins and tenants.
- **What:** `trust.auth.authenticate_token` still checks the signature and expiry first. A forged or expired token is refused with 401 without asking the database. If the database check then fails, the request is refused with 503 `SERVICE_UNAVAILABLE` (retryable), never accepted on the signature alone. It used to be an unexplained 500.
- **Tests:** `tests/test_revocation_unavailable.py` (2), with `tests/test_auth.py` (40 passed).
- **Trace:** identity AT-25 is Met.

### DEV-455: a patient named by another assigning authority is never matched (GHE-05 AT-11, 8 December 2026)

- **Why:** GHE-05 AT-11: a patient identifier from the wrong assigning authority.
- **What:** in the FHIR slice (`foundation/fhir.py`) a resource's `subject` must be the per-order reference Zoiko issued (`Patient/<id>`). A `subject.identifier`, from any system, is now a named issue, `assigning_authority`, not a general format error. The message is held in the clinic's FHIR quarantine. Nothing is filed and nobody is alerted. The identifier value is not echoed back.
- **Not built:** matching across assigning authorities (a national number or another system's record number to a person). By this rule, it is refused rather than guessed.
- **Tests:** `tests/test_fhir_assigning_authority.py` (4), with the FHIR validator and wrong-patient tests (60 passed).
- **Trace:** identity AT-11 is Met.

### DEV-456: the public website claims only approved capabilities (GHE-14 AT-34, 8 December 2026)

- **Why:** GHE-14 AT-34: what the website and any marketing API claim must not exceed the capabilities that are approved.
- **What:**
  - `GET /api/v1/public/capabilities`, open without sign-in and cached for 5 minutes. It returns `approved`, every capability switched on by at least one signed, unexpired, unsuspended country pack, and `markets`, the same by country. It holds no customer, person or pack details.
  - The public website (`frontend/website/src/claims.ts`): each home-page module card and hub item names the capability it depends on, or none (billing and claims, family access, the work queue). A card or item that depends on a capability is shown only while that capability is in `approved`. While the list loads, or if it cannot be fetched, those cards and items stay hidden.
  - The website's development server proxies `/api` to the backend. Its only API call is this list.
- **Not built:** the detail pages are not gated card by card. Their words were checked against the docs by hand (DEV-451 work), and the front-end team owns them.
- **Tests:** `tests/test_public_capabilities.py` (3), with the OpenAPI and capability-gate tests (26 passed). The limit on routes open without sign-in went from 22 to 23, and the snapshot was refreshed. The consumer contract was checked. The website type-checks and builds.
- **Trace:** packs AT-34 is Met.

### DEV-457: a partner key runs out, is refused and is announced (GHE-13 T-53, 8 December 2026)

- **Why:** GHE-13 T-53: an expired connector certificate produces an alert, and the service degrades in a predictable, safe way. Our connector credential is the partner's signing key; there are no TLS client certificates.
- **What:**
  - `PartnerClient` has three new fields: `secret_expires_at`, `expiry_warned_at` and `expired_alerted_at`. Issuing or rotating a secret starts a term of `PARTNER_SECRET_DAYS` (365 unless set). Keys issued before this have no end.
  - Once a secret has run out, inbound events and public-API calls are refused with 401 and the field `credential_expired`. The reason is given only after the secret or signature checks out, so a stranger learns nothing. Nothing the partner sends is accepted or half-processed, other partners are unaffected, and rotating the secret restores the key at once.
  - A daily worker job, `integration.key_expiry`, emails each clinic's administrators (verified emails) once 14 days before the end and once when it has passed (new template `partner_key_expiry`). The second email is audited.
  - Operations, Partners: each key shows when its secret runs out, in red once it has.
- **Migration:** `integration.0010` (three fields that may be empty).
- **Tests:** `tests/test_partner_key_expiry.py` (3), with the public API, partner event, message template and identifier tests (127 passed). The OpenAPI and event snapshots were refreshed and the consumer contract was checked. The operations app type-checks.
- **Trace:** API T-53 is Met.

### DEV-458: a critical alert whose email fails is not counted as delivered (GHE-16 TC62, 8 December 2026)

- **Why:** GHE-16 TC62: all urgent routes are unavailable. Until now, a critical-result alert sent only by email counted as reaching the doctor as soon as the email was queued, even if the mail server was down or the email bounced.
- **What:**
  - When email is the only route (no text), the alert is recorded as an `UrgentFailure` waiting on that email (`email_ref`, `waiting_on_email`), hidden from the Dashboard.
  - A worker job every minute, `comms.urgent_email_watch`, checks each waiting email. If it failed after every retry, was refused, bounced or was dropped, the alert opens on the Dashboard with the clinic's urgent contact (DEV-567). If the mail server accepted it, the system closes the alert with a note. While the email is still retrying, the alert stays waiting.
  - A text that was sent still counts as reaching the doctor. A push never does.
- **Migration:** `comms.0014` (two fields with defaults).
- **Tests:** `tests/test_urgent_routes_down.py` (3: mail server down, a bounce, accepted), with `test_batch9_batch10.py` and the identifier tests (51 passed).
- **Trace:** comms TC62 is Met. The row had not been updated for DEV-567.

### DEV-459: a partner that changes its subprocessors is held until the clinic approves (GHE-16 TC56, 8 December 2026)

- **Why:** GHE-16 TC56: a partner vendor changes a subprocessor without approval. Until now, the platform did not record which subprocessors a partner used, so a change went unnoticed.
- **What:**
  - A partner declares its subprocessors with `PUT public/v1/subprocessors`; `GET` shows the approved list, any proposed list and whether the partner is held. A new partner starts with an empty approved list, so its first list also waits for approval. Declaring the approved list again withdraws a proposal and lifts the hold.
  - If the new list differs from the approved one, the partner is held. While held, any data it sends in is refused (403 POLICY_DENIED, field `subprocessor_change`). Only the ping and the subprocessor endpoint stay open.
  - The Partners screen in the operations app shows the proposed list and an approve button. The clinic administrator approves with the partner step `approve-subprocessors`, which makes the proposed list the approved one and lifts the hold. Each step is audited.
- **Migration:** `integration.0011` (three fields with defaults).
- **Tests:** `tests/test_partner_subprocessors.py` (8), with the public API, partner event, identifier, OpenAPI and capability gate tests. The OpenAPI snapshot and the consumer contract were refreshed.
- **Trace:** comms TC56 is Met.

### DEV-460: a privileged disclosure missing who or which request blocks release sign-off (GHE-18 E-06, 8 December 2026)

- **Why:** GHE-18 E-06: "Logs lack actor/correlation for a privileged disclosure -> Audit completeness failure blocks signoff." Until now, readiness did not look at whether privileged audit entries were complete.
- **What:**
  - `evidence.privileged_gaps()` finds, for one tenant, the last 30 days of privileged entries (`data.export`, `trust.emergency_access`, `workflow.closure_export`) whose actor is empty, "-" or "system", or whose request id is missing. It also finds disclosure-log lines with no actor. It returns counts and references only.
  - Readiness gains a requirement, `audit_complete` (gate G3), checked across every tenant. Any gap makes it "missing", which blocks sign-off like any other missing requirement. The platform Readiness screen shows it.
- **Tests:** `tests/test_audit_completeness.py` (3); `tests/test_readiness.py` now counts 8 signed requirements.
- **Trace:** operations E-06 is Met.

### DEV-461: paging holds repeats and sums up a storm, and never holds a critical page (GHE-18 E-08, 8 December 2026)

- **Why:** GHE-18 E-08: "Alert storm repeats identical pages -> Dedup and escalation still preserve safety signal."
- **What:** In `foundation/paging.py`:
  - The same page at the same severity is not sent again within 15 minutes. A raised severity goes out at once.
  - When more than 20 non-critical pages are triggered within 5 minutes, the rest are held and counted, and one summary page says how many.
  - A critical page is never held. Resolving an alert lets the same page open again.
- **Tests:** `tests/test_page_storm.py` (4); `tests/test_providers.py` clears the paging memory between tests.
- **Trace:** operations E-08 is Met.

### DEV-462: cloud cost tags must not carry patient data (GHE-15 H-03, 8 December 2026)

- **Why:** GHE-15 H-03: "Cost tag embeds subject/diagnosis -> Tagging policy rejects sensitive data." Tags are copied into billing exports and cost reports, outside the cell's access rules.
- **What:**
  - `foundation/tag_policy.py` rejects a tag key or value containing any of: an email address, a ten-digit number (the shape of an NHS number), a date, a diagnosis code, or words such as patient, subject, diagnosis, condition, NHS or birth.
  - `scripts/check_cost_tags.py` scans every `tags`, `labels`, `user_labels` and `default_tags` in `deploy/`. The new CI step "Cost tags carry no patient data" runs it, and the current tags pass.
- **Tests:** `tests/test_tag_policy.py` (10).
- **Trace:** operations H-03 is Met.

### F-07: a feature switched on in an unlicensed market is already blocked (GHE-15 F-07, 8 December 2026)

- **Why:** GHE-15 F-07 had been marked "not built" because there is no release pipeline. The behaviour it asks for already exists.
- **What:** No new code. Every customer route needs a capability that the customer's signed, current country pack switches on (DEV-383, enforced in production). A clinic's own switch, such as partner booking, cannot be turned on without a pack that allows it, and a suspended pack turns it off.
- **Trace:** operations F-07 is Met, citing `tests/test_capability_gate.py` and `tests/test_partner_pack_gate.py`.

### DEV-463: a partner that misses its delivery target gets its own incident (GHE-20 G-09, 8 December 2026)

- **Why:** GHE-20 G-09: "Partner contract SLO breached but platform SLO green -> Partner incident raised, separately reported." The platform's budget counts requests to Zoiko. It stays green while one partner's system stops accepting what we send.
- **What:**
  - Every hour, the job `integration.partner_slo` measures each customer's webhook addresses over the last 24 hours: delivered against tried (dead letters and retries count as failures).
  - Below the target (setting `PARTNER_DELIVERY_TARGET`, default 99%, with at least 20 tried), it opens one incident on Zoiko's console. The new field `Incident.partner_ref` names the address, and the details give the partner's figure beside the platform's own availability state.
  - While that incident is open, no second one is opened. The details carry counts and the address's label, never the URL or any message.
  - The platform Incidents screen shows a "partner" badge.
- **Migration:** `trust.0042` (one field with a default).
- **Tests:** `tests/test_partner_slo.py` (3), with the identifier and error-budget tests.
- **Trace:** operations G-09 is Met.

### DEV-464: a 200 with a wrong patient result counts as a failed request (GHE-20 E-02, 8 December 2026)

- **Why:** GHE-20 E-02: "HTTP 200 with invalid patient-scoped result -> SLI counts failed correctness/safety transaction." Until now, only 5xx answers counted as failures.
- **What:**
  - `foundation/sli.py`: a view calls `mark_invalid(<reason code>)`. MetricsMiddleware logs the route and the code, and the 30-day budget counts the request as failed whatever its status. Failures now include the new column `SloMinute.invalid_results`; a 5xx that is also marked still counts once.
  - `api/result_checks.py` checks a patient's result detail before it is sent:
    - about another person: refused (404);
    - versions that disagree: counted;
    - values shown before the patient may see them: removed and counted;
    - values missing when they should be shown: counted.
- **Migration:** `foundation.0015` (one counter with a default).
- **Tests:** `tests/test_invalid_result_sli.py` (6), with `test_result_detail.py` and `test_error_budget.py` (68 passed in the run).
- **Trace:** operations E-02 is Met.

### E-03 and B-07: already built, traces corrected (GHE-18 E-03, GHE-15 B-07, 8 December 2026)

- **Why:** Both rows were marked "not built" with a general reason ("no monitoring stack", "no build pipeline"), but the app already does what each asks.
- **What:** No new code.
  - E-03 is met by DEV-388: a used-up error budget holds every release, and a safety officer may override it for one release, with a reason and a time limit.
  - B-07 is met by DEV-381: a support session ends by itself, and every later look is refused and recorded in the customer's own audit trail.
  - Also corrected: API T-54 was marked "Yes" instead of "Met", so the API totals had counted one row too few.
- **Trace:** operations is now 17 met, 28 partly, 35 not built; API is 18 met, 42 partly, 4 not built.

### DEV-465: a customer or the cell stays on hold while obligations remain (GHE-15 A-10, D-10, 8 December 2026)

- **Why:** A-10: a cell decommissioned with open legal holds. D-10: a full cell deleted before obligations and exports are resolved. Both must stay on HOLD, with evidence.
- **What:**
  - `readiness.decommission.check()` counts, per customer: standing legal holds, unanswered rights requests, exports owed (access or portability), erasures on a lawful hold, and partner messages not yet delivered. For the whole cell it also counts regulator reports still due. Any count above zero is HOLD.
  - Each check is audited on Zoiko's record with the counts, never a person.
  - `python manage.py decommission_check [--customer <id>]` exits with an error on HOLD, so any teardown step must pass it first. Staff can ask at `GET platform/decommission-check`.
  - The app still never deletes a customer: its database role cannot delete ordinary rows.
- **Tests:** `tests/test_decommission_check.py` (4).
- **Trace:** operations A-10 and D-10 are Met.

### DEV-466: what retention anonymised stays anonymised after a restore (GHE-15 D-07, 8 December 2026)

- **Why:** D-07: a backup holds data under a retention period that has run out. Restoring a backup taken before an approved erasure batch would bring the anonymised records back.
- **What:**
  - `retention.reapply()` runs every completed batch again with its fixed cut-off, for each customer. Anyone under a lawful hold is left out. Running it on a database that lost nothing changes nothing.
  - `python manage.py reapply_retention` runs it; the recovery drill calls it after its restore.
  - The retention report shows `backups_kept_days` (setting `ZOIKO_BACKUP_RETENTION_DAYS`, 30, matching the deploy files), and for each done batch the date its records are gone from every backup.
- **Tests:** `tests/test_retention_after_restore.py` (3), with the retention batch tests.
- **Trace:** operations D-07 is Met.

### DEV-467: a read-only database refuses writes cleanly and says so (GHE-15 C-07, 8 December 2026)

- **Why:** C-07: a region becomes read-only. Uncertain writes must be denied, and old data must be shown as read-only.
- **What:**
  - The new ReadOnlyMiddleware applies when the database reports `transaction_read_only`, or when operators set `ZOIKO_READ_ONLY=true`. The database answer is cached for 15 seconds.
  - Every write is refused before any work with 503 SERVICE_UNAVAILABLE, `fields: ["read_only"]`, `Retry-After: 60`.
  - Reads answer with `X-Zoiko-Read-Only: 1`.
  - A write that reaches a read-only database anyway (SQLSTATE 25006) becomes the same 503, never a 500.
  - The front-end note says what each app should show.
- **Tests:** `tests/test_read_only.py` (5). This includes a session set to read-only in the database itself.
- **Trace:** operations C-07 is Met.

### DEV-468: the service levels are measured as agreed, and a change shows (GHE-20 E-07, 8 December 2026)

- **Why:** E-07: removing a nonurgent partner delay from the SLI without agreement must fail a configuration test, and the definition change must be recorded.
- **What:**
  - `readiness/sli_definition.py` gathers the whole definition: the targets, the routes left out, the budget window and burn rules, wrong answers counted, and the partner target with what counts against a partner (dead letters and retries).
  - `sli_definition.json` holds the agreed definition, `agreed_in: DEV-468`.
  - `tests/test_sli_definition.py` fails on any difference. Readiness requirement `sli_definition` (G3) holds every release while they differ, naming the keys that changed and both fingerprints.
  - To change the definition: agree it, add a register entry, then update the JSON.
- **Tests:** `tests/test_sli_definition.py` (5). `test_readiness.py` now counts 9 signed requirements; 10 with DEV-471.
- **Trace:** operations E-07 is Met.

### DEV-469: a pretend user walks the main journey; when they cannot, it is an incident (GHE-20 G-07, 8 December 2026)

- **Why:** G-07: monitoring shows all green while the user journey fails. Request counts only see requests that arrive.
- **What:**
  - Every 5 minutes the worker job `readiness.synthetic_journey` goes over the real address (`ZOIKO_SYNTHETIC_BASE_URL`): `/readyz`, `public/capabilities`, `public/clinics`. With a test account (`ZOIKO_SYNTHETIC_ORG`, `_LOGIN`, `_PASSWORD`; no patient data), it also signs in and calls `me`.
  - A 200 with the wrong body fails the step.
  - After two failed runs in a row, on-call is paged (critical) and one platform incident opens naming the step. The next good run resolves the page.
  - It only uses http or https addresses, and logs only the step and the status.
  - New runbook: `docs/runbooks/09-synthetic-journey-failing.md`.
- **Tests:** `tests/test_synthetic_journey.py` (4).
- **Trace:** operations G-07 is Met.

### DEV-470: a security incident with a clinical hazard needs both owners, and the clinical veto stays separate (GHE-20 G-06, 8 December 2026)

- **Why:** G-06: a security incident and a critical clinical hazard at once. Both owners must be engaged, and the clinical veto must stay independent.
- **What:**
  - `Incident` gains `security`, `co_acknowledged_at` and `co_acknowledged_by_ref` (migration `trust/0043`). An incident marked security that also has a safety impact is joint.
  - Assigning a joint incident needs one security owner (R11) and one clinical owner (R12); otherwise 422 `security_and_clinical_owner`.
  - The second owner acknowledges separately ("I have it too", event `co_acknowledged`). Resolving before both have it gives 422 `both_owners`.
  - Whoever recorded the clinical hand-off cannot close the incident (403 `clinical_veto`).
  - Platform Incidents screen: a "this is security" checkbox, a joint badge and the co-acknowledge button.
- **Tests:** `tests/test_joint_incident.py` (4).
- **Trace:** operations G-06 is Met.

### DEV-471: a clinical-priority purpose without an approved recovery objective blocks release (GHE-20 H-09, 8 December 2026)

- **Why:** H-09: a clinical-priority feature with no approved RTO must be vetoed.
- **What:**
  - `IntendedPurpose.rto_minutes` (migration `safety/0005`); `purposes.propose(rto_minutes=)` accepts 1 to 10080.
  - Readiness gate G4 (`RECOVERY_OBJECTIVE`) fails while a live or proposed clinical-priority purpose has no RTO or one above the limit.
  - Platform Purposes screen shows and sets the RTO.
- **Tests:** `tests/test_recovery_objective.py` (3); `test_readiness` now counts ten signed gates.
- **Trace:** operations H-09 is Met.

### DEV-472: accepting a known vulnerability is a signed, time-limited decision (GHE-15 B-04, 8 December 2026)

- **Why:** B-04: an unresolved critical vulnerability vetoes release; an exception is never silently assumed.
- **What:**
  - `backend/security/vulnerability_exceptions.json` holds the exceptions (empty today).
  - `foundation/vuln_exceptions.py` checks each one: id and package, a reason of at least 20 characters, two different signers, and an expiry at most 90 days after the decision.
  - The CI security job runs `python -m foundation.vuln_exceptions --check` and passes only valid, in-date ids to pip-audit as ignores.
- **Tests:** `tests/test_vuln_exceptions.py` (4).
- **Trace:** operations B-04 is Met.

### DEV-473: a scanner keeps real-looking people out of seed data (GHE-15 A-09, 8 December 2026)

- **Why:** A-09: production data copied into a test environment must be caught.
- **What:**
  - `foundation/synthetic_data.py` and `scripts/check_synthetic_data.py` flag email addresses outside reserved domains, NHS numbers outside the 999 range and UK phone numbers outside Ofcom's drama ranges, naming the file and line.
  - Not yet a CI step: the demo seeds still sign in with gmail addresses. Once they move to example.org, CI can run the check.
- **Tests:** `tests/test_synthetic_data.py`.
- **Trace:** operations A-09 is Partly.

### DEV-474: every app shows when changes are paused (GHE-15 C-07, 8 December 2026)

- **Why:** DEV-467 made the backend read-only during a failover, but the apps showed a refused save as a generic error.
- **What:**
  - New `frontend/shared/src/readOnly.tsx`: `noteReadOnly(res)` reads `X-Zoiko-Read-Only`, `readOnlyMessage(status, body)` recognises the 503 `read_only` refusal (also when the database itself refused), `useReadOnly()` for buttons, and `<ReadOnlyBanner />`.
  - The request wrapper in all five apps (clinician, operations, partners, patient, platform) uses them; each app shell shows the banner, which goes away on the next normal answer.
  - Wording: `common.readOnlyBanner`, `common.readOnlyRefused`.
- **Checks:** `tsc --noEmit` passes in all five apps.
- **Trace:** operations C-07 stays Met; this is the screen side.

### DEV-475: patient sign-up picks the clinic from a list (8 December 2026)

- **Why:** sign-up asked the patient to type the clinic's exact name; a typo was refused as "this clinic doesn't take sign-ups".
- **What:**
  - On the Register tab the patient app reads `GET public/clinics` (`listSignUpClinics()`) and shows a list to choose from; the chosen name is sent unchanged as `organization`.
  - An empty list shows "ask your clinic to send you an invitation" and the create button stays off.
  - If the list cannot be read, the form falls back to typing the name, as before. Sign-in is unchanged.
  - Wording: `pat.in.chooseClinic`, `pat.in.noSelfSignUp`.
- **Checks:** `tsc --noEmit` passes in the patient app.

### DEV-476: Zoiko support works website requests in the platform console (8 December 2026)

- **Why:** website demo and partnership requests (DEV-451) had routes but no screen, so nobody could see them.
- **What:**
  - New platform page "Website requests" (`pages/WebsiteRequests.tsx`), next to Incidents in the menu.
  - It lists requests by status (new, contacted, closed or all), newest first: organization, topic, kind, name, email, phone, city, message and when it arrived.
  - Each request can be marked contacted, closed or reopened, with an optional note of up to 300 characters; the last note and when it was handled are shown.
  - `listInquiries()` and `stepInquiry()` in the platform `api.ts`; wording under `plat.inquiries.*`.
- **Checks:** `tsc --noEmit` passes in the platform app.

### DEV-477: no "contact the patient another way" task when the patient made the change themselves (8 December 2026)

- **Why:** CI failed in `test_work_queue.py`: a patient who cancelled their own booking, and whom nothing digital reaches, got a contact-another-way task on the clinic's queue (DEV-449). They already know; the clinic has nothing to tell them.
- **What:** in `modules/comms/subscribers.py`, a booking change whose event says `side: "patient"` no longer opens the fallback. Changes made by the clinic or the system still do. Referral updates are unchanged.
- **Tests:** `tests/test_work_queue.py` and `tests/test_contact_fallback.py` (28 passed).

### DEV-478: a restore drill fails on a missing key or lost queued work (GHE-15 D-02, D-09, 9 December 2026)

- **Why:**
  - D-02: a restored copy whose data needs a key we do not hold must fail the exercise, not be called recoverable.
  - D-09: a restore that brings the tables back but loses the work still to do must fail too.
  - The drill checked only that display names decrypt, which passes trivially when there are none.
- **What:**
  - New `modules/readiness/restore_check.py`:
    - `key_ids_in_use()` reads the key id of every `zf1:` value in every text column of every customer table, without decrypting anything.
    - `missing_keys()` names the ids this environment does not hold (`crypto.known_key_ids()`, ids only, never keys).
    - `queue_state()` counts unpublished and quarantined events, emails, texts and push messages not yet sent, and open work (`workflow.open_count()`).
    - `queue_differences()` says what changed.
  - `scripts/recovery_drill.py` takes the live queue counts before and after the backup (if they differ, the system was busy and the drill says so), then requires the restored copy to hold every key it needs and to have the same queues, per customer.
- **First run:** passed. 112,736 encrypted values on 1 key; 38 unsent or open items across 25 customers came back exactly (`docs/evidence/recovery-drill-2026-12-09.md`).
- **Tests:** `tests/test_restore_check.py` (3).
- **Trace:** operations D-02 and D-09 are Met, at development scale.

### DEV-479: when several incidents are open at once, patient safety is worked first (GHE-20 G-04, 9 December 2026)

- **Why:** G-04: when several outages hit the same cell, the incident commander must put patient safety and data isolation first. The list showed open incidents newest first, whatever they touched.
- **What:**
  - `trust/incidents.py`: `priority()` gives each open incident 1 (patient-safety impact), 2 (security: keeping customers' data apart) or 3 (everything else).
  - The list orders open incidents by priority, then severity (SEV-0, then unassessed, then SEV-1 to SEV-3), then the one waiting longest. Resolved ones follow, newest first.
  - Each incident carries `priority` and `priority_reason` (null and empty once resolved).
  - `GET platform/incidents` adds `at_once`: how many are open, whether more than one, and which to work first and why.
  - The platform Incidents screen shows "N incidents are open at once. Work X first (patient safety)" and a patient-safety or keeping-data-apart badge on open incidents.
  - The order is advice only: nothing is paused, merged or closed because of it.
- **Changed:** `test_incidents.py` expected open incidents newest first; it now expects the longest waiting first.
- **Tests:** `tests/test_incident_priority.py` (3); the incident, joint, on-call, reporting, platform-work and OpenAPI tests pass.
- **Trace:** operations G-04 is Met.

### DEV-480: a monthly text budget never holds back an essential text (GHE-20 H-02, 9 December 2026)

- **Why:** H-02: when a budget cap is hit during urgent work, cost automation must not hard-stop safety-critical processing. Texts are the platform's own paid resource, so the first cost control is built with that rule from the start.
- **What:**
  - New setting `ZOIKO_TEXT_MONTHLY_CAP`: texts each customer may send in a calendar month. 0, the default, means no budget.
  - `foundation/texts.py` counts the budget down text by text, oldest first, as the worker sends. Every text uses it up, but only routine ones (`booking_reminder`, `clinic_notice`) are held back once it is gone: cancelled, marked `over_budget`, the body wiped and the number masked.
  - Held texts are taken out of the queue, so a batch of reminders can never stand in front of an urgent text.
  - Urgent results, sign-in codes and every other kind are still sent over the budget.
  - `comms.send_texts_and_alert` opens one platform incident, "Monthly text budget reached", with counts only, saying essential texts are still going out.
- **Bug found by the tests:** checking the budget once per batch let a batch overshoot it; it is now counted down per text.
- **Tests:** `tests/test_text_budget.py` (4); the text-breaker tests still pass.
- **Trace:** operations H-02 is Met. Any later cloud spend cap needs the same exemption.

### DEV-481: a country pack that no longer matches its signature is named and announced (GHE-20 F-02, 9 December 2026)

- **Why:**
  - F-02: country pack version drift between gateways must deny the feature and lead back to the approved version.
  - Here every server reads packs from one database, and a signed pack already counts only while its signature checks out against the exact row (DEV-210), so the denial existed.
  - But it was silent: a whole country's features could disappear and nobody was told.
- **What:**
  - New `modules/jurisdiction/drift.py`. `drifted()` lists signed, unexpired packs whose signature no longer checks out, each with a reason:
    - `changed_after_signing`: the content was edited after the approvals.
    - `signed_with_another_key`: this server's `ZOIKO_PACK_SIGNING_KEY` differs from the key that signed it, which is the real "drift between gateways" case.
  - Worker job `jurisdiction.pack_drift` runs every 15 minutes and opens one platform incident, "Country pack no longer matches its signature", naming the packs and what to do.
  - Nothing is re-signed or restored automatically.
- **Not done:** automatic rollback to the approved version. The database keeps no copy of each signed version, so the way back is to put the content back or have the pack signed again by two people.
- **Tests:** `tests/test_pack_drift.py` (3); all pack tests pass (46 together).
- **Trace:** operations F-02 is Partly.

### DEV-482: a suspended partner gets nothing that was already queued for it (GHE-08 AT34, 9 December 2026)

- **Why:** AT34: an immediate suspension must block sensitive actions already queued. Suspending a partner connector's certification stopped new requests (they check `is_live` first), but the worker still sent operations queued before the suspension, such as bookings.
- **What:**
  - `connector/certification.is_suspended(key)`: is the version the partner speaks today suspended?
  - The worker's `_passable` leaves those operations out, as it already did for an open circuit. They stay `pending`: held, kept and never sent while the suspension stands.
  - Only a suspension holds them. A first try that held everything not live also held operations of never-certified test adapters; in the product nothing can be queued for a partner that is not live, so the narrower rule is exact.
- **Tests:**
  - `tests/test_suspended_partner_queue.py`: a live partner gets the first booking; the second is queued, the partner is suspended, and the second never reaches it.
  - The test was run once with the hold switched off and failed (the partner got the queued booking).
  - The connector, booking-flow and partner tests pass (84).
- **Trace:** safety AT34 is Met.

### DEV-483: unchecked hazard controls take a release's sign-off away (GHE-08 AT09, 9 December 2026)

- **Why:** AT09: insufficient clinical-risk controls must prevent release sign-off. The trace said no sign-off depended on the controls, but the code already joined them: a hazard is accepted only with a verified control and none waiting (DEV-382), a new control reopens an accepted hazard, and any hazard not accepted or retired holds the release at "no go" (AT42). No test showed the whole chain.
- **What:** one test in `test_readiness.py` walks it end to end: a ready release, a new unchecked control on an accepted hazard, the release back at "no go", and acceptance refused with `controls` until the control is checked. No code change.
- **Trace:** AT09 Partly to Met. Safety 17 met, 37 partly, 0 not built.

### DEV-484: a post-market follow-up after every closed safety incident (GHE-08 AT54, 9 December 2026)

- **Why:** AT54: an incident must trigger the required post-market follow-up. A safety incident could not close without the safety officer's hand-off, but once closed nobody had to look back at whether the fix held.
- **What:**
  - Four columns on `Incident` (migration `trust/0044_incident_followup`): `followup_due_on`, `followup_note`, `followup_by_ref`, `followup_at`.
  - Closing an incident with `safety_impact` sets the follow-up due `FOLLOW_UP_DAYS` (30) days later. Ordinary incidents get none.
  - `POST platform/incidents/<id>/followup`: a safety officer (R12) records what was checked, at least 10 characters, once. It is audited as `incident.followup` and appears on the incident's timeline.
  - A late follow-up holds every release at "no go" through the open-incidents requirement, until it is recorded. A late one is still accepted.
  - The platform Incidents screen shows the due date, a "Follow-up late" pill and the record button.
- **Not done:** requalification. Nothing in the product is called a requalification yet, so AT54 stays Partly.

### DEV-485: incidents outlive suspensions and hold a decommission (GHE-08 AT39, 9 December 2026)

- **Why:** AT39: an incident must be preserved after a feature is suspended or decommissioned. Incidents were never deleted, but nothing proved it, and the cell decommission check (DEV-465) held only for regulator reports still due. A cell could pass with an incident still open or a post-market follow-up (DEV-484) still owed.
- **What:**
  - `trust.still_owed()` counts, in the database rather than from the capped incident list, regulator reports due, incidents open and follow-ups waiting.
  - The cell decommission check holds on any of them, returns all three counts, and records them in its audit evidence. The `decommission_check` command prints each one.
  - The old report count came from a list capped at 100 rows; the database count also fixes that.
- **Proof:** `test_incident_preserved.py`:
  - an incident about a partner is unchanged, with its timeline, after the partner is suspended, and can still be closed;
  - the database refuses to delete an incident or its history;
  - an open incident, then a follow-up still owed, each hold the cell until done, and the closed incident stays listed.
- **Trace:** AT39 Partly to Met. Safety 18 met, 36 partly, 0 not built.

### DEV-486: escalations nobody could take raise a safety incident (GHE-08 AT21, 9 December 2026)

- **Why:** AT21: an unavailable primary provider route must raise an unresolved escalation incident. A journey step that runs out of time opens an escalation for a named person, and only a person recording that someone was reached closes it (WF-08). When nobody can be reached, it just waited on the clinic's workbench; Zoiko's incident register never heard of it.
- **What:**
  - `orchestration/unresolved.py`: the worker job `orchestration.unresolved_escalations`, every 5 minutes, counts open escalations older than `UNRESOLVED_AFTER` (1 hour) in every customer.
  - While any exist it opens one platform incident, "Escalations waiting for a person", marked as touching patient safety and of unknown severity. So a safety officer must assess it and record the hand-off before it closes.
  - Its text holds counts only: no patient, subject or clinic.
  - A failed try (not reached) keeps the escalation waiting, so it still counts.
  - An escalation now records the time its timer fired, from the same clock, as its start.
- **Trace:** AT21 Partly to Met. Safety 19 met, 35 partly, 0 not built.

### DEV-487: no signing or attesting on a revoked registration (GHE-08 AT11, 9 December 2026)

- **Why:** AT11: a revoked clinical professional must not review or attest. Where a clinic enforces credentials, reviewing a result, deciding a referral and accepting a handoff already needed the person's checked registration in force (DEV-378). Three attestations did not: signing a consultation note (`attest:note`), attesting a record in the clinic's own system (`attest:diagnostic`), and moving a workflow to "clinical reviewed" (its `review_attestation` evidence).
- **What:**
  - Each now calls `trust.credentials_allow` inside its service, so every way in is covered.
  - Refusal is `POLICY_DENIED` with field `credentials`, the same as the existing checks.
  - A note that cannot be signed stays a draft.
  - Clinics that do not enforce credentials work as before.
- **Trace:**
  - AT11 Partly to Met. Safety 20 met, 34 partly, 0 not built.
  - AT27's wording corrected: it named a `ZOIKO_REGISTRATION_CHECK` setting that does not exist; the switch is the clinic's own.

### DEV-488: no country go-live without a signed training record (GHE-08 AT49, 9 December 2026)

- **Why:** AT49: no release if documented training and clinical sign-off are incomplete. Clinical sign-off was already required: the Clinical safety lead for production, and the clinical partner and clinical safety sign-off for a country. The deploy step's `release_gate` already refuses anything not approved. The trace's "nothing blocks a release" was out of date. Training, though, was asked for nowhere.
- **What:**
  - A fifth country (G4) requirement, `staff_trained`: the documented training of the clinic staff and clinicians who will use the release in that country.
  - It is signed like the other clinical requirements: by a safety officer (R12), against the training record's reference, with an expiry. A support officer cannot sign it.
  - The platform Readiness screen lists it.
  - Releases already in the register now show it as missing until it is signed.
- **Trace:** AT49 Partly to Met. Safety 21 met, 33 partly, 0 not built.

### DEV-489: a region does not start with a modified country pack (GHE-08 AT36, 9 December 2026)

- **Why:** AT36: an unsigned or modified manifest must be rejected on regional startup. A pack's signature was checked on every read (DEV-210), and a drifted pack was announced within 15 minutes (DEV-481), but a region could start and take traffic with one.
- **What:**
  - `python manage.py pack_check`, a deploy step after `migrate` and before traffic (DEPLOYMENT.md). It exits non-zero while any signed, unexpired pack was changed after signing or was signed with a key other than this server's `ZOIKO_PACK_SIGNING_KEY`, and prints each pack and the reason, never the key.
  - It is not part of `/readyz`: `foundation` may not import modules, and one bad pack (whose features are already off) should not take the whole server out.
- **Trace:** AT36 Partly to Met. Safety 22 met, 32 partly, 0 not built.

### DEV-490: no release until its build passed every safety-critical test (GHE-08 AT50, 9 December 2026)

- **Why:** AT50: the go-live dossier must fail when one safety-critical integration test fails. Each verified hazard control names the test that proves it, and the dossier required those tests to exist (DEV-382), but their result was never read.
- **What:**
  - **Recording results.** New append-only table `readiness_safetytestrun` (migration `readiness/0003`, with the same no-change trigger as the other readiness evidence). `python manage.py record_safety_tests --release --build --report` reads the JUnit XML that `pytest --junitxml` writes and keeps, for the release's own build, the result of every test named by a verified control: passed, failed, skipped or not run. A parametrized test passes only when every case does. A report with a DTD or entities is refused.
  - **The new requirement.** System requirement `safety_tests` (G3) is signed only when the latest run for the release's build has all of them passed. Otherwise it reads "no test run recorded for build ..." or "N of M safety tests did not pass", and `release_gate` refuses the deploy. With no verified control yet there is nothing to run: the hazard register requirement holds a release until hazards have controls.
  - **Deploy step.** DEPLOYMENT.md step 3 records the report before `release_gate`.
- **Trace:** AT50 Partly to Met. Safety 23 met, 31 partly, 0 not built.

### DEV-491: no rollback to a release carrying a retired feature (GHE-08 AT35, 9 December 2026)

- **Why:** AT35: a rollback must not silently reinstate a retired unsafe feature. Retiring a capability's intended purpose only failed the country (G4) requirement. An earlier production release still carrying the capability passed G3, so `release_gate` without `--country` would redeploy it.
- **What:**
  - `safety.retired_for(capabilities)`: capabilities whose approved statement was retired with no newer one approved. A proposal withdrawn before approval does not count.
  - New system requirement `retired_feature` (G3) is **vetoed** while any capability of the release is among them, so every release carrying it, old or new, production or country, is "no go" and `release_gate` refuses it.
  - A retired statement can never be approved again. The feature comes back only through a new statement reviewed and approved by another safety officer, and then the veto clears by itself.
- **Trace:** AT35 Partly to Met. Safety 24 met, 30 partly, 0 not built.

### DEV-492: feature activation requests and approvals in the audit trail (GHE-08 AT53, 9 December 2026)

- **Why:** AT53: a feature activation request and its approval must be recorded in the cell-local audit trail. Features are switched on for a country's customers only by a signed country pack, and every pack step was audited, but only as "this pack moved", not which features or country.
- **What:**
  - Every pack audit event now carries `country`, `revision`, `asks_count` and one `asks_<feature>` key per feature the pack asks to switch on. This covers the request (`submitted`), each approval (`approved_legal`, `approved_clinical`) and every status change.
  - Each status change also records the difference it made to the country's enabled features: `switched_on_count` and `switched_off_count`, with one `on_<feature>` or `off_<feature>` key each. Signing records what it turned on, a suspension or retirement what it turned off, and a request or rejection nothing.
  - Audit details must be flat (`foundation/payloads.py`: no lists or nested objects), hence one key per feature. A first version that stored lists was refused there and broke pack creation; the test suite caught it.
  - The events are in the platform tenant's own chained audit trail in this cell.
- **Trace:** AT53 Partly to Met. Safety 25 met, 29 partly, 0 not built.

### DEV-493: a withdrawn report no longer counts as reviewed (GHE-08 AT14, 9 December 2026)

- **Why:** AT14: a preliminary or revoked report must not satisfy the "reviewed final" milestone. Preliminary reports could never be reviewed, but a report the lab withdrew AFTER a doctor reviewed it kept the state `reviewed`. The patient's screens still showed "Reviewed by your doctor", and the doctor's value trend still plotted it as reviewed.
- **What:**
  - `exchange.reviewed_final(row)`, the one rule: state reviewed, not withdrawn, not preliminary, no re-review due after a correction, and the reviewed version is the current one. It is given to the clinic, partner and patient as `reviewed_final`.
  - The patient sees a withdrawn report as `withdrawn` ("Report withdrawn", with who withdrew it), never as reviewed.
  - The doctor's value trend leaves withdrawn reports out and marks a point reviewed only when it is reviewed final.
  - The stored state and history do not change: the withdrawal is still shown to the clinic with its reason.
- **Trace:** AT14 Partly to Met. Safety 26 met, 28 partly, 0 not built.

### DEV-494: one clinical safety record per release; the deploy refused on unaccepted risk (GHE-08 AT41, AT42, 9 December 2026)

- **Why:**
  - AT41: the clinical safety record must trace to the build digest, controls and test runs. The pieces existed (hazards, controls with the build they were verified on, and since DEV-490 test runs per build), but nothing put them together.
  - AT42: unaccepted residual risk must veto a live release. The trace still said the register "stops no real release", which stopped being true when `release_gate` became the deploy step (DEV-397), but no test proved that the deploy itself is refused on that ground.
- **What:**
  - A release's detail (`GET platform/readiness/<id>`) now carries `safety_record`: build and tuple fingerprint, the test run recorded for that build with its report's sha256, and a chain row per verified control. Each row holds the hazard, its status and residual risk, the control, the test, the build it was verified on and the test's result in this build's run.
  - A test shows `release_gate` approving a release, refusing it while one hazard is verified but not accepted, and approving it again once accepted.
- **Trace:** AT41 and AT42 Partly to Met. Safety 28 met, 26 partly, 0 not built.

### DEV-495: unknown-severity incidents evaluated by a registered clinician, in time (GHE-08 AT38, 9 December 2026)

- **Why:** AT38: an incident of unknown severity must stay open pending a clinician's evaluation. It stayed open until a safety officer gave it a level, but any safety officer could, with no check that they are a clinician, and nothing happened if nobody did.
- **What:**
  - **A registered clinician evaluates it.** Assessing a severity now needs the safety officer's checked professional registration in force (`registration_in_force`); otherwise `403` with field `registration`. A clinical safety officer is a registered clinician. The test platform's safety officers are given one.
  - **A time limit.** `ASSESS_WITHIN` is 4 hours. The incident worker job also runs `assessment_overdue`: an open incident still unknown after that is flagged once (`assessment_overdue_at`, migration `trust/0045`). That means a timeline entry, an email to every safety officer with a verified address, and a page. It stays open and unknown, and a late evaluation is still accepted.
  - The platform Incidents screen shows "Not evaluated in time".
- **Trace:** AT38 Partly to Met. Safety 29 met, 25 partly, 0 not built.

### DEV-496: an expired pack proven to stop clinical work (GHE-08 AT04, 9 December 2026)

- **Why:** AT04: an expired market pack must block clinically consequential use. The trace said "no clinical use is gated". In fact, since DEV-365 and DEV-383, starting a lab order needs `diagnostics`, sending to a partner `record_exchange`, and emergency access `emergency_access`, all checked against the signed, current packs in enforce mode. But no test showed an EXPIRED pack doing it, and the gate table still gave the old "not built" reason for the result routes.
- **What:**
  - `test_expired_pack_clinical.py`: with a signed pack for the clinic's country that switches `diagnostics` on and expires in three days, a lab order is accepted. Moved four days on, the same order is refused `403 JURISDICTION_INACTIVE`, while reading existing requests still works.
  - The gate table's reason for the result routes now says how they are really gated.
  - No change in behaviour.
- **Trace:** AT04 Partly to Met. Safety 30 met, 24 partly, 0 not built.

### DEV-497: a tampered workflow raises a safety incident; definitions in use cannot be deleted; an expired registration stops a review (GHE-12 WF-T33, WF-T05, WF-T12, 9 December 2026)

- **Why:**
  - WF-T33: a workflow whose stored history no longer agrees with itself was frozen, but only found when someone next tried to move it. That refusal rolls back, so nothing was raised.
  - WF-T05: the database refusal to delete a definition still in use was never tested.
  - WF-T12: the trace pointed at a setting that does not exist. The real check (DEV-487) was not shown for a registration expiring between request and review.
- **What:**
  - `modules/orchestration/integrity.py`: an hourly worker job (`orchestration.integrity`) replays every live workflow in every active customer, up to 2000 each. While any fail it opens one platform incident, "Workflow history failed its integrity check", marked as touching patient safety. The incident gives counts by kind of problem only, never a subject, patient or clinic. Nothing is repaired automatically.
  - `test_workflow_integrity.py`:
    - a tampered workflow raises one incident, and a second check does not raise another;
    - deleting a definition in use is refused by the model (`ProtectedError`) and by the database's foreign key;
    - a registration that expires after the request stops the clinical review with `credentials`.
- **Trace:** WF-T05, WF-T12, WF-T33 Partly to Met. Workflow 37 met, 21 partly, 2 not built.

### DEV-498: a clinical journey is not published without its fallbacks (GHE-12 WF-T02, 9 December 2026)

- **Why:** WF-T02: a workflow template must not activate without designated clinical fallbacks for a safety-relevant step. A clinical path already needed the clinical switch and an approved safety plan (TC32). But nothing made sure that a review or handoff nobody picks up is ever chased.
- **What:**
  - Publishing a definition whose path has "clinical reviewed" or "handoff acknowledged" now needs, on the step just before each, a timer of the matching kind (`clinical_review_overdue`, `handoff_overdue`). When it runs out it escalates to a person, and unanswered escalations go to the fallback owner (WF-08) and, after an hour, raise a safety incident (DEV-486). Without them: `403 POLICY_DENIED`, `fields: ["timer_policies"]`.
  - The minutes are the clinic's own choice; there is no default (GHE-12 section 06).
  - The Workflow screen explains the refusal (`ops.wf.needsFallbacks`).
  - Drafts can still be saved without them; only publishing is refused. Definitions already published are unchanged.
  - `test_workflow_integrity.py`: missing either timer, or the wrong kind, is refused; with both it publishes and the review timer starts when the result is available. An ordinary journey needs none.
- **Trace:** WF-T02 Partly to Met. Workflow 38 met, 20 partly, 2 not built.

### DEV-499: a partner's message moves a workflow (GHE-12 WF-T29, WF-T44, WF-T45, WF-T47, 9 December 2026)

- **Why:** partner messages were checked and stored (DEV-131), but nothing connected them to the workflow engine. So "a callback from an unapproved key", "the same callback delivered again", "an outcome the partner cannot confirm" and "a message that keeps failing" had nothing to act on.
- **What:**
  - A checked partner message whose type starts `partner.workflow.` publishes `integration.partner_workflow.v1` (references only) in the same transaction as it is stored. Only a key the clinic allowed that prefix gets this far; any other key's message is held at the door, as before.
  - `modules/orchestration/partners.py`, subscriber `orchestration.partner_updates`:
    - `partner.workflow.progress.v1` `{"workflow", "state"}` moves the workflow forward to accepted, in progress or output available. It goes one state at a time, under every rule an automatic step already followed (path, clinical switch, safety plan, country pack, frozen history). The message is the evidence and the partner's key is the actor. A partner never reviews, hands off, closes or cancels.
    - `partner.workflow.outcome_unknown.v1` `{"workflow"}` sets the health to "reconciling", which blocks closing until a person clears it with evidence (WF-T54).
    - A message the engine cannot use is held (`integration.hold_workflow_message`) with its reason (`workflow_unreadable`, `workflow_state_refused`, `workflow_not_found`, `workflow_finished`, ...), audited, and never retried.
  - The engine's automatic step is now one function, `move_on_record`, which both the standard journeys (DEV-407) and partner updates use. Standard journeys behave as before.
  - `test_event_catalog.py` lists the two incoming message kinds as not published events.
  - `test_partner_workflow.py`.
  - **Open decision:** a live partner key for `partner.workflow.` is still refused (`403`, `partner_kind`). Only laboratory, pharmacy and booking keys go live (`PARTNER_LIVE_KINDS`, DEV-401). Sandbox keys can test workflow updates now. Turning it on in production means adding `partner.workflow.` to that setting, which is a business decision, not made here.
- **Trace:** WF-T29, WF-T44, WF-T45, WF-T47 Partly to Met. Workflow 42 met, 16 partly, 2 not built.

### DEV-500: a safety obligation never stays with someone who has left (GHE-12 WF-T26, 9 December 2026)

- **Why:** WF-T26: a required safety obligation must not remain unowned. When a workflow's deadline ran out, the escalation went to its accountable person even if they had been suspended or had left. Nobody active then held it until the workflow was reassigned by hand (WF-T42 only flags it).
- **What:**
  - When a timer fires and the person it would go to is no longer active, the escalation goes to the administrator who published the journey. It is audited as `orchestration.escalation_rerouted` (reason `owner_inactive`).
  - If that administrator is gone too, it stays where it was, and the hourly check on escalations nobody has taken raises a safety incident (DEV-486).
  - The workflow's own owner does not change; reassigning it is still an administrator's decision (WF-T42).
  - `test_workflow_integrity.py`.
- **Trace:** WF-T26 Partly to Met. Workflow 43 met, 15 partly, 2 not built.

### DEV-501: a clinical review names the result and version it reviewed (GHE-12 WF-T21, 10 December 2026)

- **Why:** WF-T21: a verified result and its review attestation must match version. The workflow's review step needed only "a review attestation" with any reference. Nothing tied it to the result the workflow had received, so a review of another result, or of an older version, could be recorded as reviewing this one.
- **What:**
  - Workflow evidence may now say which version of a thing it is (`version`, a whole number from 1 to 1,000,000).
  - Moving to "clinical reviewed" needs, beside the attestation, an `output_reference` with the same reference and version as the output recorded when the workflow became "output available". Otherwise: `422`, `fields: ["reviewed_output"]`, and nothing moves. A workflow with no recorded output (none of today's) is unaffected.
  - The instance now carries `output` (what was received), so the Workflow screen shows "This review is of result X, version N" and sends it with the review. A stale screen is refused with a message to reload.
  - The reviewed output is kept in the review step's evidence, in the chained history.
  - `test_workflow_integrity.py`; `test_orchestration.py`'s helper names the output in its reviews.
- **Trace:** WF-T21 Partly to Met. Workflow 44 met, 14 partly, 2 not built.

### DEV-502: forged partner signatures are audited and alerted (GHE-13 T-52; T-20 and T-60 confirmed, 10 December 2026)

- **Why:**
  - T-52: a spoofed source must be rejected AND alerted. A forged signature was refused, but nobody was told, so someone repeatedly trying a partner's key id would go unnoticed.
  - T-20 and T-60 were waiting on partner messages having a business effect and reaching the workflow engine, which DEV-499 now provides.
- **What:**
  - A message carrying a live partner key id with a wrong signature is still refused with the same `401` as every identity failure. It is now also audited on the clinic's trail (`integration.partner_signature_forged`, outcome denied).
  - The fifth such refusal within 15 minutes for one key opens one platform security incident, "Partner messages with forged signatures". It gives the count only, never the key, customer or message, and says to check the partner's audit trail and rotate the key. While it stays open no second one opens.
  - An unknown key id is refused without counting against anyone.
  - The count is taken outside the refused request, so refusing never loses the record.
  - New `evidence.count_recent(action, object_ref, since)`.
  - `test_forged_signatures.py`.
- **Trace:** T-20, T-52, T-60 Partly to Met. API 21 met, 39 partly, 4 not built.

### DEV-503: a rotated partner key keeps its old secret only for an approved overlap (GHE-13 T-14, 10 December 2026)

- **Why:** T-14: rotated signing keys must validate across only the approved overlap interval. Rotating a partner's key ended the old secret at once. A partner could not switch over without losing the messages it sent in between, and there was no approved, bounded overlap.
- **What:**
  - `POST .../partners/<id>/rotate-secret` takes an optional `overlap_hours`: a whole number from 0 to 72, default 0 (as before). It is recorded on the audit trail (`overlap_hours`).
  - Within the overlap a message signed with either secret is accepted. After it, the old one is refused like any wrong signature, and counts as forged (DEV-502).
  - Suspending or revoking the key ends any overlap, so resuming never brings an old secret back.
  - The old secret is kept sealed like the new one (`PartnerClient.previous_secret_enc`, `previous_secret_until`, migration `integration/0013_partner_secret_overlap`) and included in encryption-key rotation. The client listing shows `previous_secret_until`.
  - Webhook secrets Zoiko signs with are unchanged: the receiver chooses how long to accept the old one.
  - `test_partner_key_overlap.py`.
- **Trace:** T-14 Partly to Met. API 22 met, 38 partly, 4 not built.

### DEV-588: an older lab version arriving late never replaces a newer one (GHE-13 T-37, 10 December 2026)

- **Why:** T-37: an out-of-order old event must never regress the source version or override a clinical correction. A late original result was already ignored (a result was on file) and a late preliminary one refused. But between two corrections, whichever arrived last won. A correction the lab issued at 10:00, arriving after the one it issued at 11:00, replaced it.
- **What:**
  - The FHIR intake reads the report's `issued` instant, which the structural check already requires to carry a time zone. It is kept on the request (`result_issued_at`) and on every earlier version (`ExchangeResultVersion.issued_at`; migration `exchange/0017_result_issued_at`).
  - A correction issued at or before the version on file changes nothing. It is audited (`exchange.result_older_version`) and held in the clinic's quarantine for a person (`older_version`), never filed.
  - A source that does not say when it issued a report is judged as before, by its content.
  - `test_exchange.py` covers an older correction arriving late, a later one still applying, and the original arriving after its correction.
- **Trace:** T-37 Partly to Met.

### DEV-589: a partner's result cannot close a pathway without a person (GHE-13 T-58, 10 December 2026)

- **Why:** T-58: a clinically consequential event with no human acknowledgment must not close the pathway. The trace said "human acknowledgment of a partner event is not modelled", which was true until partners could move workflows (DEV-499).
- **What:**
  - No new rule was needed; a test now shows the whole chain. A partner's result moves a clinical pathway to "output available", and a partner's "closed" is held. A person cannot close it either until the review names that result (DEV-501) and the handoff is done; then it closes.
  - "Outcome unknown", open exceptions and escalations waiting for a person already block closing.
  - `test_partner_workflow.py`.
- **Trace:** T-58 Partly to Met. API 24 met, 36 partly, 4 not built.

### DEV-590: audit rows say where a call came from and which evidence it rested on (GHE-13 T-49, 10 December 2026)

- **Why:** T-49: the masked audit must include origin and source evidence. Rows recorded who, what, the outcome and the rules in force, but not where the call came from or what the decision rested on.
- **What:**
  - Two new audit fields, `origin` and `source_ref` (migration `evidence/0005`), covered by the hash from hash version 3. Older rows keep the layout they were sealed with.
  - The origin is the API door ("staff", "bookings", "partners"...) and a 12-character network fingerprint, keyed with the server secret so the address cannot be recovered by trying every address. Outside a request it is "system".
  - Workflow moves record the evidence reference they rested on; a held partner message records the message. A source reference must be a plain reference, never data.
  - `test_audit_origin.py`; `test_audit_who.py` now expects hash version 3.
- **Also:** my earlier DEV-504 and DEV-505 entries (late lab versions, a partner's result needing a person) clashed with main's numbers and are now DEV-588 and DEV-589.
- **Trace:** T-49 Partly to Met. API 25 met, 35 partly, 4 not built.

### DEV-591: safety work has its own rate budget; each region has a cap (GHE-13 T-51, 10 December 2026)

- **Why:** T-51: rate limits must protect regional services and keep safety workflows separately governed. Safety routes already skipped the customer-wide cap (DEV-387), but they shared the login's ordinary budget, and there was no regional cap.
- **What:**
  - New limit `cell`: every request in one region, all customers together (default 30,000 a minute). New limit `actor_safety`: a login's own budget for safety routes (default 300 a minute), apart from `actor_read` and `actor_write`.
  - A safety route counts only against `actor_safety`; nothing else counts against it. `foundation/ratelimit.kinds_for` decides which limits apply.
  - Moving a workflow and handling a safety incident (acknowledge, assess, assign, hand off, follow up, resolve) joined the safety routes.
  - `test_rate_limits.py`.
- **Trace:** T-51 Partly to Met. API 26 met, 34 partly, 4 not built.

### DEV-592: an employer's or payer's webhook is never sent anything about a person (GHE-13 T-61, 10 December 2026)

- **Why:** T-61: an employer or payer subscription must exclude clinical details unless law and role allow them. Webhook events were references only, but nothing knew who was receiving them.
- **What:**
  - `WebhookEndpoint.receiver_kind`: `clinic_system` (the default, every family), `employer` or `payer` (migration `integration/0014`).
  - `RECEIVER_FAMILIES` in `integration/services.py` is the one table. An employer or payer may take `professional.` and `slot.` only. Bookings, messages, family links, delegations and waiting lists say someone is seeking care, so they are refused with field "topics".
  - The fan-out checks every event again (`may_receive`), so an address whose stored topics were changed still gets nothing about a person. Creating an address audits its receiver kind.
  - Staff screen: "Who receives it" on a new address; an employer or payer sees only the allowed families.
  - `test_webhooks.py`.
- **Open:** no legal basis or role that could allow more is modelled, so none is allowed. Whether employers or payers should ever receive more is for the lead (HANDOVER, open questions).
- **Trace:** T-61 Partly to Met. API 27 met, 33 partly, 4 not built.

### DEV-593: a worker killed at any point loses nothing and doubles nothing (GHE-13 T-38, 10 December 2026)

- **Why:** T-38: a crash after the local outbox commit must still deliver, without losing the request or creating duplicate effects. The design already promised this; no test showed it.
- **What:** tests only; no code changed. A worker is "killed" with an exception the code does not catch, so its open transaction is rolled back, as the database does when a process dies. Three points are covered:
  - After the event is saved, before relaying: the event waits and is delivered later.
  - After deliveries are queued, before the event is marked published: both roll back together. The next relay queues exactly one delivery and a further relay adds none.
  - After the partner answered, before the delivery is marked delivered: it is sent again with the same `Zoiko-Delivery-Id` and the same bytes, so the partner can tell it is a repeat.
  - `test_webhooks.py`.
- **Trace:** T-38 Partly to Met. API 28 met, 32 partly, 4 not built.

### DEV-594: ending every outside connection in one step (GHE-13 T-56, 10 December 2026)

- **Why:** T-56: offboarding must revoke every transport credential and keep the mandatory evidence. Keys and addresses could only be revoked one at a time, and there was no offboarding step.
- **What:**
  - `POST /api/v1/staff/integrations/offboard {reason, confirm}` (`integration/offboarding.py`). Only a customer administrator may run it, with a recent second step. The reason is one of contract_ended, security_concern, customer_leaving or other, and the confirmation must be exactly "END ALL CONNECTIONS".
  - Every partner key (pending ones too) and every webhook address is revoked, and its sealed secret is destroyed, the overlap secret included. Deliveries still waiting are closed unsent ("offboarded").
  - Nothing else is removed. The answer and one audit row ("integration.offboarded") count what was revoked and what was kept; each key and address also gets its own revoke row. Running it again revokes nothing more.
  - Staff screen: an "End all outside connections" card on Integrations.
  - Registered in the capability gate; the OpenAPI snapshot is refreshed. `test_offboarding.py`.
- **Trace:** T-56 Partly to Met. API 29 met, 31 partly, 4 not built.

### DEV-595: a partner's signature names its audience and region (GHE-13 T-10, 10 December 2026)

- **Why:** T-10: a machine client must not be able to use a wrong-audience or wrong-region credential. The partner signature named no audience, so a message signed for one region's door would pass at another holding the same key.
- **What:**
  - A v2 signature: `t=<time>,kid=<key>,aud=zoiko:<cell>:partner,v2=<HMAC of "v2.<time>.<audience>.<delivery id>." + body>`. The audience is signed, so it cannot be swapped.
  - Both partner doors (`partner-events` and the FHIR and HL7 intake) read the header through one function, `inbound.read_signature`. A v2 signature for another audience or region is refused with the same 401 as any identity failure. A v1 signature carrying an audience is malformed.
  - `ZOIKO_PARTNER_AUDIENCE`: "required" (the default, and the release check insists on it) refuses the older v1 signature; "optional" (development and tests) still accepts it.
  - Key overlap after rotation (DEV-503) and forged-signature counting (DEV-502) work with both versions.
  - `test_partner_audience.py`.
- **Note:** partners already sending v1 must move to v2 before a release with the default setting. No partner is live yet.
- **Trace:** T-10 Partly to Met. API 30 met, 30 partly, 4 not built.

### DEV-596: no Zoiko staff screen or log line shows a patient (GHE-13 T-50, 10 December 2026)

- **Why:** T-50: global logs, support tickets and metric labels must reveal no patient identifiers or clinical data. Metric labels and log lines were already covered. Zoiko has no ticket system: support works from the cross-customer platform screens, and nothing checked them as a whole.
- **What:** a test only; no code changed. `test_support_sweep.py`:
  - plants distinctive, invented patient details (name, NHS-style number, birth date, a critical result) in a partner's lab message, plus a booking, a forged message and a failed webhook delivery;
  - confirms the details are stored in the clinic's own data;
  - reads every `platform/` screen that needs no record id, as each kind of Zoiko staff (R04, R10, R11, R12), and checks every answer and every log line written: none shows the details or the patient's references.
  - A new platform screen is swept automatically.
- **Trace:** T-50 Partly to Met. API 31 met, 29 partly, 4 not built.

### DEV-597: a breaking API change without a major version blocks the release (GHE-13 T-04, 10 December 2026)

- **Why:** T-04: a breaking schema change without a version bump must block release. The OpenAPI snapshot showed every change, but could not tell a breaking one from an additive one. Events already had this (DEV-212); the HTTP API did not.
- **What:**
  - `foundation/contracts.py`: `api_surface` keeps what a client relies on, for each operation: whether it needs a login, its required parameters and its success answers; plus the error shape's fields and codes. `api_breaking_changes` names, in plain words, what breaks a client of a frozen release:
    - an operation gone;
    - a login newly needed;
    - a parameter newly required;
    - a success answer gone;
    - an error field or code gone.
  - Additions never break. A higher major `info.version` allows a break.
  - `manage.py freeze_api_contract <release>` writes `foundation/released_api.json` and refuses to freeze over a break. The baseline is frozen as `2026.12.10-baseline` (455 operations).
  - `test_contracts.py` compares today's API with the frozen release, so CI blocks the merge and therefore the release.
- **When a release goes out:** run `freeze_api_contract` next to `freeze_event_contract`, with the same release name.
- **Trace:** T-04 Partly to Met. API 32 met, 28 partly, 4 not built.

### DEV-598: an app's contract covers the fields it reads, not only its routes (GHE-13 T-03, 10 December 2026)

- **Why:** T-03: a backward-compatible change must pass consumer-driven contract tests. The contract listed each app's routes and methods, so a renamed or dropped response field broke an app without any test failing.
- **What:**
  - `scripts/consumer_contract.py` also reads the type each app gives a GET answer (`v1<T>(...)`, `request<T>(...)`), finds that type in the app's or the shared source, and writes its always-present top-level fields (those without `?`) to `api/consumer_fields.json`: 152 routes across the five apps. `--check` covers both files.
  - `test_consumer_contract.py` builds a clinic with a booking, partner, payer and employer logins and Zoiko's own staff, reads each route as the logins its app is for, and fails if a field is missing. It reads 146 of the 152; the other six need a person, a cursor or a grant, and the test fails if more than ten go unread.
  - An added field or route passes; a dropped one fails.
- **Not covered:** nested fields, and routes with an id in the path. No outside partner has published a contract, so none is included.
- **After changing an app's types:** run `python scripts/consumer_contract.py` and commit both files.
- **Trace:** T-03 Partly to Met. API 33 met, 27 partly, 4 not built.

### DEV-599: the OpenAPI document describes request and answer fields, and passes an outside validator (GHE-13 T-01, 10 December 2026)

- **Why:** T-01: the OpenAPI 3.1 document must validate and include the schemas and examples. It listed every route, but every body was a loose object, and nothing outside our own test checked it.
- **What:**
  - `api/openapi_schemas.py` reads each view's source (never runs it), following the request or its body into helpers in the same file:
    - Request fields: `text(body, "x")` is a required string, `text(body, "x", False)` an optional one; `body.get("x")`, `body["x"]` and `"x" in body` are optional.
    - Answer fields: the keys of each `JsonResponse({...})` returned with a success status; a key in every answer is required. `_with_cursor` adds an optional `next_cursor`; `status=200 if replayed else 201` gives both. A file download is described as a file.
    - Branches under `if request.method == "POST":` belong to that method only.
    - An answer built elsewhere (a variable or a `**spread`) keeps its schema open and says it can carry other fields.
  - Coverage on 10 December: 416 of 455 operations describe their answer, 186 of 248 writes their body. Most writes without fields take no body; the others are signed raw bodies (FHIR, HL7, provider webhooks).
  - Every operation keeps its "200" answer (the frozen release lists it) and adds its real 201 or 202.
  - The only example is an invented error, checked against the error schema (T-08).
  - `openapi-spec-validator` is added to `requirements/dev.txt`; `test_openapi.py` validates the document with it.
  - The fields each app relies on (DEV-598) must be documented wherever an answer is fully known.
- **T-04 too:** `api_surface` now records required body fields and always-present answer fields; a newly required body field, or an answer field no longer always present, is a break. The baseline `2026.12.10-baseline` was frozen again with these lists (no release had used it).
- **Not covered:** field types other than text, nested objects, and answers built in other files.
- **Trace:** T-01 Partly to Met. API 34 met, 26 partly, 4 not built.

### DEV-600: every event field is typed, checked when published, and the document passes the official AsyncAPI schema (GHE-13 T-02, 10 December 2026)

- **Why:** T-02: the AsyncAPI document must validate and match the approved catalogue and schema hashes. Every payload field was just "string", nothing checked a published value against it, and no outside schema checked the document.
- **What:**
  - `foundation/event_catalog.py`:
    - a `*_ref` field follows the outbox's identifier rule;
    - a state, status, attendance or overlay lists the values its model field allows (`CHOICES`, read from the model by name so foundation imports no module);
    - anything else is text of at most 128 characters.
  - The `Envelope` schema describes what a receiver actually gets around the data (`id`, `type`, `occurred_at`, `aggregate`, `data`); a test checks a real webhook body against it.
  - `outbox._check_against_catalogue` checks every published value. `ZOIKO_STRICT_EVENTS` is on in tests and development, so every test that publishes checks the catalogue; production logs the field name (never the value) and still publishes, so no booking fails on it.
  - `foundation/schemas/asyncapi-3.0.0.json` is the official AsyncAPI 3.0.0 JSON Schema (Apache 2.0, licence alongside); `test_event_catalog.py` validates the document with `jsonschema` (added to `requirements/dev.txt`).
  - `contracts.event_breaking_changes`: narrowing a field (a list of values, a pattern or a limit where there was none) is safe; widening it (a new value, a dropped list or pattern, a longer limit) is a break. The release frozen on 16 November still passes.
- **Not done:** an approved review of the topic catalogue. Who approves a new or changed event is a business decision (HANDOVER, open questions).
- **Trace:** T-02 stays Partly (the approval part).

### DEV-601: API versions have a table, and an old or unknown version gets upgrade guidance (GHE-13 T-05, 11 December 2026)

- **Why:** T-05: an unsupported major version must get a documented, safe answer with deprecation guidance. An unknown version got the plain not-found body; nothing could say a version was on its way out.
- **What:**
  - `foundation/api_versions.py` lists every version of `/api/` and `/api/public/` as current, deprecated or retired, with its release, deprecation and sunset dates and successor.
  - A version that never existed: 404 `API_VERSION_UNSUPPORTED`. A retired version: 410 `API_VERSION_RETIRED` with `sunset`, `successor_version`, `Sunset` and `Deprecation` headers. Both carry `supported_versions`, `latest_version`, `versions_url` and a successor-version Link. Only table values; nothing the request sent is echoed, and there is no redirect that could repeat a write.
  - `ApiVersionMiddleware`: every answer from a deprecated version carries Deprecation (RFC 9745), Sunset (RFC 8594) and links to the successor and to `GET /api/versions`, which lists the table without sign-in.
  - The OpenAPI document describes the versions (`info.x-api-versions`) and the extra problem fields.
  - `api_versions.problems()` (tested): a deprecated or retired version needs a deprecation date, a later sunset and a successor still served; a current version has none; each family has a current version.
- **Not decided:** how much notice a deprecation must give before its sunset. The table only requires the sunset to come later. Only v1 exists today, so nothing is deprecated yet.
- **Trace:** T-05 Met.

### DEV-602: Zoiko's FHIR checker and the official UK Core validator agree on what is refused; a held message names its profile (GHE-13 T-25, 11 December 2026)

- **Why:** T-25: a FHIR resource failing its pinned profile must be held without creating clinical state. The hold and "no clinical state" were built (DEV-315). But the official validator (DEV-422) only proved that what Zoiko *accepts* is real UK Core, not that Zoiko *refuses* what the profile refuses. A held row also did not say which profile it failed.
- **What:**
  - `synthetic.nonconformance_samples()`: 15 broken examples (orders, lab reports, lab values, a Bundle). Each breaks one rule the published profile enforces: a required element, a required value set, the lab category slice, an interpretation code, a Bundle entry's fullUrl.
  - `test_ukcore_conformance.py`: Zoiko's checker holds each one, at exactly that element.
  - `scripts/ukcore_conformance.py`: the CI job `ukcore` fails if the official HL7 validator accepts any broken example, as well as if it errors on a good one. Run on 11 December (validator 6.3.4 in a Java 21 container): 12 good examples with 0 errors, 15 of 15 broken refused, each for the same rule.
  - `FhirQuarantine.profile` (migration `integration 0015`) and the intake answer name the package the message failed (`fhir.r4.ukcore.stu2#2.0.2`). A retry records the pin in force at the time. The field is blank when a message is held for another reason (unreadable, wrong patient, no order).
  - `test_fhir_profile_hold.py`, through the real door with an order waiting: five reports, each failing the profile a different way, are held. There is no result, the order does not move, there is no critical-result email and no outbox event. The same report put right is filed.
- **Not covered:** terminology (SNOMED CT UK codes need the NHS terminology server). At run time Zoiko still uses its own checker, not the full StructureDefinitions (DEV-355): the broken examples show they agree on the rules that refuse a message.
- **Trace:** T-25 Met.

### DEV-603: HL7 v2 acknowledgements are transport receipts only (GHE-13 T-26, 11 December 2026)

- **Why:** T-26: an HL7 v2 ACK updates transport receipt only, not clinical acceptance. Zoiko answered HL7 messages with the FHIR JSON receipt only (DEV-340 left out HL7 acknowledgements). An acknowledgement a lab sent Zoiko was read as an unreadable result and held, with nothing to say it could never count as acceptance.
- **What:**
  - **Zoiko's acknowledgement:** a partner that asks with `Accept: x-application/hl7-v2+er7` gets an HL7 v2 ACK in enhanced mode.
    - The codes: **CA** means received and stored (the text says "not reviewed by a clinician"). **CE** means not stored, send again (429 or 5xx). **CR** means refused, do not repeat unchanged (other 4xx).
    - Zoiko never sends AA (application accept): `hl7.ack` refuses any code but CA, CE and CR.
    - A message held for a person is still CA: it was received.
    - A forged message (signature fails) gets no acknowledgement.
    - Sender and receiver swap places. Only the message's own control id comes back, cleaned; nothing from PID.
    - JSON stays the default answer.
  - **A lab's acknowledgement:** a message whose MSH-9 is ACK, with any MSA code including AA, is recorded as `integration.hl7_ack_received` (reason `transport_receipt_only`). It changes no order, result, review or outbox event, and is not held as an unreadable result.
  - `test_hl7_ack.py` (11 tests):
    - after a CA the result stays `result_available`, with no review, until a doctor reviews it;
    - a repeat delivery is CA again and nothing new;
    - a lab's AA, CA, AE or AR changes nothing.
- **Not built:** MLLP transport. Messages still come over HTTPS, signed like FHIR.
- **Trace:** T-26 Met.

### DEV-604: identifier collisions cannot cross-link two patients; a sender can be tied to the partner it speaks for (GHE-13 T-27, 11 December 2026)

- **Why:** T-27: FHIR and source identifier collisions must not cross-link two patients. Most defences existed:
  - filing only by Zoiko's own order reference;
  - outside patient identifiers held (DEV-455);
  - another order's patient reference held (DEV-582);
  - a differing date of birth held (DEV-583);
  - Bundle values bound to the report's subject (DEV-330).
  Two things were still open:
  - nothing tested a source reusing ids across orders;
  - any sender a clinic registered could file a result on any of the clinic's orders, including one that went to a different partner.
- **What:**
  - `PartnerClient.speaks_for` (migration `integration 0016`): the partner organisation whose results a sender sends.
    - It is set when the sender is registered (`POST staff/integrations/partners`, a public id, else 422).
    - The staff Partners page offers it as "Results come from".
    - When it is set, a report for an order that went to another organisation is held as `wrong_source` (path `basedOn[0]`): nothing is filed, nobody is alerted, and a retry holds it again.
  - `test_fhir_collisions.py`:
    - two orders given the same report id and the same lab patient number each keep their own result;
    - a correction with the colliding id changes only its own order;
    - a sender tied to one lab cannot file on another lab's order, and can on its own;
    - `speaks_for` must be a reference;
    - an outside patient identifier is refused.
- **Not decided:** whether `speaks_for` should be required for every new sender. A sender registered without it is not checked against the order's partner, and some partners send on behalf of several labs (HANDOVER, open questions).
- **Trace:** T-27 Met.

### DEV-605: every result version keeps its source message, and the chain is FHIR Provenance (GHE-13 T-30, 11 December 2026)

- **Why:** T-30: a source's amendment or correction supersedes with provenance, and the original evidence stays traceable. Corrections already made new versions and kept the old ones read-only (DEV-325, DEV-373). But nothing recorded *which message* a version came from, and there was no provenance in FHIR form.
- **What:**
  - `ExchangeRequest.result_source` and `ExchangeResultVersion.source` (with `received_at`), migration `exchange 0018`.
    - Each records `{via: fhir | hl7v2 | partner_app, sender, delivery_id, digest}`. The digest is the SHA-256 of the exact bytes received.
    - A correction copies the replaced version's source to its history row. A held result keeps its source in the held payload and files it on release.
    - A repeat of the same held result in another message still counts as the same (its source is not compared).
  - The FHIR door fills the source. A version typed into the partner app is `partner_app`, with no delivery id or digest: none is invented.
  - `fhir.provenance()`: a FHIR R4 Provenance for each version:
    - its target is `DiagnosticReport/<request>-v<n>`, and `recorded` is when it reached Zoiko;
    - the activity is CREATE for the first version and UPDATE for a correction;
    - the partner is the author agent;
    - the source message is an entity (its delivery id, with the digest);
    - a correction also has a `revision` entity naming the version it replaces.
  - The doctor's result answer carries `source`, `received_at` and `provenance` (oldest first), and each earlier version its `source`.
  - A Provenance sample joins the UK Core conformance examples (checked against base R4; Zoiko builds these and never takes them in, `SENT_ONLY`). The official validator run on 11 December found 0 errors (only the usual "no narrative" warning).
- **Checked:** `test_result_provenance.py`:
  - a FHIR result corrected by FHIR keeps both messages and digests, with a CREATE then UPDATE chain;
  - an HL7 correction names its HL7 message;
  - a typed-in result claims no message.
  - The exchange and conformance tests pass too (136 passed).
- **Trace:** T-30 Met.

### DEV-606: an unreviewed critical result is chased after an hour (GHE-13 T-59, 11 December 2026)

- **Why:** T-59: a partner's critical-result message must never stand in for our own urgent channel. The first alert already went through our own email, text and push (DEV-310, DEV-334), with a fallback to clinic staff when no route works (DEV-381). But nothing happened if the result then sat unreviewed.
- **What:**
  - `ExchangeRequest.critical_reminded_at`, migration `exchange 0019`. `CRITICAL_REMIND_MINUTES = 60`.
  - `chase_unreviewed_critical()`: a CRITICAL result still in `result_available` an hour after it arrived (not on hold) is marked once, with a `critical_reminder` event and an `exchange.critical_reminder` audit row.
  - The worker job `exchange.chase_critical` (every 5 minutes) then alerts the orderer again through `comms.alert_critical_result`, in the clinic's space. A failed alert is logged by class only; the mark stays, so staff still see it.
  - A correction clears the mark: the new version starts its own hour.
  - `critical_overdue` on each request; `partner_critical_overdue` on the staff home screen for every member of staff (not only the administrator), until a doctor reviews it.
  - Staff console: a red "critical, not reviewed for over an hour" mark and a home-screen line. Doctor app: a red "not reviewed for over an hour" mark on the result.
- **Tests:** `test_critical_reminder.py` (chased once after an hour and cleared by review; never for a reviewed or non-critical result; a correction restarts the clock; a failed alert still shows overdue).

### DEV-607: work in flight when a partner is switched off goes to the clinic (GHE-13 T-55, 11 December 2026)

- **Why:** T-55: on connector suspension, in-flight healthcare obligations remain tracked and assigned. An operation that gave up already became work (DEV-226), and a suspended partner's queue was already held (DEV-482). But a held operation was assigned to nobody, and could not be settled by hand unless it was `unknown` or `dead`.
- **What:**
  - `ExternalOperation.held_at` and the operation step `held`, migration `connector 0005`.
  - `hold_switched_off()`, run in each customer's space by the connector worker pass: an operation not yet final whose partner's version is suspended is marked once, with a `held` step in its chained history, and announced as `connector.operation.held.v1` (added to the event catalogue and AsyncAPI).
  - The work queue opens "Settle a partner operation" for it, due within the clinic's response target. Opening is once only, so a later `dead` event does not add a second item.
  - `resolve_by_hand` now also takes a held operation that is still queued or received. It stays a person's word (`source_confirmed` false), and as a final state it is never sent if the partner is put back.
  - `held` on each operation.
- **Tests:** `test_switched_off_partner_work.py` (held once, work opened once, nothing sent; settled by hand closes the work and is never sent; a live partner holds nothing).

### DEV-608: settling by hand keeps how it was checked and what was uncertain (GHE-13 T-63, 11 December 2026)

- **Why:** T-63: a manual reconciliation screen must not fabricate a clinical attestation or erase the source's ambiguity. The settle screens existed (DEV-217, DEV-223) and never showed a person's word as the partner's. But a person could settle with one click, saying nothing about how they checked, and the settled row no longer showed that its outcome had been unknown. Operations held by DEV-607 did not appear in the "needs a person" list.
- **What:**
  - `ExternalOperation.resolution_note` and `settled_from`, migration `connector 0006`.
  - `POST staff/connector/{id}/resolve` now needs `note`: how it was checked, 5 to 200 characters, refused if it holds an NHS number. `resolve_by_hand(note=)` keeps it and records the state it came from (`unknown`, `dead` or `held`).
  - Each operation shows `settled_by_person`, `settled_from` and `resolution_note`. A partner's own answer has none of them.
  - The "needs a person" list now includes held operations, and they leave the in-flight list.
  - Staff console: Exceptions and Partner systems ask "How did you check with the partner?" before the settle buttons work. Settled rows say what was uncertain before and how it was checked. Held operations are marked "partner switched off".
- **Tests:** `test_manual_reconciliation.py` (a note is needed; an NHS number in it is refused; the doubt and the note are kept and never read as the partner's word; a partner's own answer is not marked as a person's; no second settlement). `test_console.py` and `test_bookingflow.py` now send a note.

### DEV-609: a lab order is never sent twice by accident, and a withdrawn one never goes (GHE-13 T-35, T-36, 11 December 2026)

- **Why:** T-35 and T-36 said lab orders did not go through a connector. They have since DEV-323: the patient's agreement queues an `exchange.order` operation to the lab's own system. So the connector's rules already applied: a lost answer becomes `unknown` and is asked about, and a resend happens only with our key. But nothing proved it for orders. And an order still queued (its system down, paused or suspended) would still be sent after the patient withdrew or the clinic cancelled.
- **What:**
  - A new final operation state, `cancelled` ("Cancelled before it was sent"), and step `cancelled`, migration `connector 0007`. It is in `FINAL_STATES`.
  - `connector.cancel_unsent(subject_ref, operation_type, reason, actor_ref)` cancels only `pending` operations: queued, held, or waiting to retry after a call that certainly did not arrive. Each one gets a chained step, an audit row and the event `connector.operation.cancelled.v1` (catalogue and AsyncAPI). The event closes any "Settle a partner operation" work for it.
  - The patient's `withdraw` (reason `consent_withdrawn`) and the clinic's `cancel` (reason `request_cancelled`) cancel the unsent order. One that was sent, received or is unknown is left to reconciliation: it may have arrived and is never "taken back". The lab sees the withdrawal in its app.
  - The staff console shows "Cancelled before it was sent" among finished operations.
- **Tests:** `test_order_reconciliation.py` (a lost answer is asked about, one order at the lab; a lost order goes again only with the same key; withdrawing or cancelling before sending cancels it; one that may have arrived is not cancelled).

### DEV-610: a clinic can end one partner connection without losing what is open (GHE-13 T-39, 11 December 2026)

- **Why:** T-39: a disconnect with a pending pathway must create an assigned human reconciliation task. Suspending a whole customer already held its open requests and assigned them (DEV-169, DEV-170), with a 3-day escalation (DEV-303). But a clinic could not end a single connection: every clinic could send to every partner.
- **What:**
  - `ExchangeDisconnection` (clinic_tenant_ref, partner_tenant_ref, reason, disconnected_by_ref, reconnected_at, reconnected_by_ref), migration `exchange 0020`. At most one open row per pair. It is kept after reconnection as the record.
  - `POST exchange/partners/{partner}/disconnect {reason}` and `.../reconnect`, for a clinic administrator (R13) only, each audited.
    - The reason is 5 to 200 characters and never an NHS number.
    - Disconnecting holds every request still open with that partner and assigns it to its sender (`on_hold_owner_ref`), with an `on_hold` step. The 3-day escalation to the administrator applies.
    - New requests to that partner are refused (403).
    - Reconnecting releases them, unless the partner is itself suspended.
    - A partner's reinstatement no longer releases requests from a clinic that has disconnected it.
  - `GET exchange/partners` says `disconnected` for each partner, and `can_disconnect`.
  - Staff console (Partner requests): a "Partners you work with" card with Disconnect (and a reason) or Reconnect. Disconnected partners are left out of the send forms in the console and the doctor app.
  - Registries: `partner_tenant_ref`, `disconnected_by_ref` and `reconnected_by_ref` in identifiers; the route in the capability gate; the consumer contract regenerated.
- **Tests:** `test_partner_disconnect.py` (held and assigned to the sender, new requests refused, the lab cannot move them, the sender may cancel; escalated after 3 days; reconnecting releases them; a suspension and a disconnection never undo each other; administrator only, with a clean reason).

### DEV-611: a certification binds countries, use cases and the approved contract (GHE-13 T-44, 11 December 2026)

- **Why:** T-44: the certification matrix binds partner, region, use case, version and approved contract. A certification was tied to the partner and its interface version only (DEV-230). A partner certified for one thing in one country was live for everything everywhere.
- **What:**
  - `ConnectorCertification.regions`, `use_cases` and `contract_ref`, migration `connector 0008`.
    - Use cases: booking, lab_order, pharmacy_request, homecare_referral.
    - Regions: ISO 3166 alpha-2 codes, 1 to 30 of them.
    - The contract reference is 3 to 40 characters.
  - Support sets the scope when enrolling (`enrol` with a body) or later with the new step `POST platform/connectors/{key}/scope`, only while in the sandbox. Accepting a developer's application still enrols without a scope.
  - `certify` and `live` are refused (422, field `scope`) without all three. Once certified the scope cannot change (409): a wider use needs a new certification.
  - `is_live(key, region=, use_case=)` is true only for a covered country and use case. An unknown country is never covered. The booking flow checks bookings in the customer's country, and a lab's order system is checked for the order's kind in the clinic's country.
  - Platform console (Partner systems): each certification shows what it covers, or that it has none yet, and a sandbox certification has a scope form.
  - `contract_ref` is in the identifiers catalogue.
- **Note:** a certification that went live before DEV-611 has no scope, so it is no longer live for bookings or orders until it is certified again with one. The development database had none.
- **Tests:** `test_certification_scope.py` (nothing certified or live without a scope; the scope is checked, set by support, frozen once certified; live only for a covered country and use case; a clinic cannot book through a partner certified only for lab orders; the overview shows the scope). The certification test helpers enrol with a default scope (GB; bookings and lab orders).

### DEV-612: a change of authentication or interface is checked and recertified by risk (GHE-13 T-48, 11 December 2026)

- **Why:** T-48: a material profile or authentication change requires a compatibility check and risk-based recertification. A new profile version already started again in the sandbox (DEV-230). But a change of authentication was not detected, there was no automated compatibility check, and every change took the same full path whatever its risk.
- **What:**
  - Adapters may declare `auth_scheme`: `hmac_sha256` (every HTTP partner adapter, which signs its calls), `oauth2_client_credentials`, `mtls` or `api_key`. "" means not declared.
  - `ConnectorCertification` gains `auth_scheme`, `idempotent`, `compatibility` and `carried_from_version`, migration `connector 0009`. Uniqueness is now per key, version AND auth scheme, so a change of either is a new certification and the partner is not live until it is certified.
  - `compatibility(key)`:
    - Checks that the adapter can submit and query, states its idempotence, uses a known auth scheme and has a well-formed version.
    - Compares it with the last LIVE certification. Risk is `new`, `high` (auth changed, major version changed, idempotence lost) or `low`.
    - It runs at enrolment and is stored with the certification. `certify` needs one that passed (422, field `compatibility`).
    - `GET platform/connectors/{key}/compatibility` reports it and changes nothing. It is a separate route so the step route's answer stays as released.
  - `POST platform/connectors/{key}/carry_over`: a safety officer (R12) certifies a LOW-risk change on the strength of the live version before it, copying its scope. A support officer who did not carry it over puts it live. Any other risk gets 409: the sandbox again.
  - The overview shows each adapter's auth scheme and, for a version not yet enrolled, what its change means.
  - Platform console: the risk and its reasons, a failed check, a "carried over from" line, and a Carry over button for a safety officer.
- **Note:** an HTTP partner certified before DEV-612 was certified with no auth scheme. Its adapter now declares `hmac_sha256`, so it needs certifying again. The development database had none.
- **Tests:** `test_recertification.py` (a change of authentication is not live until certified from the sandbox and cannot be carried over; a minor version is carried over by a safety officer and put live by someone else; a major version or lost idempotence is high risk; a failed check blocks certification; the overview explains a change before enrolment).

### Merge of main (PR #16, maruthi) into venky (14 December 2026)

- **The same reminder, built twice.** main's DEV-598 and venky's DEV-606 both remind about an unreviewed critical result, using the same column `critical_reminded_at`.
  - **Kept:** venky's job (`exchange.jobs.chase_critical_all`), after one hour, by email, text and push, with the result shown overdue to staff.
  - **Taken from main:** it leaves out withdrawn, held and disputed results; it uses main's own reminder email (`critical_result_reminder`); the doctor's page says when the reminder went out.
  - **Removed:** main's second job (`comms.critical_reminders`, `remind_unreviewed_critical`, `critical_unreviewed`, `mark_critical_reminded`). Otherwise two jobs would have chased the same result.
- **One column, two migrations.** Both `exchange/0018_critical_reminded` (main) and `exchange/0019_critical_reminder` (venky) now add the column only if it is missing, and only 0019 declares it. `0022_merge_critical_reminders` joins them, so a fresh database, one that ran main and one that ran venky all migrate cleanly.
- **Traces:** each conflicting row kept the side with the newer evidence.
  - **From main:** T-11 (`test_partner_patient_reads.py`) and identity AT-32.
  - **Rewritten:** T-45, citing venky's `test_safety_test_gate.py`, because the file main cited does not exist here.
  - **Recounted:** every Totals line, from the rows. main's own lines were out of date.
- **Screens:** the doctor's results keep venky's overdue mark and main's "a reminder went out" line. The partner operation keeps venky's required note when settling by hand (DEV-608), and main's rule that a suspended connector cannot be tried again (DEV-602).
- **Numbers:** main's DEV-595, 596, 598, 601, 602 and 603 are different decisions from venky's entries with the same numbers. Both are kept, as at the last merge.

### Note: trace documents refreshed against the code (8 December 2026)

- The API, identity, packs, safety and workflow traces were checked row by row against the tests. Rows that changed say "(updated 2026-12-08)". Totals now: API 16 met, 42 partly, 5 not built; identity 12 / 24 / 4; packs 7 / 25 / 4; safety 13 / 39 / 2; workflow 33 / 24 / 3.
- **Numbering found wrong:** earlier summaries cited DEV-582 and DEV-583, which do not exist. DEV-415 and DEV-417 were replaced by DEV-379, DEV-565, DEV-357 and DEV-564. The docstrings in `test_batch9_batch10.py` use main's numbers, not this branch's.

### Note: the whole backend suite, run once on 23 November

3,097 passed, 2 skipped, 4 failed (3 hours). The 4 failures were the API and event snapshot checks, because code was changed while the run was going (the merge events of DEV-365 and the endpoints of DEV-366 to DEV-368 were added after it started). Run again on the final code, the event catalogue and OpenAPI tests pass (31 passed, then the snapshot refreshed for the last new endpoint: 7 passed).

## B. Open and not ours to decide (ESCALATE)

| ID | Question | Docs ref | Owner |
|---|---|---|---|
| DEV-011 | First market, buyer and journey (we use J1 for learning only) | ADR-07 | Board / Commercial |
| DEV-012 | Zoiko's legal operating role per service (infrastructure vs marketplace vs provider) | ADR-06 | Board + Legal |
| DEV-013 | Retention periods, key rotation, transfer destinations per data class and market | ADR-10 | Legal / Privacy / DPO |
| DEV-014 | One incident-severity scale: SEV-C/1..4 (GHE-18) vs SEV-0..3 (GHE-20) vs P0..P3 (GHE-09). Only GHE-20 gives SEV-0 to SEV-3 meanings (as proposed internal classes); we now use GHE-20's SEV-0 to SEV-3 as a temporary choice (DEV-118; it was low, medium, high before) | GHE-09/18/20 | Security + SRE + Clinical Safety |
| DEV-015 | Statuses the docs never enumerate: qualification status, JIT-grant status, claim verification status, partner operation full list, webhook subscription full list, rights-case state, actor status | GHE-06/09/13/05 | Module owners |
| DEV-016 | Cloud provider, IAM vendor, message broker | ADR-08 | CTO |
| DEV-041 | May Zoiko store clinical notes and results at all, and with what encryption | ADR-06, DEV-024 | Board + Legal + Privacy |

## C. Verification debt (things we have not checked ourselves)

- GHE-02 (buyer economics and journey prioritization) has not been read.
- Table and field details for GHE-04..09, 11..14, 16..23 came from four agent extractions and were not re-verified line by line against the source files.
- `/readyz` and the Postgres connection have not been run (Docker Desktop was off).
- Nothing has been reviewed by your lead or a clinical-safety owner.

## Merged from the maruthi branch (30 November 2026)

These entries were written on the maruthi branch while main used the same numbers for other decisions. They are renumbered here; comments in the code written on maruthi still say the old number. Where main had already built the same thing, main's version was kept and the maruthi entry says so at its end.

| Old number (maruthi) | Number here |
|---|---|
| maruthi DEV-318 | DEV-504 |
| maruthi DEV-319 | DEV-505 |
| maruthi DEV-320 | DEV-506 |
| maruthi DEV-321 | DEV-507 |
| maruthi DEV-322 | DEV-508 |
| maruthi DEV-323 | DEV-509 |
| maruthi DEV-324 | DEV-510 |
| maruthi DEV-325 | DEV-511 |
| maruthi DEV-326 | DEV-512 |
| maruthi DEV-327 | DEV-513 |
| maruthi DEV-328 | DEV-514 |
| maruthi DEV-329 | DEV-515 |
| maruthi DEV-330 | DEV-516 |
| maruthi DEV-331 | DEV-517 |
| maruthi DEV-332 | DEV-518 |
| maruthi DEV-333 | DEV-519 |
| maruthi DEV-334 | DEV-520 |
| maruthi DEV-335 | DEV-521 |
| maruthi DEV-336 | DEV-522 |
| maruthi DEV-337 | DEV-523 |
| maruthi DEV-338 | DEV-524 |
| maruthi DEV-339 | DEV-525 |
| maruthi DEV-340 | DEV-526 |
| maruthi DEV-341 | DEV-527 |
| maruthi DEV-342 | DEV-528 |
| maruthi DEV-343 | DEV-529 |
| maruthi DEV-344 | DEV-530 |
| maruthi DEV-345 | DEV-531 |
| maruthi DEV-346 | DEV-532 |
| maruthi DEV-347 | DEV-533 |
| maruthi DEV-348 | DEV-534 |
| maruthi DEV-349 | DEV-535 |
| maruthi DEV-350 | DEV-536 |
| maruthi DEV-351 | DEV-537 |
| maruthi DEV-352 | DEV-538 |
| maruthi DEV-353 | DEV-539 |
| maruthi DEV-354 | DEV-540 |
| maruthi DEV-355 | DEV-541 |
| maruthi DEV-356 | DEV-542 |
| maruthi DEV-357 | DEV-543 |
| maruthi DEV-358 | DEV-544 |
| maruthi DEV-359 | DEV-545 |
| maruthi DEV-360 | DEV-546 |
| maruthi DEV-361 | DEV-547 |
| maruthi DEV-362 | DEV-548 |
| maruthi DEV-363 | DEV-549 |
| maruthi DEV-364 | DEV-550 |
| maruthi DEV-365 | DEV-551 |
| maruthi DEV-366 | DEV-552 |
| maruthi DEV-367 | DEV-553 |
| maruthi DEV-368 | DEV-554 |
| maruthi DEV-369 | DEV-555 |
| maruthi DEV-370 | DEV-556 |
| maruthi DEV-371 | DEV-557 |
| maruthi DEV-372 | DEV-558 |
| maruthi DEV-373 | DEV-559 |
| maruthi DEV-374 | DEV-560 |
| maruthi DEV-375 | DEV-561 |
| maruthi DEV-376 | DEV-562 |
| maruthi DEV-377 | DEV-563 |
| maruthi DEV-378 | DEV-564 |
| maruthi DEV-379 | DEV-565 |
| maruthi DEV-380 | DEV-566 |
| maruthi DEV-381 | DEV-567 |
| maruthi DEV-383 | DEV-568 |
| maruthi DEV-384 | DEV-569 |
| maruthi DEV-385 | DEV-570 |
| maruthi DEV-386 | DEV-571 |

### DEV-504: a test that delivery attempts never show the message (GHE-13 T-54)

- **What was done:** no product change, a proof. `test_support_view.py` asserts the exact fields the delivery attempt list returns (status, counts, owner, a fingerprint, no message body, and the sent text and its references appear nowhere in the answer), and that a Zoiko support login (R11) is refused (403) on a clinic's delivery and inbound-event lists. T-54 stays **partly**: there is no separate view that lets regional support inspect attempts.
- **Checked:** 2 tests passed; ruff clean.

### DEV-505: UK Core checks in the FHIR checker (LEAD DECISION, follows DEV-315 and DEV-316)

- **Decided by the lead (18 Nov 2026, DEV-316):** the first country profile is UK Core, pinned to FHIR R4 (4.0.1).
- **What was done:** `foundation.fhir.validate(resource, profile="uk-core")` adds the UK Core rules **we are sure of** on top of the base checks: the request or report code must include a **SNOMED CT** coding (`http://snomed.info/sct`); every SNOMED CT code, including a report's conclusion codes, must be a real-looking **concept identifier** (6 to 18 digits, no leading zero, the **Verhoeff** check digit, partition 00 or 10); and **an NHS number is never accepted anywhere in a message**, whether as an identifier with the NHS number system or written in any text (Zoiko's own rule, DEV-222: a partner learns who a patient is only through the patient's agreement, DEV-300). Without the profile the base check is unchanged; an unknown profile is refused. The UK Core profile addresses are recorded for later use.
- **TEMPORARY:** these are not the whole UK Core profile. The full rules (cardinalities, value sets, the UK Core Patient and Organization references) must be checked against the **published UK Core package** before anything relies on them; nothing here downloads or reads it.
- **Not built:** the intake (`modules/integration/fhir.py`, another piece of work) still calls the base check only; switching it to `profile="uk-core"` is one line but changes what it accepts, so it is left to that work's owner with its own tests. Code mapping and the review queue for unmapped codes (design step 4) are not built.
- **Checked:** 13 new tests in `test_fhir_validator.py` (41 in all): SNOMED-coded resources accepted; LOINC-only accepted by the base check but refused by UK Core; bad SNOMED identifiers refused (wrong check digit, leading zero, too short, a description id); the check digit verified on known SNOMED CT concepts; conclusion codes checked; an NHS number refused by system and in free text; an unknown profile refused. ruff, mypy and import-linter clean.

### DEV-506: the notes list and the employer's code list page too (follows DEV-171)

- **What was done:** `GET /clinician/notes?patient=` and `GET /programme/codes` accept `?limit=&cursor=` and return `next_cursor`, with the same signed cursor as DEV-171 (one login, one list, 15 minutes, rights checked on every page). The notes cursor belongs to one patient's list and one doctor: another doctor cannot reuse it, and another doctor's draft is never in any page. Without the parameters both lists behave as before (the notes list had no cap at all; the code list was capped at 500). T-07 stays **partly**: lists in modules other than mine still return a fixed number.
- **Checked:** 1 new test in `test_clinical_notes.py` and 1 in `test_programme.py`; both files passed (41 tests); mypy clean.

### DEV-507: the live FHIR intake applies the UK Core checks (LEAD DECISION, follows DEV-319)

- **Decided by the project lead (19 Nov 2026):** switch it on now.
- **What was done:** the intake (`modules/integration/fhir.py`) now validates every message with `profile="uk-core"`. A message whose request or report code has **no SNOMED CT code** (for example LOINC only), a SNOMED code that is not a real-looking concept identifier, or an NHS number anywhere, is **held in quarantine** for a person and moves nothing; nothing is lost. The intake's own test payloads now carry a SNOMED CT code next to their LOINC code.
- **Checked:** 1 new test in `test_fhir_intake.py` (a LOINC-only report is held with "code required" and no exchange step is taken); the FHIR intake, API and validator tests: 55 passed.

### DEV-508: partners' local codes are mapped to SNOMED CT by two people, never guessed (LEAD DECISION, GHE-13 T-29; FHIR design step 4)

- **Decided by the project lead (19 Nov 2026):** Zoiko decides, two people: regional support proposes, a different person, the clinical safety officer, approves.
- **What was done:** a new module `modules/codemap` in Zoiko's platform space (migration `codemap/0001`, row-level security). After a signed FHIR message is taken in (accepted or quarantined), every **local** code it carries next to SNOMED CT (in the request or report code and the conclusion codes) is listed **once**, counting repeats, as *needs review*; a refused message lists nothing, and listing can never break the intake or change the message. Regional support (R11) **proposes** the SNOMED CT concept a code means (checked as a real-looking concept id); a **different** person, the clinical safety officer (R12), **approves** it, or **rejects** it with a fixed reason (no equivalent, wrong match, other), which sends it back for a new proposal. Nobody decides their own proposal. `codemap.lookup` answers only with an **approved** match, never a proposal or a guess. The platform app has a **Code mapping** page. Routes: `GET /platform/codemaps`, `POST /platform/codemaps/<id>/propose|approve|reject`.
- **Not built:** using an approved mapping inside the intake (adding the SNOMED CT code to a stored message), and a count of codes waiting on the platform home screen.
- **Checked:** `test_codemap.py` (9 tests: listed once and SNOMED not listed; support proposes and a different safety officer approves; only support proposes and only a safety officer decides; nobody decides their own proposal; proposals must be real SNOMED ids; reject and re-propose with fixed reasons; reject with no proposal; Zoiko staff only; a taken-in message lists its codes and a refused one nothing); with identifiers and contracts 58 passed; OpenAPI, contract, event, prohibition and FHIR tests 36 passed (snapshot refreshed); the platform app type-checks and its every-page robot passes.

### DEV-509: a coded order goes to the lab's own system when the patient agrees (LEAD DECISION, FHIR design step 3)

- **Decided by the project lead (19 Nov 2026):** the order is sent when the patient agrees; the lab chooses its order system in the partner app.
- **What was done:**
  - **The lab's choice:** `GET/POST /portal/order-system` lets a lab, pharmacy or home-care partner choose the system that receives its orders, only among systems Zoiko has certified and put live (DEV-230); the pretend system only in development; "" means the partner app only. The partner app's Incoming requests page has the choice.
  - **A coded order:** a clinic (the doctor app's order form) may give a **SNOMED CT** code with an order; a bad code is refused. Only a coded order can go to a lab's system; an uncoded one stays in the partner app. Migration `exchange/0007_order_code`.
  - **Sent on agreement:** when the patient agrees (DEV-300), a coded order to a lab that has chosen a live system is queued on the partner connector (`modules/connector`), which already handles retries, unknown outcomes and the circuit breaker. **The patient's own "I agree" is the authority**: it is the receipt, so the audit and the operation say the patient asked. Asking twice sends once (one key per request and agreement). The queued request is **references only** (request, order number, SNOMED code, kind, urgency, agreement time): no name, birth date or patient reference. The FHIR `ServiceRequest` is built from these at send time by `foundation.fhir.service_request`, which always passes the UK Core checks and names nobody (the subject is a per-order pseudonym). Nothing is sent without a code, a chosen live system or an agreement, and a failure never undoes the agreement.
  - **Connector:** `request_operation` takes one new, backward-compatible flag, `receipt_without_organization`, so a patient's own decision (made for the patient, not at an organisation) is checked exactly; agreed with the connector's owner.
  - **Fix found on the way:** the FHIR intake imported the exchange's tables directly, which broke the import contract; it now uses `exchange.delivery_lookup`. **Open point:** that lookup ran in the clinic's space and could not work under row-level security. **Fixed in DEV-326.**
- **Not built:** a real FHIR adapter for a named lab (only the pretend one exists), the patient's name and birth date in FHIR (a Patient resource), corrections and versions (step 5).
- **Checked:** 4 new tests in `test_exchange.py` plus the order-system test (119 exchange, connector and booking-flow tests passed); 2 builder tests in `test_fhir_validator.py`; intake tests 14 passed; OpenAPI, contract, identifier, contract-migration and prohibition tests 63 passed (snapshot refreshed); import contracts kept; mypy clean; the doctor and partner apps type-check; browser robots 21 and 23 pass.

### DEV-510: how long notes are kept, guardians and children's notes, and the production switch (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** keep notes by the NHS rules; a guardian reads a child's notes only while the child is under 16, and a doctor can keep a single note from the guardian; notes stay off in production until the clinical safety review signs them off.
- **What was done:**
  - **Retention (NHS Records Management Code):** adults, 8 years after the last care; children, until their 25th birthday, or 26th if they were 17 at the last care; whichever is later. It is counted from the patient's **last** note, so recent care keeps every older note. With no known birth date nothing is erased (a child's notes must never go early). A daily worker job (`clinicalnote.retention`) erases the **text** of the note and its addenda; the row stays, so the record that a note existed is kept, and the erasure is audited. The doctor and patient apps say a note was erased. The job runs even with the switch off. Migration `clinicalnote/0003`.
  - **Guardians:** a new part of a guardian's grant, `notes`, separate from `records` (which stays closed, DEV-110). The guardian role (R02) may read notes only with that part, and the patient app shows a child's notes only while the child is **under 16** (checked against the birth date on file; none on file means no). Reads are audited as `read_by_guardian`, and the list says whose note it is. The staff app offers the new part when approving a guardian; the patient app's family page names it.
  - **Keeping one note from a guardian:** the author can tick "Keep this note from a parent or guardian" (`POST clinician/notes/{id}/guardian {hidden}`); the patient still sees it. Audited.
  - **The switch:** on by default in development; in production the app refuses to start with notes on unless `ZOIKO_NOTES_SAFETY_SIGNOFF` names the clinical safety review's sign-off.
- **Not built:** reading notes for a person who has died (the NHS rule of 8 years after death needs a recorded date of death); a review step before erasure (the NHS code expects one for records of long-term value); guardians of adults who lack capacity.
- **Checked:** 7 new tests in `test_clinical_notes.py` (39 with the prohibition tests passed); family, guardian-scope, people and policy tests 86 passed; import contracts kept; mypy clean on a fresh cache; the doctor, patient and staff apps type-check.

### DEV-511: corrections and versions of a lab result (FHIR design step 5, T-30)

- **Context:** the FHIR design says a later report that corrects an earlier one is stored as a new version that supersedes it, and the original stays traceable, the same rule as notes. No lead decision was needed; the clinical choices below follow that rule and are safe defaults the lead may change.
- **What was done:**
  - **A new version, the old one kept:** `exchange.correct_result` replaces the current result (reference, summary, rating) and keeps the one it replaces in a new table, `ExchangeResultVersion`, exactly as delivered, with who delivered it and whether it had been reviewed. It is never changed or deleted. The summary stays encrypted, bound to its request. Migration `exchange/0008_result_versions` (row-level security on).
  - **Review again:** a corrected result goes back to "result available", so a clinician must review the new version even if the old one was reviewed. A correction to **critical** emails the person who ordered it, as a first delivery does (DEV-310).
  - **Why it changed:** a fixed choice, the FHIR DiagnosticReport statuses `corrected`, `amended`, `appended`. The same correction sent twice changes nothing. No new agreement from the patient is needed: a correction to a result already given must always reach the doctor.
  - **Partner app:** "Send a correction" on a delivered request (`POST exchange/incoming/{id}/correct`). **Doctor app:** the result shows its version and why it changed, and each earlier version opens below it.
  - **FHIR intake:** a `DiagnosticReport` with status `corrected`, `amended` or `appended` for a result already delivered becomes a new version; before any delivery it is simply delivered. One with status `cancelled` or `entered-in-error` is **held in quarantine for a person**: a withdrawn result is never applied automatically.
- **Not built:** withdrawing a result (the held message is the signal; a person acts on it with the lab); telling the patient about a correction; the FHIR intake still sends no critical-result email itself (only the partner app's delivery does; this was already so before this change).
- **Checked:** 5 new tests in `test_exchange.py` and 3 in `test_fhir_intake.py`; exchange, contract, identifier, OpenAPI and public-id tests 137 passed (snapshot refreshed); FHIR intake 13 passed; import contracts kept; mypy clean; the doctor and partner apps type-check.

### DEV-512: a lab's FHIR report now really reaches the doctor; critical alerts from FHIR (fix)

- **What was wrong:** the FHIR intake looked the request up with an unscoped query, then tried to change it from inside the clinic's space. The exchange lives in Zoiko's platform space, so its own tenant filter never found the row: **a valid `DiagnosticReport` was held in quarantine as `exchange_conflict` instead of delivered**, and under production row-level security even the lookup would have failed. The unit tests mock the exchange, so they never saw it. This was the open point recorded in DEV-323.
- **What was done:** the intake now does all exchange work inside the platform space (the same way the screens do), and `exchange.delivery_lookup` is scoped to the bound tenant, so it works under row-level security. A quarantine row is still written in the clinic's own space. A critical result arriving by FHIR now emails the person who ordered it, once, as the partner app's delivery does (DEV-310).
- **Checked:** 3 new end-to-end tests in `test_exchange.py` that post a signed FHIR message through the real HTTP route: a report delivers the result and a later `corrected` one versions it; a critical report emails the orderer once, even when sent twice; a report for a request that is not the clinic's is held. They failed before the fix. FHIR intake and FHIR API tests 17 passed; import contracts kept; mypy and ruff clean.

### DEV-513: approved code mappings are used by the FHIR intake (FHIR design step 4, finished)

- **What was done:** before a message is checked against UK Core, a `code` that carries no SNOMED CT code of its own but has a local code with an **approved** mapping (DEV-322: proposed by one Zoiko person, approved by another) gets that SNOMED CT code added. A lab that sends only its own codes is then accepted instead of held for that alone. Only approved mappings count; a proposed or rejected one is never used. The partner's own codes stay in the message. Each use is audited (`integration.fhir_code_mapped`, reason `approved_code_mapping`, no content). A lookup failure never fails the intake; the message is then judged as it came.
- **Not built:** re-running messages already held for a missing SNOMED code once their mapping is approved (staff ask the partner to resend, as today); mapping inside `conclusionCode`.
- **Checked:** 2 new end-to-end tests in `test_exchange.py` (a local LOINC-only report is held, then accepted once its mapping is approved; a proposed mapping is never used); FHIR, exchange and codemap tests 34 passed; import contracts kept; mypy and ruff clean.

### DEV-514: regional support's view of delivery attempts (GHE-13 T-54)

- **What was done:** `GET platform/delivery-attempts`, for Zoiko's own staff only (R11, R12, in the platform space). For every customer in this region (this cell) that has any: counts by state (waiting, will be tried again, gave up, delivered), the attempts not yet delivered with **status only** (event type, state, tries, last answer, next try), and how many FHIR messages are held for the customer's staff (a count). Never the message, its fingerprint, the receiving address, who registered it, or any person. Customers with the most give-ups come first. Each look is recorded in the platform's audit chain. Support cannot resend; only the customer can (as before). The Platform app has a "Delivery attempts" page.
- **Checked:** 2 new tests in `test_support_view.py` (the exact fields support sees, nothing of the message or the address; only Zoiko staff may look, and each look is recorded); 4 passed; OpenAPI snapshot refreshed and contract tests 28 passed; mypy and ruff clean; the Platform app type-checks.

### DEV-515: a partner developer's sandbox with synthetic patients

- **What was done:** `foundation/synthetic.py` holds five fixed, made-up patients ("synthetic-001" to "-005", names starting "Synthetic Testpatient", birth dates in 1900 or 2099), one per case a developer must try: normal, abnormal and critical results, a correction, and a message the intake holds (local code only). For each, the FHIR order Zoiko would send (built with `fhir.service_request`) and an example report back, and whether the intake would accept or hold it. Nothing is stored or read from the database, so no synthetic record can mix with real ones. `GET portal/sandbox` serves them; `POST portal/sandbox/check` checks a developer's own resource against the intake's rules (FHIR R4 + UK Core) and says accepted or held and why, keeping nothing (64 KB at most). Partner developers (R10) only. The Partner app's developer area has a "Sandbox" page.
- **Not built:** a pretend clinic in which a developer places synthetic orders end to end (the pretend partner covers development); sandbox keys separate from live keys.
- **Checked:** `test_sandbox.py`, 3 tests (every synthetic patient is plainly synthetic and its messages behave as promised; only a partner developer gets the sandbox; the checker says accepted or held and why, and refuses a huge message); OpenAPI and contract tests 61 passed (snapshot refreshed); mypy, ruff and import contracts clean; the Partner app type-checks.

### DEV-516: measured values of a lab result, for the treating doctor (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** labs may also send individual values (each with unit and normal range); only the treating doctor sees them, encrypted like the summary; the summary and the rating stay.
- **What was done:**
  - **Exchange:** a delivery or a correction may carry up to 50 values: a name (80 characters), an optional SNOMED CT code, a value (a number, or a text of up to 40 characters), and an optional unit, normal range and flag (normal, high, low, abnormal, critical). Nothing else is accepted, so no free text can hide in them; values always come with the lab's overall rating. They are stored **encrypted** (`result_values_enc`, migration `exchange/0009_result_values`) and returned only by the treating doctor's result read (DEV-307 rule), never in a list (lists say only `has_values`). A correction keeps the earlier version's values with it (DEV-325).
  - **FHIR:** the intake accepts a `Bundle` of type `collection` holding exactly one `DiagnosticReport` and the `Observation`s its `result` lists, every one exactly once and about the same subject. An `Observation` holds only status, a SNOMED CT code (UK Core), a quantity or a short text, up to two normal ranges and an interpretation (N, A, H, L, HH, LL, AA, CRIT map to the flags). A single report with no values works as before.
  - **Screens:** the partner app's delivery and correction forms have a "Measured values" table; the doctor app shows the values as a table with the normal range and flag, and each earlier version's values below it.
- **Not built:** showing values to the patient (the lead chose the doctor only); trends across results; approved code mappings inside a Bundle's entries (only a single report's own code is mapped, DEV-327).
- **Checked:** 3 validator tests, 4 exchange tests (only the treating doctor reads values; bad values refused; stored encrypted and kept with an earlier version; a lab's FHIR Bundle delivers its values end to end); exchange, FHIR, sandbox, OpenAPI, contract, identifier and public-id tests 210 passed before DEV-331, then the FHIR and exchange end-to-end tests again after it; mypy, ruff and import contracts clean; the doctor and partner apps type-check; browser robots 21 and 23 pass.

### DEV-517: Zoiko ids in FHIR messages (fix)

- **What was wrong:** a Zoiko id is URL-safe base64 and may contain "_", which a FHIR id may not. So, at random, about half of all orders had an id the FHIR rules refuse: the order Zoiko sends to a lab's own system (DEV-323) failed to build (silently, since a send failure never undoes the patient's agreement), and a lab's report pointing at such an order was held. The full exchange test run caught it as a test that failed only sometimes.
- **What was done:** `fhir.to_fhir_id` writes "_" as "." (allowed in FHIR, never in our ids) and `fhir.from_fhir_id` turns it back. The order we build uses it, and the intake turns the report's `basedOn` back into our id. A test converts 300 random ids both ways and checks every order built from them passes UK Core.
- **Partners must know:** in FHIR, our request ids appear with "." in place of "_"; a partner echoes them back unchanged.

### DEV-518: a patient sees a result's values a day after the doctor reviewed it (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** patients see their result values only after a doctor has reviewed the result, plus 24 hours (the same delay as notes); a critical result is never shown before review.
- **What was done:** `GET exchange/mine/{id}/values` returns the measured values (DEV-330) of one of the patient's own results once the CURRENT version is reviewed and 24 hours have passed; before that, or for anyone else, it is not found. A correction sends the result back to review, so its values wait again. The lab's summary text is not shown to the patient (it is written for clinicians). Every read is audited (`exchange.values_read_by_patient`). The patient's list says `values_ready`; the patient app shows "See the measured values" with a table of values, units and usual ranges. A guardian sees none (results are a "records" class, never granted, DEV-110).
- **Checked:** 3 new tests in `test_exchange.py` (values only a day after review and never before; a correction waits again; nobody else reads them); 22 related tests passed; the patient app type-checks.

### DEV-519: recording that a patient has died (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** a clinic administrator records the date of death with how the clinic knows; it closes the patient's bookings and reminders and starts the 8-year notes clock; audited, correctable by a second person.
- **What was done:** `POST people/{id}/death {died_on, source}` (clinic administrator, R13, for a patient connected to their site): the date (never in the future, not before 1900) and a fixed source (death certificate, hospital notice, family notice, other) are stored on the patient record (migration `trust/0028_person_death`). The patient's future bookings are cancelled with the new clinic reason "The patient has died", which also stops their reminders. **Nothing more is sent to the patient**: no notification, email or text (a family member might read "your appointment was cancelled"). Recording the same thing twice changes nothing; a different date is refused until it is withdrawn. `POST people/{id}/death/withdraw {reason}` (recorded in error, wrong patient) only by a **different** administrator; cancelled bookings are not restored. Both steps are audited. Notes are kept **8 years after death** (NHS rule), whatever the age. The staff app's patient details have a "Death" card.
- **Not built:** stopping the deceased patient's own login (it still signs in; a guardian's access is unchanged); closing waiting-list entries and open partner requests; telling the treating doctors.
- **Note for the other session:** this adds `trust` migration 0028; if you also add one, the numbers need merging.
- **Checked:** `test_death.py`, 5 tests (an administrator records it and the future booking is cancelled; only an administrator, with valid input; only a second administrator withdraws; the 8-year clock; no notice reaches the family); notification tests still pass (15 with these); mypy, ruff and import contracts clean; the staff app type-checks.

### DEV-520: a text to the doctor when a result they ordered is critical (LEAD DECISION: text messages next)

- **Decided by the project lead (19 Nov 2026):** text messages next. Most of texting already existed (DEV-194 Twilio and approved wording, DEV-198 phone codes, DEV-200 breaker, DEV-228 market switch, the `console` stand-in for development; patients already get reminders and updates by text when they turn texts on). The gap was the critical-result alert, which only emailed.
- **What was done:** a clinician (or other clinic staff) can give their own mobile number (`staff/alert-phone`), prove it with the same 6-digit code flow as patients, and turn on "text me when a result I ordered is critical" (only once proved). The number is stored **encrypted**, compared only by its keyed fingerprint, and shown masked. The critical alert (partner app or FHIR, DEV-310, DEV-326) now also queues a text from a new approved template, "A result needs your attention on Zoiko Access. Please sign in now.", never what the result is or whom it is about, and only where texts are switched on for the market (DEV-228). Migration `comms/0006_alert_phone`. The doctor app's "My account" page has an "Urgent alerts by text" card.
- **Not built:** texts for the 3-day hold escalation to administrators; push notifications; a real provider account (Twilio values are still to be supplied).
- **Checked:** `test_alert_phone.py`, 4 tests (prove the number, then the critical alert texts the fixed wording; no text unproved or unasked; stored encrypted, wrong code refused; patients have no alert number); the existing text, phone-check and text-market tests still pass (45 with these); OpenAPI snapshot refreshed and contract, identifier, public-id and prohibition tests 64 passed; no missing migrations; mypy, ruff and import contracts clean; the doctor app type-checks.

### DEV-521: a deceased patient's own login stops (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** when a death is recorded, the patient's own login can no longer sign in; reversed if the death is withdrawn. (Waiting lists, open lab requests and telling the doctors were not chosen.)
- **What was done:** sign-in, every signed session and the development sign-in refuse a login that is a patient's OWN login while that patient is recorded as having died (`trust.auth.login_of_deceased`), with the same answer as any failed sign-in (no hint why). Nothing about the login is changed, so withdrawing the death (DEV-333) lets it straight back in. Guardians and staff are unaffected.
- **Checked:** 1 new test in `test_death.py` (signed out after the record, staff unaffected, back after the withdrawal); the sign-in tests still pass (44 with the death tests).

### DEV-522: the 3-day hold escalation is also texted to administrators who asked (LEAD DECISION)

- **Decided by the project lead (19 Nov 2026):** text too, with the same fixed wording style, once a day, only to administrators who turned it on.
- **What was done:** a clinic administrator (R13) who proved their own number (DEV-334) can turn on "text me once a day when partner requests have been on hold for more than 3 days". The hourly escalation job then queues one text a day per such administrator, from a new approved template, "Something at your clinic needs a decision on Zoiko Access. Please sign in.", never what or whom; only where texts are switched on for the market. The day last texted is kept (migration `comms/0007_hold_texts`), so a missing email address cannot make it repeat hourly. `trust.actors_with_role` lists who holds a role. The staff app's Settings page has the "Urgent alerts by text" card; the switch shows for administrators only.
- **Checked:** 1 new test in `test_alert_phone.py` (administrators only; once a day; never to one who did not ask; the fixed wording); escalation, text and alert tests 34 passed; OpenAPI snapshot refreshed and contract, identifier, alert and death tests 67 passed; no missing migrations; mypy, ruff and import contracts clean; the staff and doctor apps type-check.

## B. Open and not ours to decide (ESCALATE)

| ID | Question | Docs ref | Owner |
|---|---|---|---|
| DEV-011 | First market, buyer and journey (we use J1 for learning only) | ADR-07 | Board / Commercial |
| DEV-012 | Zoiko's legal operating role per service (infrastructure vs marketplace vs provider) | ADR-06 | Board + Legal |
| DEV-013 | Retention periods, key rotation, transfer destinations per data class and market | ADR-10 | Legal / Privacy / DPO |
| DEV-014 | One incident-severity scale: SEV-C/1..4 (GHE-18) vs SEV-0..3 (GHE-20) vs P0..P3 (GHE-09). Only GHE-20 gives SEV-0 to SEV-3 meanings (as proposed internal classes); we now use GHE-20's SEV-0 to SEV-3 as a temporary choice (DEV-118; it was low, medium, high before) | GHE-09/18/20 | Security + SRE + Clinical Safety |
| DEV-015 | Statuses the docs never enumerate: qualification status, JIT-grant status, claim verification status, partner operation full list, webhook subscription full list, rights-case state, actor status | GHE-06/09/13/05 | Module owners |
| DEV-016 | Cloud provider, IAM vendor, message broker | ADR-08 | CTO |
| DEV-041 | May Zoiko store clinical notes and results at all, and with what encryption | ADR-06, DEV-024 | Board + Legal + Privacy |

## C. Verification debt (things we have not checked ourselves)

- GHE-02 (buyer economics and journey prioritization) has not been read.
- Table and field details for GHE-04..09, 11..14, 16..23 came from four agent extractions and were not re-verified line by line against the source files.
- `/readyz` and the Postgres connection have not been run (Docker Desktop was off).
- Nothing has been reviewed by your lead or a clinical-safety owner.

### DEV-523: key management and outside sign-in (ADD, GHE-05 / ADR-10, GHE-06)

- **What was done (keys):** `foundation/keys.py` decides where the field-encryption keys come from: the environment (as before, development only), a **key file** that only the service can read (refused if other users can read it), or a **wrapped** key file whose keys are sealed under a key-encryption key held by a managed key service (the built-in stand-in reads it from `ZOIKO_KEY_WRAP_KEK`; a real service plugs in with `register_unwrapper`). A key ring is cached for a minute and reloaded when a setting changes. If every copy of a key is lost, the values it sealed are unreadable for ever, so a ring can be **split into shares** (Shamir, any `threshold` of `shares` rebuild it, fewer reveal nothing) with `manage.py field_keys split` and rebuilt with `combine`. `field_keys` also makes a new key (`new`), seals a ring (`wrap`) and shows where keys come from (`status`: fingerprints only, never a key). The release check now refuses a server whose keys sit in an environment variable unless `ZOIKO_ALLOW_ENV_KEYS=1` says so knowingly, and refuses a key ring that cannot be loaded. The platform console has a read-only **Keys and sign-in** page (`GET platform/keys`; every view is audited).
- **What was done (sign-in):** standard OpenID Connect (authorization code with PKCE) in `modules/trust/sso.py`, so one implementation serves Google and any company identity provider (Microsoft Entra, Okta, Auth0, Keycloak). `POST auth/sso/start` and `auth/sso/finish`; the sign-in pages show a button only for providers the server really offers (`GET auth/providers`). The one-time state lives ten minutes, is used up before anything else (a failed attempt still burns it), and only hashes of the state and nonce are stored. The ID token is accepted only if its RS256 signature checks against the provider's published keys, and issuer, audience, expiry, nonce and subject all check; `none` and shared-secret algorithms are refused. A person is matched by the provider's stable subject once linked; the first time, only by an email the provider verified AND the account verified itself, and never when two accounts share it. **No account is created from a provider's say-so.** Every failure is the same 401 as a wrong password, with the reason in the audit trail. Roles and permissions are decided by the policy engine exactly as for a password sign-in.
- **Configuration:** `ZOIKO_FIELD_KEY_PROVIDER`, `ZOIKO_FIELD_KEY_FILE`, `ZOIKO_KEY_WRAP_KEK`, `ZOIKO_KEY_UNWRAPPER`, `ZOIKO_ALLOW_ENV_KEYS`; `GOOGLE_CLIENT_ID` + `GOOGLE_CLIENT_SECRET`, `ZOIKO_SSO_PROVIDERS` (JSON list), `ZOIKO_SSO_REDIRECT_URIS` (exact sign-in page addresses), `ZOIKO_SSO_ALLOW_INSECURE` (development only).
- **Temporary rules to confirm:** which provider a real customer uses; whether staff and doctors must sign in by provider only (today it is an addition, not a requirement); the 10 minute state lifetime and one minute key cache are our choices; a 30-day "remember me" session is still only for the password form.
- **Not built:** unlinking a provider from an account; requiring SSO for a customer; multi-factor sign-in; a real key service adapter (a stand-in is included and the plug-in point is tested); automatic rotation (`rotate_field_keys` is still run by a person).
- **Checked:** `tests/test_keys.py` (providers, wrapped keys, recovery shares, the command, the release check), `tests/test_sso_token.py` (every ID-token check can refuse), `tests/test_sso.py` (the whole flow against a pretend provider: linking, refusals, single-use and expiring state, no secret kept or logged, row-level security) and the platform key page tests in `tests/test_console.py`; typecheck of the five apps.
- **After the merge (30 Nov 2026):** Superseded in part: keys now come from AWS KMS (DEV-396); the file and wrapped key rings and the platform Keys page were removed. Outside sign-in is kept and now ends in main's two-step check (DEV-380).

### DEV-524: consent register, age-of-majority review and a patient's control over family access (ADD, GHE-05 / GHE-06)

- **What was done:** (1) **Consent register** (`modules/consent`): a patient's choice about who may see part of their information, purpose by purpose, with an optional end date (it simply stops counting when it passes) and a chained, append-only history (`ConsentEvent`, row-level security, a database trigger that refuses change or removal). Nothing is shared without a choice. Insurance sharing now runs on it: a choice made through the register wins, a choice recorded before it existed still counts, and the older `coverage/sharing` switch writes both and can now carry `days`. (2) **Age-of-majority review** (`trust/age_review.py`, run a few times a day by `trust.age_review`): when a child reaches the age of majority, every active **parent or guardian** grant is suspended, marked `review_reason = age_of_majority` and announced (`delegation.age_review.v1`, references only). The person, through their own login, then **keeps** access (recorded as `age_reviewed_at`, so it is never suspended for age again) or **ends** it. Caregivers and legal agents are not age-bound. The clinic cannot resume a grant paused for age. (3) **A patient's own control** (`trust/access.py`, `api/access.py`, patient app "Privacy & Consent"): see everyone who may act for me and what they may do (proof shown by kind only), give a delegate **fewer** scopes or an **earlier** end date, end access, and say yes (for good or for N days) or no to each sharing choice. Access can never be widened from here: that stays a clinic decision after proof. Staff see why a guardian is paused on the Family requests screen.
- **Configuration:** `ZOIKO_AGE_OF_MAJORITY` ("GB=18,SG=21") and `ZOIKO_AGE_OF_MAJORITY_DEFAULT` (18). The age is a legal fact per country, so a deployment states it; we ship only the default.
- **Temporary rules to confirm (add to docs/LEAD-NOTE.md questions):** the default age of 18 and the list of age-bound relationships (parent, guardian); that a person with no login of their own cannot decide (the guardian's access stays paused and the clinic must help them make a login); that a child's confidentiality exceptions (for example adolescent services) are not modelled yet.
- **Not built:** consent purposes beyond insurance details (a purpose is added only when something real reads it); consent for a minor given by their guardian; sensitive-category exclusions for a delegate; telling the person by email that their guardian's access is paused.
- **Checked:** `tests/test_family_access.py` (the age rule on the birthday and the day before, by country, only parent and guardian, repeat-safe, confirmed grants never re-suspended; keep, end and narrow including every refusal; the overview shows only my own guardians and never a proof reference; the register: defaults, expiry, history chain, tamper detection, database trigger, row-level security, audit and events without personal details; insurance sharing on top of it), the existing family and insurance tests; typecheck of the patient and staff apps.

### DEV-525: Billing & Claims overview: insurance only, no money (ADD, TEMPORARY rule)

- **What was done:** the staff **Billing & Claims** page is now real but read only (`api/billing.py`, `GET staff/billing`). For this clinic's own patients it shows counts and a list: insured, insurance ending within 30 days, no insurance in force, and **not shared**. A second list, "Ask before the visit", names patients with a visit still to come (requested or confirmed, not cancelled) whose insurance is missing, ending soon, or not shared. It reads only what exists: the insurance patients recorded (coverage module) and bookings (scheduling module).
- **Privacy rules kept:** staff see a patient's insurance only when the patient chose to share it (DEV-096, default not shared). For a patient who has not shared, the page says only "has not shared": it is identical whether or not they hold insurance, and tests prove it. Member numbers are never returned (the last four characters only). Only the clinic's own patients appear (`trust.people_at_site`); another clinic's staff see none.
- **Temporary rules to confirm (add to docs/LEAD-NOTE.md questions):** the page reuses the existing `read:coverage` right at clinic level (clinic administrator R13 and clinic staff with that right). The 30 day "ending soon" window is our choice. The first draft listed every patient of the customer; it now lists only the clinic's own.
- **Not built:** prices, invoices, payments, entitlements, eligibility checks with an insurer, claims, the ledger, and the patient "Bills & Payments" screen. They wait on DEV-011 (first market) and DEV-012 (Zoiko's legal role per service), and the lead's note puts insurers out of the first release.
- **Checked:** 15 backend tests (what is shown, what must stay hidden, who may look, who may not); typecheck and build; page load and accessibility robots on the staff console.
- **After the merge (30 Nov 2026):** Kept, beside main's insurance status page (DEV-368), which was ported from this entry.

### DEV-526: referral journey on the workflow engine (ADD, GHE-12 / GHE-14 WF-16, WF-17)

- **What was done:** a released journey `J2.referral` (`modules/workflow/bundled/j2_referral.v1.json`) follows every new referral: **sent**, **acknowledged** (staff marked it received), **needs information** (waiting for the sender), then **accepted** or **declined**. It is kept beside the referral from the referral events (`modules/workflow/referral_journey.py`, started in `workflow/subscribers.py`); marking a referral received now also emits `referral.acknowledged.v1`. Timers only raise exceptions (never decide): not seen in 1 day, seen but not decided in 3 days, waiting for information 7 days. The staff **Referrals** screen shows each referral's journey step, and the **Journeys** and **Exceptions** screens list them like any other journey.
- **Rules kept:** the referral module still decides who may answer; the journey records afterwards. "Seen" is not "accepted": only a doctor's decision accepts or declines, and the journey records it with a clinician's acknowledgment as evidence. The journey itself refuses a step by the system or a partner. A referral sent before this change has no journey and none is invented for it. The referral and the patient's own views are unchanged.
- **Temporary rules to confirm (add to docs/LEAD-NOTE.md questions):** the three deadlines are our choice and are fixed in the released definition; the clinic's own response target (DEV-120) still drives the existing "not answered" flag and the two are not joined yet. It is on for every clinic (it only records, so there is no setting).
- **Not built:** a per-clinic response deadline in the journey; moving a referral between clinics as a journey step; carrying a referral over a partner connector.
- **Checked:** new tests in `tests/test_referral_journey.py` (the path through each outcome, repeats, refused decisions, a journey that has ended, no journey for an old referral, timers raising exceptions without closing, another clinic seeing nothing); typecheck and build of the operations app.
- **After the merge (30 Nov 2026):** Superseded: the referral journey runs as a standard template on main's workflow engine (DEV-394, DEV-211). This engine was removed.

### DEV-527: waiting-list journey on the workflow engine (ADD, GHE-12 / GHE-14)

- **What was done:** a released journey `J3.waitlist` (`modules/workflow/bundled/j3_waitlist.v1.json`) follows every new waiting-list request: **waiting**, **offered** a time, then **booked** or **left** (an unused offer goes back to waiting and can be offered again). It is kept beside the request from the waitlist events (`modules/workflow/waitlist_journey.py`, started in `workflow/subscribers.py`). The waitlist module now also emits `waitlist.joined.v1`, `waitlist.left.v1`, `waitlist.booked.v1` and `waitlist.returned.v1` (flat ids and the new state, with the login that acted for joining and leaving), beside the existing `waitlist.offered.v1`. Timers only raise exceptions (never offer or close): waiting 14 days, and offered but neither booked nor returned within 3 days. The staff **Waiting list** screen shows each request's journey step; **Journeys** and **Exceptions** list them like any other journey.
- **Rules kept:** the waitlist module still decides who is offered which time and when an offer goes back. An offer and a return are recorded as the product's own steps (the system); booking and leaving are a person's steps, and the journey itself refuses the system or a partner for them. A request that joined before this change has no journey and none is invented for it. The patient's own view of the list is unchanged.
- **Temporary rules to confirm (add to docs/LEAD-NOTE.md questions):** the 14 day and 3 day deadlines are our choice and fixed in the released definition. It is on for every clinic (it only records, so there is no setting).
- **Not built:** a per-clinic waiting deadline; showing the journey step to the patient.
- **Checked:** new tests in `tests/test_waitlist_journey.py` (join, offer, return and re-offer, booked, left by the patient or by staff, repeats and replays, an ended journey, no journey for an old request, the system refused for a person's step, timers raising exceptions without changing the request, another customer seeing nothing, the staff list); typecheck and build of the operations app.
- **After the merge (30 Nov 2026):** Superseded: the waiting-list journey runs as a standard template on main's workflow engine (DEV-395, DEV-211). This engine was removed.

### DEV-528: waiting-list priority and each clinic's own offer window (ADD, TEMPORARY rule, table row 6)

- **What was done:** clinic staff can mark a waiting person Routine, Priority or Urgent, with a reason in words (required above routine, up to 200 characters). Times that open up are offered to the most urgent first, then to whoever joined first, one person per time. A clinic's administrator also sets how many hours a person has to use an offered time (1 to 168; empty means the service default `WAITLIST_OFFER_HOURS`), and an unused offer returns to the queue after that clinic's own window.
- **Rules held:** a patient or guardian can never rank themselves, and never sees where the clinic ranks them (priority is on the staff screens only). Only an entry still waiting or offered can change. Every change is audited and announced as `waitlist.prioritized.v1` (entry and state only, never the reason).
- **Temporary rules to confirm:** three levels is our own choice, not a clinical triage scale; the reason is free text; the service default stays 24 hours.
- **Not built:** per-service queues with different rules, priority by clinical urgency from a referral, telling the patient why they were moved.
- **Checked:** `tests/test_waitlist_rules.py` (offer order, same-level order, reasons and bad levels, patient and other-clinic denial, closed entries, repeats, the event payload, the clinic window and its default).
- **After the merge (30 Nov 2026):** Superseded in part by DEV-366: a priority needs a coded reason, never free text. The offer window per service (DEV-541) is kept.

### DEV-529: journey deadlines follow the clinic: response target, offer window and opening hours (ADD, TEMPORARY rule, table rows 7 and 11)

- **What was done:** a clinic can state its working days, opening and closing times and holidays (`foundation/business_time.py`, stored on the organization). A referral's journey must be seen within the receiving clinic's own response target and decided within three times that; a waiting-list journey's offer deadline is the clinic's own offer window. When the clinic has set opening hours, those deadlines count only the open minutes, read on the clinic's own clock; otherwise every hour counts, as before. The referral "late" flag uses the same rule.
- **Rules held:** the lengths and the opening hours are copied onto the journey when it starts, so changing a setting later never moves a deadline already running. A timer still only raises an exception for a person: it never decides anything.
- **Temporary rules to confirm:** decide-by is three times the response target; the digest emails and counts elsewhere still count every hour; no per-service hours and no half-day holidays.
- **Not built:** business hours for the other journeys, compensation steps, calendars shared by several clinics.
- **Checked:** `tests/test_business_time.py` (no database: weekends, holidays, exact closing time, clock changes, other zones, bad input), `tests/test_deadlines.py` (target, three times, default, copied-at-start, opening hours, the engine refusing bad lengths, the settings screen and its denials).
- **After the merge (30 Nov 2026):** Superseded: deadlines follow main's opening hours (DEV-367) and workflow timers (DEV-211); the journey deadlines here were removed with this engine.

### DEV-530: a patient's choice to let a parent or guardian be emailed (ADD, TEMPORARY rule, table rows 2 and 30)

- **What was done:** a new choice in the consent register, `guardian_email`, off until the patient says yes. When a booking is confirmed, cancelled, moved or reminded, each parent or guardian who holds an approved, in-date grant that still includes the "appointments" scope, has a confirmed email address and has turned emails on gets one short email saying only that there is an update to look at.
- **Rules held:** only the patient can say yes (a guardian cannot consent to being emailed about someone else); any other kind of carer, a suspended grant, one waiting for an age review and one that was narrowed to leave out appointments are never emailed; the email names no service, time or clinic; the patient screen shows each choice with its own button wording.
- **Temporary rules to confirm:** a young child with no login of their own cannot make the choice, so their parents are not emailed; "parent" and "guardian" are the only relationships emailed.
- **Not built:** a clinic-side choice for children without a login, emailing about messages or results, per-guardian choices.
- **Checked:** `tests/test_guardian_email.py` (default off, the email and its contents, the patient's page, withdrawing, a guardian trying to agree, unknown choices, unconfirmed address, emails off, narrowed, ended, other carers, the history chain) and the updated `tests/test_family_access.py`.

### DEV-531: more report measures and a weekly summary email (ADD, TEMPORARY rule, table row 16)

- **What was done:** the staff report now also shows how far ahead people book (days from booking to appointment, bookings still wanted), how full the offered times were (open times in the period that someone holds), the cancelled share of bookings made, the missed share of recorded visits, and how long people on the waiting list waited before booking. A clinic's administrator can switch on a weekly summary email, off by default: counts for the seven whole days before today on the clinic's own clock, to the administrators' confirmed addresses, once per clinic per ISO week.
- **Rules held:** counts and shares only, never a patient, name or message; an empty measure is shown as empty, never as a made-up zero.
- **Temporary rules to confirm:** the weekly email goes to administrators (R13) only; "full" counts every open time in the period, including times not yet in the past.
- **Not built:** per-doctor utilisation, scheduled reports to other roles, a CSV of the new measures.
- **Checked:** `tests/test_reports_more.py` (empty measures, lead time, cancelled share, missed share, how full, no personal data, the waiting wait, the weekly email: off by default, contents, once a week, off again, unconfirmed address, who may change it, other settings untouched, administrators only).

### DEV-532: the disclosure log (ADD, TEMPORARY rule, table row 15)

- **What was done:** `GET disclosures` gives a patient (or a guardian, for the person they act for) one newest-first list of every time information about them went to ANOTHER organization: a referral to another service, a request to a partner (lab, pharmacy, home care) and a claim to a payer. Each entry names the recipient, says in plain words what it was for, and says whether that organization can see the details now (a partner holds the patient's name and birth date only while the patient agrees; a payer sees a claim's details only after they agree). The Privacy page shows it.
- **Rules held:** built from the referral, request and claim records themselves, so it can never disagree with them; only the people the login may read, checked per kind with the same rights those records use; never an internal person id, a member number, an order number or the reason text; staff and other patients see none of it.
- **Temporary rules to confirm:** these three kinds are the outward transfers that exist today; new kinds of outward transfer must be added here when they are built. The list holds the newest 200.
- **Not built:** a separate stored log that outlives the records, a clinic-side report of disclosures, disclosures to the patient's employer programme.
- **Checked:** `tests/test_disclosures.py` (empty log, claim and request entries and their shared flag, decline and withdraw, mixed newest-first order and its fixed fields, a referral, another patient, staff, a guardian and the child, login and method).

### DEV-533: the standard lifecycles of a booking and a referral, and the booking intent (ADD, TEMPORARY rule, table rows 5 and 7)

- **What was done:** `foundation/lifecycles.py` holds the specification's state machines as plain data and pure functions (GHE-14 section 06 and WF-17): fifteen booking states (the specification's thirteen plus attended and not attended) and ten referral states, the steps that may follow each, and a plain-words label. A booking and a referral now each show a `lifecycle` (state, label, whether it is final, what may follow), and a referral also shows its `timeline`. `GET bookings/<id>/intent` is the booking intent of the specification: where the request stands and, once answered, who confirmed it.
- **Rules held:** a technical acknowledgement is never confirmed or accepted (a request the clinic's system only received stays PENDING_SOURCE; a referral only seen is INTAKE_PENDING until a clinician decides); an unanswered referral is ESCALATED, never quietly accepted; the stored statuses are unchanged, the lifecycle only reads them.
- **Temporary rules to confirm:** states with no record behind them yet are listed but not reached today: DRAFT and VALIDATING (a booking is stored once submitted), RECONCILING (staff settle an unknown answer by hand without a separate step) and NOT_ACCEPTED (a receiving office refusing delivery, which cannot happen inside one database); a moved appointment shows SOURCE_CONFIRMED_NEW for the rest of its life.
- **Not built:** storing each step as it happens, partner-held slots (HELD) and slot freshness checks.
- **Checked:** `tests/test_lifecycles.py` (the graph: every state reachable, final states lead nowhere, the specification's paths allowed and its shortcuts refused; every combination of facts read into the right state; the timeline; the API for a booking, a referral and the intent with its denials).

### DEV-534: partner API key rotation and expiry (ADD, TEMPORARY rule, table row 13)

- **What was done:** a clinic's administrator can replace an API client's key and set when it runs out, from the Integrations screen. Replacing a key shows the new key once (only a hash is kept) and the old key keeps working for a grace period the administrator chooses (none to 7 days, 24 hours by default), so a partner can swap keys without an outage. Replacing again while an old key is still in its grace period ends that older key at once, so at most two keys ever work. A key can be set to run out in 1 to 730 days or never; the screen flags a key that runs out within 14 days and one that has run out.
- **Rules held:** only the clinic's own administrator (the same right as creating a client); another clinic sees such a client as not found; a revoked client cannot be changed; both actions are audited without any key; expiry is kept when a key is replaced.
- **Temporary rules to confirm:** the 24 hour default grace period, the 14 day warning and the 730 day maximum.
- **Not built:** emailing the administrator before a key runs out, automatic rotation, usage reports per key.
- **Checked:** `tests/test_developer_keys.py` (both keys during the grace period, none, ending on time, two rotations, only hashes stored, audit without keys, bad grace periods and expiries, who may and may not, another clinic, revoked and unknown clients, expiry kept after rotation, the staff list).
- **After the merge (30 Nov 2026):** Superseded: main's partner keys, webhooks and rate limits (DEV-393, DEV-387) replace the developer module, which was removed.

### DEV-535: a provider-neutral mail sender with delivery receipts, and files on messages (ADD, TEMPORARY rule, table rows 8 and 34)

- **What was done (mail):** queued email now goes out through a provider chosen by `ZOIKO_MAIL_PROVIDER`: `smtp` (the mail server, as before and still the default), `http_api` (a vendor's web API: one JSON POST with a bearer key to `ZOIKO_MAIL_API_URL`) or `console` (development: nothing is sent). A real vendor with a different request shape registers its own adapter. Each sent email records which provider took it and the provider's own id, and a vendor's delivery receipt (accepted, deferred, delivered, bounced, complained) posted to `webhooks/mail/status` moves it forward. A receipt is checked by an HMAC signature over the exact bytes before anything in it is read, can only move a message forward, and answers the same for a message we do not know. The platform mail numbers now show delivered and bounced in the last day.
- **What was done (files):** a patient or the clinic may attach up to three small files (PDF, PNG, JPEG or plain text, each up to 1 MB) to a message or a reply. The kind is read from the file's own bytes, the name must agree with it and is made safe, every file passes a scanner before anything is stored (a refused file refuses the whole message), and the content is stored encrypted for the customer with a fingerprint checked on every download. Only people who may read the conversation can download, always as a download (never shown in a page), and names and content never travel in events.
- **Rules held:** the web API provider is only called over https (plain http only when development allows it), never follows a redirect and never sends the key elsewhere; only the exception class of a failure is kept, never an address; the release check refuses the console provider, an unknown one, and `http_api` without an https address, a key and a receipt signing secret.
- **Temporary rules to confirm:** the built-in scanner only recognises the standard anti-virus test file, so the product says plainly that files are checked for type and size but NOT for viruses until a real scanner registers itself (`register_scanner`); the three-file, 1 MB and four-type limits; the vendor request shape of the generic `http_api` adapter.
- **Not built:** a named vendor's adapter, attachments on other kinds of messages (doctor messages, partner messages), a clinician sending a file, removing an attached file, virus scanning in the worker.
- **Checked:** `tests/test_mail_providers.py` (the three providers, a vendor's own adapter, the web API's request and its refusals, receipts and their signature, order and shapes, the release check) and `tests/test_message_attachments.py` (what is read from the bytes, names, sizes, the scanner, who may open a file, download headers, refusals leaving nothing behind, encryption and fingerprint, events).
- **After the merge (30 Nov 2026):** Superseded in part: email goes through main's providers and delivery receipts (DEV-354, DEV-400). Files on messages are kept.

### DEV-536: asking an insurer whether a policy covers something (ADD, TEMPORARY rule, table rows 9 and 26)

- **What was done:** a patient, or the clinic's staff while the patient shares their insurance, can ask whether a policy covers a visit (`POST coverage/<id>/check`, `GET coverage/<id>/checks`; the patient Insurance page has "Check my cover"). The question goes through a plug-in point: an insurer is reached only by an adapter registered under its name, and a pretend insurer (development only, `COVER_SIMULATOR`) answers from the end of the member number. The answer is eligible, not eligible or unknown with a reason from a fixed list, and is kept as an append-only record.
- **Rules held:** no guessing (no adapter, a failure or a strange answer is "unknown"); a policy outside its dates is answered "expired" without asking anyone and an ended one is refused; at most ten checks an hour per policy; the member number goes to the adapter only for the call and is never stored with the answer, returned, or put in an event; every answer says it is not a promise to pay; the release check refuses the pretend insurer on a real server.
- **Temporary rules to confirm:** ten checks an hour; an answer shows as current for 24 hours; staff may check only while the patient shares their insurance.
- **Not built:** any real insurer adapter, co-payment or limit details, checking automatically before a visit, a staff screen for the check (staff use the API). An identity merge moves the policy but leaves past answers naming the earlier patient record (the history cannot be rewritten); they are still listed under the policy.
- **Checked:** `tests/test_cover_check.py` (every outcome, unconnected and switched-off insurers, a registered adapter, failures and strange answers, dates, ended policies, categories, the rate limit, nothing sensitive kept, append-only, audit, who may ask and read, the release check).

### DEV-537: erasing what is past a retention period (CHANGE to DEV-213, TEMPORARY rule, table row 15)

- **What was done:** where a deployment sets `ZOIKO_RETENTION_DELETION=1`, a clinic administrator can erase the content of data past an approved period (`GET` and `POST staff/retention-erasure/<kind>`; the staff Keeping records page). The first kind that can be erased is closed message conversations: the subject, every message's text and every attached file are blanked. The conversation, who and when, and the audit trail stay, and the screens say the content was erased. Consultation notes already have their own erasing (DEV-324). Attached files are now also re-encrypted on key rotation.
- **Rules held:** off by default (the product then only counts); administrators only; only for a kind a module has given an eraser; only under an approved period with a number of days; only this clinic's records; never an open conversation or a patient on lawful hold; nothing happens unless the number confirmed is exactly the number due; nothing is erased on a timer.
- **Replaces:** the statement in DEV-213 that nothing in the product deletes anything.
- **To confirm (TEMPORARY):** the legal periods, and which other kinds may be erased (bookings and the rest are only counted).
- **Checked:** `tests/test_retention_erase.py` and `tests/test_retention.py`.
- **After the merge (30 Nov 2026):** Superseded: past a period, data is anonymised in batches two administrators approve (DEV-398); this erase flow and its switch were removed. Pointers to records (DEV-545) use main's batches.

### DEV-538: a stored disclosure log (ADD, table row 2)

- **What was done:** a line is written when information about a patient is sent to another organization (a referral, a request to a partner, a claim to a payer), when the patient's agreement releases their details, and when they take the agreement back. A clinic administrator reads one patient's lines from the patient's details (`GET staff/disclosures?person=`). The patient's own list (`GET disclosures`) is unchanged.
- **Rules held:** lines are append-only (the database refuses changes); they hold who, to whom, which record and when, never what was said; declining writes nothing; a referral inside one organization writes nothing; each look is audited.
- **Limits:** records sent before this existed have no lines; after two patient records are merged, earlier lines stay on the record they were written for.
- **Checked:** `tests/test_disclosure_log.py`.

### DEV-539: screens catching up with the product (ADD)

- **What was done:** a doctor can open and send files in a conversation; clinic staff can ask an insurer about a patient's policy from the patient's insurance (only while the patient shares it); the clinic dashboard counts its claims by where they stand; claims and partner requests show their history in the staff and partner apps; and screen text that still said claims, exchange or insurer checks were not built was corrected, including the partner app's overview.
- **Rules held:** the same access rules as before: no new access was added; claim counts are shown only to someone who may read the clinic's claims; histories name sides, never people.
- **Checked:** `tests/test_screen_gaps.py` (history access is already covered by `tests/test_claims.py` and `tests/test_exchange.py`).

### DEV-540: screens for features that only had a backend (ADD, TEMPORARY development switches)

- **What was done:** a patient can pay an issued bill online and see each attempt (the bills answer now says whether online payment is available and whether it is practice only); clinic staff see payment attempts, where each appointment stands (booking stage, who confirmed it, the booking system's answer), and can write, release and retire workflow definitions, start workflows and move, block, resume, reassign or cancel them; regional support can update a requirement's standing; a doctor can list and withdraw pointers to records held in a clinic's own system, and the patient sees where their records are held.
- **Rules held:** every action goes through the same server checks as before; no access was added. Payment retries reuse one key, so a bill is never paid twice.
- **Development only:** `config/settings/dev.py` now turns on the pretend payment provider (`BILLING_PAYMENT_PROVIDER=pretend`) and clinical references (DEV-041). Production and test settings keep both off, and the release check still refuses the pretend provider.
- **Checked:** `tests/test_screen_gaps.py`, with `tests/test_payments.py`, `tests/test_orchestration.py`, `tests/test_traceability.py`, `tests/test_clinical_references.py` and `tests/test_lifecycles.py` for the rules behind the screens.

### DEV-541: a service's own waiting-list window (ADD, table row 6)

- **What was done:** a service may give people longer or shorter to use an offered time than its clinic does (`GET` and `POST staff/waitlist-rules`; the staff Waiting list page). The order is the service's rule, then the clinic's, then the product default; the journey's offer deadline follows the same rule.
- **Rules held:** only the clinic administrator changes it, only for the clinic's own services, 1 to 168 hours, audited.
- **Checked:** `tests/test_waitlist_rules.py`.

### DEV-542: two-step sign-in, and unlinking an outside sign-in (ADD, table row 1)

- **What was done:** any person with a password can turn on a six-digit code from an authenticator app (RFC 6238), with ten single-use recovery codes. Signing in, with a password or through a provider, then needs the code. A clinic administrator can reset it for their own staff. Each person can unlink an outside sign-in and allow it again, on their account page in every app.
- **Rules held:** the secret is stored encrypted (and re-encrypted on key rotation); recovery codes only as hashes; a code works once; wrong codes count toward the same lock as wrong passwords and the password step does not reset that count; the step in between holds a five-minute signed challenge that is not a session; setting up and turning off need the password; an unlinked provider is refused rather than silently linked again.
- **To confirm (TEMPORARY):** whether any role must use it (today it is each person's choice), and how a patient who loses both phone and codes is identified before a reset (no patient reset exists).
- **Checked:** `tests/test_second_factor.py`.
- **After the merge (30 Nov 2026):** Superseded in part: two-step sign-in is main's (DEV-380). Unlinking an outside sign-in is kept.

### DEV-543: doctors' qualifications and privileges (ADD, TEMPORARY rules, table row 4)

- **What was done:** a doctor, or a clinic administrator for a doctor who works there, writes down a qualification; an administrator records that they checked it and against what, or withdraws it with a reason. The clinic also records which of its services a doctor may do, from and until which day. Doctor app "My qualifications", staff Providers page, and checked qualifications on the patient's Find a Doctor page.
- **Rules held:** nobody checks their own qualification or grants themselves a privilege; a checked one is never edited; after its expiry date it counts for nothing; patients see only checked, unexpired ones, never a number, a note or who checked; a clinic changes only its own doctors and services; every step is audited.
- **To confirm (TEMPORARY):** one administrator is enough to check; privileges are recorded but not enforced on booking or times until the clinic's policy is written; Zoiko verifies nothing itself.
- **Checked:** `tests/test_qualifications.py`.

### DEV-544: two more consent choices, on until the patient says no (ADD, TEMPORARY, table row 2)

- **What was done:** patients can turn off appointment reminders (in the app, by email and by text) and can keep their messages to the clinic's desk, so the doctors who treat them do not see or answer them. Patient Privacy & Consent page. Changes to an appointment are always told.
- **Rules held:** the choice is the patient's own, kept with its history like the other consents; a doctor's list leaves those conversations out and opening one is "not found"; the clinic's desk is not affected.
- **Why on by default:** both were already happening before patients could choose. The register's other choices stay off until the patient says yes. **To confirm:** whether a country pack should make either of them off by default.
- **Checked:** `tests/test_consent_choices.py`.

### DEV-545: pointers to clinical records can be erased too (CHANGE to DEV-351, table row 15)

- **What was done:** pointers to records held in a clinic's own system join closed conversations as a kind the clinic's administrator can erase after an approved period (staff Keeping records page). Erasing blanks the record's number in the other system and marks the pointer withdrawn "erased after the retention period"; what kind of record, its date and which clinic held it stay, so the patient still knows whom to ask.
- **Rules held:** the same as DEV-351: switched off unless the deployment allows it, the exact number confirmed, only this clinic's, never a patient on lawful hold. A doctor cannot choose the "erased" reason by hand, and an erased pointer is not counted again.
- **Not erasable:** appointments stay count-only, because their history and invoices depend on them.
- **Checked:** `tests/test_retention_erase.py`.

### DEV-546: bookings' and referrals' lifecycle stages are written down (ADD, table rows 5 and 7)

- **What was done:** a new module, `modules/stages`, writes down each standard lifecycle stage (foundation/lifecycles.py) of a booking or referral when it is first seen: on every booking and referral event, and whenever someone opens its stages (`GET bookings/<id>/stages`, `GET referrals/<id>/stages`). That last part catches stages no event announces, such as a booking system that has gone quiet or a referral past its target. Staff Appointments ("Where this appointment stands") and Referrals pages show them.
- **Rules held:** append-only (the database refuses changes); a stage is written only when it differs from the last one, so a repeated event adds nothing; read access is the same as for the record itself; the record's own status is still the truth, and the stages are its history.
- **Limits:** a record from before this has its history start at the first look or event after this change.
- **Checked:** `tests/test_stages.py`.

### DEV-547: partner adapters plugged in by configuration (ADD, table row 12)

- **What was done:** a partner adapter no longer needs a change to the product. `CONNECTOR_PLUGINS` names adapter code ("package.module:attribute"); `CONNECTOR_HTTP` lists partners speaking Zoiko's own simple JSON contract (`modules/connector/plugins.py`), served by a ready-made adapter that signs each request (HMAC-SHA256) and sends the idempotency key. The platform's Partner systems page shows where each adapter came from and lists any that did not load, with why.
- **Rules held:** nothing that fails to load stops the server, and no secret is shown; an adapter must have a usable key, say whether it is idempotent, and have `submit` and `query`; a key cannot be taken twice; the pretend partner is still refused outside development; addresses must be https (plain http only in development, and the release check refuses that switch). A plugged-in adapter is usable only once its version is certified and live (DEV-230). An unclear or failed answer is "we do not know", never a guess; HTTP 501 halts the connector.
- **Checked:** `tests/test_connector_plugins.py`.

### DEV-548: the patient's health record in one place (ADD, table row 1)

- **What was done:** `GET my/health` gathers the patient's signed visit notes (a list, no text), the results that came back with whether their values may be seen yet, and where clinics keep their records. Patient app: a full "My Health Records" page (results with their values, notes, records held, and "Download my records") and a real "My Health Overview" card on Home in place of "not built yet". The data download now includes these three sections.
- **Rules held:** it is built from the patient's own screens, so the same rights, guardian limits and delays apply (notes a day after signing, values a day after a doctor's review). Note text is read only on the notes page, where each reading is recorded. Patients and guardians only.
- **Not built:** vital signs and a clinic's own clinical record: Zoiko Access does not hold them.
- **Checked:** `tests/test_health_record.py`.

### DEV-549: matching a patient between separate customers (ADD, TEMPORARY, table row 3)

- **What was done:** a new module, `modules/crossmatch`, in Zoiko's platform space. A customer that chooses to take part (its administrator, on the staff Duplicates page) shares, for each patient who did not say no, a fingerprint of the date of birth with the surname and one of the phone. When another taking-part customer has the same date-of-birth-and-surname fingerprint, a possible match is opened. Each organization answers for its own patient; only when both say "same" does either learn the other's name. Patients have a new choice on Privacy & Consent ("cross_matching", on until they say no).
- **Rules held:** no name, date or number crosses between customers, only keyed fingerprints under a key the platform holds; customers' own tables are never read by another customer; leaving, or a patient saying no, removes the fingerprints at once; a phone match alone opens nothing; nothing is merged and no access is given; staff see only initials and birth year of their own patient; every step is audited.
- **To confirm (TEMPORARY):** which countries allow this at all, and whether a patient must say yes first rather than being able to say no.
- **Checked:** `tests/test_cross_matching.py`.

### DEV-550: one country-pack system (CHANGE, replaces DEV-181's cell-wide packs)

- **What was done:** there were two. `modules/jurisdiction` (DEV-128 onward: drafted, checked, approved by two people, signed with Ed25519 on approval and checked on every read, suspended, retired, per customer country) and `modules/packs` (DEV-181: signed documents installed into a cell by a command, for ONE country set on the server, `ZOIKO_COUNTRY`). Partner booking, texts, workflows, data-request deadlines, the emergency number and go-live readiness already read the first; only the booking, messaging and referral gate read the second. The gate now reads the first too: with `ZOIKO_PACKS_ENFORCED=1`, booking needs `booking`, messages `messaging` and referrals `referrals` switched on by a signed, current pack for the customer's own country. `modules/packs`, its `install_pack` command, the platform "Signed packs" page, `ZOIKO_COUNTRY` and `ZOIKO_PACK_PUBLIC_KEYS` are gone; a migration drops its two tables (configuration only, no patient data). The platform Country packs page shows, per country, what is in force and for how many customers.
- **Lost, stated plainly:** installing a pack signed outside Zoiko (by a separate governance plane) and the cell-wide revocation floor. Suspending or retiring a pack takes its place; neither existed beyond tests.
- **Checked:** `tests/test_packs_in_use.py` (rewritten against signed packs per country); `tests/test_signed_packs.py` and the signed-packs page tests in `tests/test_console.py` were removed with the module.
- **After the merge (30 Nov 2026):** Superseded in part: whether a capability is refused follows main's ZOIKO_PACK_GATING (DEV-383); the ZOIKO_PACKS_ENFORCED switch was removed. The one country-pack system stays.

### DEV-551: diagnostics, clinical AI and record exchange can be switched on by a country pack (CHANGE, TEMPORARY)

- **What was done:** the three capabilities were listed but refused in every pack as "not built". Each now gates a real feature, so a pack may switch it on: `diagnostics` gates sending a lab order; `record_exchange` gates sending a pharmacy or home-care request to a partner and a doctor recording a new clinic record reference; `clinical_ai` gates authorizing, trying in shadow and running any AI permit outside lane A (admin assist). As for booking, messages and referrals (DEV-364), the gate applies only with `ZOIKO_PACKS_ENFORCED=1`, reads the signed pack for the customer's own country, and never gates reading what exists. Results coming back from partners (FHIR) are never refused. Staff Settings shows what the customer's country pack switches on; the platform pack form and the go-live release form list all nine capabilities.
- **To confirm (TEMPORARY):** whether pharmacy and home-care requests belong under record exchange or a capability of their own.
- **Checked:** `tests/test_switchable_and_followups.py`, `tests/test_packs.py`.
- **After the merge (30 Nov 2026):** Kept, under main's gating mode (DEV-383): diagnostics, record exchange, emergency access and clinical AI are checked in the view.

### DEV-552: a clinic can enforce doctors' privileges (ADD, replaces DEV-357's "not enforced")

- **What was done:** a clinic administrator can switch "Doctors' privileges" to enforced on the Settings page (off by default, audited). While on, staff cannot add times with a named doctor for a service the doctor holds no privilege for on the first day, and a patient cannot book a doctor's time unless the doctor holds a privilege for that service on the day of the visit (not withdrawn, started, not ended). Times without a named doctor are not affected.
- **Checked:** `tests/test_switchable_and_followups.py`.

### DEV-553: a clinic resets a patient's two-step sign-in (ADD)

- **What was done:** on a patient's Identity card, staff who may change the patient's record see whether two-step sign-in is on and can turn it off for a patient who lost their phone and recovery codes. Only while the patient's identity is verified (an official document checked by staff and still valid), never for one's own login, only for a patient connected to the clinic. The patient is signed out everywhere and can set it up again; it is audited (`auth.second_factor_reset_patient`). The patient's Two-step card says this help exists.
- **Checked:** `tests/test_switchable_and_followups.py`.
- **After the merge (30 Nov 2026):** Removed with this branch's two-step sign-in; main's version (DEV-380) has no patient reset by a clinic.

### DEV-554: patients by region (ADD)

- **What was done:** each site can give the region it serves, in its own words, on the Settings page (administrator, audited). The staff Dashboard shows administrators how many patients each site is connected to, grouped by region; a patient connected to two sites of one region counts once in it. Counts only, never a name. This replaces the "Patients by region: not planned" placeholder; it covers one customer's sites, not several cells.
- **Checked:** `tests/test_switchable_and_followups.py`.

### DEV-555: a patient is told when a clinic erases pointers to their records (ADD)

- **What was done:** erasing clinical record references past the approved keeping period (DEV-351) now announces `reference.erased.v1` once per patient concerned, in the same transaction, carrying only the patient and the clinic. The notifier tells the patient in the app that the clinic removed pointers to records it keeps about them because the keeping period ended, and to ask the clinic for a copy. The notice never says which record. The staff Retention page says patients are told.
- **Checked:** `tests/test_switchable_and_followups.py`.

### DEV-556: one workflow engine (CHANGE, replaces the separate `orchestration` module of DEV-132)

- **What was done:** there were two engines. `modules/workflow` ran the product's own journeys (booking, partner booking, referral, waiting list) as state machines with evidence, timers and exceptions; `modules/orchestration` ran pathways a clinic administrator writes (the universal states in order) with an accountable owner, a health overlay, escalations, a closing check and country-pack gating. The pathways now run on the workflow engine: their definitions are a new tenant-scoped table (`workflow.PathwayDefinition`, with row-level security), and their instances, chained steps, timers and escalations share the journey tables, which gained the columns pathways need. One timer job fires both kinds: a journey's timer raises an exception, a pathway's marks it at risk and opens an escalation (an exception with a named owner). Every rule of DEV-132 to DEV-188 is kept (next state only, typed evidence and refused shortcuts, compare-and-swap, idempotent start and steps, owner-only review and handoff, closing check, replay and hold, clinical switch, country-pack gating). The staff screens and API answers are unchanged. The Exceptions page now also lists pathway escalations, which are settled only on the Workflow engine page by recording who was reached. Audit actions are now `workflow.*` instead of `orchestration.*`.
- **Lost, stated plainly:** the former module's tables are dropped by the migration; pathways and their history in a development database are not carried over.
- **Checked:** `tests/test_orchestration.py` and `tests/test_workflow_packs.py` (kept under their names, now on the one engine), `tests/test_workflow_engine.py`, the journey tests.
- **After the merge (30 Nov 2026):** Reversed by the lead's decision DEV-211: main's orchestration module is the one workflow engine. Handoffs (DEV-566) are kept in the workflow module.

### DEV-557: a cover check reads a payer's own plans when the insurer is a payer on Zoiko (ADD)

- **What was done:** a patient's or clinic's cover check used to answer "we cannot check with this insurer" for any insurer without an adapter. When exactly one active payer customer on Zoiko has the insurer's name (case and spacing ignored), the check now asks that payer's own plans and members, in the payer's own space: is the member on a plan, in force on that day, covering that kind of service. The answer uses the existing patient-readable reasons; the clinic and the patient see "answered from the payer's own plan records" and the plan's code. The payer's staff are not involved; the lookup is in their audit. A registered adapter or the development simulator still comes first. Two payers with the same name give no answer rather than a guess.
- **Checked:** `tests/test_batch6_batch7.py`.

### DEV-558: a partner attaches files to a result (ADD)

- **What was done:** a lab, pharmacy or home-care partner can attach up to three files (PDF, PNG, JPEG or text, 1 MB each) when delivering or correcting a result, checked exactly like message attachments (kind read from the bytes, the scanner, the name). They are stored encrypted in Zoiko's platform space with a fingerprint, kept for every version. The treating doctor downloads them with the result; the patient only once they may see the values (a day after the doctor's review, DEV-332). Every download is audited; a file whose bytes no longer match is never served; downloads are never shown inside a page.
- **Checked:** `tests/test_batch6_batch7.py`.
- **After the merge (30 Nov 2026):** Superseded: a lab attaches its PDF report (DEV-345). Files on results, and patients downloading them, were removed.

### DEV-559: a partner developer applies for certification and follows it (ADD, TEMPORARY)

- **What was done:** a partner developer (R10) applies on a new Certification page for their system and interface version, and sees the application and then the certification's own stages (sandbox, certified, live, suspended). Zoiko support (R11) accepts on the platform Connectors page, which enrols the version in the sandbox (DEV-230), or declines with a reason the developer sees. One open application per system and version.
- **To confirm (TEMPORARY):** support stands in for partner management, as for certification itself.
- **Checked:** `tests/test_batch6_batch7.py`.

### DEV-560: the roles each kind of customer may give (ADD, TEMPORARY, conformance audit item 7)

- **What was done:** a proposed table: a clinic gives patient, guardian, doctor, receptionist, home-care, developer and administrator roles; a payer, employer or partner only its own kind, a developer (not employers) and an administrator; Zoiko's platform only support, safety and administrators. Inviting someone into a role that does not fit the customer's kind is refused (the Team page says so). Existing assignments are not changed; the platform's set-up report counts them (DEV-376).
- **To confirm (TEMPORARY):** the table itself is the lead's decision.
- **Checked:** `tests/test_batch6_batch7.py`.

### DEV-561: forecasts on the dashboards (ADD)

- **What was done:** the staff Dashboard shows the next four weeks (already booked, and what to expect: the average of the last four complete weeks, never less than what is booked), the missed-visit rate of the last eight weeks (of appointments whose attendance was recorded), and the waiting list per week (joined, booked, gave up, waiting now). The platform Overview shows the same appointments added up over every clinic customer. Counts only; the method is stated on screen; it is not a prediction about any patient.
- **Checked:** `tests/test_batch6_batch7.py`.

### DEV-562: what each customer still has to set up (ADD)

- **What was done:** a platform Overview card lists each active customer with what is missing: a country, a signed current pack for it, a region or opening hours on a site, and roles in force that do not fit its kind (DEV-374). Customer names and counts only.
- **Checked:** `tests/test_batch6_batch7.py`.

### DEV-563: a result that does not match is held; preliminary, final and withdrawn reports; a review is bound to its version (ADD, GHE-08 AT12-AT15, AT19; GHE-12 WF-T11, WF-T20, WF-T22, WF-T28)

- **What was done:** a partner may state the order number and the patient's date of birth on its result. When either disagrees with the request, the result is held: it reaches no doctor and no patient, nobody is notified, and the request stays where it was. Clinic staff see it on the Exceptions page and release it (one person proposes, a different person confirms; it is then filed exactly as sent) or send it back with a reason the partner sees. A partner marks a report preliminary or final (a correction is amended or final) and may withdraw a delivered report with a reason. Only a final or amended report can be reviewed or reach the patient. A review states the version the doctor saw; when a newer one has arrived, it must be read first. A correction that arrives after a review marks the result "corrected after review: review again".
- **Not built:** a duplicate result while a duplicate-patient case is open is not held separately; an API caller may still review without stating a version (the apps always state it).
- **Checked:** `tests/test_batch9_batch10.py`.
- **After the merge (30 Nov 2026):** Superseded in part: preliminary results (DEV-370) and the reviewed version (DEV-373) are main's. Held results, withdrawn reports and review again after a correction are kept.

### DEV-564: a doctor's registration is checked when they act (ADD, GHE-06 AT04, AT37; GHE-08 AT27; GHE-12 WF-T12, WF-T30)

- **What was done:** where a clinic enforces credentials (the "Doctors' privileges" switch, DEV-366), a doctor may review a result, decide a referral or accept a handoff only while they hold a professional registration that an administrator checked and that is neither withdrawn nor expired. Refused with POLICY_DENIED (field `credentials`). The doctor's qualifications page warns when there is none in force, and 30 days before one runs out.
- **Not built:** work already waiting when a licence lapses does not open an exception by itself.
- **Checked:** `tests/test_batch9_batch10.py`.

### DEV-565: emergency ("break-glass") access (ADD, TEMPORARY, GHE-06 AT33-AT35)

- **What was done:** a doctor finds a patient they have no care link with by full name and date of birth (exactly one exact match, or none; only the initials are shown), chooses a reason from a fixed list, writes a note and enters their password again. They get a care link with the reason "emergency" that ends by itself after 60 minutes; the usual access rules then apply. Every use is listed for the clinic's administrator to review (appropriate, or not appropriate with a note; never by the doctor who used it) and is shown to the patient on "Who can see my record". A new country-pack capability, `emergency_access`, switches it on where packs are enforced.
- **To confirm (TEMPORARY):** how long access lasts, the list of reasons, and whether an authenticator code should be required as well as the password.
- **Checked:** `tests/test_batch9_batch10.py`.

### DEV-566: handoffs that are accepted or declined, with a fallback (ADD, GHE-16 TC31)

- **What was done:** a doctor or clinic staff member offers a patient to a named colleague (a doctor, or a community or home-care coordinator at the clinic), optionally with a fallback, and a note. The colleague accepts (and gets a care link for the patient; with credentials enforced, only while their registration is in force) or declines with a reason. A decline, or no answer within 24 hours, offers it to the fallback once; after that it returns to the sender as declined or timed out. The sender always sees who holds it now; timed-out handoffs are counted on the Dashboard; the patient sees who is looking after them. A worker job checks the deadlines every five minutes. New Handoffs page in the doctor app.
- **Checked:** `tests/test_batch9_batch10.py`.

### DEV-567: critical results that reach nobody, and the clinic's urgent contact (ADD, GHE-16 TC45, TC62; GHE-18 G-02)

- **What was done:** when a critical-result alert reaches the ordering doctor by no channel (no confirmed email and no text), it is recorded as "not delivered" and shown on the staff Dashboard with the clinic's urgent contact, until a person records who reached the doctor and how. It is never shown as delivered. Each clinic records an urgent contact (a phone or pager) on Settings; when it is unset, or not confirmed for 30 days, the Dashboard says so.
- **Checked:** `tests/test_batch9_batch10.py`.

### DEV-568: discharge to home or community care (ADD, GHE-16 TC32; Product Orientation J5)

- **What was done:** a discharge is a handoff (DEV-380) that also needs the day care starts and a named safeguarding contact; without them it is refused. The receiving person accepts or declines as for any handoff; the patient sees who takes over and from when.
- **Not built:** a discharge to a home-care partner outside the clinic still goes as a home-care request (DEV-163), without these fields.
- **Checked:** `tests/test_batch9_batch10.py`.

### DEV-569: prior authorization and the patient's explanation of benefits (ADD, GHE-17 WF-07, WF-22)

- **What was done:** a clinic asks a payer on Zoiko to approve a service before it happens (member, kind of service and the service; never the patient). The payer approves with its own reference and an end date, declines with a reason from a fixed list, or asks for something from a fixed list; the clinic marks that it has sent it, and the request goes back to the payer. An approved authorization past its end date reads as expired. A claim may name an authorization, which must be approved, for the same payer and kind of service, and valid on the service date. A payer may now approve less than was claimed. The patient's claims page shows what was billed, what the payer approved and paid, and what they may owe. New Authorizations page for payers, and a card on the staff Claims page.
- **Checked:** `tests/test_batch9_batch10.py`.

### DEV-570: prescriptions sent to a pharmacy, and what the pharmacy dispensed (ADD; Product Orientation J3; GHE-07 section 09)

- **What was done:** new module `modules/medication`. A doctor records a prescription they issued in their own clinical system (the medicine, an optional code, the dose wording kept encrypted, the quantity, and the reference in their system) and sends it to a pharmacy partner as a pharmacy request (record exchange must be switched on, DEV-365). Delivering a pharmacy request now needs the pharmacy's own outcome: dispensed, partly dispensed, or could not dispense. The doctor's Medicines page shows each prescription beside what the pharmacy says (the reconciliation view) and flags any not fully dispensed. The patient sees the medicine, the pharmacy and the outcome, never the dose text. Zoiko never prescribes, substitutes or dispenses. Doctors' access to medication changed from read to read and write, for patients they have a care link with.
- **Checked:** `tests/test_batch9_batch10.py`.

### DEV-571: care plans (ADD; Product Orientation J7)

- **What was done:** new module `modules/careplan`. A doctor with a care link creates a plan with goals (kept encrypted) and changes the goals only as a new version (a stale version is refused; earlier versions are kept and shown). Tasks have an owner (a named person at the clinic, or the patient) and a due date. Clinic staff and doctors mark any task done or no longer needed; the patient marks only their own task done. Overdue tasks are counted on the staff Dashboard. New Care plans page in the doctor app; the patient sees their plans on My Health Records.
- **Checked:** `tests/test_batch9_batch10.py`.

### DEV-572: a ledger behind the bills (ADD, roadmap row 27)

- **What was done:** every change to money on a clinic's bills now also posts one balanced, double-entry ledger entry, in the same transaction: a bill issued (owed by the patient, against fees), a credit note, a bill cancelled after it was issued (reversed; a draft posts nothing), a payment taken at the desk or online (each to its own account), and an online payment for a bill that changed while it was being paid, which is kept apart as "not matched to a bill" against the patient, for the clinic to apply or refund, instead of only being noted in the audit. The ledger is append-only in the database (a correction is a new entry) and an entry can be posted only once per document. The staff **Ledger** page (under Billing) shows the checks, who owes what, each account's debits and credits (which must be equal), and the journal. The checks compare the ledger with each bill and each successful payment and name anything that disagrees. Bills issued before the ledger existed are brought in by the clinic administrator with one button (from what each bill records; safe to repeat).
- **Part 2 (held money):** a patient's payment that matched no bill can now be used for one of their open bills (staff; the whole amount left to pay is taken, never a part) or recorded as given back (the clinic administrator; never more than is held, the same reference twice is one refund). Two new entry kinds, `applied` and `refunded`; the checks understand both and bringing earlier bills in does not rebuild a payment for a bill settled this way. The money itself is returned outside this system, so a refund here is a record.
- **Not built:** claims to payers are not in the ledger yet (they need their own account design); part payments of a bill; payouts from the payment provider matched to the bank (money movement belongs to a licensed partner, per the billing module's rule).
- **Checked:** `tests/test_ledger.py`.

### DEV-573: urgent push alerts for doctors and clinic staff (A11b, 2 December 2026)

- **Why:** a critical result reached a doctor only by email or, if they asked, a text. DEV-423 built push for patients on parts that already name only a login, so the same parts serve a doctor's or a staff member's own phone or computer.
- **What:**
  - Doctors and clinic staff (not partners, payers or Zoiko's own staff) use `GET/POST /api/v1/my/push` to turn push on for a device, and off again, exactly as patients do.
  - **A critical result** now also pushes every device of the doctor who ordered it, with the wording the urgent text uses ("A result needs your attention on Zoiko Access. Please sign in now."), at high urgency and at once, ignoring quiet hours.
  - **Held partner requests** push every device of each clinic administrator (R13), once a day per device, with "Something at your clinic needs a decision on Zoiko Access. Please sign in."
  - Never what, never about whom. Only the two wordings that already exist for texts, so the same approval rule (DEV-386) applies; a wording not approved sends nothing.
  - **A push is a nudge, not a record:** it never counts as having reached the doctor. A critical result with no confirmed email and no proved number still lands on the clinic's "reach the doctor another way" list (DEV-381).
  - **Screens:** an "Urgent alerts on this device" card on the staff Settings page and the doctor Account page (beside the alert mobile), with the person's devices and Turn off. Hidden when the server has no push set up. Each app serves its own `push-sw.js`.
- **Not yet:** pushes for a guardian; other urgent events (for example a failed urgent route); and a try on a real phone, which needs a VAPID key and https.
- **Checked:** `tests/test_push.py` (22, including a critical-result push read back as a browser would, no push for a doctor with no device, a push never counting as reaching the doctor, and the daily reminder going once per device); `tests/test_alert_phone.py`; OpenAPI and capability gate; consumer contract; ruff, mypy; the staff and doctor apps type-check; robot 26 (the card, its devices, Turn off, accessibility, and hidden when push is off) and the card at 320 pixels.

### DEV-574: searching and exporting the clinic's bills and claims (3 December 2026)

- **Why:** both lists only ran newest first with "Show older", so finding one bill or claim meant scrolling, and finance staff could not hand figures on.
- **What:**
  - Filtering is done on the server, so older rows are found too. `GET /staff/billing/invoices` takes `status`, `person`, `q` (part of a bill number), `since` and `until` (the day the bill was made). `GET /claims/sent` takes `state`, `payer`, `patient`, `q` (part of the claim number or of what was done), `since` and `until` (service date). Asking for one patient needs permission for that patient. A page cursor belongs to the filters it was made with.
  - Both screens have a search row and **Download CSV**, which reads every matching page (up to 100 pages of 50; the screen says so if there were more).
  - The files name a patient only by reference, never by name, and a claim's member id never leaves the server. Cells are made safe against spreadsheet formulas.
- **Not built:** search on Patients and Inbox; a server-made export for very large lists.
- **Checked:** `tests/test_list_filters.py` with the billing, claims and paging tests; OpenAPI, capability gate, consumer contract; ruff, mypy; the staff app type-checks; robot 27 (search, clear, download, accessibility, 320 pixels) and robots 16 and 24.

### DEV-575: the development server ran out of database connections (3 December 2026)

- **Why:** browser robots failed now and then, with a click that changed nothing (robot 21 on CI, and the same kind of failure in robots 14, 16, 22 and 24). The backend log showed `FATAL: sorry, too many clients already`. `CONN_MAX_AGE` was 60 seconds everywhere; the development server starts a new thread for each request, so a kept connection is never used again and they piled up to PostgreSQL's limit.
- **What:** in development settings only, a connection is closed with its request (`CONN_MAX_AGE = 0`). Production settings are unchanged. Robot 21 also fills the patient's OWN "My details" card, so a developer's data with family members does not confuse it.
- **Checked:** robot 21 five times in a row and robots 14, 16, 22 and 24, with no refused connection in the log and a handful of connections held. This removes a cause we could see; CI timing on a busy machine can still vary.


### DEV-576: filtering a list asks about all its patients at once (3 December 2026)

- **Why:** staff screens were slow, and slower with every patient: each name or row on a list was its own permission check, with its own transaction, role lookup, link lookup, decision row and audit event. The bills list also read credit notes one bill at a time.
- **What:** `policy.allowed_among` answers for a whole list in one transaction. Roles and patient links are looked up once. Every patient asked about, allowed or refused, still gets their own stored decision and their own link in the audit chain (`evidence.record_many`); `decide` and `relationship_verified` now go through the same code with a list of one, so there is one set of rules. Used for patient names on every list, the doctor's schedule, patients and messages, and the patient's requests, claims and programmes. Bills read their credit notes together. No migration.
- **Changed behaviour:** the decisions of one list are saved together (all or none) where before each was saved on its own; a patient listed twice is asked about once.
- **Checked:** `tests/test_batch_access.py` (same answers as one at a time, a record for each, the chain verifies, queries do not grow with the list, works with the application's database rights).
- **Measured** (patient list on one machine's test database, median of five): 5 patients 0.56 s and 136 queries before, 0.15 s and 68 after; 50 patients 4.0 s and 901 queries before, 0.15 s and 68 after; 200 patients 7.8 s before, 0.25 s after.

### DEV-577: insurer claims in the ledger, and search and export on the inbox and patient list (3 December 2026)

- **Claims in the ledger:** when an insurer approves a claim, the clinic's ledger records it as owed by insurers against its own income account (income from insurer claims); payment clears it, and paying less or more than approved changes that income. Claims now record the clinic site that sent them. The posting follows the insurer's saved step: if it fails, the ledger checks report the claim as missing and the administrator's "bring in" posts it; so do claims sent before the site was recorded.
- **Chosen with a known limit:** claims are not linked to patients' bills, so a visit both billed to the patient and claimed from an insurer counts in both incomes. The screen says so. Linking a claim to a bill is the later, larger change.
- **Inbox:** the clinic can filter conversations by state, patient and the day of the newest message, on the server (a page cursor belongs to its filters). Subjects and messages are stored encrypted, so there is no word search, and the downloaded file never holds them.
- **Patients:** filters for record status, identity check and sign-in account beside the name search, and a CSV of the rows shown.
- **Migrations:** `billing.0005` (two ledger accounts), `claim.0006` (the sending site).
- **Held money:** browser robot 28 covers its screen with answers given by the robot (the pretend payment provider never answers late, so real held money cannot be made from the screens).

### DEV-578: a claim can cover a patient's bill (3 December 2026)

- **Why:** a visit billed to the patient and claimed from an insurer counted as income twice (the known limit of DEV-577).
- **What:** when sending a claim, staff may name the patient's issued or paid bill it covers (same patient, site and currency; no more than the bill has left). When the insurer approves, that amount moves from owed by the patient to owed by the insurer, in the ledger and on the bill, and the patient is asked only for the rest. A bill covered in full is closed, with the claim number as its payment reference. A bill the patient had already paid shows what the clinic owes them back. Anything approved beyond what the bill has left (it changed meanwhile, or was cancelled) is claim income.
- **Rules:** a bill with insurer cover cannot be cancelled, and credit notes only reduce what no claim has taken. If the insurer pays less than it approved, the clinic carries the difference (claim income); it is never put back on the patient. The bill is named when the claim is sent; claims already sent cannot be linked. The insurer never sees the bill.
- **Migrations:** `billing.0006` (two amounts on a bill), `claim.0007` (the bill a claim covers), both with database defaults.

### DEV-579: money overview and monthly statement (3 December 2026)

- **Why:** the ledger records patient and insurer money correctly, but staff had to read journal entries to see how the clinic stands.
- **What:** a staff page, Money. Today: owed by patients (one patient's credit never hides another's debt; money to give back is shown apart), owed by insurers, received this month, held money. Unpaid bills by days past their due date and approved claims by days since approval, with the ten that have waited longest. A monthly statement for any month: opening amount, each kind of change and closing amount for what patients owe, what insurers owe and held money; money received by source; income. Downloadable as CSV (amounts only, no patient).
- **Rules:** read only, from the ledger, bills and claims; needs the right to read billing. A month runs on the clinic's own clock (UTC when its places use different ones). When the ledger checks find something to look at, the page says the totals may be incomplete. No migration.

### DEV-580: the requirements matrix re-read against what is built (4 December 2026)

- **Why:** work since the matrix was written (held and corrected results, registration checks, emergency access, handoffs, urgent failures, contact problems, provider refusals, push, message sign-offs) was never recorded in it, so rows read as not built when they were.
- **What:** only the rows then marked not built, and only those a search of tests, code and this register pointed to. 16 are now met, each naming a test that asserts the behaviour: GHE-06 AT-33; GHE-08 AT13, AT14, AT15, AT19; GHE-12 WF-T22, WF-T30; GHE-16 TC13, TC15, TC23, TC31, TC40, TC46, TC50, TC54, TC62. 14 are now partly, saying what is missing: GHE-06 AT-04, AT-08, AT-34, AT-35, AT-37; GHE-08 AT07, AT12, AT27; GHE-12 WF-T12, WF-T20; GHE-16 TC32, TC45; GHE-18 G-02, B-04. Notes on 23 other rows that claimed there was no messaging channel, patient matching, emergency access or single sign-on now say that no test was found.
- **Totals (398 rows):** met 79 to 95, partly 184 to 198, not built 135 to 105.
- **Not done:** the rows already marked partly were not re-read, and a row left not built was not proved absent: only no test was found for it. These readings are the developer's own, as before; nobody independent has verified them.

### DEV-581: a correction for the wrong patient is held, and releasing a held critical result alerts (FIX, 4 December 2026)

- **Why:** writing tests for safety behaviour the matrix called partly proven found two faults. A partner's CORRECTION was never compared with the request (DEV-563 compared only the first result), so a correction naming another order or date of birth replaced the real result and could alert on it. And when two people released a held result rated critical, nobody was alerted.
- **What:** a correction that states another order number or date of birth is now held like a first result; the result already filed stays as it is, and releasing the held one files it as a new version that must be reviewed. The Exceptions page says when a held result is a correction. Confirming a release of a critical result now alerts the person who ordered it. No migration.
- **Still true:** only what the partner states is compared; a partner that sends neither is not checked. Corrections arriving as FHIR reports follow their own intake checks and were not changed.
- **Checked:** `tests/test_safety_gaps.py` (14), which also proves behaviour that already worked: a result with another date of birth is held; an expired or withdrawn registration blocks a review; emergency access needs a listed reason and ends; the Dashboard flags a stale urgent contact. Matrix: 6 more rows met (GHE-06 AT-08, AT-34, AT-35; GHE-08 AT12; GHE-12 WF-T12, WF-T20): met 101, partly 192, not built 105.

### DEV-582: a lab system's report that names another order's patient reference is held (FIX, 4 December 2026)

- **Why:** found by checking the FHIR and HL7 routes for the fault of DEV-581. A FHIR report names the order it answers (`basedOn`) and a patient reference (`subject`), and nothing compared them: a report for one order carrying the per-order reference Zoiko had sent with another was filed, and alerted on if critical.
- **What:** such a report, first or correction, is held in the clinic's FHIR quarantine (`wrong_patient`); nothing is filed and nobody is alerted; trying it again holds it again. A reference that matches none of Zoiko's orders (a lab's own patient number) is left alone, because there is nothing to compare it with. No migration.
- **HL7 v2:** the patient reference is made from the order number, so the two cannot disagree. The PID segment is still ignored by design (DEV-340): a message carrying the wrong ORDER number for a patient is not detected.
- **Checked:** `tests/test_fhir_wrong_patient.py` (4), with the existing FHIR intake and HL7 tests.

### DEV-583: an HL7 message for someone born on another day is held (ADD, changes DEV-340, decided 4 December 2026)

- **Why:** an HL7 v2 result carries only the order number as its link to a request, and the patient segment was ignored entirely (DEV-340), so a message with the wrong order number for a patient was filed.
- **What:** the intake reads ONE field of the patient segment, the date of birth (PID-7), and compares it with the date the patient agreed to share for that order. A different date holds the message in the clinic's FHIR quarantine (`wrong_patient`): nothing is filed, nobody is alerted, and trying it again holds it again; corrections are treated the same. The date is not filed, not in the reason shown, and not in the audit log. Names and numbers are still not read.
- **Not compared:** a message with no patient segment or only a partial date; an order whose patient shared no date of birth; two patients born on the same day.
- **As before:** a held message is stored as received, encrypted, patient segment included. No migration.
- **Owner to confirm:** privacy: that comparing the date of birth in a partner's message is within the patient's agreement to that order.
- **Checked:** `tests/test_hl7_birth_date.py` (15), with the existing HL7 and FHIR intake tests.

### DEV-584: held results never pile up or linger (FIX, 7 December 2026)

- **Why:** each time a partner sent a mismatched result again, another held entry appeared, and nothing closed an entry once the request had moved on. A temporary test showed the worst case: releasing an older held correction replaced a newer, correct result.
- **What:** one request has at most one result waiting. The same one sent again adds nothing; a different one takes the older one's place, and a release already proposed for the older one no longer counts. When a result or correction is filed, the report is withdrawn or the request is cancelled, what was held for it is closed. Closed entries stay on record and cannot be released. An entry held before this change cannot be released once its request has moved on. The Exceptions page says how many earlier versions an entry replaces and lists what closed in the last 7 days.
- **Not changed:** the FHIR quarantine (messages from a lab's system) still keeps one entry per message.
- **Migration:** `exchange.0015` adds the status "closed" (choices only, no database change).
- **Checked:** `tests/test_held_leftovers.py` (8).

### DEV-585: an out-of-date lab message is never applied (FIX, 7 December 2026)

- **Why:** a message held in the FHIR quarantine could be taken in after a newer result had been filed for the same order: by staff trying it again, or on its own by the hourly retry once a code mapping was approved. Tests confirmed that an older correction replaced a newer one, and that a held correction brought back a withdrawn report.
- **What:** before a held message is tried again, its order is checked. If a result that reached Zoiko later has been filed, the report has been withdrawn since, or the request is cancelled, the message is closed as "superseded" and not applied. The hourly job also closes such messages held for other reasons. Messages held together are still taken in in the order they arrived. The Integrations page says why each one closed.
- **How "newer" is decided:** by when each reached Zoiko, not by dates inside the message. A lab that sends an older correction after a newer one is not detected.
- **Not at once:** a message stays listed as held until the hourly job runs or somebody tries it.
- **Migrations:** `exchange.0016` adds one empty column, `result_received_at` (results filed earlier use the time they were filed); `integration.0009` adds the state "superseded" (choices only).
- **Checked:** `tests/test_fhir_out_of_date.py` (6), browser robot 34.

### DEV-586: the employer programme says what the employer learns (FIX, 7 December 2026)

- **Why:** the patient page said the employer "is never told who you are". The employer makes each code for its own member reference and sees that reference marked as linked, with the date, and later as ended. If it knows whose reference it is, it knows that the person joined or left.
- **What:** the words on the page say so before the patient agrees. Nothing else changed: the employer is still told only monthly totals, hidden below the minimum group.
- **Owner to confirm:** privacy: whether people who joined under the earlier wording must be told or asked again. The app does not record which wording a patient agreed to.
- **Checked:** browser robot 25.

### DEV-587: interrupted and cancelled messages (FIX, 7 December 2026)

- **Why:** writing tests for untested messaging cases found three faults. A text or push alert whose send was interrupted (the worker stopped) stayed "sending" for ever; email already recovered. A text or email to a number or address reported as wrong WHILE it was being sent was queued again if that attempt failed, against "no automatic resend" (GHE-16 TC15, TC46). Other texts to that number already picked up in the same batch were still sent.
- **What:** push alerts, and texts not yet handed to the provider, left unfinished for 5 minutes are picked up again. A text that was already with the provider when the worker stopped is recorded as unconfirmed and never resent, the rule of DEV-432. Cancelling a number or address also stops the one in flight from ever being retried. Each message is checked again just before it is sent. No migration.
- **Accepted risk:** an email or push alert interrupted after the provider had taken it is sent again, so the same words can arrive twice. Texts are not resent in that case, so one may be lost instead (DEV-432).
- **Also tested:** identity cases GHE-06 AT-25 and AT-38. Matrix: AT-25, TC22 and TC24 met; AT-38 and AT-40 partly.
- **Checked:** `tests/test_message_failures.py` (8), with `tests/test_text_timeouts.py`, `tests/test_identity_failures.py` (2).

### DEV-588: nothing stays in the name of somebody who has left (FIX, 7 December 2026)

- **Why:** GHE-16 TC11. When a person was switched off, work they had taken stayed theirs and nobody else could take it; a handoff offered to them waited 24 hours; they stayed the referral owner; their care tasks kept their name; a critical result they had ordered could still be emailed, texted or pushed to them.
- **What:** switching somebody off releases their work at once, and a worker job (every 5 minutes) does the same when a role ends any other way. Handoffs go to the fallback once, else back to the sender with the reason. Care tasks lose the name and a doctor gives them to a colleague. A critical result for them goes on the clinic's "could not reach" list instead. Team page: what moved, and what still needs a person (appointments booked with them, unreviewed partner results they ordered, care tasks with no owner, handoffs back with them); no patient is named. No migration.
- **Choices made:** nothing is taken back if the person is switched on again. Appointments and results are listed, not moved or cancelled: that is a clinical decision.
- **Checked:** `tests/test_departures.py` (11), browser test `35-work-left-behind.spec.ts`.

### DEV-589: a cancelled appointment and the clinic's booking system (FIX, 8 December 2026)

- **Why:** GHE-12 WF-T27. A question to the booking system not yet sent was still sent after the appointment was cancelled, and the system could confirm it. Where the system already had it, nobody was told to cancel it there.
- **What:** cancelling or moving an appointment marks its questions withdrawn: what has not gone never goes, by any retry route. Where the system may have it (being sent, received, answer lost, or confirmed), the work queue gets "Cancel it in the booking system" with the service, time and the system's own reference, never the patient. A person closes it; a later refusal by the system closes it too. Migrations connector 0005, workflow 0006.
- **Choice made:** the system is not sent a cancel message: no connector here has one. A person cancels it there.
- **Checked:** `tests/test_cancel_partner.py` (11), browser test `36-cancel-in-booking-system.spec.ts`.

### DEV-590: an on-call rota, escalation that does not stop at the deputy, and a checked hand-off (FIX, 8 December 2026)

- **Why:** GHE-18 G-01 and G-08. An incident the system opened itself had no owner and was never escalated. If the deputy did not answer either, nothing more happened. A safety incident closed on one person's free-text note, and could not be marked as touching safety after it was logged.
- **What:** support keeps a rota of shifts (owner and deputy, up to 31 days, no overlap). A serious incident with nobody named goes to the shift running then. Nobody named, or neither answers within 15 minutes each: everyone who can be on call is emailed and paged, once. A hand-off now needs what shows it is in place, and a second person confirms it or sends it back before the incident can close. Support or safety staff can mark an open incident as touching safety. The timeline shows names, not internal ids. Migration trust 0040.
- **Choices made:** 15 minutes is still the developer's number. The check may be done by support or safety staff, so one safety officer is not a dead end. The safety mark can be added, never removed. An open incident with an older hand-off note also needs the check.
- **Not covered:** the evidence is a written reference that a person checks; the system cannot verify it. Pages go out only where the paging service is configured.
- **Checked:** `tests/test_incident_cover.py` (15), `test_incidents.py`, browser test `37-on-call-and-hand-off.spec.ts`.

### DEV-591: emergency wording in the patient's language, and right-to-left layout (FIX, 8 December 2026)

- **Why:** GHE-12 WF-T57 and GHE-16 TC35. A country pack could state an emergency number but no wording, and no screen could be laid out right to left.
- **What:** a pack may carry emergency wording per language (10 to 600 characters). A patient sees it on Help and Messages beside the app's English, only from a signed, current pack and only for a language their browser asks for ahead of English. A pack whose default language is not English cannot be signed without wording in it; any wording needs the clinical evidence provided. All five apps set their direction from the language and use start/end styles instead of left/right. No migration.
- **Choices made:** nothing is translated by us or by the system; without approved wording the English stays. A pack without wording keeps the same content as before, so earlier signatures still match. A preview switch (browser storage `zoiko.direction` = `rtl`) mirrors the layout until a right-to-left language exists.
- **Not covered:** no real translated wording and no right-to-left screen translation. The sign-in page stays English. Arrow icons are not mirrored.
- **Checked:** `tests/test_emergency_wording.py` (15), browser test `38-emergency-wording-and-rtl.spec.ts` (7).

### DEV-592: what a partner's system sends is held when it cannot safely be used (FIX, 8 December 2026)

- **Why:** GHE-08 AT23 and AT44, GHE-06 AT-10 and AT-11, GHE-13 T-27. Found on the way, and the more serious point: a result sent by HL7 or FHIR was rated **normal** when no rating was given, when the code was a valid one we did not handle (such as HU), or when a value was critical but the report carried no overall code.
- **What:** one rating rule reads the report and every value, worst first. An unknown rating holds the message unless something says critical. No rating is a new state, "not rated by the lab". A normal range in another unit than its value, or upside down, is held. One report number used for another patient is held. A clinic may record who issues a system's patient numbers (HL7 PID-3); another issuer is held. Migrations: `exchange 0017`, `integration 0010`.
- **Choices made:** nothing is converted or guessed. A critical flag is never held back by something else that is unreadable. A wrong patient is reported before an unreadable rating. The issuer check is off until a clinic records one.
- **Not covered:** results already filed keep the rating they were given. Anyone with real lab connections should check past results rated normal.
- **Checked:** `tests/test_incoming_checks.py`, and the exchange, FHIR and HL7 tests.

### DEV-593: cover for critical results (FIX, 9 December 2026)

- **Why:** GHE-08 AT20 and AT22.
- **What:** a clinic keeps a duty rota and, per partner, an agreed procedure for critical results, recordable only with somebody on duty; with one in force the duty doctor is alerted too. Migration `workflow 0009`.
- **Choices made:** the alert to whoever ordered a test is never blocked or replaced.
- **Merged with `main` (10 December 2026):** this entry also built the follow-up after an incident (AT54). `main` had built the same as DEV-484, so that version is kept and this one is removed, with its migration `trust 0045_incident_followup`. A database that applied it must be migrated back to `trust 0044_merge_handoff_and_incident_reporting` before this code runs.
- **Checked:** `tests/test_clinical_duty.py`.
### DEV-595: four matrix rows moved from "not built" to "partly" (FIX, 9 December 2026)

- **Why:** the five rows I had listed as needing only a test (GHE-06 AT-29, AT-30, AT-32; GHE-16 TC08, TC48) do not. Four describe things Zoiko does not have: overseas support sessions, regional instances, a backup vendor, a failover zone. Writing a test would only have proved a rule about something that does not exist.
- **What:** AT-29, AT-32, TC08 and TC48 are now "partly", each citing what does exist and is tested: nothing goes to an address nobody approved (`test_egress.py`), no address can be approved for data kept outside the UK (`test_residency.py`), and support looks only after the customer approves (`test_support_access.py`). AT-30 stays "not built": there are no cells to refer across.
- **Not covered:** none of the four is "met"; there is no location check on staff and no failover.
- **Checked:** `tests/test_traceability.py`.

### DEV-596: no scope opens a patient resource, and a test keeps it that way (GHE-13 T-11, 9 December 2026)

- **Why:** T-11 asks that a partner holding a read scope without a relationship and purpose cannot fetch patient resources. No such scope exists: the public API has four routes and two scopes, none touching a person.
- **Choices made:** I did not build a patient-read endpoint just to put checks on it. That would reverse the rule that the public API opens no person's record (DEV-393), and nothing in the product needs it today. Instead the absence is pinned: the scope list and the route list are asserted exactly, patient-like paths answer 404 to a key with every scope, patient-like scopes are refused when a key is made, and the published contract names none. Adding such a read has to change those tests, and the test says what it must bring: a relationship check (the key's customer is party to the order) and a stated purpose.
- **Trace:** T-11 is "partly", not "met": the protection is by absence, and the check itself is unbuilt.
- **Checked:** `tests/test_partner_patient_reads.py`.

### DEV-598: a critical result nobody has reviewed gets a reminder (GHE-13 T-59, 9 December 2026)

> **Merged into DEV-606 (14 December 2026):** venky built the same reminder. One job remains, venky's, after one hour by email, text and push. It now also leaves out withdrawn, held and disputed results, and sends this entry's reminder email. See "Merge of main (PR #16) into venky".

- **Why:** the matrix said there was no reminder if a critical partner result stayed unreviewed. One email was the only warning.
- **What:** two hours after a result rated critical arrives, if it is still unreviewed, not held, not withdrawn and not in an open dispute, the person who ordered it gets one more email, from our own system, to a confirmed address only. A worker check runs every five minutes. With no confirmed address, the clinic's urgent-failure list shows it. The doctor's page says "A reminder went out at ...".
- **Choices made:** two hours is my figure, not the document's. One reminder, not a repeating one. The reminder holds no result values.
- **Not covered:** an approved list of urgent channels, and any text or phone alert.
- **Checked:** `tests/test_critical_reminder.py`, robot 43. Migration `exchange/0018_critical_reminded`.

### DEV-601: patient email and push wait for the market too (GHE-16 TC01, 10 December 2026)

- **Why:** texts were held back in a market that was not switched on, but email and push still went.
- **What:** with a real provider (SendGrid or SES for email, web push), a patient's or guardian's update is queued only while a signed, current country pack switches messaging on. The in-app notice is still written. A patient with no other route counts as unreachable, so the clinic's queue asks for another way. The patient's Notifications page says emails are not switched on in their country yet.
- **Also fixed:** on a 320px screen, a patient who acts for family members had "Sign out" pushed off the page.
- **Choices made:** the same `messaging` switch covers all three. Account and security emails and staff messages are not held.
- **Not covered:** a message already waiting for quiet hours to end is not checked again if the pack is suspended meanwhile; plain SMTP is treated as the development mailbox.
- **Checked:** `tests/test_email_market.py`, `tests/test_text_market.py`, robot 45.

### DEV-602: a suspended connector hands its unfinished work to the clinics (GHE-13 T-55, 10 December 2026)

- **Why:** suspending a connector's certification stopped new use, but the worker still sent what was queued and nothing told the clinics.
- **What:** on its next pass the worker marks each queued, received or unknown operation of a suspended connector as needing a person, which puts it on that clinic's work queue. Nothing more is sent or asked. "Try again" is refused while it is suspended. Staff see why; whoever suspends is told what it does.
- **Choices made:** it uses the existing "gave up" state, so no new state or migration. Queued work is handed over rather than held, because a suspended version is never resumed.
- **Not covered:** a call already in progress at the moment of suspension is picked up on a later pass. Paused webhook addresses open no work.
- **Checked:** `tests/test_connector_suspension.py`, robot 46.

### DEV-603: a suspended clinic gives no care, and people keep their data rights (GHE-04 AT-30, 10 December 2026)

- **Why:** suspending a customer shut everyone out, so its patients could not ask about their own data.
- **What:** while suspended, patients may sign in to file and withdraw data requests and download their data; administrators may sign in to answer the requests. Every other screen and route refuses with `suspended`.
- **Choices made:** deny by default: a view answers only if marked `while_suspended`. Administrators are let in, though they may be part of why the customer was suspended, because otherwise nobody can answer. Other staff stay shut out.
- **Not covered:** password reset and outside (SSO) sign-in during a suspension, and emails telling the patient an answer is ready.
- **Checked:** `tests/test_suspended_rights.py`, robot 47. No migration.

### DEV-604: a country pack's review date is warned about before it arrives (GHE-04 AT-28, 10 December 2026)

- **Why:** a pack stopped counting on its review date with no notice, switching its features off.
- **What:** a worker job opens one platform incident 30 days before, 7 days before and once the date has passed. The packs screen shows the days left.
- **Choices made:** 30 and 7 days are my figures. Each warning is raised once per revision, so a closed one does not come back. A platform incident is used, as for a pack whose signature fails, so no new state or migration is needed.
- **Not covered:** dates on individual evidence items; no email of its own.
- **Checked:** `tests/test_pack_expiry.py`, robot 48. No migration.

### DEV-605: a doctor whose registration lapses keeps no clinical work (GHE-08 AT27, 10 December 2026)

- **Why:** where registrations are enforced a lapsed doctor was refused when they acted, but work already waiting on them stayed in their name.
- **What:** treated like somebody who left. Hand-offs offered to them go to the fallback or back, with their own reason; work items held only as a doctor are released; no new hand-off can be offered to them; results, appointments and referral ownership are listed on the Team page.
- **Choices made:** only where the clinic enforces credentials. The worker acts within 5 minutes. A doctor who is also an administrator keeps administrative work. Referral ownership and appointments are listed, not changed, because only the clinic can name a replacement.
- **Not covered:** care plan tasks stay with them; nobody is emailed.
- **Checked:** `tests/test_lapsed_registration.py`, robot 49. No migration.

### DEV-606: approved places to call when the emergency number cannot be reached (GHE-08 AT47)

- **What:** a country pack can list up to 5 places (a name and a phone number). Patients see them under the local emergency number, also while their clinic is suspended.
- **Choices made:** shown always, because nothing can tell whether a call got through. A list needs the clinical evidence, like emergency wording. Packs listing different numbers show none. Names are shown as written, never translated.
- **Not covered:** no check that a number is reachable; no list is supplied by us.
- **Checked:** `tests/test_emergency_number.py`, robot 50. No migration.

### DEV-607: a doctor without a registration in force cannot act clinically (GHE-08 AT11)

- **Why:** sign-offs already checked it (DEV-487), but referring, prescribing, ordering, care plan goals and deciding a disputed result did not.
- **What:** those are refused too, and the doctor app says so on every page.
- **Choices made:** only where the clinic enforces credentials. Cancelling an unsent prescription stays allowed, since it only stops something. Clinic staff sending an order are not checked: they are not doctors.
- **Not covered:** nothing checks the registration against a national register.
- **Checked:** `tests/test_revoked_attestation.py`, robot 51. No migration.

### DEV-608: a suspension also stops what was already queued (GHE-08 AT34)

- **Why:** after a country pack or a customer was suspended, queued booking questions and webhooks still went out, and a patient could still agree to share details on a held order.
- **What:** unsent booking questions go to the clinic to confirm by hand; a suspended customer's webhooks wait; agreeing is refused while the order is on hold or the market is off.
- **Choices made:** webhooks are held, not dropped. Calls already sent are still asked about, so no outcome is left unknown. Declining and taking back agreement always work.
- **Not covered:** a webhook already being sent at the moment of suspension.
- **Checked:** `tests/test_suspend_queued.py`, robot 52. No migration.

### DEV-609: journeys stopped by a switched-off market go to a person (GHE-13 T-62)

- **Why:** a journey whose country pack was suspended or expired could not move, but nobody was told.
- **What:** the worker opens an escalation for the accountable owner, marks the journey at risk, and the Workflow engine page says why.
- **Choices made:** the owner already named on the journey is the fallback person, so nothing new has to be configured. Asked once per switching off. Blocked journeys are left alone, as they already have a named owner.
- **Not covered:** nobody is emailed; an escalation nobody takes raises the existing platform incident.
- **Checked:** `tests/test_workflow_packs.py`, robot 53. No migration.

### DEV-610: a clinician takes on the next step after a review (GHE-13 T-57)

- **Why:** a reviewed result said nothing about whether anyone was dealing with what comes next.
- **What:** a doctor treating the patient records that they take it on; the patient's status says someone has.
- **Choices made:** it is a step in the request's history, so no migration. The patient is not told who. It does not claim the next step is done. A correction or withdrawal cancels it.
- **Not covered:** handing the follow-up to a colleague, and a list of reviewed results nobody has taken on.
- **Checked:** `tests/test_exchange.py`, robot 54. No migration.

### Matrix correction: 14 rows put back to Met (DEV-485 to DEV-500)

- **Why:** these were built on 9 December and traced as Met above, but the matrix seeds still said partly, so they were offered as work to do.
- **What:** WF-T02, T26, T29, T33, T44, T45, T47 and AT04, AT21, AT35, AT36, AT39, AT42, AT53 now read Met, each citing its decision and test.
- **Checked:** the tests named in each row were run. No behaviour changed.

### DEV-611: retiring a journey hands over what is still running (GHE-12 WF-T59)

- **Why:** retiring stopped new starts, but nobody was told about the journeys already under way.
- **What:** each running journey goes to its accountable owner as an escalation, and the Workflow engine page says why.
- **Choices made:** the owner already named on it takes it. Asked once. Blocked ones already have a named owner. The journey itself is not changed, so work on it carries on; like any open escalation, it has to be recorded before the journey can close.
- **Not covered:** no written wind-down plan; nothing is cancelled automatically.
- **Checked:** `tests/test_orchestration.py`, robot 55. No migration.

### DEV-612: a country pack cannot switch on a feature with no stated purpose (GHE-08 AT01)

- **Why:** a release needed approved intended-purpose statements, but a country pack could switch a feature on without one.
- **What:** neither reviewer can approve a pack while a feature it asks for has no approved statement; the Country packs page names them. Withdrawing a statement switches its feature off for every market.
- **Choices made:** a pack already signed whose features never had a statement stays on, so nothing running stops on deploy; the page flags it.
- **Not covered:** statements have no review date.
- **Checked:** `tests/test_packs.py`, robot 56. No migration.

### DEV-613: settling a partner operation by hand says what was checked (GHE-13 T-63)

- **Why:** one click recorded an unknown outcome as done or refused, and the Partner systems page then showed it like a real answer.
- **What:** the person chooses how they checked (phone, email, partner's website, document) and gives the partner's reference. Both pages label it "settled by hand".
- **Choices made:** the reference is required, in letters, numbers and `. / # _ -` only, so it holds no free text about a patient. Kept in the operation's history, so no migration.
- **Not covered:** the reference is not checked with the partner.
- **Checked:** `tests/test_connector.py`, `tests/test_bookingflow.py`, robot 46. API snapshot refreshed. No migration.

### DEV-614: a partner that changes how it signs in is certified again (GHE-13 T-48)

- **Why:** only a new version number ended a certification, and calls already queued were still sent to the changed system.
- **What:** how an adapter signs in is part of what is certified. A system changed since it went live is sent nothing; queued work goes to the clinic; the platform page says why.
- **Choices made:** an adapter says its sign-in method (`auth_method`); the usual one is `hmac-sha256`, so existing certifications are unaffected. A new secret is not a change.
- **Not covered:** no automated compatibility check; an adapter that does not declare a change is not detected.
- **Checked:** the connector tests, robot 58. No migration.

### DEV-615: a cancellation is sent to the booking system (GHE-12 WF-T46)

- **Why:** only "confirm this booking" was ever sent; every cancellation was a person's job.
- **What:** a system that says it takes cancellations is sent `booking.cancel`. Refused, unanswered, suspended or changed: the work queue says it was not confirmed.
- **Choices made:** a system must say so (`cancels`), because sending something unsupported halts a connector. Sent even when the market is off, since it only takes something back.
- **Not covered:** no real partner takes cancellations yet. Cancellations made before this are not sent.
- **Checked:** `tests/test_cancel_partner.py`, the connector and work queue tests, robot 59. No migration.

### DEV-616: the audit trail says what was asked and where it came from (GHE-13 T-49)

- **Why:** an entry did not say which permission an access decision was about, or what a settlement rested on.
- **What:** access decisions record the permission; hand settlements record the partner's reference; the entry screen shows both and where it came from.
- **Choices made:** origin is worked out from what is already sealed in the entry, so old entries show it too.
- **Not covered:** other decisions do not yet name the record they relied on.
- **Checked:** the audit, policy and connector tests, robot 60. No migration.

### DEV-617: late result copies, pack schema version, missing partner checks (GHE-13 T-37, GHE-04 AT-11, AT-27)

- **Why:** an old correction arriving late replaced a newer one; a pack could not say which shape it was written for; a clinic could not see why a partner was not connected.
- **What:** a result identical to a replaced version is held for two people; a pack may state `schema_version` 1 and nothing else; the Partners panel names the checks still missing. 19 other matrix rows that tests already proved are now Met, with tests added for TC47, AT-28, AT-36 and AT-01.
- **Choices made:** held rather than refused, since a lab may really be going back to an earlier value. Version 1 is not stored, so signed packs keep their fingerprint.
- **Not covered:** an older version that never reached Zoiko.
- **Checked:** the pack, exchange, partner and gate tests, robots 33 and 61. No migration.

### DEV-618: a journey whose owner leaves moves to a deputy (GHE-12 WF-T42)

- **Why:** the journey was only flagged, and waited until an administrator noticed and reassigned it.
- **What:** the worker moves it to the publishing administrator, else another one, records the change and raises an escalation saying why.
- **Choices made:** the deputy is the one timer escalations already use (DEV-500). The journey is marked at risk so it stays on the workbench. A tampered history is left for a person.
- **Not covered:** no clinic on-call rota; an incident owner named on a block who leaves, while the journey owner stays, is not replaced.
- **Checked:** the new and existing workflow tests, robot 62. No migration.

### DEV-619: a patient can challenge what is in their record (GHE-06 AT-40)

- **Why:** a patient could dispute one result, but had no way to say their record holds somebody else's details.
- **What:** a new kind of data request, "something in my record is about someone else". While it is open their results are held, as during a duplicate-record check.
- **Choices made:** it is a data request, so it has a reference, an owner, a deadline and an outcome without anything new to learn. Closing it in any way lifts the hold.
- **Not covered:** bookings and messages are not held, and the record is corrected by hand.
- **Checked:** the new tests, data requests, held results, robot 63. Migration rights 0006 (choices only).

### DEV-620: a capability can be limited to named roles (GHE-08 AT07)

- **Why:** intended users were written down as free text that nothing checked.
- **What:** a purpose statement may list the roles that may use the capability; everyone else is refused once it is approved.
- **Choices made:** an empty list means no limit, so nothing changes until a safety officer sets one. It follows the country-pack setting: report only logs, enforce refuses.
- **Not covered:** patient population and clinician specialty. The check made inside a request (lab orders) does not apply it.
- **Checked:** the new tests, purposes, the gate, robot 63. Migration safety 0006 (adds one column).

### DEV-622 A retried order is not sent twice

- **Gap:** sending an order to a laboratory, pharmacy or home-care partner had no repeat protection, so pressing send again after a lost connection could create a second order.
- **Built:** the send takes an Idempotency-Key; a repeat answers with the first order (200, `Idempotent-Replayed: true`). The doctor's and the staff screens send one, and reuse it until the order is known to be sent.
- **Not covered:** a caller that sends no key is still accepted, as for other requests (DEV-148).
- **Checked:** test_order_retry.py, both screens type-checked. No migration.

### DEV-623 The audit chain is signed

- **Gap:** each audit entry carries the hash of the one before it, so someone with full database access could rewrite the whole chain and recompute the hashes.
- **Built:** the proven point of each customer's chain is signed (HMAC with a key derived from the field keys, which are not in the database). The screens' fast check and the daily full check both refuse an unsigned or non-matching point. The migration signs the points already there.
- **Not covered:** someone who deletes the checkpoint row altogether starts a new proven point; a copy of the signatures kept elsewhere would be needed to notice that. Keep an old field key until the daily check has run after a rotation.
- **Checked:** test_audit_signed.py, test_audit_checkpoint.py, test_audit.py. Migration evidence 0005.

### DEV-625 An employer login cannot read patient messages

- **Found while testing TC12:** the employer role held read access to messages across its organisation, so an employer login at a clinic could open a patient's message thread by its address.
- **Fixed:** the right is removed and messages are now on the role's "never" list, checked before any rule.
- **Not covered:** nothing else used it; there is no employer screen for messages.
- **Also proven by new tests:** a partner credential is refused on every signed-in route (AT-05), a doctor cannot reach an unlinked patient (TC04), a removed guardian cannot open an earlier notice (TC10), and measurements and logs carry no patient detail (AT30). No migration.

### DEV-626 Undoing a wrong merge leaves a list to check

- **Gap:** undoing a merge moved back what the merge had moved, but said nothing about appointments, messages or notes made for the kept record while the two were one. Those could belong to either person.
- **Built:** the undo counts them by kind; the case on the Duplicates screen lists them until a reviewer records that they have checked them.
- **Not covered:** the screen gives kinds and counts, not the records themselves; nothing is moved automatically.
- **Also:** T-59 is recorded as Met; the text to the doctor already existed (DEV-334).
- **Checked:** test_identity_merge.py, robot 64. Migration trust 0047.

### DEV-627 The demo data check runs on every build

- **Gap:** the check for real-looking personal details could not run in CI, because the demo sign-ins used gmail addresses.
- **Built:** the demo and setup scripts and their notes now use example.org addresses, and the check is a CI step.
- **To know:** a database seeded earlier keeps its old sign-ins; run the seed scripts again to get the new ones.
- **Checked:** the script reports 94 files clean.

### DEV-628 Closing a serious incident tells customers and partners

- **Gap:** the restoration notice was written down but sent to nobody.
- **Built:** closing a SEV-0 or SEV-1 incident queues an email to each active customer's administrators and each partner's people, and the notice shows for two weeks on the staff dashboard, the doctor's schedule and the partner home page. The email carries no free text, only the date and a link.
- **Choice made:** everyone is told, because an incident does not record which customers it touched.
- **To know:** the new email wording has to be approved (clinical and privacy) like any other; until then, where approval is enforced, it waits and goes once approved.
- **Not covered:** there is no public status page.
- **Checked:** test_service_restored.py, API description and contract tests, robot 65, four apps type-checked. No migration.

### DEV-629 A clinic on-call rota that says when it is stale

- **Gap:** a clinic had one urgent contact and no rota, so nothing could say a rota had gone out of date.
- **Built:** shifts of one person each (up to 31 days, no overlap), on the Team page; the administrator edits them. The dashboard shows "nobody is on call now" once a clinic has a rota that no longer covers this moment, including when its person has left or been switched off.
- **Choice made:** a clinic that never made a rota is not warned; its urgent contact is its cover. Alerts are not rerouted by the rota.
- **Checked:** test_clinic_on_call.py, test_attention.py, API description, robot 66. No migration (the existing shift table, kept apart by customer).

### DEV-632: the referral journey starts only for a received referral (GHE-12 WF-T08)

- **Why:** a person could start the referral journey with any reference, so for a patient the clinic has nothing to do with.
- **What:** starting it by hand needs the reference of a referral this clinic received.
- **Choices made:** received, not sent, because the journey is the receiving clinic's work. Other journeys still take any reference.
- **Not covered:** the app has no screen for starting a journey by hand (the form exists in the code but is on no page), so this guards the API.
- **Checked:** test_journey_start_referral.py and the workflow tests. No migration.

### DEV-633: checks the build and release run before anything reaches a server (GHE-18 A-06, B-01, B-02, B-03, A-07)

- **Why:** CI never built the production image, nothing scanned the Terraform, and nothing stopped a release that lacked a bill of materials, named an image by a movable tag, or used an expired credential. The first scan found two real faults: the app and the scanner could send any protocol anywhere.
- **What:** `scripts/check_iac.py` (rules in `foundation/pipeline_checks.py`) reads the Terraform in CI and fails on the rules above; the app and the scanner now send HTTPS only, and reach the database and scanner by their groups. New CI jobs build the production image, fail on a critical flaw with a fix, keep the image's bill of materials, and run `scripts/release_gate.py` (a bill of materials for the server, each app and the image; at release also the digest, the registry and the credential register). A weekly `drift.yml` compares the real account with the files. Runbook 10.
- **Choices made:** an exception is a `# approved:` comment with a reason of 20 letters or more, so it is read in review. The release is named by digest, from our registry only. The credential register starts empty and the release (not CI) requires an entry. The image scan fails only on critical flaws that have a fix, so it cannot be blocked by something nobody can fix.
- **Not covered:** nothing signs the image; no admission check at the platform; the credential register is kept by hand; the drift workflow has never run (no account yet); a required status check on the repository is a setting, not code. The Terraform has still not been planned or applied, so the narrowed rules are checked by reading, not by a real deployment.
- **Checked:** `tests/test_pipeline_checks.py` (13 cases, run on the checks directly; to be run by the test runner after the full suite); `python scripts/check_iac.py` on the real files; both workflow files parse. No screen, no migration.

### DEV-634: a deploy's migration runs only when the readiness register approves the release (GHE-18 F-05, H-08, H-10, F-08; GHE-16 TC61; GHE-04 AT-15)

- **Why:** the register said whether a release was ready, and `manage.py release_gate` could check it, but the deploy definitions never ran it: those rows said "records a decision and blocks nothing". A release with a missing signature, or a recovery requirement not signed, could still be deployed.
- **What:** the AWS migration task and the GCP migration job now run `release_gate` before `migrate`, with `release_ref`, `release_country` and `first_run` as Terraform variables. The gate also refuses a release made for another cell. `scripts/check_iac.py` fails the build if a migration task has no gate before `migrate`. Runbook 10 and the deployment guide say what each refusal means.
- **Choices made:** the very first migration of an empty database has no register to read, so `first_run = true` passes only while the readiness tables do not exist and is refused after. Terraform needs 1.9 or later (a variable check reads another variable). The release is named in the Terraform variables, not guessed.
- **Not covered:** a person with deploy rights can still update a running service directly and skip the migration task; closing that needs a cloud permission rule so only the pipeline can update a service. The release names a build label, not the image digest, so the image that runs is not compared with the one approved (F-08 stays partly). Never run against a real account.
- **Checked:** `tests/test_named_roles.py` (another cell refused, first run), `tests/test_pipeline_checks.py` (a migration task with no gate, or a late gate, fails), the real Terraform passes `check_iac.py`. No screen and no migration.

### DEV-635: a declined handoff's audit entry is tested (GHE-16 TC31)

- **Why:** the decline was already recorded (`handoff.declined`), but no test asserted it, so the row stayed partly.
- **What:** `tests/test_handoff_decline_audit.py` declines a handoff and reads the audit entry (who, which handoff, outcome) and the kept reason. No product change, no screen, no migration.

### DEV-636: the log scrubber also catches tokens, keys and NHS numbers (GHE-18 E-05)

- **Why:** the scrubber knew only the product's own secret shapes. A signed token, a cloud key, a pasted private key or a patient's NHS number in a log line or exception text would have been kept.
- **What:** `redact()` now also replaces a signed web token, an AWS access key, a private key block and a ten-digit number that passes the NHS check digit. A ten-digit number that is not an NHS number is left alone.
- **Not covered:** nothing flags a privacy issue when it catches one; free text with a clinical detail and no known shape is not recognised. No screen, no migration.
- **Checked:** `tests/test_log_redaction.py`.

### DEV-637: CI fails when a tracked file holds a secret (GHE-18 B-05)

- **Why:** the log scrubber catches a secret that reaches a log, but nothing stopped one reaching the repository, and so every build log.
- **What:** `scripts/check_secrets.py` (rules in `foundation/secret_scan.py`) reads the tracked files and names the file and line of a cloud key, private key, signed token, partner or webhook secret, or a literal password in a settings or environment file, never the value. A line can be approved with `# not-a-secret: <reason of at least 20 letters>`. New CI step. Code files and the demo seed scripts are not checked for literal passwords, because code names such variables constantly and the seeds set synthetic ones on purpose.
- **Not covered:** a shape the rules do not know; no security incident is raised; CI output itself is not scrubbed. No screen, no migration.
- **Checked:** `tests/test_secret_scan.py` (including the whole repository); `python scripts/check_secrets.py` finds 0.

### DEV-638: `migrate` refuses to go backwards by accident (GHE-18 F-06)

- **Why:** migrations only add, so a rollback never needs a step that loses data, but running `migrate <app> <earlier>` by hand could still undo one and drop a column or table with its rows.
- **What:** `foundation/management/commands/migrate.py` wraps Django's command and refuses any plan that undoes a migration unless `--allow-backwards` is given, then prints what it is undoing. Going forward is unchanged.
- **Choice made:** the flag is a deliberate, visible act, not a block; there are real cases (a development database) where undoing is wanted.
- **Not covered:** someone with direct database access can run SQL by hand. No screen, no migration.
- **Checked:** `tests/test_no_backward_migrate.py`.

### DEV-639: a text already queued is withdrawn when its market is switched off (GHE-16 TC07)

- **Why:** a suspended, expired or unsigned country pack stopped new texts, but a text queued before the change still went out when the worker next ran.
- **What:** the worker's text job first looks at every customer with a text waiting and cancels those whose country pack no longer switches messaging on (body wiped, number masked, reason `market_off`). A text already handed to the provider cannot be taken back. The stand-in providers send nothing real, so nothing is withdrawn for them.
- **Not covered:** a text is withdrawn at the next worker run, up to 30 seconds after the change, not at the instant of suspension. No screen, no migration.
- **Checked:** `tests/test_text_market.py`.

### DEV-640: the second confirmation of a critical identity match is the clinic administrator's (GHE-06 AT-14)

- **Why:** a critical match (twins, a slipped birth date) links two people. It already needed two different people, but any two reviewers qualified, so there was no approving role.
- **What:** any reviewer may give the first opinion or overrule; the confirmation that links the records must come from the clinic's administrator (R13). The matches page tells another reviewer so and hides the button, and the board says whether you can approve (`can_approve`).
- **Choice made:** the administrator is the approving role because it is the customer's own highest role. If the specification names another approver, this is one constant to change.
- **Not covered:** a clinic with a single administrator who also gave the first opinion cannot finish the case; a second person with the role is needed. No migration.
- **Checked:** `tests/test_identity.py`, `tests/test_identity_merge.py`.

### DEV-641: in-app notices are approved templates too (GHE-16 TC49)

- **Why:** emails and texts had approved wording with named, shape-checked gaps; the notices a patient reads in the app were sentences built in code.
- **What:** every in-app notice is now a template (`INAPP_TEMPLATES`) with named gaps and a shape for each. A value the template does not name, a missing one, or a wrong shape is refused; names from the data are cleaned before they go in; the templates are on the approval screen's list as `in_app`. No notice is worded anywhere else (a test fails if one is).
- **Not covered:** in-app templates are listed but not held for sign-off the way emails and texts are, because nothing queues them. Their wording changes only through reviewed code. No migration.
- **Checked:** `tests/test_inapp_templates.py` and the notice tests.

### DEV-642: quiet hours for a clinic and for a country (GHE-16 TC30)

- **Why:** only a patient could set quiet hours, and only email honoured them.
- **What:** a reminder waits by the patient's own hours, else the clinic's (set by its administrator on the Settings page, on the clinic's clock), else the hours a signed, current country pack states (new optional pack setting, needs the pack's time zone). Email, text and push all follow it; appointment changes, clinic messages and urgent notices never wait.
- **Choice made:** the patient's own choice comes first, then the clinic, then the country, so a country rule is a default and not a ban. If a country must forbid night reminders outright, that is a different rule.
- **Needs a migration:** `trust.0048_organization_quiet_hours`. Packs signed before keep their fingerprint.
- **Checked:** `tests/test_quiet_hours_levels.py`, `tests/test_email_notices.py`.

### DEV-643: evidence in a country pack has dates (GHE-04 AT-28)

- **Why:** only the pack as a whole had a review date.
- **What:** a pack may give the day each kind of evidence (legal, DPIA, cyber, clinical) stops being good. The pack stops counting on the earliest of those days and its review date; support gets one incident at 30 days, 7 days and once passed, for each date; evidence already out of date cannot be signed. The packs page has a date field for each kind.
- **Not covered:** the evidence documents stay in the country's own vault; only the dates are here. No migration.
- **Checked:** `tests/test_pack_continuity.py`, `tests/test_pack_expiry.py`.

### DEV-644: tests for suspension, rollback and an unreachable backup (GHE-04 AT-19, AT-20, AT-29; GHE-16 TC29)

- **What:** tests that a suspended pack has no way back to signed, that suspending changes no booking already made, that only support or a safety officer can suspend and must say why, and that an escalation whose fallback does not answer stays open and raises one incident. AT-19 and TC29 now count as met.
- **Found, not fixed:** while a pack is suspended every booking route is switched off, so nobody can cancel or record attendance on work already in flight, and no local continuation person is named. AT-20 and AT-29 stay partly met until that is decided.
- **Checked:** `tests/test_pack_continuity.py`, `tests/test_backup_contact_unreachable.py`.

### DEV-645: work in flight can be finished while a market is switched off (GHE-04 AT-20, AT-29)

- **Why:** switching booking off refused every booking route, so nobody could cancel a booking already made or record who came, and no one was named to carry the work on.
- **What:** seeing, cancelling, marking attendance on and adding to a calendar a booking that exists stay possible while booking is off; making, confirming, moving or asking a partner about a booking is still refused (a new booking is checked in the view). The patient's Appointments page and the clinic's stay, with a notice and without the buttons that would start something new. The clinic's dashboard shows how many bookings are asked for and not confirmed and how many are confirmed and to come, with the clinic's urgent contact as the person to carry them on (or says nobody is named).
- **Choice made:** the clinic's urgent contact is the "local continuation" person, because it is the one contact the clinic already keeps current. If a separate role is wanted, that is a new setting.
- **Not covered:** a patient asking to cancel a confirmed booking still waits for the clinic to confirm, as before. Referrals and messages are not given this treatment. No migration.
- **Checked:** `tests/test_pack_continuity.py`, `tests/test_capability_gate.py`.

### DEV-646: emergency access checks the doctor's registration and can be ended early (GHE-06 AT-34, AT-35)

- **Why:** the matrix said emergency access needed an active registration and could be ended early, but the code did neither: a doctor with a lapsed registration could break glass, and the only way an access ended was the hour running out.
- **What:** where a clinic checks credentials, finding a patient and opening emergency access both need a registration in force (same rule and wording as reviewing a result). A doctor can end their own access from the Emergency access page ("End access now"), and an administrator who judges a use not appropriate ends it at the same moment. Ending is allowed even where the country has switched emergency access off. The care link ends with it, so the next read is refused.
- **Choice made:** the registration check follows the clinic's existing "check credentials" setting rather than being always on, so clinics that have not turned it on behave as before.
- **Not covered:** the administrator cannot end an access without judging it; a doctor cannot end someone else's. No migration.
- **Checked:** `tests/test_emergency_limits.py`, `tests/test_batch9_batch10.py`, browser robot 71.

### DEV-647: an email change can be undone from the old address (GHE-06 AT-02)

- **Why:** the old address was told when a login email changed, but could do nothing about it. Whoever held a stolen session and password could move the account to an address of their own and reset the password from there.
- **What:** the notice to the old (verified) address now carries a one-time link, valid 7 days. Opening it puts the old address back as verified, signs everyone out, makes the current password unusable and emails a reset link to the old address, because whoever changed the address knew the password. The page is shown by all five apps. Only the latest change can be undone; a second change cancels the first link; a used, expired or wrong link gets the same plain refusal.
- **Choice made:** the password is locked on undo, not just the address restored, because an attacker who changed the email had the password.
- **Not covered:** an old address that was never verified is not told and has no link; nothing detects a changed address on its own. One migration, `trust.0049_credential_previous_email`, adds two columns and one choice to `AuthToken.purpose`.
- **Checked:** `tests/test_email_undo.py`, browser robot 72.

### DEV-648: GHE-04 AT-35 corrected, nothing built

- **Why:** the matrix row said support access has "no purpose or ticket duration", so a build of exactly that was planned.
- **What was found:** it is already built (DEV-381). A request needs a ticket, a reason, the views wanted and 10, 20 or 30 minutes; the customer's administrator approves; every look is audited; both the platform and the customer's screens show it. `tests/test_support_access.py` has 19 tests on it.
- **Change:** the row's evidence was out of date, so it is rewritten and the row set to met.
- **Choice made:** "approved cell" is read as the customer's own tenant and cell, because there is one region (DEV-418) and a grant is stored inside the customer it is for. If a second region is ever added, this row needs the cell named separately.
- **Not covered:** nothing places Zoiko support staff by country, so GHE-06 AT-29 (overseas support session) stays partly.
- **Checked:** `tests/test_support_access.py`, `tests/test_matrix_documents.py`.
