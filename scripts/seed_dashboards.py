"""Fill the empty dashboards with made-up demo data, through the real APIs. DEVELOPMENT ONLY.

    python scripts/seed_dashboards.py

Needs the stack running and the demo logins (scripts/seed_simple_demo.py, seed_admins.py,
seed_platform_tenant.py, seed_partners.py). Every person, result and message below is invented.
It acts as each real user would, so every screen shows the same story from its own side:

  Demo Clinic's doctor orders six tests for the demo patient (Asha Rao, patient@example.org):
    Lipid profile           waiting for the patient to agree to share her details
    Thyroid function        the lab accepted it and is working on it
    Full blood count        normal result with values, reviewed by the doctor
    Potassium               CRITICAL result: the doctor is alerted, not yet reviewed
    HbA1c                   abnormal result, then corrected by the lab (version 2)
    Iron tablets            a pharmacy request, dispensed
  The doctor writes and signs a note, a care plan, a prescription and a referral to Cardiology.
  The patient asks a question by message (the receptionist answers) and a copy of her records.
  The clinic sets a price, bills the visit, and registers a webhook and a lab system sender.
  Zoiko support checks that sender; the lab system then sends one good and one broken message,
  and the broken one is held for staff (FHIR quarantine). Zoiko support logs two incidents.

Run it once: it stops if its first lab order (DASH-1001) already exists.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
import uuid

API = "http://127.0.0.1:8000/api/v1/"
DEV = "http://127.0.0.1:8000/dev/api/"

from seed_guard import local_only  # DEV-719: local backends only

local_only(API, DEV)
CLINIC, CLINIC_PW = "Demo Clinic", "demo@123"
PARTNER_PW = "E2e-Pass-2026!"
TODAY = dt.date.today()


def call(path: str, token: str | None = None, body: object = None, headers: dict | None = None,
         raw: bytes | None = None, base: str = API) -> tuple[int, dict]:
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    head = {"Content-Type": "application/json", **(headers or {})}
    if token:
        head["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(  # noqa: S310 - fixed local http address
        base + path, data, head, method="GET" if data is None else "POST")
    try:
        with urllib.request.urlopen(req) as res:  # noqa: S310
            return res.status, json.loads(res.read() or b"{}")
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.loads(err.read())
        except ValueError:
            return err.code, {}


def must(what: str, result: tuple[int, dict]) -> dict:
    status, body = result
    if status not in (200, 201, 202):
        raise SystemExit(f"{what} failed: {status} {body.get('code', '')} {body.get('fields', '')}")
    print(f"  {what}")
    return body


def login(org: str, user: str, password: str) -> str:
    return must(f"signed in as {user}", call("auth/login", body={
        "organization": org, "login": user, "password": password}))["token"]


# ------------------------------------------------------------------ who
print("Signing in")
doc = login(CLINIC, "venkydoctor@example.org", CLINIC_PW)
adm = login(CLINIC, "clinicadmin@example.org", CLINIC_PW)
rec = login(CLINIC, "reception@example.org", CLINIC_PW)
pat = login(CLINIC, "patient@example.org", CLINIC_PW)
lab = login("E2E Lab", "e2e.lab@example.org", PARTNER_PW)
pharmacy = login("E2E Pharmacy", "e2e.pharmacy@example.org", PARTNER_PW)
support = login("Zoiko Platform", "vikram@zoiko.example", "Demo-Pass-2026!")

ORDERS_DONE = any(r.get("token") == "DASH-1001"
                  for r in call("exchange/requests", doc)[1].get("requests", []))

patients = must("the doctor's patients", call("clinician/patients", doc))["patients"]
person = next(p["id"] for p in patients if p.get("patient_name") == "Asha Rao")
partners = {p["name"]: p["id"]
            for p in must("partners", call("exchange/partners", doc))["partners"]}
services = {s["name"]: s.get("public_id") or s.get("id")
            for s in must("services", call("services", adm))["services"]}
tenants = {t["name"]: t["public_id"] for t in call("state", base=DEV)[1].get("tenants", [])}
must("the patient's details", call(f"people/{person}/profile", pat,
                                   {"name": "Asha Rao", "birth_date": "1990-04-12"}))


# ------------------------------------------------------------------ lab and pharmacy orders
def order(token: str, label: str, code: str = "", kind: str = "lab_order",
          to: str = "E2E Lab", urgency: str = "routine", agree: bool = True) -> str:
    made = must(f"order {token} {label}", call("exchange/requests", doc, {
        "partner": partners[to], "kind": kind, "label": label, "token": token,
        "urgency": urgency, "patient": person, "order_code": code}))["request"]["id"]
    if agree:
        must("  the patient agrees to share her details",
             call(f"exchange/mine/{made}/agree", pat, {}))
    return made


def step(who: str, request_id: str, name: str, **extra) -> None:
    must(f"  {name}", call(f"exchange/incoming/{request_id}/{name}", who, extra))


FBC_VALUES = [
    {"name": "Haemoglobin", "code": "26604007", "value": 128, "unit": "g/L", "low": 115,
     "high": 165, "flag": "normal"},
    {"name": "White cell count", "code": "767002", "value": 6.2, "unit": "10*9/L", "low": 4.0,
     "high": 11.0, "flag": "normal"},
    {"name": "Platelets", "code": "61928009", "value": 250, "unit": "10*9/L", "low": 150,
     "high": 400, "flag": "normal"},
]

print("Lab and pharmacy orders")
if ORDERS_DONE:
    raise SystemExit("The dashboard demo data is already there (DASH-1001 exists).")
order("DASH-1001", "Lipid profile", agree=False)

tsh = order("DASH-1002", "Thyroid function (TSH)")
step(lab, tsh, "accept")
step(lab, tsh, "start")

fbc = order("DASH-1003", "Full blood count", "26604007")
for name in ("accept", "start"):
    step(lab, fbc, name)
step(lab, fbc, "deliver", result_ref="RES-DASH-1003", flag="normal", values=FBC_VALUES,
     summary="Full blood count within normal limits.")
must("  the doctor reviews it", call(f"exchange/requests/{fbc}/review", doc, {"version": 1}))

potassium = order("DASH-1004", "Urea and electrolytes", urgency="urgent")
for name in ("accept", "start"):
    step(lab, potassium, name)
step(lab, potassium, "deliver", result_ref="RES-DASH-1004", flag="critical",
     summary="Potassium 6.8 mmol/L: critically high. Repeat urgently.",
     values=[{"name": "Potassium", "code": "88480006", "value": 6.8, "unit": "mmol/L",
              "low": 3.5, "high": 5.3, "flag": "critical"}])

hba1c = order("DASH-1005", "HbA1c (diabetes check)")
for name in ("accept", "start"):
    step(lab, hba1c, name)
step(lab, hba1c, "deliver", result_ref="RES-DASH-1005", flag="abnormal",
     summary="HbA1c 52 mmol/mol: above target.",
     values=[{"name": "HbA1c", "code": "1107481000000106", "value": 52, "unit": "mmol/mol",
              "low": 20, "high": 41, "flag": "high"}])
step(lab, hba1c, "correct", result_ref="RES-DASH-1005B", flag="abnormal", correction="corrected",
     summary="Corrected: HbA1c 48 mmol/mol, borderline. The first sample was mislabelled.",
     values=[{"name": "HbA1c", "code": "1107481000000106", "value": 48, "unit": "mmol/mol",
              "low": 20, "high": 41, "flag": "high"}])

iron = order("DASH-1006", "Ferrous sulfate 200 mg, 28 tablets", kind="pharmacy_request",
             to="E2E Pharmacy")
for name in ("accept", "start"):
    step(pharmacy, iron, name)
step(pharmacy, iron, "deliver", result_ref="RX-DASH-1006", fulfilment="dispensed")

# ------------------------------------------------------------------ the doctor's own records
print("Doctor's notes, care plan, prescription and referral")
note = must("a consultation note", call("clinician/notes", doc, {
    "patient": person, "note_date": TODAY.isoformat(), "diagnoses": [], "medications": [],
    "body": "Tiredness for 3 weeks. Pale. Ordered full blood count, U&E and HbA1c. "
            "Started iron tablets. Review in 2 weeks."}))["note"]["id"]
must("  signed", call(f"clinician/notes/{note}/sign", doc, {}))
must("a care plan", call(f"clinician/patients/{person}/care-plans", doc, {
    "title": "Tiredness and low iron", "goals": [
        "Take iron tablets daily for 3 months", "Recheck blood count in 6 weeks",
        "Repeat potassium within 24 hours"]}))
must("a prescription", call(f"clinician/patients/{person}/prescriptions", doc, {
    "medicine": "Ferrous sulfate 200 mg tablets", "dose": "One tablet daily with food",
    "quantity": "28 tablets", "source_ref": "DASH-RX-1"}))
if "Cardiology" in services:
    must("a referral to Cardiology", call("clinician/referrals", doc, {
        "patient": person, "service": services["Cardiology"], "urgency": "routine",
        "reason": "Palpitations with high potassium; please assess."}))

# ------------------------------------------------------------------ the patient side
print("Patient messages and requests")
thread = must("the patient asks a question", call("messages/threads", pat, {
    "subject": "My blood test results",
    "body": "Hello, I had blood taken last week. Are my results back?"}))["thread"]["id"]
must("  the receptionist answers", call(f"messages/threads/{thread}/reply", rec, {
    "body": "Hello Asha, some results are back. The doctor will call you today."}))
if call("rights", pat, {"type": "access", "note": "Please send me a copy of my records."})[0] in (
        201, 409):                                       # 409: she already has one open
    print("  a request for a copy of her records")

# ------------------------------------------------------------------ billing
print("Billing")
gp = services.get("General Physician")
if gp:
    must("a price for General Physician", call("staff/billing/fees", adm, {
        "service": gp, "currency": "GBP", "amount_minor": 4500,
        "effective_from": TODAY.isoformat()}))
    for paid in (True, False):                           # last visit paid; this one owed
        bill = must("an invoice for a visit", call("staff/billing/invoices", adm, {
            "person": person, "lines": [{"service": gp, "quantity": 1}],
            "due_days": 14}))["invoice"]["public_id"]
        must("  issued to the patient", call(f"staff/billing/invoices/{bill}/issue", adm, {}))
        if paid:
            must("  paid at the desk", call(f"staff/billing/invoices/{bill}/pay", adm,
                                            {"payment_ref": "DESK-CARD-0001"}))

# ------------------------------------------------------------------ integrations
print("Integrations")
must("a webhook to the clinic's record system", call("staff/integrations/webhooks", adm, {
    "label": "Demo record system", "url": "https://8.8.8.8/demo-hook",
    "topics": ["booking.", "message."]}))
sender = must("a lab system that may send results", call("staff/integrations/partners", adm, {
    "label": "E2E Lab results system", "allowed_types": ["partner.lab."],
    "speaks_for": partners["E2E Lab"]}))["client"]
clinic_tenant = tenants.get(CLINIC)
if clinic_tenant:
    for which in ("identity", "legal", "security", "sandbox_test"):
        must(f"  Zoiko support records the {which} check", call(
            f"platform/partner-checks/{clinic_tenant}/{sender['public_id']}/{which}", support,
            {"note": "Demo check: documents seen."}))
    issued = must("  the clinic issues its secret", call(
        f"staff/integrations/partners/{sender['public_id']}/issue-secret", adm, {}))["client"]

    def send_fhir(resource: dict) -> dict:
        raw = json.dumps(resource).encode()
        delivery, stamp = f"demo-{uuid.uuid4().hex[:12]}", int(time.time())
        mac = hmac.new(issued["secret"].encode(), f"{stamp}.{delivery}.".encode() + raw,
                       hashlib.sha256).hexdigest()
        return must(f"  the lab system sends a {resource['resourceType']}", call(
            "fhir", raw=raw, headers={
                "Content-Type": "application/fhir+json", "Zoiko-Delivery-Id": delivery,
                "Zoiko-Signature": f"t={stamp},kid={issued['key_id']},v1={mac}"}))

    thyroid = {
        "resourceType": "DiagnosticReport", "id": "rep-dash-1002", "status": "final",
        "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0074",
                                  "code": "LAB"}]}],
        "code": {"coding": [{"system": "http://snomed.info/sct", "code": "61167004"}]},
        "subject": {"reference": "Patient/p-demo"},
        "basedOn": [{"reference": f"ServiceRequest/{tsh.replace('_', '.')}"}],
        "conclusion": "TSH 2.1 mU/L: normal thyroid function.",
        "conclusionCode": [{"coding": [{
            "system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation",
            "code": "N"}]}]}
    send_fhir(thyroid)                                   # filed: the thyroid result arrives
    broken = {k: v for k, v in thyroid.items() if k != "category"}
    broken["id"] = "rep-dash-broken"
    send_fhir(broken)                                    # held for staff: no lab category

# ------------------------------------------------------------------ Zoiko's own log
print("Platform incidents")
must("a minor incident", call("platform/incidents", support, {
    "happened_on": (TODAY - dt.timedelta(days=2)).isoformat(), "severity": "sev3",
    "title": "Demo: appointment reminders sent 20 minutes late",
    "details": "Mail queue slow. No one missed an appointment."}))
must("a partial outage", call("platform/incidents", support, {
    "happened_on": (TODAY - dt.timedelta(days=1)).isoformat(), "severity": "sev2",
    "title": "Demo: lab results delayed for 2 hours",
    "details": "Partner system slow to answer. Results arrived later; none lost."}))

print("\nDone. Open dev-links.html (python scripts/dev_links.py) and sign in as any demo user.")
