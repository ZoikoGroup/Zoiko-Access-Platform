"""Load a large SYNTHETIC data set into a DEVELOPMENT database (DEV-406). Never for production.

    docker compose exec backend python -m devconsole.seed_synthetic             # 25,000 patients
    docker compose exec backend python -m devconsole.seed_synthetic --patients 500  # quick

What it makes (every number is a default; see --help):
  - partners: one laboratory and two pharmacies ("Synthetic Lab", "Synthetic Pharmacy ..."),
  - CLINICS clinic customers ("Synthetic Health <area>"), each with a site, a location in London,
    four published services, an administrator, a receptionist and DOCTORS doctors,
  - PATIENTS patients, shared across the clinics, each with a name, birth date and a phone number
    from Ofcom's drama range (07700 900000 to 900999, never a real line), connected to their clinic
    and looked after by one of its doctors,
  - for some of them: past visits (confirmed, then attended or missed) and upcoming ones; signed
    consultation notes with coded diagnoses and medications; lab orders with results and measured
    values, most reviewed by the doctor; and prescriptions to the patient's chosen pharmacy, with
    what the pharmacy supplied.

Everything goes through the same module APIs and policy checks as real use, so the data is
encrypted, audited and walled off per customer exactly as real data would be. That makes it slow
(about 3 patients a second per clinic, the clinics loading side by side): 25,000 patients over
5 clinics take about half an hour. It prints progress.

Every customer's name starts with "Synthetic", every login is @synthetic.example, and every
patient's details are made up from fixed lists. Logins (password SYNTHETIC_PASSWORD) are printed at
the end. It refuses to run unless DEBUG and DEV_AUTH_STUB are both on (the dev console's rule), and
refuses to run twice: delete the database volume to start again.
"""
from __future__ import annotations

import argparse
import datetime as dt
import multiprocessing
import os
import random
import sys
import time
from typing import Any

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
django.setup()

from django.conf import settings  # noqa: E402
from django.db import connections  # noqa: E402

from foundation.cell_context import CellContext, bind_context, tenant_transaction  # noqa: E402
from foundation.errors import ZoikoError  # noqa: E402
from foundation.timeutil import FixedClock, utc_now  # noqa: E402
from modules.catalog import api as catalog  # noqa: E402
from modules.clinicalnote import api as notes  # noqa: E402
from modules.exchange import api as exchange  # noqa: E402
from modules.policy import api as policy  # noqa: E402
from modules.scheduling import api as scheduling  # noqa: E402
from modules.trust import api as trust  # noqa: E402

BY = "synthetic_seed"
SYNTHETIC_PASSWORD = "Synthetic-Pass-2026!"  # noqa: S105  (development logins only)
DOMAIN = "synthetic.example"
AREAS = ("North", "South", "East", "West", "Central", "Riverside", "Hillview", "Parkside")
LONDON = "Europe/London"

FIRST = (
    "Olivia", "Amelia", "Isla", "Ava", "Mia", "Grace", "Sophia", "Lily", "Freya", "Emily", "Ella",
    "Aisha", "Priya", "Zara", "Fatima", "Chloe", "Ruby", "Evie", "Hannah", "Niamh", "Sienna",
    "Noah", "Oliver", "George", "Leo", "Arthur", "Muhammad", "Harry", "Oscar", "Jack", "Charlie",
    "Jacob", "Thomas", "Rohan", "Arjun", "Kwame", "Tomasz", "Mateo", "Ethan", "Samuel", "Daniel",
    "Joseph", "Liam", "Ibrahim", "Yusuf", "Adam", "Finley", "Reuben", "Kofi", "Wei", "Hiroshi",
)
LAST = (
    "Smith", "Jones", "Taylor", "Brown", "Williams", "Wilson", "Johnson", "Davies", "Patel",
    "Robinson",
    "Wright", "Thompson", "Evans", "Walker", "White", "Roberts", "Green", "Hall", "Wood", "Jackson",
    "Clarke", "Khan", "Ahmed", "Singh", "Shah", "Ali", "Hussain", "Begum", "Okafor", "Mensah",
    "Nowak", "Kowalski", "Murphy", "Kelly", "O'Brien", "Campbell", "Stewart", "Morgan", "Hughes",
    "Edwards", "Turner", "Phillips", "Chen", "Wang", "Nguyen", "Garcia", "Silva", "Rossi", "Haddad",
)
DOCTOR_LAST = ("Rao", "Okoye", "Fraser", "Lindqvist", "Mehta", "Adeyemi", "Byrne", "Novak",
               "Hartley", "Iqbal", "Moreau", "Sato")

