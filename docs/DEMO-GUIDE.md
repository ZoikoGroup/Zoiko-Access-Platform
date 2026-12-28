# Zoiko Access: demo guide (start from nothing)

Written for: the person giving the demo, who has not used the platform before.

## 0. What the platform is, in one minute

Zoiko Access connects **patients**, **clinics**, **doctors**, **partners** (labs, pharmacies, home care, insurers, employers, developers) and **Zoiko's own staff**. Each group has its own browser app on its own port:

| # | App | Address | Who uses it | One line |
|---|---|---|---|---|
| 1 | Patient app | http://localhost:5174 | patients, family | find care, book, see results, control privacy |
| 2 | Staff console | http://localhost:5173 | clinic receptionist (R04), clinic administrator (R13) | run the clinic: appointments, people, billing, rules |
| 3 | Doctor app | http://localhost:5176 | doctors (R03) | schedule, patients, orders, notes, referrals |
| 4 | Partner app | http://localhost:5177 | lab, pharmacy, home care, payer, employer, developer | receive requests, send results, claims, API keys |
| 5 | Platform console | http://localhost:5175 | Zoiko support (R11), safety officers (R12) | onboard customers, country packs, safety, incidents |
| + | Mail inbox | http://127.0.0.1:8025 | everyone | every email the system "sends" lands here |

**The one idea to repeat in the demo:** an action in one app causes a visible reaction in another. Every step below names *where to look for the reaction*.

## 1. Before you start

1. Start Docker: `docker compose up -d` (backend, database, worker, mail inbox). Check http://127.0.0.1:8000/readyz says `ready`.
2. Start each app in its own terminal, from its folder: `npm run dev -- --strictPort --port 5173` (operations), `5174` (patient), `5175` (platform), `5176` (clinician), `5177` (partners).
3. Dev database: the migrations `trust/0061` and `jurisdiction/0006` must be applied (`migrate`) and the backend restarted, or the Settings "Urgent alert channels" card and the Country packs page will fail to load.
4. Open `python scripts/dev_links.py` to get one page with every link and a green or red dot per app.
5. Keep the **mail inbox** open in a spare tab.

### Logins (development only)

Sign-in asks for **organization**, **login** and **password**. The one-click links in `docs/LOGIN-LINKS.md` sign in for you.

| Role | Organization | Login | Password | App |
|---|---|---|---|---|
| Patient | E2E Clinic | `e2e.patient@example.org` | `E2e-Pass-2026!` | 5174 |
| Receptionist (R04) | E2E Clinic | `e2e.reception@example.org` | same | 5173 |
| Clinic administrator (R13) | E2E Clinic | `e2e.admin@example.org` | same | 5173 |
| Doctor (R03) | E2E Clinic | `e2e.doctor@example.org` | same | 5176 |
| Lab (R05) | E2E Lab | `e2e.lab@example.org` | same | 5177 |
| Pharmacy (R06) | E2E Pharmacy | `e2e.pharmacy@example.org` | same | 5177 |
| Home care (R09) | E2E Homecare | `e2e.homecare@example.org` | same | 5177 |
| Payer (R07) | E2E Payer | `e2e.payer@example.org` | same | 5177 |
| Employer (R08) | E2E Employer | `e2e.employer@example.org` | same | 5177 |
| Developer (R10) | E2E Developer | `e2e.developer@example.org` | same | 5177 |
| Support (R11) | Zoiko Platform | `vikram@zoiko.example` | `Demo-Pass-2026!` | 5175 |
| Second support (R11) | Zoiko Platform | `priya@zoiko.example` | `Demo-Pass-2026!` | 5175 |
| Safety officer (R12) | Zoiko Platform | `iyer@zoiko.example` | `Demo-Pass-2026!` | 5175 |
| Second safety officer (R12) | Zoiko Platform | `rao@zoiko.example` | `Demo-Pass-2026!` | 5175 |

Use **different browser profiles or private windows** for different people, so sessions do not overwrite each other. A person who signs in to the wrong app is told which app is theirs.

(An older set, "Demo Clinic" with `patient@example.org` and password `demo@123`, is described in `docs/RUNNING-LOCALLY.md`; use whichever your database was seeded with. Robots use the E2E set.)

---

## 2. The recommended demo order (about 40 minutes)

The story: *a patient books, the clinic confirms, the doctor orders a test, the lab returns a result, the patient sees it, the clinic bills the insurer, and Zoiko supervises safety.*

