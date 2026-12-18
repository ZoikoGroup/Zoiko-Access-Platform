# Zoiko Access: handover

Updated 2026-12-17. Read with `docs/decisions/REGISTER.md` (every decision and change, DEV-001 onwards).
The progress report, backlog and go-live checklist were removed on 30 November 2026; the register is the
record of what was built since.

## Where we are

Every one of the 13 roles can sign in and reach its own home screen, and core end-to-end journeys work.
The product is **not ready for real patients**: production cloud provisioning, registered mail/SMS senders,
legal, privacy and clinical-safety sign-offs, the first real lab specification, and remaining clinical
features are still to come.

## What works (all in the running system)

| Area | State |
|---|---|
| Patients | Find care, **their own signed notes (24 hours after signing)**, **agreeing to each claim**, **joining an employer programme with a one-time code**, book, move and cancel, referrals, family and guardians, insurance sharing, messages, privacy views, download my data, **tests and requests made for them, with agreement to share their name** |
| Clinic staff | **Claims to payers**, appointments, people, services and listings, waiting list, referrals, messages, team, reports, workflows, partner requests, integrations (webhooks, keys) |
| Doctors | Schedule, patients, referrals, messages, **orders to labs, pharmacies and home care**, **lab summaries with a critical flag**, partner results to review, **consultation notes** |
| Partners (lab, pharmacy, home care, payer, employer, developer) | Own home screen, services, team, incoming requests, plans and members, API keys, webhooks, documents |
| Zoiko platform staff | Customers, country packs, service levels, suspending a customer, hazards, releases |
| Safety | Every access decision recorded; histories cannot be edited; per-customer walls enforced in the database; sensitive fields encrypted; development settings refused in production |

## Decisions the project lead made on 17 Nov 2026 (built)

Further decisions the same day: a patient reads their own signed notes 24 hours after signing (DEV-306); the lab sends a text summary with a rating and a critical result stands out (DEV-307); the payer sees only member id, service, amount and date, and the patient agrees to each claim first (DEV-308, DEV-311); email alerts for a critical result and a request held too long (DEV-310); an employer sees monthly totals for people who join with a one-time code, groups of 10 or more only (DEV-312); the sandbox sign-off stays as the other session built it (DEV-230).

1. A partner learns **only a patient's name and birth date**, **only after the patient agrees for that one order** (DEV-300).
2. The agreement is **per order, lasts 30 days, can be taken back**; taking it back erases what was shared (DEV-300, DEV-301).
3. A partner gets no key until identity, legal and security checks are recorded (already built, DEV-174).
4. Zoiko may **store consultation note text, encrypted**; a signed note is **never edited**, a correction is a new version (DEV-304).
5. A held partner request escalates to the clinic administrator after **3 days** (DEV-303).
6. Data standard to plan for: **FHIR only, one pinned version, one country first** (decided, not started).

## Switches that must be set on purpose

| Setting | Effect | Default |
|---|---|---|
| `ZOIKO_CLINICAL_NOTES=true` | Turns consultation notes on. With it off every notes route answers not-found. | off |
| `CLINICAL_REFERENCES_ENABLED` | Pointers to records in a clinic's own system (DEV-041). | off |

Turn notes on only where the legal and clinical-safety reviews are done.

## What is built since 17 Nov (summary — details in REGISTER.md)

- **Clinical & safety controls:** versioned result review (DEV-373), emergency (break-glass) access (`DEV-415`), expiring clinician registration checks (`DEV-417`), UK-only residency gating (`DEV-418`), and the platform "Who does what" ownership view (`DEV-419`).
- **Interoperability:** inbound FHIR R4 intake & quarantine (`DEV-315`), HL7 v2 ORU^R01 intake (`DEV-340`), two-person local-to-SNOMED code mappings (`DEV-322`), immediate re-run of held lab messages when a code mapping is approved (DEV-420), Pretend Clinic UK sandbox orders (`DEV-404`), and separated sandbox API keys isolated from live queues (DEV-420).
- **Frontends & local dev:** shared translation catalogue (`@shared/i18n`) wired into Patient, Clinician, Platform (`DEV-402`), and Staff (`frontend/operations`) consoles with `"Show older"` cursor paging across long lists, plus `--noreload` by default on Docker Compose `backend` for Windows performance. Since 3 Dec every screen of all five apps and every shared component reads its words from the catalogue (`DEV-427`).
- **Channels:** push notifications on the person's own devices: patients (`DEV-423`), doctors and clinic staff (`DEV-425`), and a young patient's parent or guardian (`DEV-426`).

