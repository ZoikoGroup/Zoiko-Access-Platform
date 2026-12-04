# Browser tests ("robots")

These tests open the real apps in a headless browser and click like a person. Development only.

## Before you run them

1. The stack is up: `docker compose up -d` (API on 8000). If the API is on another port, start the apps with `BACKEND_URL=http://127.0.0.1:<port>` and run the robots with `E2E_API=http://127.0.0.1:<port>/api/v1/`.
2. The five apps are running, each on its own port (start each with `npm run dev -- --strictPort --port <n>`):
   staff 5173, patient 5174, platform 5175, doctor 5176, partners 5177.
3. The test clinic exists: `python scripts/seed_e2e.py` (once). Robots 17 and 19 also need the partner test customers: `python scripts/seed_partners.py` (once). The platform robot also needs the
   support logins: `python scripts/seed_platform_tenant.py` (once).

If an app is not on its usual port (for example another project holds 5173), start it elsewhere and tell the robots with `E2E_STAFF`, `E2E_PATIENT`, `E2E_PLATFORM` or `E2E_DOCTOR` (for example `E2E_STAFF=http://localhost:5183`).

## Run

```
cd frontend/e2e
npm install                      # first time only
npx playwright install chromium  # first time only
npx playwright test              # all robots, about one and a half minutes
npx playwright test tests/03     # one robot
```

A failed robot leaves a screenshot and a trace under `test-results/` (not committed).

## The robots

| # | What it does |
|---|---|
| 1 | A patient books a free time and sees "Waiting for the clinic". |
| 2 | Clinic staff confirm it; the patient then sees "Confirmed". |
| 3 | The doctor sees the booking only after the clinic confirms it. |
| 4 | A patient moves an appointment, reads its History, then cancels with a reason. |
| 5 | One support person asks to suspend the test clinic, a different one approves, its staff are refused, and two people reinstate it. |
| 6 | Signs in to each of the four apps and opens every page in its menu; fails on a crash screen, a browser error or a server error (5xx). |
| 7 | The clinic administrator proposes an AI permit, moves it one step, retires it with a reason (it never switches anything on). |
| 8 | The administrator records that a doctor's name was checked; a patient sees "Verified" next to that doctor's free times; withdrawing the check removes it. |
| 9 | Staff see a patient's insurance only after the patient shares it, and lose sight of it when the patient takes the choice back. |
| 10 | An automated accessibility scan (WCAG 2.2 AA rules) of every page of all four apps and the sign-in pages; fails on any serious or critical finding. |
| 11 | Every "Open signed in" button on the local launcher page really lands signed in, and the password leaves the address bar. |
| 12 | One safety officer assesses a hazard, a different one verifies and accepts it, and the first cannot review their own work. |
| 13 | A patient asks the clinic about their own data; staff record the identity check (an administrator cannot close it before that) and close it with a note; the patient sees the outcome. |
| 14 | A patient who ticks "Remember me for 30 days" is still signed in on a device that kept only long-term storage, and "Sign out" ends it; one who does not tick it is not; staff cannot tick it. |
| 15 | The patient and platform apps, when a refresh fails after a good load, keep the old page and say "The information below is old: it was last updated at <time>". |
| 16 | The clinic administrator sets a price, staff make, issue and mark an invoice as paid with a payment reference, and the patient sees it as paid in their own app (invoices from earlier runs stay in the list). |
| 17 | Every page of the staff, patient, doctor and platform apps at 320 pixels: no sideways scrolling, automated accessibility rules pass, patient menu works from the keyboard. |
| 18 | The patient and staff inboxes each have a polite live region that states how many new messages are waiting, for screen readers. |
| 19 | The partner app: a lab, pharmacy, home-care partner, payer and employer each sign in and see their own role and what it may reach; a lab adds a service and asks for a listing and adds a colleague; an employer enrols people and sees only counts; every kind of login sees real numbers on its home screen; a partner developer makes a key and finds the documents; a payer sets up a plan and a member and checks cover; a clinic administrator is pointed to the staff console. |
| 20 | A patient writes to the clinic; the doctor who cares for them reads it in the doctor app and answers; the patient sees the clinic's reply. |
| 21 | A clinic sends a lab order, the lab accepts, starts and delivers a result, the patient agrees to share their name, the lab then sees it and can proceed, a doctor marks it reviewed, and the clinic sees every step; the patient sees it is ready (not yet reviewed) and then reviewed; the lab's home screen counts its requests. |
| 22 | Every kind of login (patient, doctor, receptionist, clinic administrator, regional support, safety officer, lab, pharmacy, home care, payer, employer, developer) signs in and lands on its own home screen with no error; a picture of each is kept in `screens/` (not committed). The one-click links for the same logins are in `docs/LOGIN-LINKS.md`. |
| 23 | A doctor places a lab order for their own patient from the doctor app and sees it waiting for the service. |
| 24 | A clinic sends a claim to a payer; the payer sees nothing until the patient agrees; the patient agrees; the payer sees only member id, service, amount and date, approves and pays it; the clinic sees it paid. |
| 25 | An employer enrols a member and makes a one-time code; the patient types it and agrees to be counted, then leaves; the employer sees the member as linked and nothing more. |
| 26 | A patient and a doctor each see their push-alert device on their own page (added through the API with a real key pair: a headless browser cannot subscribe) and turn it off. Skipped when the server has no push set up; CI switches it on (`PUSH_PROVIDER=console`). |
| 27 | With a made-up position in London, a patient's Find Healthcare sorts by distance and shows the clinic's nearest site, then forgets the position. |
| 28 | A clinic administrator gives a service its own time to use an offered waiting-list slot, sees it marked as the service's own rule, and puts it back to follow the clinic. |
| 29 | The clinic's Ledger page opens with its checks and journal, and nothing shows as not balanced. |
| 30 | A patient sends the clinic a message with a file (the picker refuses more than three); staff download exactly that file and answer with one of their own; the patient sees the clinic's file. |
| 31 | A claim the clinic sent and withdrew shows both steps under History, oldest first, each by "the clinic" and never a person; Hide history folds it away. |
| 32 | A doctor writes down a qualification ("Not checked yet"); patients see nothing until the clinic administrator records a check; then patients see it with the doctor, without its number; withdrawing it hides it again. |

## Good to know

- They use their own "E2E Clinic", never your demo data. Each robot adds its own free times and
  cancels what it books, so you can run them again and again. Cancelled cards from earlier runs stay
  in the patient's list.
- Robots read screen words, so changing a button's wording means updating the robot.
- One robot at a time (they share one clinic). Nothing runs them automatically yet.