### Act 1: the patient books (Patient app, 5174)
1. Sign in as the patient. **Home** shows what is coming up.
2. **Find Healthcare**: search, filter, sort. Pick a service and a free time (times are in the clinic's own time zone). Click **Book**. The confirmation says *the clinic must confirm*.
3. **Appointments**: your booking shows "Waiting for the clinic".
   **Reaction to show:** the mail inbox has a "booking received" email; the staff console has a new item (next act).

### Act 2: the clinic confirms (Staff console, 5173)
1. Sign in as the receptionist. **Dashboard** shows "waiting" counts.
2. **Appointments**: find the booking and click **Confirm** (or **Confirm all waiting**, which asks first).
   **Reaction:** back in the patient app, Appointments now says confirmed (reload); the mail inbox has a confirmation email; the doctor app **My schedule** now lists it.
3. Try **Move**, **Cancel** (with reason), **Attended** / **Did not come**; open **History** to show the story is recorded.

### Act 3: the doctor orders a test (Doctor app, 5176)
1. Sign in as the doctor. **My schedule** shows only confirmed appointments with this doctor.
2. **My patients**: open the patient (allowed only through a care relationship; the look is logged with a reason).
3. **Orders & results**: place an order to the lab (or pharmacy or home care).
   **Reaction:** the partner app (next act) receives it under "Incoming requests".

### Act 4: the lab answers (Partner app, 5177)
1. Sign in as the lab. **Overview** shows counts. **Incoming requests**: **Accept**, then **Start**, then **mark a result available** and enter values.
   **Reaction:** the doctor app **Orders & results** shows the result to review (**mark reviewed**); the patient app **Results** and **My Tests & Requests** show status and, once reviewed, values; urgent values trigger an alert to the doctor by the channels the clinic allowed in Settings.

### Act 5: money (Staff console, Partner app as payer, Patient app)
1. Staff console **Claims**: the clinic sends a claim to the insurer (member id, service, amount, date only).
2. Partner app as the **payer**: **Claims**: approve, decline (fixed reasons) or mark paid. **Plans and members**: the cover check that says why not. **Authorizations**.
   **Reaction:** staff **Claims** and patient **My Claims** change state.
3. Patient **Bills & Payments**, **Insurance & Claims**: tick "Who can see my insurance"; staff **Insurance status** and **Patients → Edit** then show the insurer, plan, dates and last four digits (and nothing else). Untick to hide again.

### Act 6: privacy rights (Patient app, Staff console)
1. Patient **Privacy & Consent**: "who looked at my record", "download my data", make a **data request**.
2. Staff **Data requests**: the request is waiting; act on it within the deadline. Staff **Audit trail** shows every look and action.

### Act 7: Zoiko supervises (Platform console, 5175)
1. Sign in as `vikram`. **Overview**, **Customers** (add a customer with **Add customer**).
2. **Customers → suspend**: `vikram` asks; he cannot approve it. Sign in as `priya` and approve. The suspended customer's staff can no longer sign in. Reinstate the same two-person way. (Use a throw-away customer, never E2E Clinic.)
3. **Country packs**: a pack moves draft, checked, sent to reviewers, approved by support (legal) and by a safety officer (clinical), then **signed**. New: name an **owner**; if a signed pack drifts, the page offers **Restore approved version** and the incident names the owner.
4. **Intended purposes**: what each capability is for; a changed class or marketing claim needs two different safety officers; **Claim history** shows each version and who decided it.
5. **Hazards**: `iyer` assesses; `rao` verifies and accepts the remaining risk (nobody may approve their own; a HIGH remaining risk cannot be accepted).
6. **Incidents** and **Releases**: add a line; it cannot be edited afterwards.

---

## 3. Page by page

For each app: every menu item, what it is, what to do on it, and where the reaction appears. Items marked *(role)* appear only for that role. Capabilities switched off by a country pack hide their menu items.

### 3.1 Patient app (5174), login: patient

| Menu | What it is | Things to do | Reaction appears in |
|---|---|---|---|
| Home | Summary: next appointments, alerts, messages | Read the cards; click through | none |
| Find Healthcare | Search for clinics and services | search, filters, sorting; pick a free time; **Book** | Staff **Appointments**; mail inbox; patient **Appointments** |
| Find a Doctor | Doctors who are listed | open a doctor; "Name checked" mark means the clinic verified the doctor's name | Staff **Providers** (administrator checks or withdraws the mark) |
| Appointments | All bookings | **History**, **Change time**, **Cancel** (polite reason list), **Add to calendar** (downloads a file) | Staff **Appointments**; mail inbox |
| My Referrals | Referrals made for you | view status; accept where offered | Doctor **Referrals**; staff **Referrals** |
| Results | Test results once a doctor has reviewed them | open one to see values | Appears after lab marks it and doctor reviews it |
| My Tests & Requests | Orders to labs, pharmacies, home care (status only) | watch status move | Partner **Incoming requests** |
| My Notes | Notes shared with you | read | Doctor **Notes** |
| My Claims | Insurance claims on your care | read state | Staff **Claims**; payer **Claims** |
| Employer Programme | If your employer enrolled you | join with a one-time code | Employer **Programme** (counts only) |
| My Health Records | Record references | read | Doctor **Record references** |
| My Care Team | Who cares for you | read | none |
| Family Members | Guardians and people you act for | add a request; guardian acts in proxy mode after approval | Staff **Family requests** |
| Bills & Payments | Charges | view | Staff **Billing**, **Ledger** |
| Insurance & Claims | Your insurer; **Who can see my insurance** tick-box (off at first) | tick/untick | Staff **Insurance status**, **Patients → Edit** |
| Messages | Secure messages with clinic and doctors | start a thread, send, set message language | Staff **Messages**; Doctor **Messages**; mail inbox |
| Notifications | **How we reach you** card (read-only summary), email and text on/off, phone proof, quiet hours, push devices | toggle each; each control stays where it is | Mail inbox; reminders respect quiet hours |
| Privacy & Consent | Who looked at your record, download your data, data requests, consents | make a request | Staff **Data requests**, **Audit trail** |
| My Profile | Name, contact details, password | edit; change password; sign out | Staff **Patients** |
| Help & Support | Help text, emergency information | read | none |

### 3.2 Staff console (5173), login: receptionist (R04) or administrator (R13)

The administrator sees everything the receptionist does plus team, listing review, integrations, AI permits, workflow definitions and Settings changes.

| Menu | What it is | Things to do | Reaction appears in |
|---|---|---|---|
| Dashboard | Today, late work, what is waiting | click the cards through to the work | none |
| Patients | The people list and detail | open, **Edit** (insurance shows only if the patient shared it), contact needs | Patient **My Profile** |
| Duplicates | Possible duplicate patients | review, merge or dismiss | Patients list |
| Providers | The doctors | administrator records that a name was checked, or withdraws it; review credentials | Patient **Find a Doctor** ("Name checked") |
| Organizations | Clinics and sites | view, edit | none |
| Team | Staff logins and roles | add, suspend (administrator) | Staff sign-in |
| Services | What the clinic offers, and free times | add one time, repeating times, remove one, remove a range (booked times refuse with a clear message) | Patient **Find Healthcare** |
| Appointments | All bookings | **Confirm**, **Confirm all waiting**, **Move**, **Cancel**, **Attended**, **Did not come**, **History** | Patient **Appointments**; doctor **My schedule**; mail inbox |
| Waiting list | Patients waiting for a slot | offer a time | Patient app and mail inbox |
| Family requests | Guardian or family access requests | approve or decline | Patient **Family Members** |
| Referrals | Referrals in and out | accept, decline, issue | Patient **My Referrals**; doctor **Referrals** |
| Partner requests | Orders sent to labs, pharmacies, home care | watch status; settle by hand if needed | Partner **Incoming requests** |
| Claims | Claims to insurers | create, track | Payer **Claims**; patient **My Claims** |
| Insurance status | Who shared insurance | read | Patient **Insurance & Claims** |
| Work queue | Tasks created by workflows | open, close, **History** | none |
| Messages | Messages with patients | reply | Patient **Messages** |
| Billing, Ledger, Money | Charges, the ledger, money overview | read, record, settle | Patient **Bills & Payments** |
| Compliance | Compliance numbers and the CSV | read, export | none |
| Audit trail | Every action and look, with who and why | filter, read | none |
| Data requests | Patients' data requests | act before the deadline | Patient **Privacy & Consent** |
| Workflow engine | Workflow definitions (administrator) | view, edit | Work queue |
| Reports | The next 7 days booked versus usual, CSV | read, export | none |
| Exceptions | Things needing a human | resolve | none |
| Integrations, Partner systems | Webhooks, partner keys, partner connections | view, add (administrator) | Partner app; platform **Partner systems** |
| AI permits | Proposed, moved and retired permits; says AI is switched off | propose, move, retire (administrator) | Platform **AI permits** |
| Keeping records | Retention rules | view | none |
| Settings | Clinic details, business hours, quiet hours, **Urgent alert channels** (email, text, push; email or text must stay on) | change something, reload, it stays | Critical-result alerts to doctors use only the chosen channels |

### 3.3 Doctor app (5176), login: doctor

| Menu | What it is | Things to do | Reaction appears in |
|---|---|---|---|
| My schedule | Confirmed appointments with this doctor | read, open a patient | Staff **Appointments** |
| My patients | Patients you have a care relationship with | open (reason is logged) | Staff **Audit trail** |
| Notes | Clinical notes | write, share with patient | Patient **My Notes** |
| Referrals | Referrals in and out | issue, accept | Patient **My Referrals**; staff **Referrals** |
| Orders & results | Orders to labs, pharmacies, home care; results | place an order; **mark reviewed** | Partner **Incoming requests**; patient **Results** |
| Messages | Messages with own patients | reply | Patient **Messages** |
| Handoffs | Handing patients to a colleague | create, accept | Colleague's Handoffs |
| Medicines | Medicines for a patient | view, record | none |
| Care plans | Plans for a patient | view | Patient **My Care Team** |
| Emergency access | Break-glass access with reason | request with a reason | Staff **Audit trail** |
| My qualifications | Registrations and credentials | view | Staff **Providers** |
| My account | Change password, "Is my name checked?" | change, sign out | none |

### 3.4 Partner app (5177), the menu depends on the login

| Login | Menu | What to do | Reaction appears in |
|---|---|---|---|
| Lab, pharmacy, home care | Overview, **My services** (add; ask for a listing; a colleague reviews it), **Incoming requests** (accept, decline, start, mark result available) | follow Act 4 | Doctor **Orders & results**; patient **My Tests & Requests**, **Results**; platform **Go-live readiness** (go-live checks, including licence for pharmacies) |
| Payer | Overview, **Plans and members**, **Claims** (approve, decline with a fixed reason, mark paid), **Authorizations** | follow Act 5 | Staff **Claims**; patient **My Claims** |
| Employer | Overview, **Programme** (enrol by opaque reference, one-time join codes, monthly totals; groups under 10 are hidden) | enrol, make a code | Patient **Employer Programme** |
| Developer | Overview, **API keys** (secret shown once), **Webhooks** and delivery log, **API documents** (OpenAPI, AsyncAPI), **Sandbox**, **Certification** | make a key, add a webhook, run sandbox | Platform **Delivery attempts**, **Partner checks** |
| Everyone | **My team**, **My account** | add a colleague; change password | none |

### 3.5 Platform console (5175), login: support (R11) or safety officer (R12)

| Menu | What it is | Things to do | Reaction appears in |
|---|---|---|---|
| Home (Overview) | Platform health and counts | read | none |
| Customers | Every customer; **Add customer**; two-person suspension | add; vikram asks, priya approves; reinstate | The customer's staff sign-in |
| Partner checks | Go-live checks for partners (certificate, tests, licence for pharmacies) | tick checks | Partner app status |
| Intended purposes | What each capability is for; classification; **marketing claim**; **Claim history** | propose a statement; a different safety officer approves | Capability gate (what customers may use) |
| Incidents | Incident log, on-call, assign owner | open, assess, close | none; on-call contacts alerted |
| Inquiries | Website requests | read, answer | none |
| Hazards | Product and AI hazards | `iyer` assess; `rao` verify and accept | Go-live readiness |
| Releases | Release log (append-only) | add a line | none |
| Requirements matrix | Spec rows and their status | read, filter | none |
| Go-live readiness | Can a market go live? Safety vetoes | read | none |
| Service levels | Targets and measured results | read, set | none |
| Country packs | Draft to checked to reviewed to signed; owner; **Restore approved version** | follow Act 7 | Customers in that country: features switch on or off |
| Partner systems, Code mapping | Connectors and code mappings | review | Partner app |
| Safety holds | Holds that stop a thing going live | place, lift | Readiness |
| Delivery attempts | Webhook and email delivery log | read | Partner **Webhooks** |
| Outgoing addresses | Fixed outgoing IPs | read | none |
| AI permits | Permits across customers | read | Staff **AI permits** |
| Who does what | Responsibilities map and gaps | read | none |
| Message templates | Wording of system emails and texts | edit | Mail inbox |
| Support access | Time-limited support access to a customer | request, approve | Customer **Audit trail** |
| Settings, My account | Platform settings; password | change | none |

---

## 4. Quick checks while presenting

- A reaction is not showing: reload the other app (apps do not live-update everywhere).
- A page is blank: `Ctrl+Shift+R`; the apps show "Something went wrong on this screen" with a reference if a page fails.
- Narrow the window to phone width to show every page is responsive.
- Emails never contain private health detail. Show one in the inbox.
- Pages marked "not built yet" say so honestly; do not click through to them in a demo.

## 5. Where this guide is thin

I wrote the page-by-page table from the menus, the page source and the earlier build work, not from clicking every page. Before presenting, run through Acts 1 to 7 once yourself, and use `docs/CLICK-THROUGH.md` as the checklist of what should look right. If a button is named differently on screen, trust the screen.
