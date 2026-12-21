"""One demo story, played through the real API as each person. DEVELOPMENT ONLY.

    python scripts/seed_venky_story.py              (after scripts/seed_venky_demo.py)
    python scripts/seed_venky_story.py --reviewed   (also do the doctor's review at the end)
    python scripts/seed_venky_story.py --show-now   (review it too, and let Venky see it all today)
    add --follow-up-soon: the follow-up is in 3 days: reception lists it and Venky is reminded

Venky has had fever for three days and hurt his left leg in a fall:
  1. Venky books a General Physician visit with Dr Kavya today (the clinic adds one time today, in
     the next hour, so the visit is today), and Ashraf at reception confirms it.
  2. Dr Kavya writes and signs the visit note with the check-in (temperature, blood pressure, pulse,
     breathing, oxygen, weight, main complaint) and a provisional diagnosis.
  3. Dr Kavya orders a full blood count (CBC) from Demo Lab; Venky agrees to share his name and
     birth date with the lab for that order; Bhanu at the lab delivers the result with its values
     (white cells high).
  4. The same for an X-ray of the left leg; Spandana at the lab reports a hairline fracture.
  4b. Dr Kavya records a prescription for paracetamol and sends it to Demo Pharmacy; Venky agrees
     to share his name with the pharmacy; the pharmacist dispenses it.
  5. Without --reviewed the story stops here: both results wait for Dr Kavya ("Orders & results"),
     and Venky sees "Result ready, not reviewed yet" but not what they say. With --reviewed Dr Kavya
     marks both reviewed.
The visit note appears in Venky's "My Notes" a day after signing, and the result's values a day
after the doctor's review (the app's rules, so the doctor can follow up first). --show-now is for a
same-day demo: it moves those two times back 25 hours in the LOCAL database (through docker compose),
so Venky sees the note and the values at once. It changes no rule in the app.
Every value is made up. Run it once per fresh seed.
"""
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request
import uuid

API = os.environ.get("ZOIKO_API", "http://127.0.0.1:8000/api/v1/")
DEV = os.environ.get("ZOIKO_DEV_API", "http://127.0.0.1:8000/dev/api/")

from seed_guard import local_only  # DEV-762: local backends only

local_only(API, DEV)
CLINIC, LAB, PHARMACY, PASSWORD = "Demo Clinic", "Demo Lab", "Demo Pharmacy", "demo@123"