## Built 3 to 8 December (details in REGISTER.md, DEV-428 to DEV-464)

- **Messages and contact:** wrong-person contact details (DEV-428), refused and timed-out texts (DEV-429, DEV-432), clock changes and time zones on screen (DEV-430), one notice to many patients and its recall (DEV-433, DEV-434 second pair), marketing only with consent (DEV-435), right-to-left readiness (DEV-448), other ways to reach a patient and access needs (DEV-449), partner notices over FHIR and messages arriving out of order (DEV-450), a critical alert whose only email fails (DEV-458), partner subprocessor changes held until approved (DEV-459).
- **Safety and identity:** legal hold (DEV-437), safety-plan gate on safety-critical journeys (DEV-438), regulator reporting deadlines and acknowledged notices (DEV-452), a token refused when revocation cannot be checked (DEV-454), another authority's patient never matched (DEV-455).
- **Staff and patients:** invitations as their own page (DEV-439), signed-in devices (DEV-440), result detail with its source (DEV-441), insurer approvals (DEV-442), choosing whose account (DEV-443), roles and permissions (DEV-444), audit search (DEV-445), real addresses for every screen and `/login` (DEV-446, DEV-447), workflow closure record (DEV-453).
- **Partners and the public site:** website demo requests and clinic list (DEV-451), only approved capabilities claimed (DEV-456), partner key expiry (DEV-457).
- **Operations:** `/readyz` fails without keys (DEV-433 first pair), incident alerts for the text breaker and dead letters (DEV-434 first pair), audit completeness blocks sign-off (DEV-460), page storms summed up (DEV-461), cost tags checked in CI (DEV-462), a partner's own incident when it misses its target (DEV-463), a wrong 200 counted as a failure (DEV-464), decommission and restore checks (DEV-465, DEV-466), read-only mode (DEV-467), an agreed SLI definition (DEV-468), a synthetic journey (DEV-469), joint security and clinical incidents (DEV-470), recovery objectives as a release gate (DEV-471), signed vulnerability exceptions (DEV-472), a synthetic-data scanner (DEV-473; in CI since DEV-613, demo logins now on example.org), a restore drill that fails on a missing key or lost queued work (DEV-478), incidents ordered for the incident commander when several are open (DEV-479), a monthly text budget that never holds back essential texts (DEV-480), country packs that no longer match their signature named and announced (DEV-481), a suspended partner gets nothing that was already queued (DEV-482), unchecked hazard controls take a release's sign-off away (DEV-483), a post-market follow-up after every closed safety incident (DEV-484), no cell decommission while an incident is open or its follow-up owed (DEV-485), escalations nobody could take raise a safety incident (DEV-486), no signing or attesting on a revoked registration (DEV-487), no country go-live without a signed training record (DEV-488), a region does not start with a modified country pack (DEV-489), no release until its build passed every safety-critical test (DEV-490), no rollback to a release carrying a retired feature (DEV-491), feature activation requests and approvals in the audit trail with what they switched on (DEV-492), a withdrawn report no longer counts as reviewed (DEV-493), one clinical safety record per release and the deploy refused on unaccepted risk (DEV-494), unknown-severity incidents evaluated by a registered clinician within 4 hours (DEV-495), an expired pack proven to stop new lab orders (DEV-496), a tampered workflow raises a safety incident, definitions in use cannot be deleted and an expired registration stops a review (DEV-497), no clinical journey published without the timers that chase its clinical steps (DEV-498), a partner's signed message moves a workflow, once, and one the engine cannot use is held (DEV-499), a deadline for someone who has left goes to the administrator (DEV-500), a clinical review names the result and version it reviewed (DEV-501), forged partner signatures audited and alerted (DEV-502), an approved overlap when rotating a partner key (DEV-503), an older lab version arriving late never replaces a newer one (DEV-588), a partner's result never closes a pathway without a person (DEV-589), audit rows record their origin and source evidence (DEV-590), safety work has its own rate budget and each region a cap (DEV-591), an employer's or payer's webhook is never sent anything about a person (DEV-592), a worker killed at any point loses and doubles nothing (DEV-593), every outside connection ended in one step with the evidence kept (DEV-594), a partner's signature names its audience and region (DEV-595), no Zoiko staff screen or log line shows a patient (DEV-596), a breaking API change without a major version blocks the release (DEV-597; run `freeze_api_contract` with `freeze_event_contract` at each release), the apps' contract checks the response fields they read (DEV-598; rerun `scripts/consumer_contract.py` after changing an app's types), the OpenAPI document describes request and answer fields from the code and passes an outside validator (DEV-599), every event field is typed, checked when published and the AsyncAPI document passes the official schema (DEV-600), API versions have a table and an old or unknown version gets upgrade guidance (DEV-601), Zoiko's FHIR checker and the official UK Core validator agree on what is refused and a held message names its profile (DEV-602), HL7 v2 acknowledgements are transport receipts only, both ways (DEV-603), identifier collisions cannot cross-link two patients and a sender can be tied to the partner it speaks for (DEV-604), every result version keeps its source message and the chain is FHIR Provenance (DEV-605), an unreviewed critical result is chased after an hour and shown overdue until reviewed (DEV-606), work in flight when a person switches a partner off goes to the clinic to settle (DEV-607), settling a partner operation by hand needs a note of how it was checked and keeps the doubt it came from (DEV-608), a lab order is asked about rather than resent and one withdrawn before sending is never sent (DEV-609), a clinic can disconnect one partner and what is still open goes to its sender to decide (DEV-610), a partner certification states the countries, use cases and contract it covers and is live only there (DEV-611), a partner's change of authentication or interface is checked automatically and recertified according to its risk (DEV-612), a customer's contract can be ended for good, by two people, only once nothing is left open for its patients (DEV-623), a restored workflow that disagrees with its history raises the safety incident at once through `manage.py check_workflow_history` and fails the recovery drill (DEV-624), a secret caught by the log filter opens a security incident with its kind and count only (DEV-625), no release until its build passed the WCAG 2.2 AA robot (DEV-626), a partner mock server to build and test against, `backend/tools/partner_mock.py` (DEV-627), a language picker, right-to-left fonts and text parts counted per script (DEV-628), a crash of the communications worker simulated at every point (DEV-629), staff told why their booking system is off (DEV-630), only the patient and the clinic take part in a patient's conversation: an employer, payer or partner login is refused (DEV-631, a fixed leak), an outside provider can be required to have used a second factor (DEV-632), the deploy gate refuses a release for another cell or one whose record no longer matches its digest (DEV-633), a registration limited to an area does not count at a site in another region (DEV-634), refused work for another cell and refused webhooks audited in this cell (DEV-635), no impersonation or superuser path, proven by test (DEV-636), a restart between the write and the answer proven to leave exactly one booking (DEV-637), a replayed critical result or event proven to alert once (DEV-638), one stopped partner never holding back the others, with the backlog shown (DEV-639), a partly built clinical-safety requirement blocking go-live (DEV-640), registrations limited to a UK nation from a fixed list (DEV-641), support's booking rows without the patient (DEV-642), a service withdrawn for safety held until Zoiko's safety officer clears it (DEV-643), a partner slower than its contract tripping its circuit (DEV-644), an incident's safety hand-off resting on a verified risk control (DEV-645), affected customers emailed when a serious incident closes (DEV-646), an overdue step's owner emailed (DEV-647), an escalation moved on when its owner leaves (DEV-648), a cancellation sent to the partner's booking system (DEV-649), queued texts withdrawn when their market closes (DEV-650), email values checked like texts (DEV-651), a pack raising the smallest group a count may show (DEV-652), a scan for secrets in the shipped apps (DEV-653), a pack's preflight rehearsed for real and undone (DEV-658), local emergency alternatives (DEV-654), the deciding identity confirmation by an administrator or clinician (DEV-655), a failed CI safety test blocking hazard acceptance (DEV-656), patients of a suspended clinic keeping their data rights (DEV-657), pack schema versions (DEV-659), conflicting packs never both signed (DEV-660), a workflow stopped by its market handed to a person (DEV-661), administrators told when the backup cannot be reached either (DEV-662), employees seeing what their workplace programme supports (DEV-663), an employee-started occupational-health handoff with a named owner at the provider (DEV-664), identity-match evidence exported only by a clinician or the administrator (DEV-665), a guardian's waiting messages withdrawn when their access ends (DEV-666), a child's guardian accepted only with a document that fits the relationship (DEV-667), an email change undone from the old address (DEV-668), a sign-up finished from the email link without revealing whether the address has an account (DEV-669), identity decisions refused while the audit trail fails its integrity check (DEV-670), and clinical records shown to patients only once their identity is checked, where the customer requires it (DEV-671), and no prescribing without a registration in force where credentials are enforced (DEV-672), a workload never acting as or for a person (DEV-673), and staff organization sign-ins only from the customer's own domains (DEV-674), and the same name and birth date always reviewed by two people (DEV-675), and a self-registered newcomer's duplicate case holding only the newcomer (DEV-676), an older, broader country pack never widening the newest (DEV-677), an emergency access that ran out opened again from the start (DEV-678), a stopped partner's patients handed to a person (DEV-680), a clinical task taken back from a doctor whose registration lapsed (DEV-681), and an address that leads nowhere saying so (DEV-682).

Demo gaps closed on 17 December: reception chooses or changes a booking's doctor (DEV-688), and booking lists show current bookings first (DEV-689).

Built on 17 and 18 December from the demo story (see the register for each):
- **DEV-690:** the visit's check-in on the doctor's note (main complaint, temperature, blood pressure, pulse, breathing rate, oxygen, weight), encrypted, signed with the note, shown to the patient.
- **DEV-691:** a result that is a written report without values (an X-ray) says so to the patient. The doctor's plain-words message for the patient was then built (DEV-696); the lead should confirm it.
- **DEV-692:** a dispensed prescription is no longer listed under Results as waiting for a doctor.
- **DEV-693:** the doctor's follow-up on a note (come back in N days, for one of the clinic's services, why); the patient books it from the note.
- **DEV-694:** reception's "Follow-ups to book" list, with closing by reason; never the doctor's reason.
- **DEV-695:** the patient is reminded 3 days before a follow-up they have not booked.
- **DEV-696:** when reviewing a result, the doctor may write a plain-words message the patient sees a day later, also on reports without values.
- **DEV-697:** a booking made from "Book this visit" is linked to its note; the doctor's schedule shows which visit it follows up.
- **DEV-698:** the follow-up visit's note points back to the first visit, and the first visit lists it; a followed-up visit leaves the desk's list and is not reminded.
- **DEV-699:** "Show the whole episode" on a doctor's note: linked visits, and the patient's tests and medicines over that time.
- **DEV-700:** "See the whole story" on a patient's own note, in plain words: their linked visits, and their tests and medicines from the first visit until the last (or until today while a follow-up is still to come). A guardian never learns of a visit kept from guardians.
- **DEV-701:** "Write the visit note" on a doctor's schedule booking (today or earlier, not a missed visit): opens Notes for that patient on that day, and for a follow-up booking (DEV-697) with "This visit follows up" already set to the earlier visit.
- **DEV-702:** a booked follow-up visit the patient then missed no longer counts as booked: the patient comes back on reception's follow-up list marked "Missed the booked visit", and the reminder is sent if it was not already.
- **DEV-703:** a follow-up is booked once: the note shows "Booked for {date} at {time}" (or "Asked for ...") in place of the book button, and the server refuses a second booking for the same follow-up unless the first was missed.

