# Zoiko Access: printable demo script

Written for: the person giving the demo (about 60 minutes). It tells you what to say, what to click and what to type, one page at a time, and where the reaction shows up.

All names, numbers and values below are **made up on purpose**. Never type a real person's details into a demo.

## How this script works

1. **It is one story told through five apps.** A patient books; the clinic confirms; the doctor orders a test; a lab answers; the patient sees the result; the clinic claims from the insurer; Zoiko supervises. Each step you do in one app **causes a visible change in another app**. That change is the point of the demo: always say "now look at the other window".
2. **You need six browser windows** (use separate private windows or profiles so sessions do not overwrite each other) plus the mail inbox. Put them side by side in this order:

   | Window | App | Address |
   |---|---|---|
   | A | Patient | http://localhost:5174 |
   | B | Staff console | http://localhost:5173 |
   | C | Doctor | http://localhost:5176 |
   | D | Partner (lab, then payer, then developer) | http://localhost:5177 |
   | E | Platform console | http://localhost:5175 |
   | F | Mail inbox | http://127.0.0.1:8025 |

3. **Each sign-in asks for three things:** organisation, login, password. Apps do not update by themselves everywhere: if a reaction is not there, reload that window.
4. **Run the acts in order.** Act 3 needs Act 2, Act 4 needs Act 3, and so on. Do not skip.
5. **Before you start** (do this once, 10 minutes before the audience arrives):
   - [ ] `docker compose up -d`, then http://127.0.0.1:8000/readyz says `ready`.
   - [ ] All five apps are running (`npm run dev -- --strictPort --port <port>` from each app folder: 5173 staff, 5174 patient, 5175 platform, 5176 doctor, 5177 partners).
   - [ ] `python scripts/dev_links.py` shows a green dot for every app.
   - [ ] The clinic has free times to book (the staff console, **Services**, shows some). If it has none, add them first (Act 2, step 7).
   - [ ] Rehearse once. If a button has a slightly different name on your screen, trust the screen and fix this page.

### Logins

| Person | Organisation | Login | Password | Window |
|---|---|---|---|---|
| Patient | E2E Clinic | `e2e.patient@example.org` | `E2e-Pass-2026!` | A |
| Receptionist | E2E Clinic | `e2e.reception@example.org` | `E2e-Pass-2026!` | B |
| Clinic administrator | E2E Clinic | `e2e.admin@example.org` | `E2e-Pass-2026!` | B |
| Doctor | E2E Clinic | `e2e.doctor@example.org` | `E2e-Pass-2026!` | C |
| Lab | E2E Lab | `e2e.lab@example.org` | `E2e-Pass-2026!` | D |
| Pharmacy | E2E Pharmacy | `e2e.pharmacy@example.org` | `E2e-Pass-2026!` | D |
| Home care | E2E Homecare | `e2e.homecare@example.org` | `E2e-Pass-2026!` | D |
| Insurer (payer) | E2E Payer | `e2e.payer@example.org` | `E2e-Pass-2026!` | D |
| Employer | E2E Employer | `e2e.employer@example.org` | `E2e-Pass-2026!` | D |
| Developer | E2E Developer | `e2e.developer@example.org` | `E2e-Pass-2026!` | D |
| Support | Zoiko Platform | `vikram@zoiko.example` | `Demo-Pass-2026!` | E |
| Second support | Zoiko Platform | `priya@zoiko.example` | `Demo-Pass-2026!` | E |
| Safety officer | Zoiko Platform | `iyer@zoiko.example` | `Demo-Pass-2026!` | E |
| Second safety officer | Zoiko Platform | `rao@zoiko.example` | `Demo-Pass-2026!` | E |

These are development logins only.

### Values used in the script

| What | Value |
|---|---|
| Service to book | E2E General Consult |
| Cancel reason | `Patient asked to change the day` |
| Lab result reference | `LAB-2026-0042` |
| Lab result summary | `Fasting glucose within the normal range.` |
| Lab rating | the "normal" choice (Act 4); try "critical" only if you want to show the doctor alert |
| Claim: member id | `MEM-100234` |
| Claim: amount | `120.00` |
| Throw-away customer to suspend | name `Demo Suspend Clinic`, site `demo-suspend`, administrator email `admin@demo-suspend.example` |
| Partner colleague email | `colleague@lab.example` |
| Developer webhook address | `https://example.org/hooks/zoiko` |
| Programme references (employer) | `EMP-1001, EMP-1002, EMP-1003` |