def send(method, path, token=None, body=None, base=API, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    if token:
        h["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data, h, method=method)
    try:
        with urllib.request.urlopen(req) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} answered {e.code}: {e.read().decode()[:300]}") from None


def login(org, who):
    return send("POST", "auth/login", body={"organization": org, "login": f"{who}@example.org",
                                            "password": PASSWORD})


def step(n, text):
    print(f"{n}. {text}")


venky_login = login(CLINIC, "venky")
venky, clinic_id = venky_login["token"], venky_login["tenant"]
clinic_id = clinic_id["id"] if isinstance(clinic_id, dict) else clinic_id
kavya_login = login(CLINIC, "kavya")
kavya, kavya_id = kavya_login["token"], kavya_login["actor"]["id"]
ashraf_login = login(CLINIC, "ashraf")
ashraf, ashraf_id = ashraf_login["token"], ashraf_login["actor"]["id"]

# 1. a time with Dr Kavya today, booked by Venky and confirmed by reception
services = send("GET", "services", venky)
services = services.get("services", services) if isinstance(services, dict) else services
gp = next(s for s in services if s["name"] == "General Physician")
ortho = next(s for s in services if s["name"] == "Orthopaedics")
FOLLOW_UP_DAYS = 3 if "--follow-up-soon" in sys.argv else 14
place = send("GET", "locations", ashraf)
place = (place.get("locations", place) if isinstance(place, dict) else place)[0]["id"]
now = dt.datetime.now()
start = (now + dt.timedelta(minutes=40)).replace(second=0, microsecond=0)
start = start.replace(minute=0 if start.minute < 30 else 30)
if start.date() != now.date():                      # too late in the day: the first time tomorrow
    start = None
else:
    send("POST", "slots", body={"tenant": clinic_id, "actor": ashraf_id, "service": gp["id"],
                                "location": place, "first_local": start.isoformat(), "count": 1,
                                "provider": kavya_id}, base=DEV)
slots = send("GET", f"services/{gp['id']}/slots", venky)["slots"]
slot = next(s for s in slots if s.get("provider"))
booking = send("POST", "bookings", venky, {"slot": slot["id"]},
               headers={"Idempotency-Key": uuid.uuid4().hex})["booking"]["id"]
send("POST", f"bookings/{booking}/confirm", ashraf, {})
step(1, f"Venky booked General Physician with {slot['provider']['name']}; Ashraf confirmed it.")

# 2. the visit note, with the check-in, signed
person = send("GET", "clinician/patients", kavya)["patients"][0]["id"]
note = send("POST", "clinician/notes", kavya, {
    "patient": person, "note_date": dt.date.today().isoformat(),
    "body": ("Fever for 3 days with body ache. Fell on the left leg yesterday: pain and swelling "
             "below the knee, can walk with difficulty. Plan: full blood count; X-ray of the left "
             "leg; paracetamol for fever; review with results."),
    "vitals": {"complaint": "Fever for three days, pain in the left leg after a fall",
               "temperature_c": 38.6, "systolic": 124, "diastolic": 82, "pulse": 104,
               "respiratory_rate": 20, "spo2": 97, "weight_kg": 68.5},
    "diagnoses": [{"code": "386661006", "text": "Fever", "status": "provisional"}],
    "follow_up": {"in_days": FOLLOW_UP_DAYS, "service": ortho["id"],
                  "reason": "Check the left leg and how the bone is healing"},
})["note"]["id"]
send("POST", f"clinician/notes/{note}/sign", kavya, {})
step(2, "Dr Kavya signed the visit note with the check-in, a provisional diagnosis (Fever) and a "
        f"follow-up: Orthopaedics in {FOLLOW_UP_DAYS} days.")

# Orthopaedics times with Dr Kavya on the follow-up day, so Venky can book it from his note (the
# demo seed already has them for the first five days).
due = dt.datetime.combine(dt.date.today() + dt.timedelta(days=FOLLOW_UP_DAYS), dt.time(14, 0))
if FOLLOW_UP_DAYS > 5:
    send("POST", "slots", body={"tenant": clinic_id, "actor": ashraf_id, "service": ortho["id"],
                                "location": place, "first_local": due.isoformat(), "count": 6,
                                "provider": kavya_id}, base=DEV)

# 3-5. Each test: Dr Kavya orders it from Demo Lab, Venky agrees to share his name with the lab for
# that order, and a lab technician accepts, starts and delivers the result.
lab = next(p for p in send("GET", "exchange/partners", kavya)["partners"] if p["name"] == LAB)
mine_seen: set = set()


def agree(label):
    """Venky agrees to share his name and birth date for the newest request with this label."""
    mine = send("GET", "exchange/mine", venky)
    mine = mine.get("requests", mine) if isinstance(mine, dict) else mine
    mine_id = next(r["id"] for r in mine if r.get("label") == label and r["id"] not in mine_seen)
    mine_seen.add(mine_id)
    send("POST", f"exchange/mine/{mine_id}/agree", venky, {})


def partner_delivers(org, who, token, result):
    """The partner accepts, starts and delivers, checking the order number and birth date."""
    t = login(org, who)["token"]
    incoming = next(r for r in send("GET", "exchange/incoming", t)["requests"] if r["token"] == token)
    for s in ("accept", "start"):
        send("POST", f"exchange/incoming/{incoming['id']}/{s}", t, {})
    send("POST", f"exchange/incoming/{incoming['id']}/deliver", t, {
        "order_ref": token, "patient_birth_date": "1995-06-15", **result})


def order_test(n, label, code, tech, result):
    token = f"DR-{dt.date.today():%y%m%d}-{code}"
    order = send("POST", "exchange/requests", kavya, {
        "partner": lab["id"], "kind": "lab_order", "label": label, "token": token,
        "urgency": "routine", "patient": person,
    }, headers={"Idempotency-Key": uuid.uuid4().hex})["request"]["id"]
    agree(label)
    partner_delivers(LAB, tech.lower(), token, {"result_ref": f"RES-{token}", **result})
    step(n, f"{label}: ordered by Dr Kavya ({token}), Venky agreed to share his name, "
            f"{tech} at Demo Lab delivered the result.")
    return order


blood = order_test(3, "Full blood count (CBC)", "CBC1", "Bhanu", {
    "flag": "abnormal",
    "summary": "White cells raised with more neutrophils, which fits a bacterial infection. "
               "Haemoglobin and platelets normal.",
    "values": [
        {"name": "Haemoglobin", "value": 14.1, "unit": "g/dL", "low": 13.0, "high": 17.0,
         "flag": "normal"},
        {"name": "White blood cells", "value": 13.8, "unit": "x10^9/L", "low": 4.0, "high": 11.0,
         "flag": "high"},
        {"name": "Neutrophils", "value": 82, "unit": "%", "low": 40, "high": 75, "flag": "high"},
        {"name": "Platelets", "value": 245, "unit": "x10^9/L", "low": 150, "high": 410,
         "flag": "normal"},
    ],
})
xray = order_test(4, "X-ray left leg (tibia and fibula)", "XR1", "Spandana", {
    "flag": "abnormal",
    "summary": "Hairline (undisplaced) fracture of the left tibia, lower third. Bones in line. "
               "Fibula, knee and ankle normal. Suggest a cast or splint and a review in 2 weeks.",
})

# 4b. the prescription, sent to the pharmacy and dispensed
pharmacy = next(p for p in send("GET", "exchange/partners", kavya)["partners"]
                if p["name"] == PHARMACY)
rx_ref = f"RX-{dt.date.today():%y%m%d}-001"
medicine = "Paracetamol 500mg tablets"
rx = send("POST", f"clinician/patients/{person}/prescriptions", kavya, {
    "medicine": medicine, "quantity": "32 tablets", "source_ref": rx_ref,
    "dose": "Two tablets every 6 hours when needed for fever or pain. "
            "No more than 8 tablets in 24 hours.",
})["prescription"]["id"]
send("POST", f"clinician/prescriptions/{rx}/send", kavya, {"partner": pharmacy["id"]})
agree(medicine)
partner_delivers(PHARMACY, "pharmacist", rx_ref,
                 {"result_ref": f"DISP-{rx_ref}", "fulfilment": "dispensed"})
step("4b", f"Dr Kavya prescribed {medicine} ({rx_ref}), sent to Demo Pharmacy; Venky agreed to "
           "share his name; the pharmacist dispensed it.")

# 5. the doctor's review, only when asked
SHOW_NOW = "--show-now" in sys.argv
orders = (blood, xray)
if "--reviewed" in sys.argv or SHOW_NOW:
    mine_orders = send("GET", "exchange/requests", kavya)
    rows = mine_orders.get("requests", mine_orders) if isinstance(mine_orders, dict) else mine_orders
    # Dr Kavya's plain words for Venky (DEV-739): he sees them a day after her review.
    words = {
        blood: ("Your blood count shows signs of an infection, which fits your fever. Take the "
                "paracetamol and rest. Contact the clinic if the fever lasts 3 more days."),
        xray: ("Your X-ray shows a small crack in the shin bone (a hairline fracture). It heals "
               "with rest and a cast. We will check it at your follow-up visit."),
    }
    for order in orders:
        version = next(r for r in rows if r["id"] == order).get("result_version", 1)
        send("POST", f"exchange/requests/{order}/review", kavya,
             {"version": version, "message": words[order]})
    step(5, "Dr Kavya reviewed both results, with a message for Venky on each.")
else:
    print("5. Both results now wait for Dr Kavya: Doctor app > Orders & results > "
          "\"I have reviewed this result\". Until then Venky sees they are ready, not what they say.")

if SHOW_NOW:
    # Development data only: the ids are this run's own note and orders, made above.
    ids = ", ".join(f"'{o}'" for o in orders)
    sql = ("update clinicalnote_clinicalnote set signed_at = signed_at - interval '25 hours' "
           f"where public_id = '{note}'; "
           "update exchange_exchangeresultversion set reviewed_at = reviewed_at - interval '25 hours' "
           "where reviewed_at is not null and request_id in "
           f"(select id from exchange_exchangerequest where public_id in ({ids})); "
           "update exchange_exchangerequest set reviewed_at = reviewed_at - interval '25 hours' "
           f"where public_id in ({ids});")
    subprocess.run(["docker", "compose", "exec", "-T", "db", "psql", "-q", "-U", "zoiko",
                    "-d", os.environ.get("ZOIKO_DEV_DB", "zoiko_dev01"), "-c", sql],
                   cwd=pathlib.Path(__file__).resolve().parent.parent, check=True)
    print("6. Moved the signing and reviews back a day: Venky sees the note (My Notes) and both "
          "results (Results) now.")