Demo data: `scripts/seed_venky_demo.py` (Demo Clinic, Demo Lab, Demo Pharmacy and their logins, password `demo@123`), then `scripts/seed_venky_story.py --show-now --follow-up-soon` plays Venky's visit through the real API. The demo seed refuses to run when its organizations already exist: reset the local database first. The one-page login is generated by `scripts/dev_links.py`.

Trace totals on 17 December (G-03, A-06 and F-02 closed by DEV-685 to DEV-687) (met / partly / not built): API 53/9/2, Comms 42/22/0,
Identity 35/4/1, Operations 48/17/15, Packs 19/14/3, Safety 39/15/0, Workflow 53/5/2.

## Open questions for the project lead

- **The public website (`frontend/website`):** keep it in this repository, or move or delete it?
- **"Drop mock data":** which seed scripts and demo data should go before go-live?
- **`ghe16.json` seed:** keep it as test data or remove it?
- **Partner workflow updates live (`DEV-499`):** may a live partner key send `partner.workflow.` updates? It is built and tested, but `PARTNER_LIVE_KINDS` still lists only lab, pharmacy and booking keys (DEV-401), so a live key for it is refused.
- **Workflow updates to partners (WF-T27):** should a partner be told by signed webhook when a workflow it acted on is cancelled? Webhook endpoints are not tied to one partner today, so subscribing to "workflow." would show an endpoint every workflow's state in the clinic. It needs a decision on how an endpoint is linked to its partner first.
- **Employer and payer webhooks (`DEV-592`):** an employer's or payer's address is sent only news about clinicians and free times. Should either ever receive more (for example a payer told a booking happened, for billing), and on what legal basis and role? Until decided, nothing about a person is sent to them.
- **Who approves an event (`DEV-600`, T-02):** the event catalogue is typed and checked, but T-02 also asks for an approved topic catalogue. Who signs off a new or changed event (for example the integration lead, plus the clinical safety officer for events about patients), and where is that approval recorded?
- **Notice before an API version is switched off (`DEV-601`, T-05):** a deprecated version keeps working until its sunset date, but how long that must be (for example six or twelve months for partners) is not set. The version table only checks that the sunset comes after the deprecation.
- **Must every sender name the partner it speaks for (`DEV-604`, T-27)?** A sender tied to a lab cannot file results on orders sent to another lab. A sender registered without it is not checked, which suits a network that sends for several labs. Making it required would hold results from every existing sender until a clinic administrator sets it.
- **How long may a critical result wait unreviewed before it is chased (`DEV-606`, T-59)?** Today it is 60 minutes, for every clinic, and it is chased once per version. A clinical safety officer should confirm the time, and whether a second chase should go to someone other than the person who ordered it.
- **Register numbers DEV-433 and DEV-434 are used twice** (4 and 5 December, by the two sessions). Renumber the second pair, or leave both and cite them by date?