SERVICES = (
    ("General Physician", "general_physician", 20, "Everyday health concerns"),
    ("Long-term conditions review", "general_physician", 30, "Diabetes, blood pressure, asthma"),
    ("Blood test", "diagnostics", 15, "Blood tests taken at the clinic"),
    ("Video follow-up", "general_physician", 15, "A short follow-up from home"),
)

# SNOMED CT concepts (every one passes the check digit; see fhir.sctid_ok at start-up).
DIAGNOSES = (
    ("38341003", "Hypertensive disorder"), ("44054006", "Type 2 diabetes mellitus"),
    ("195967001", "Asthma"), ("35489007", "Depressive disorder"), ("197480006", "Anxiety disorder"),
    ("13645005", "Chronic obstructive lung disease"), ("49436004", "Atrial fibrillation"),
    ("55822004", "Hyperlipidaemia"), ("40930008", "Hypothyroidism"),
    ("396275006", "Osteoarthritis"),
    ("68566005", "Urinary tract infection"), ("54150009", "Upper respiratory infection"),
    ("37796009", "Migraine"), ("271737000", "Anaemia"), ("279039007", "Low back pain"),
)
MEDICINES = (
    ("386864001", "Amlodipine 5mg tablets", "5 mg", "One tablet once a day", 28, "tablet"),
    ("373444002", "Atorvastatin 20mg tablets", "20 mg", "One tablet at night", 28, "tablet"),
    ("372567009", "Metformin 500mg tablets", "500 mg", "One tablet twice a day with food", 56,
     "tablet"),
    ("386872004", "Ramipril 5mg capsules", "5 mg", "One capsule once a day", 28, "capsule"),
    ("387137007", "Omeprazole 20mg capsules", "20 mg", "One capsule before breakfast", 28,
     "capsule"),
    ("372594008", "Sertraline 50mg tablets", "50 mg", "One tablet once a day", 28, "tablet"),
    ("372897005", "Salbutamol 100micrograms/dose inhaler", "200 micrograms",
     "Two puffs when needed", 1, "inhaler"),
    ("372687004", "Amoxicillin 500mg capsules", "500 mg", "One capsule three times a day", 21,
     "capsule"),
    ("387517004", "Paracetamol 500mg tablets", "1 g", "Two tablets up to four times a day", 32,
     "tablet"),
    ("387207008", "Ibuprofen 400mg tablets", "400 mg", "One tablet three times a day with food",
     24, "tablet"),
)
LAB_TESTS = (
    ("26604007", "Full blood count", (
        ("Haemoglobin", "g/L", 115, 180, 130, 170), ("White cell count", "10*9/L", 3.0, 13.0, 4.0,
                                                     11.0),
        ("Platelets", "10*9/L", 120, 450, 150, 400))),
    ("43396009", "HbA1c", (("HbA1c", "mmol/mol", 30, 90, 20, 41),)),
    ("16254007", "Lipid profile", (
        ("Total cholesterol", "mmol/L", 3.0, 8.0, 0, 5.0), ("LDL cholesterol", "mmol/L", 1.0, 5.5,
                                                             0, 3.0))),
    ("27171005", "Urinalysis", (("Protein", "g/L", 0, 1.0, 0, 0.15),)),
)

LOGINS: list[tuple[str, str, str]] = []                 # (customer, login, what it is)


