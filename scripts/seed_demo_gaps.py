"""Fill the empty spots in "Demo Clinic" after the other seeds. DEVELOPMENT ONLY.

    python scripts/seed_demo_gaps.py

Real people's addresses never belong in this repository (the synthetic-data check refuses them), so
the logins come from the environment of whoever runs it:
    DEMO_ADMIN=<the clinic admin's login> DEMO_PASSWORD=<their password> \
    DEMO_DOCTORS=<doctor login>,<doctor login> python scripts/seed_demo_gaps.py
Without them it uses made-up logins on a reserved domain, which only work if those exist.

Signs in as the clinic admin and, through the real staff APIs:
  - gives each demo doctor free times (General Physician and Dermatology) over the next days;
  - names who answers incoming referrals, when nobody is named yet.
Run it once: a second run is refused by the server (time already taken), nothing is duplicated.
Needs no migration and no restart.
"""
import datetime as dt
import json
import os
import urllib.error
import urllib.request

DEV = "http://127.0.0.1:8000/dev/api/"
API = "http://127.0.0.1:8000/api/v1/"
ORG = os.environ.get("DEMO_ORG", "Demo Clinic")
ADMIN = os.environ.get("DEMO_ADMIN", "clinicadmin@example.org")
PASSWORD = os.environ.get("DEMO_PASSWORD", "demo@123")
DOCTORS = [d.strip() for d in os.environ.get(
    "DEMO_DOCTORS", "dr.mehta@example.org,dr.sharma@example.org,drpatil@example.org").split(",")
    if d.strip()]
SERVICES = ["General Physician", "Dermatology"]


def call(url, body=None, token=None):
    head = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})}
    req = urllib.request.Request(url, None if body is None else json.dumps(body).encode(), head)
    try:
        with urllib.request.urlopen(req) as res:
            return res.status, json.load(res)
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.load(err)
        except ValueError:
            return err.code, {}


tenants = call(DEV + "state")[1]["tenants"]
tenant = next(t["public_id"] for t in tenants if t["name"] == ORG)
actors = {a["subject"].lower(): a["public_id"] for a in call(DEV + "state?tenant=" + tenant)[1]["overview"]["actors"]}
status, body = call(API + "auth/login", {"organization": ORG, "login": ADMIN, "password": PASSWORD})
if status != 200:
    raise SystemExit(f"cannot sign in as {ADMIN}")
token = body["token"]
services = {s["name"]: s for s in call(API + "services?all=1", None, token)[1]["services"]}
place = call(API + "locations", None, token)[1]["locations"][0]["id"]
first = (dt.datetime.now() + dt.timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)

for doctor in DOCTORS:
    if doctor not in actors:
        print(f"skipped {doctor}: no such login")
        continue
    for index, name in enumerate(SERVICES):
        service = services.get(name)
        if service is None or service.get("listing_state") != "published":
            print(f"skipped {name}: not published")
            continue
        start = first + dt.timedelta(hours=4 * index)
        status, body = call(API + f"services/{service['id']}/slots", {
            "location": place, "first_local": start.isoformat(), "count": 4,
            "provider": actors[doctor], "days": 3, "weekdays_only": True}, token)
        print(f"{doctor} / {name}: {'added' if status < 300 else 'refused ' + json.dumps(body)[:120]}")

status, inbox = call(API + "staff/referral-inbox", None, token)
if status == 200 and not inbox.get("owner"):
    me = actors.get(DOCTORS[0].lower()) if DOCTORS else None
    fallback = actors.get(ADMIN.lower())
    if me and fallback:
        print("referral inbox:", call(API + "staff/referral-inbox", {"owner": me, "fallback": fallback}, token)[0])