## What is not built

- **Clinical:** a full clinical record held by Zoiko. My Health Records shows notes, results and their values, and pointers to records clinics hold; storing the clinical record itself waits on `DEV-041`.
- **Interoperability:** a real adapter for the first lab (needs the chosen lab's message spec, `DEV-401`) and the full UK Core FHIR validator (`DEV-355`; the official HL7 check runs, `DEV-422`/`DEV-424`). Imaging images (DICOM) are not stored, by decision: imaging reports go through the lab flow (`DEV-348`).
- **Money and cover:** employer counts by kind of service (declined for now).
- **Operations:** more than one region (`DEV-403`; AWS London UK first). The catalogue has English only; other languages need translators and a check of the wording.

## What only people can supply

Hosting and a production database; a mail provider and SMS provider with registered senders; the privacy,
legal and clinical-safety reviews; partner contracts; FHIR partners to test against; a retention rule for notes.

## Open trace rows: what each needs (17 December 2026)

On 16 December every open row of the seven traces was sorted once. The rows code could close
were built (DEV-677 to DEV-682), re-marked Met where existing tests already proved them, or closed
by decision (DEV-684). Merging main closed seven more, and on 17 December G-03, A-06 and F-02 were built (DEV-685 to DEV-687).
The 109 still open (86 Partly, 23 Not built) cannot be closed by code in
this repository alone. Each needs one of the following:

| Needs | Rows |
|---|---|
| A second region or cell, failover, or a global control plane (one London region by decision, DEV-418) | Ops A-01, A-02, A-05, A-08, D-04, D-08, E-09; Comms TC02, TC03, TC08, TC48; Identity AT-30, AT-32; Packs AT-08, AT-09, AT-18, AT-23, AT-31, AT-32; Workflow WF-T49, WF-T50, WF-T52; API T-16, T-40; Safety AT30 |
| A deploy pipeline and cloud operations: image signing, drift checks, measured restores, canary, on-call tooling, capacity and cost controls. The `release_gate` command already refuses an unready release (DEV-397, DEV-633); a pipeline must call it | Ops A-07, B-01, B-02, B-03, B-09, B-10, D-01, D-03, D-05, D-06, E-04, E-10, F-01, F-04, F-05, F-09, F-10, G-01, G-05, H-01, H-04, H-08, H-10; Comms TC61, TC63; Packs AT-15, AT-17; Workflow WF-T58 |
| An outside vendor or tool not yet chosen: SMS or push vendor callbacks, tracing or analytics, an exporter, OAuth for partners, imaging, a deployed AI model | Comms TC05, TC06, TC09, TC10, TC25, TC52, TC57; Ops A-03, E-05; API T-09, T-11, T-28; Identity AT-24; Packs AT-06, AT-24; Workflow WF-T51; Safety AT26 |
| Outside verification, licences, contracts or sign-offs: partner proof, licence registers, legal and clinical-safety decisions | API T-02, T-31, T-41, T-46, T-47, T-64; Packs AT-04, AT-26, AT-29, AT-30; Safety AT02, AT03, AT05, AT06, AT07, AT18, AT20; Identity AT-29, AT-38 |
| People: real-device and screen-reader testing, approved translations, clinical content that does not exist yet | Comms TC26, TC30, TC33, TC34, TC35, TC37, TC39, TC45, TC53; Safety AT08, AT29, AT43, AT44, AT45, AT46; Packs AT-03, AT-20, AT-33; Workflow WF-T56, WF-T57 |

## Running it

`docker compose up -d` for the backend, then `npm run dev` in each of `frontend/operations`, `patient`,
`platform`, `clinician`, `partners`. One-click test sign-in links for 12 logins: `docs/LOGIN-LINKS.md`.
Test accounts only. Browser tests: `frontend/e2e/README.md` (robots 1 to 23). Run the backend tests in a
one-off container with your own database name: `docker compose run --rm --no-deps -e POSTGRES_DB=<name> backend ...`.

## Working notes for the next developer

- Two Claude sessions worked in this tree. Register numbers: DEV-001 to 230 and DEV-300 onwards; check the register for the last one before adding an entry.
- Never restart the backend or worker containers while another session may be testing in them.
- `ruff` currently reports a few long lines in files from the other session (`api/views.py` identity comment, `modules/trust/oncall.py`, `config/settings/base.py` Twilio URL).
- After changing any route, refresh the OpenAPI snapshot (`ZOIKO_WRITE_OPENAPI=1`) and run `python scripts/consumer_contract.py`.
- New `*_ref` fields must be catalogued in `backend/foundation/identifiers.py`.
- A new table or route also needs the capability gate (`api/capability_gate.py`) and, for a table, `foundation/dbgrants.py`; the app's database role can never delete ordinary rows, so use a flag or a state.
- Run one pytest at a time in the shared container: runs share the test database.
- New jobs: register them in the module's `apps.py` with a lazy import to avoid circular imports.
- Settings added this week: `PARTNER_SECRET_DAYS` (365), `PARTNER_DELIVERY_TARGET` (0.99), `ZOIKO_READ_ONLY`, `ZOIKO_BACKUP_RETENTION_DAYS` (30), `ZOIKO_SYNTHETIC_BASE_URL`, `ZOIKO_SYNTHETIC_ORG`, `ZOIKO_SYNTHETIC_LOGIN`, `ZOIKO_SYNTHETIC_PASSWORD`, `ZOIKO_TEXT_MONTHLY_CAP` (0 = no budget).
- `migrate` refuses to go backwards when DEBUG is off (DEV-618); add `--allow-backwards "<why>"` when you really must.
- After restoring any backup, run `python manage.py reapply_retention`, then `python manage.py check_workflow_history` (it fails, and raises a safety incident, if any live workflow disagrees with its history). Before tearing down a customer or the cell, `python manage.py decommission_check` must pass.