class Decisions:
    """Policy receipts for organisation-level writes, reused while fresh (they last 2 minutes)."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, str, str], tuple[float, Any]] = {}

    def org(self, ctx: CellContext, actor: str, op: str, purpose: str, org: str) -> Any:
        key = (actor, op, org)
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < 90:
            return hit[1]
        d = subject(ctx, actor, op, purpose, org, None)
        self._cache[key] = (time.monotonic(), d)
        return d


def subject(ctx: CellContext, actor: str, op: str, purpose: str, org: str | None,
            person: str | None) -> Any:
    with bind_context(ctx):
        return policy.authorize(actor_public_id=actor, operation=op, purpose_code=purpose,
                                organization_public_id=org, subject_ref=person)


def login(ctx: CellContext, org: str, kind: trust.ActorType, role: str, email: str,
          customer: str, what: str) -> str:
    with tenant_transaction(ctx):
        actor = trust.register_actor(actor_type=kind, issuer="local", subject=email, by=BY)
        trust.assign_role(actor_public_id=actor.public_id, organization_public_id=org,
                          role_code=role, by=BY)
        trust.set_password(actor.public_id, login=email, password=SYNTHETIC_PASSWORD, by=BY,
                           email=email)
    LOGINS.append((customer, email, what))
    return actor.public_id


def customer(name: str, kind: trust.TenantType) -> tuple[str, CellContext, str]:
    tenant = trust.create_tenant(name=name, type=kind)
    ctx = trust.context_for(tenant.public_id)
    with tenant_transaction(ctx):
        org = trust.create_organization(name=f"{name} Main", by=BY).public_id
    return tenant.public_id, ctx, org


# ------------------------------------------------------------------ partners and clinics
def make_partners() -> dict[str, Any]:
    lab_id, lab_ctx, lab_org = customer("Synthetic Lab", trust.TenantType.PARTNER)
    lab = login(lab_ctx, lab_org, trust.ActorType.FACILITY_USER, "R05", f"lab@{DOMAIN}",
                "Synthetic Lab", "lab operator")
    pharmacies = []
    for n, name in enumerate(("Synthetic Pharmacy High Street", "Synthetic Pharmacy Riverside")):
        pid, pctx, porg = customer(name, trust.TenantType.PARTNER)
        actor = login(pctx, porg, trust.ActorType.FACILITY_USER, "R06",
                      f"pharmacy{n + 1}@{DOMAIN}", name, "pharmacy operator")
        pharmacies.append({"id": pid, "name": name, "actor": actor})
    return {"lab": {"id": lab_id, "name": "Synthetic Lab", "actor": lab},
            "pharmacies": pharmacies}


def make_clinic(area: str, doctors: int, dec: Decisions, rng: random.Random) -> dict[str, Any]:
    name = f"Synthetic Health {area}"
    tid, ctx, org = customer(name, trust.TenantType.PROVIDER_ORG)
    slug = area.lower()
    admin = login(ctx, org, trust.ActorType.FACILITY_USER, "R13", f"admin.{slug}@{DOMAIN}", name,
                  "clinic administrator")
    desk = login(ctx, org, trust.ActorType.FACILITY_USER, "R04", f"desk.{slug}@{DOMAIN}", name,
                 "receptionist")
    docs = [login(ctx, org, trust.ActorType.CLINICIAN, "R03",
                  f"dr.{DOCTOR_LAST[i % len(DOCTOR_LAST)].lower()}{i + 1}.{slug}@{DOMAIN}", name,
                  "doctor") for i in range(doctors)]
    d = dec.org(ctx, desk, "write:catalog", "OPERATIONS", org)
    with tenant_transaction(ctx):
        loc = catalog.create_location(organization_ref=org, name=f"{name}, Main Building",
                                      time_zone=LONDON, address=f"{rng.randint(1, 200)} High Road",
                                      actor_public_id=desk, decision=d)["public_id"]
        services = [catalog.create_service(
            organization_ref=org, name=s, category=c, duration_minutes=m, description=t,
            listing_state="published", actor_public_id=desk, decision=d)["public_id"]
            for s, c, m, t in SERVICES]
    return {"id": tid, "name": name, "ctx": ctx, "org": org, "admin": admin, "desk": desk,
            "doctors": docs, "location": loc, "services": services, "past": [], "future": []}


def make_slots(c: dict[str, Any], dec: Decisions, past_days: int, future_days: int) -> None:
    """Each doctor's times: weekdays, 09:00 to 13:00 every 20 minutes, over the last `past_days`
    and the next `future_days`. Past times are made as if on the day before they began."""
    today = utc_now().date()
    weekdays = [today - dt.timedelta(days=k) for k in range(past_days, 0, -1)]
    past = [d for d in weekdays if d.weekday() < 5]
    future = [d for d in (today + dt.timedelta(days=k) for k in range(1, future_days + 1))
              if d.weekday() < 5]
    # One call fills at most 31 days and 400 times (scheduling's own limits): 30 weekdays at a time.
    runs = [(past[i:i + 30], True) for i in range(0, len(past), 30)]
    runs += [(future[i:i + 30], False) for i in range(0, len(future), 30)]
    for doc in c["doctors"]:
        for chunk, is_past in runs:
            first = dt.datetime.combine(chunk[0], dt.time(9, 0))
            day_before = dt.datetime.combine(chunk[0] - dt.timedelta(days=1), dt.time(6, 0),
                                             tzinfo=dt.timezone.utc)
            clock = FixedClock(day_before) if is_past else None
            d = dec.org(c["ctx"], c["desk"], "write:catalog", "OPERATIONS", c["org"])
            with tenant_transaction(c["ctx"]):
                made = scheduling.create_slots(
                    service_ref=c["services"][0], location_ref=c["location"], first_local=first,
                    count=12, step_minutes=20, days=len(chunk), weekdays_only=True,
                    provider_ref=doc, actor_public_id=c["desk"], decision=d, clock=clock)
            pool = c["past"] if is_past else c["future"]
            pool.extend((s["public_id"], s["starts_at"], doc) for s in made)


# ------------------------------------------------------------------ one patient
def birth_date(rng: random.Random) -> str:
    age = min(95, max(0, int(rng.gauss(44, 20))))
    born = utc_now().date() - dt.timedelta(days=age * 365 + rng.randint(0, 364))
    return born.isoformat()


def make_patient(c: dict[str, Any], n: int, rng: random.Random, dec: Decisions,
                 partners: dict[str, Any], platform: CellContext, stats: dict[str, int],
                 with_login: bool) -> None:
    ctx, org, desk = c["ctx"], c["org"], c["desk"]
    doc = rng.choice(c["doctors"])
    name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
    born = birth_date(rng)
    with tenant_transaction(ctx):
        person = trust.create_person(by=BY).public_id
        trust.link_person_to_site(person, org, "care")
        trust.ensure_care_relationship(actor_public_id=doc, person_public_id=person,
                                       basis=trust.CareBasis.CARE_TEAM, organization_ref=org,
                                       by=BY)
    d = subject(ctx, desk, "write:person", "OPERATIONS", org, person)
    with tenant_transaction(ctx):
        trust.set_person_profile(person, legal_name=name, birth_date=born,
                                 phone=f"07700 900{n % 1000:03d}", actor_public_id=desk,
                                 decision=d, organization_public_id=org)
    stats["patients"] += 1
    if with_login:
        email = f"patient{n}@{DOMAIN}"
        actor = login(ctx, org, trust.ActorType.PATIENT, "R01", email, c["name"],
                      f"patient ({name})")
        with tenant_transaction(ctx):
            trust.link_person_to_actor(person, actor, by=BY)

    visits = visit(c, person, doc, rng, stats)
    if visits and notes.enabled() and rng.random() < 0.45:
        note(c, person, doc, visits[-1], rng, stats)
    if rng.random() < 0.22:
        lab_order(c, person, doc, name, born, partners, platform, rng, stats)
    if rng.random() < 0.14:
        prescription(c, person, doc, name, born, partners, platform, rng, stats)


def visit(c: dict[str, Any], person: str, doc: str, rng: random.Random,
          stats: dict[str, int]) -> list[dt.date]:
    """0 to 3 past visits (attended, or now and then missed) and sometimes an upcoming one."""
    ctx, org, desk = c["ctx"], c["org"], c["desk"]
    wanted = rng.choices((0, 1, 2, 3), weights=(35, 35, 20, 10))[0]
    upcoming = rng.random() < 0.12
    if not wanted and not upcoming:
        return []
    d = subject(ctx, desk, "write:booking", "OPERATIONS", org, person)
    days: list[dt.date] = []
    picks = [("past", s) for s in _take(c["past"], doc, wanted, rng)]
    if upcoming:
        picks += [("future", s) for s in _take(c["future"], doc, 1, rng)]
    for when, (slot, starts, _) in picks:
        start = dt.datetime.fromisoformat(starts)
        clock = FixedClock(start - dt.timedelta(days=2)) if when == "past" else None
        with tenant_transaction(ctx):
            b = scheduling.book(slot_ref=slot, person_ref=person, actor_public_id=desk,
                                decision=d, clock=clock)["public_id"]
            scheduling.confirm(booking_ref=b, actor_public_id=desk, decision=d)
            if when == "past":
                outcome = "attended" if rng.random() < 0.9 else "no_show"
                scheduling.mark_attendance(booking_ref=b, outcome=outcome, actor_public_id=desk,
                                           decision=d)
                if outcome == "attended":
                    days.append(start.date())
        stats["visits_past" if when == "past" else "visits_upcoming"] += 1
    return sorted(days)


def _take(pool: list[tuple[str, str, str]], doc: str, k: int,
          rng: random.Random) -> list[tuple[str, str, str]]:
    """Up to k unused times, the patient's own doctor's first."""
    out: list[tuple[str, str, str]] = []
    for want_doc in (True, False):
        i = 0
        while len(out) < k and i < len(pool):
            if (pool[i][2] == doc) == want_doc and rng.random() < 0.5:
                out.append(pool.pop(i))
            else:
                i += 1
    return out


def note(c: dict[str, Any], person: str, doc: str, day: dt.date, rng: random.Random,
         stats: dict[str, int]) -> None:
    ctx, org = c["ctx"], c["org"]
    dx = rng.sample(DIAGNOSES, rng.randint(1, 2))
    meds = rng.sample(MEDICINES, rng.randint(0, 3))
    body = (f"Seen today about {dx[0][1].lower()}. History taken and examination done. "
            f"Plan discussed and agreed with the patient. Review in {rng.choice((2, 4, 6, 12))} "
            "weeks, sooner if worse. (Synthetic note for development.)")
    w = subject(ctx, doc, "write:note", "DIRECT_CARE", org, person)
    with tenant_transaction(ctx):
        made = notes.create_draft(
            person_ref=person, organization_ref=org, body=body, note_date=day.isoformat(), by=doc,
            decision=w,
            diagnoses=[{"code": code, "text": text} for code, text in dx],
            medications=[{"code": m[0], "name": m[1], "dose": m[2]} for m in meds])
    a = subject(ctx, doc, "attest:note", "DIRECT_CARE", org, person)
    with tenant_transaction(ctx):
        notes.sign(note_ref=made["id"], by=doc, decision=a)
    stats["notes"] += 1


def lab_order(c: dict[str, Any], person: str, doc: str, name: str, born: str,
              partners: dict[str, Any], platform: CellContext, rng: random.Random,
              stats: dict[str, int]) -> None:
    lab = partners["lab"]
    code, label, measures = rng.choice(LAB_TESTS)
    values, worst = [], "normal"
    for m_name, unit, lo, hi, ref_lo, ref_hi in measures:
        v = round(rng.uniform(lo, hi), 1)
        flag = "low" if v < ref_lo else "high" if v > ref_hi else "normal"
        if flag != "normal":
            worst = "abnormal"
        values.append({"name": m_name, "value": v, "unit": unit, "low": ref_lo, "high": ref_hi,
                       "flag": flag})
    with tenant_transaction(platform):
        made = exchange.send(
            from_tenant_ref=c["id"], from_name=c["name"], to_tenant_ref=lab["id"],
            to_name=lab["name"], kind="lab_order", subject_token=f"SYN-{rng.randrange(16**8):08X}",
            person_ref=person, label=label, urgency=rng.choice(("routine",) * 5 + ("urgent",)),
            actor_ref=doc, order_code=code)
        rid = made["id"]
        exchange.grant_consent(request_ref=rid, tenant_ref=c["id"], actor_ref=person, name=name,
                               birth_date=born)
        stats["lab_orders"] += 1
        if rng.random() < 0.1:
            return                                   # still with the lab
        for step in ("accept", "start"):
            exchange.partner_step(request_ref=rid, tenant_ref=lab["id"], step=step,
                                  actor_ref=lab["actor"])
        exchange.partner_step(request_ref=rid, tenant_ref=lab["id"], step="deliver",
                              actor_ref=lab["actor"], result_ref=f"RES-{rng.randrange(16**8):08X}",
                              summary=f"{label}: see the measured values.", flag=worst,
                              values=values)
        stats["lab_results"] += 1
        if rng.random() < 0.75:
            exchange.clinic_step(request_ref=rid, tenant_ref=c["id"], step="review", actor_ref=doc,
                                 version=1)
            stats["lab_reviewed"] += 1


def prescription(c: dict[str, Any], person: str, doc: str, name: str, born: str,
                 partners: dict[str, Any], platform: CellContext, rng: random.Random,
                 stats: dict[str, int]) -> None:
    pharmacy = rng.choice(partners["pharmacies"])
    items: list[dict[str, Any]] = [
        {"code": m[0], "name": m[1], "dose": m[2], "directions": m[3], "quantity": int(m[4]),
         "unit": m[5]} for m in rng.sample(MEDICINES, rng.randint(1, 3))]
    with tenant_transaction(platform):
        exchange.nominate(clinic_ref=c["id"], person_ref=person, pharmacy_ref=pharmacy["id"],
                          pharmacy_name=pharmacy["name"], actor_ref=person)
        made = exchange.send_prescription(
            from_tenant_ref=c["id"], from_name=c["name"], person_ref=person, items=items,
            legal_kind=rng.choice(("eps", "eps", "eps", "private")),
            legal_ref=f"{rng.randrange(16**6):06X}-Q{rng.randrange(10**5):05d}-SYN{rng.randrange(99)}",
            urgency="routine", token=None, actor_ref=doc)
        rid = made["id"]
        exchange.grant_consent(request_ref=rid, tenant_ref=c["id"], actor_ref=person, name=name,
                               birth_date=born)
        stats["prescriptions"] += 1
        if rng.random() < 0.15:
            return                                   # still with the pharmacy
        for step in ("accept", "start"):
            exchange.partner_step(request_ref=rid, tenant_ref=pharmacy["id"], step=step,
                                  actor_ref=pharmacy["actor"])
        report = []
        for i, it in enumerate(items):
            roll = rng.random()
            if roll < 0.85:
                report.append({"item": i, "status": "supplied"})
            elif roll < 0.95 and it["quantity"] > 1:
                report.append({"item": i, "status": "part_supplied",
                               "quantity": max(1, it["quantity"] // 2), "reason": "out_of_stock"})
            else:
                report.append({"item": i, "status": "not_supplied",
                               "reason": rng.choice(("out_of_stock", "not_collected"))})
        exchange.dispense(request_ref=rid, pharmacy_ref=pharmacy["id"],
                          actor_ref=pharmacy["actor"], entries=report,
                          dispense_ref=f"DSP-{rng.randrange(16**8):08X}")
        stats["dispensed"] += 1
        if rng.random() < 0.7:
            exchange.clinic_step(request_ref=rid, tenant_ref=c["id"], step="review", actor_ref=doc,
                                 version=1)


# ------------------------------------------------------------------ the run
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--patients", type=int, default=25_000)
    p.add_argument("--clinics", type=int, default=5)
    p.add_argument("--doctors", type=int, default=8, help="doctors per clinic")
    p.add_argument("--logins", type=int, default=10, help="patients per clinic who get a login")
    p.add_argument("--seed", type=int, default=2026, help="the same seed makes the same data")
    args = p.parse_args(argv)
    if not (settings.DEBUG and getattr(settings, "DEV_AUTH_STUB", False)):
        print("Refused: this is for a development database only (DEBUG and DEV_AUTH_STUB on).")
        return 2
    if not 1 <= args.clinics <= len(AREAS) or args.patients < 1 or args.doctors < 1:
        print(f"--clinics must be 1 to {len(AREAS)}; --patients and --doctors at least 1.")
        return 2
    from foundation import fhir

    bad = [code for code, *_ in DIAGNOSES + MEDICINES + LAB_TESTS if not fhir.sctid_ok(code)]
    if bad:
        print(f"Bad SNOMED CT codes in the lists: {bad}")
        return 2
    tenants = trust.list_tenants()
    if any(t["name"].startswith("Synthetic Health") for t in tenants):
        print("Synthetic data is already loaded. Delete the database volume to load it again.")
        return 1
    platform = next((t for t in tenants if t["type"] == "platform" and t["status"] == "active"),
                    None)
    if platform is None:
        print("No Zoiko platform customer yet: run scripts/seed_platform_tenant.py first.")
        return 1
    platform_ctx = trust.context_for(platform["public_id"])
    rng = random.Random(args.seed)  # noqa: S311  (repeatable made-up data, not security)
    dec = Decisions()
    started = time.monotonic()
    print("Making the partners and clinics...", flush=True)
    partners = make_partners()
    clinics = [make_clinic(AREAS[i], args.doctors, dec, rng) for i in range(args.clinics)]
    per_clinic = -(-args.patients // args.clinics)
    for c in clinics:
        make_slots(c, dec, past_days=max(30, per_clinic // (args.doctors * 12) * 2),
                   future_days=21)
        rng.shuffle(c["past"])                  # visits spread over the months, not oldest first
        rng.shuffle(c["future"])
    print(f"Loading {args.patients:,} patients, one worker per clinic...", flush=True)
    # Each clinic's patients are independent, so each clinic gets its own process (forked, so the
    # set-up above is shared without copying it through pickling). Database connections must not
    # cross a fork: close them first, and each worker opens its own.
    global _RUN
    _RUN = {"clinics": clinics, "partners": partners, "platform": platform_ctx,
            "patients": args.patients, "logins": args.logins, "seed": args.seed,
            "started": started}
    connections.close_all()
    with multiprocessing.get_context("fork").Pool(len(clinics)) as pool:
        results = pool.map(_load_clinic, range(len(clinics)))
    stats: dict[str, int] = {}
    for part, logins in results:
        for k, v in part.items():
            stats[k] = stats.get(k, 0) + v
        LOGINS.extend(logins)
    print(f"\nDone in {(time.monotonic() - started) / 60:.0f} minutes.")
    for k, v in stats.items():
        print(f"  {k.replace('_', ' '):16} {v:,}")
    print(f"\nLogins (password {SYNTHETIC_PASSWORD}):")
    for who, email, what in LOGINS:
        print(f"  {who:32} {email:44} {what}")
    return 0


_RUN: dict[str, Any] = {}


def _load_clinic(index: int) -> tuple[dict[str, int], list[tuple[str, str, str]]]:
    """One worker: every patient n with n % clinics == index goes to clinic `index`."""
    run = _RUN
    clinics = run["clinics"]
    c = clinics[index]
    rng = random.Random(run["seed"] * 100 + index)  # noqa: S311  (as above)
    dec = Decisions()
    LOGINS.clear()                              # the parent's list came across with the fork
    stats = dict.fromkeys(("patients", "visits_past", "visits_upcoming", "notes", "lab_orders",
                           "lab_results", "lab_reviewed", "prescriptions", "dispensed",
                           "skipped"), 0)
    mine = range(index, run["patients"], len(clinics))
    for done, n in enumerate(mine, start=1):
        try:
            make_patient(c, n, rng, dec, run["partners"], run["platform"], stats,
                         with_login=n // len(clinics) < run["logins"])
        except ZoikoError as e:                 # one patient's refusal never stops the load
            stats["skipped"] += 1
            if stats["skipped"] <= 5:
                print(f"  [{c['name']}] patient {n} skipped: {e.code}", flush=True)
        if done % 250 == 0 or done == len(mine):
            rate = done / (time.monotonic() - run["started"])
            left = (len(mine) - done) / rate
            print(f"  [{c['name']}] {done:,} of {len(mine):,} ({rate:.1f} a second, "
                  f"about {left / 60:.0f} min left)", flush=True)
    connections.close_all()
    return stats, list(LOGINS)


if __name__ == "__main__":
    sys.exit(main())