---

## Act 1: the patient books (window A, ~5 min)

**Say:** "This is what a patient sees. Everything here is the patient's own, and nobody else's."

1. Sign in: **E2E Clinic**, `e2e.patient@example.org`.
2. **Home**: point out the cards (next appointment, alerts, messages). Nothing to type.
3. **Find Healthcare**: type `consult` in the search box. Use a filter and the sort order once, to show they work.
4. Open **E2E General Consult**. Pick the first free time (the times are in the clinic's own time zone). Click **Book**.
   **Say:** "The confirmation says the clinic must confirm. Nothing is promised yet."
5. **Appointments**: the booking says "Waiting for the clinic".
6. **Reaction:** switch to window F (mail inbox): a "booking received" email. Open it and point out that it holds **no health detail**.

## Act 2: the clinic confirms (window B, ~8 min)

**Say:** "The clinic runs the day here. A receptionist can do the front-desk work; the administrator can do more."

1. Sign in: **E2E Clinic**, `e2e.reception@example.org`.
2. **Dashboard**: the "waiting" count includes the new booking. Click it through to the work.
3. **Appointments**: find the booking. Click **Confirm**.
   **Reaction:** window A, reload **Appointments**: now confirmed. Window F: a confirmation email. Window C (next act): the booking is on the doctor's schedule.
4. Show the other buttons on a second booking if you have one: **Move** (pick another time), **Cancel** (type `Patient asked to change the day`), **Attended**, **Did not come**.
5. Open **History** on the booking: "every change is recorded".
6. **Patients**: open the patient. Click **Edit**. Point out that **insurance details do not show** unless the patient shared them (Act 5 returns to this).
7. **Services** (administrator only): add one free time, then show "repeating times" and "remove a range". Say "booked times refuse removal with a clear message".

## Act 3: the doctor orders a test (window C, ~6 min)

**Say:** "A doctor sees only patients they have a care relationship with, and every look is logged with a reason."

1. Sign in: **E2E Clinic**, `e2e.doctor@example.org`.
2. **My schedule**: only confirmed appointments with this doctor.
3. **My patients**: open the patient. The app asks **why you are opening patient records**: choose "To treat my patients (direct care)".
4. **Notes**: write a short note, `Routine check. Ordering fasting glucose.`, and share it with the patient.
   **Reaction:** window A, **My Notes**.
5. **Orders & results**: place an order to the **lab** for the patient (pick the lab and the test). Choose normal urgency.
6. **Flags** (new): from **My patients** click **Flags** on the patient. Pick **Diabetes** and click **Set the flag**.
   **Say:** "A flag is one code from a short list, never free text. A capability can be set up to refuse patients with a flag, and the patient is not told why."
   **Reaction:** window A, **My Health Records**, card "Conditions your doctor has recorded".

## Act 4: the partner answers (window D, lab login, ~10 min)

This is the partner part. See "How to explain the partner pages" below for the words to use.

1. Sign in: **E2E Lab**, `e2e.lab@example.org`.
2. **Overview**: "What this role may reach" (the lab may handle orders and results, and never sees who the patient is by name). Point out the counts.
3. **My services**: **Add a service**: Service name `Fasting glucose`, Category (pick the lab category), minutes `15`, "In person". Click **Add service**. Then enter an evidence reference `LIC-LAB-7781` and **Ask for a listing**.
   **Say:** "A listing is reviewed and published by a colleague who did not ask for it."
   **To show the review:** the person who asked cannot review it, so first open **My team**, add `colleague@lab.example` as a lab colleague, and open the invitation in window F (mail inbox) to choose a password. Then sign in as the colleague, open **My services**, **Review** the listing, then **Publish** it. Skip this if time is short and only say it.
4. **Incoming requests**: the order from Act 3 appears. Note what it shows: an **order number, what is asked, how urgent**, and **not who the patient is**.
   - If it says "Waiting for the patient to agree to tell you who they are", say: "the patient decides whether the lab learns who they are, for this request only". Then show the consent on window A (**My Tests & Requests**) if the screen offers it.
5. Click **Accept**, then **Start work**.
6. **Mark the result as available**: Result reference `LAB-2026-0042`, Short summary `Fasting glucose within the normal range.`, Rating: normal. Add a measured value if the form offers one (glucose `5.4`, unit mmol/L). Click **Mark the result as available**.
   **Say:** "The result stays with the lab. The platform only learns that it is available. Only the ordering doctor can read the summary and the values."
7. **Reaction:** window C, **Orders & results**: the result is waiting. Click **mark reviewed**.
   Window A, **Results** and **My Tests & Requests**: status moved; values show once the doctor reviewed.
8. Back in window D, show **Send a correction** (do not send): "if a lab made a mistake it sends a correction, and the old version stays on record".

## Act 5: money (windows B, D as payer, A, ~8 min)

**Say:** "The clinic claims from the insurer with the minimum: member id, service, amount, date."

1. Window B (reception): **Claims**, create a claim: Member id `MEM-100234`, Service (pick the consult), Amount `120.00`, today's date. Send.
2. Window D: sign out, sign in as **E2E Payer**, `e2e.payer@example.org`. Open **Plans and members** (show the cover check, which says why not when someone is not covered), **Authorizations**, then **Claims**.
3. Approve the claim. Also show **Decline** (it only offers a fixed list of reasons) and **Mark paid**.
   **Reaction:** window B **Claims** and window A **My Claims** both change state.
4. Window A: **Insurance & Claims**, tick **Who can see my insurance**.
   **Reaction:** window B, **Insurance status** and **Patients → Edit** now show the insurer, plan, dates and last four digits, and nothing else. Untick it and reload to show it hides again.

## Act 6: privacy rights (windows A, B, ~5 min)

1. Window A: **Privacy & Consent**. Show **who looked at my record** (it lists the doctor's look from Act 3, with the reason). Click **download my data**. Start a **data request**.
2. Window B: **Data requests**: the request is waiting, with a deadline. **Audit trail**: filter and show the doctor's look and every action so far.
   **Say:** "Every look is recorded with who and why, and nobody can edit that record."

## Act 7: Zoiko supervises (window E, ~10 min)

1. Sign in: **Zoiko Platform**, `vikram@zoiko.example`.
2. **Overview**, then **Customers**: click **Add customer** and type `Demo Suspend Clinic`, site `demo-suspend`, administrator `admin@demo-suspend.example`. (Use this throw-away customer for the next step. **Never suspend E2E Clinic.**)
3. **Customers**: ask to suspend `Demo Suspend Clinic`. Vikram **cannot approve his own request**.
   Sign out, sign in as `priya@zoiko.example`, and approve. **Say:** "Two people for anything that can stop a customer." Reinstate the same two-person way.
4. **Intended purposes**: show a statement and the new checkboxes **Not approved for patients flagged with**. Tick **Pregnancy**, fill the form (Capability: booking, Class: administrative, "What it is for": `Lets patients book an appointment with a clinic.`, "Who uses it": `Patients and clinic staff`), click **Propose**. Sign in as `iyer@zoiko.example` and approve; a different person must approve.
5. **Country packs**: show the stages, from draft to signed. **Say:** "A country's features switch on only when a legal reviewer and a clinical reviewer have signed."
6. **Hazards**: `iyer` assesses a hazard; `rao` verifies and accepts the remaining risk. **Say:** "Nobody can approve their own work."
7. **Service levels**: show the **Email**, **Push** and **Texts** cards and the new **Circuit history**: "if a provider is down, sending pauses, work waits safely, and this page keeps the history".
8. **Requirements matrix**: "339 met, 57 partly, 2 not built. The partly ones need things outside the code, such as a cloud account."

## Act 8 (optional): the other partners (window D, ~10 min)

Use this when the audience wants home care, an employer or a developer. Sign out and in between logins. If a button has a slightly different name on your screen, trust the screen.

**Home care** (`e2e.homecare@example.org`, organisation **E2E Homecare**). Same path as the lab, but for visits at home.
1. Window B (staff console, as the receptionist or administrator): **Partner requests**, send a home-care request for the patient and pick the home-care partner. Window A: the patient agrees to share who they are, as in Act 4.
2. Window D: sign in as **E2E Homecare**. **Incoming requests** shows the referral with no name. **Accept**, **Start work**, then **Mark the result as available** (reference `HC-2026-0007`, summary `Visit completed, no concerns.`).
3. Window C: **Orders & results**: **mark reviewed**.

**Employer** (`e2e.employer@example.org`).
1. **Programme**: type `EMP-1001, EMP-1002, EMP-1003`, click **Enrol**.
2. **Say:** "The employer sees counts only. A group below the minimum size is hidden, so nobody can be picked out."

**Developer** (`e2e.developer@example.org`).
1. **API keys**: make a key and copy the secret now. **Say:** "It is shown once and never stored in plain text." Do not paste it anywhere afterwards.
2. **Webhooks**: add `https://example.org/hooks/zoiko`. Show the delivery log.
3. **Sandbox**: run a sample (synthetic data only). **Certification**: System name `demo-lab-system`, Interface version `1.0`.

---

## The partner pages: how to explain them

### The one-sentence version
"Partners are the outside organisations that work with a clinic: labs, pharmacies, home care, insurers, employers and software developers. Each gets **only the slice of the platform its role needs**, and never sees a patient's record."

### The three rules to repeat
1. **A partner never sees who the patient is, unless the patient agrees, for that one request.** Labs see an order number, what is asked and how urgent.
2. **Results stay with the partner.** The platform keeps only "available" and who may read it; the doctor reads the values.
3. **Nothing a partner does skips a human check.** A service listing is reviewed by a colleague; a go-live is checked by Zoiko.

### Page by page, by role

| Page | Who | What to say | What to type |
|---|---|---|---|
| **Overview** | everyone | "Who you are, what your role may reach, and what it never does." | nothing |
| **My services** | lab, pharmacy, home care | "What we offer. It can be found only after a second person reviews the listing." | the service in Act 4 |
| **Incoming requests** | lab, pharmacy, home care | "Work from clinics. We see an order number, not a name. Accept, start, mark available. A correction keeps the old version." | result reference, summary, rating |
| **Plans and members** | insurer | "Which plans exist and who is covered. The cover check says why not, in words." | a member id to check |
| **Claims** | insurer | "Claims arrive with the minimum data. Approve, decline with a fixed reason, or mark paid." | none |
| **Authorizations** | insurer | "Prior approvals for care." | none |
| **Programme** | employer | "Enrol staff by your own reference numbers, never names. We only ever see counts, and a group under the minimum size is hidden so nobody can be picked out." | `EMP-1001, EMP-1002, EMP-1003`, then **Enrol** |
| **API keys** | developer | "Credentials for software to call the platform. A key's secret is shown once, and never stored in plain text." | make a key; copy the secret now |
| **Webhooks** | developer | "Zoiko calls your address when something happens. Failed deliveries retry, and the log shows each try." | `https://example.org/hooks/zoiko` |
| **API documents** | developer | "The public API description, machine-readable." | none |
| **Sandbox** | developer | "Try everything with synthetic data only." | run a sample |
| **Certification** | developer, system vendors | "Before any clinic uses your system with real patients, Zoiko certifies the exact version." | System name `demo-lab-system`, Interface version `1.0` |
| **My team** | everyone | "Add colleagues of your own kind, for your organisation only. They choose their own password." | `colleague@lab.example` |
| **My account** | everyone | "Your password and sign-out." | none |

### If the audience asks
- **"Can a lab see my name?"** Only if the patient agrees, for that request, and the screen says "do not keep or use it for anything else".
- **"What if the lab makes a mistake?"** It sends a correction, marked corrected, amended or added to. The earlier version stays on record and the doctor reviews again.
- **"What stops a partner reading everything?"** The role: each login reaches only its own area, enforced on the server, and every look and action is audited.
- **"What happens when a partner's system is down?"** Messages wait and retry. For email, push and texts, a circuit breaker pauses sending and the platform keeps a history.

---

## Close (2 min)

"One action, in one app, moved things in five. Everything you saw is recorded, two people are needed for anything risky, and the patient stays in control of their own data."

## After the demo
- [ ] Reinstate `Demo Suspend Clinic` if you left it suspended.
- [ ] Untick **Who can see my insurance** if you want a clean next run.
- [ ] Clear the mail inbox (window F).
