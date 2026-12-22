"""The demo people: one clinic and one partner lab. DEVELOPMENT ONLY.

    python scripts/seed_venky_demo.py      (after python scripts/seed_platform_tenant.py)

Organization "Demo Clinic" (sign in with this organization name):
    venky@example.org        Venky            patient           patient app    http://localhost:5174/
    kavya@example.org        Dr Kavya         doctor (R03)      doctor app     http://localhost:5176/
    ashraf@example.org       Ashraf           receptionist (R04) staff console http://localhost:5173/
    admin@example.org        Clinic Admin     clinic administrator (R13), staff console

Organization "Demo Lab" (partner portal http://localhost:5177/), lab technicians (R05):
    bhanu@example.org  spandana@example.org  kumar@example.org
    akhila@example.org  amith@example.org    ankitha@example.org

Organization "Demo Pharmacy" (partner portal): pharmacist@example.org, Demo Pharmacist (R06)

Password for every login: demo@123 (8 characters: allowed only because the development Docker setup
sets PASSWORD_MIN_LENGTH=8). Every address is on the reserved example.org domain, so no real mail
is sent anywhere: messages land in the local inbox http://localhost:8025/.
Dr Kavya has free times on the next five days (General Physician and Orthopaedics), and the clinic
offers a blood test. Refuses to run twice: drop the database first for a clean start.
"""
import datetime as dt
import json
import os
import urllib.error
import urllib.request

DEV = os.environ.get("ZOIKO_DEV_API", "http://127.0.0.1:8000/dev/api/")
API = os.environ.get("ZOIKO_API", "http://127.0.0.1:8000/api/v1/")

from seed_guard import local_only  # DEV-834: local backends only

local_only(DEV, API)
CLINIC = "Demo Clinic"
LAB = "Demo Lab"
PHARMACY = "Demo Pharmacy"
PASSWORD = "demo@123"
TECHNICIANS = ("Bhanu", "Spandana", "Kumar", "Akhila", "Amith", "Ankitha")


def post(url, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(req) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{url} answered {e.code}: {e.read().decode()[:300]}") from None


def call(action, **body):
    return post(DEV + action, body)


def login(tenant, site, email, kind, role):
    actor = call("actor", tenant=tenant, actor_type=kind, issuer="local", subject=email)["public_id"]
    call("assign-role", tenant=tenant, actor=actor, organization=site, role_code=role)
    call("set-password", tenant=tenant, actor=actor, login=email, password=PASSWORD)
    return actor


def token(org, email):
    return post(API + "auth/login", {"organization": org, "login": email, "password": PASSWORD})["token"]


def name(org, email, display):
    post(API + "auth/display-name", {"name": display}, token(org, email))


state = json.load(urllib.request.urlopen(DEV + "state"))
have = {t["name"] for t in state["tenants"]}
if not any(t["type"] == "platform" for t in state["tenants"]):
    raise SystemExit("Run python scripts/seed_platform_tenant.py first.")
if have & {CLINIC, LAB, PHARMACY}:
    raise SystemExit(f'"{CLINIC}", "{LAB}" or "{PHARMACY}" already exists. Sign in with the logins '
                     "in this file.")

# The clinic
clinic = call("tenant", name=CLINIC, type="provider_org")["public_id"]
call("self-registration", tenant=clinic, enabled=True)
site = call("organization", tenant=clinic, name="Demo Clinic Main")["public_id"]
kavya = login(clinic, site, "kavya@example.org", "clinician", "R03")
ashraf = login(clinic, site, "ashraf@example.org", "facility_user", "R04")
login(clinic, site, "admin@example.org", "facility_user", "R13")
venky = login(clinic, site, "venky@example.org", "patient", "R01")
name(CLINIC, "kavya@example.org", "Dr Kavya")
name(CLINIC, "ashraf@example.org", "Ashraf")
name(CLINIC, "admin@example.org", "Clinic Admin")

person = call("person", tenant=clinic)["public_id"]
call("link-person", tenant=clinic, person=person, actor=venky)
post(API + f"people/{person}/profile",            # synthetic: a made-up birth date, an Ofcom test number
     {"name": "Venky", "birth_date": "1995-06-15", "phone": "07700 900123"},
     token(CLINIC, "venky@example.org"))

place = call("location", tenant=clinic, actor=ashraf, organization=site, name="Demo Clinic, Main Block",
             time_zone="Asia/Kolkata", address="1 Demo Road")["public_id"]
services = (
    # Dr Kavya: General Physician in the morning, Orthopaedics in the afternoon (never both at once)
    ("General Physician", "general_physician", 30, "Fever, cough and everyday health concerns", kavya, 10),
    ("Orthopaedics", "orthopaedics", 30, "Bones, joints, sprains and fractures", kavya, 14),
    ("Blood test (CBC)", "diagnostics", 15, "Lab tests: a sample is taken at the clinic", None, 9),
)
today = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
for title, category, minutes, about, doctor, hour in services:
    service = call("service", tenant=clinic, actor=ashraf, organization=site, name=title,
                   category=category, duration_minutes=minutes, description=about)["public_id"]
    for day in range(1, 6):
        start = today + dt.timedelta(days=day, hours=hour)
        extra = {"provider": doctor} if doctor else {}
        call("slots", tenant=clinic, actor=ashraf, service=service, location=place,
             first_local=start.isoformat(), count=6, **extra)

# The partner lab
lab = call("tenant", name=LAB, type="partner")["public_id"]
lab_site = call("organization", tenant=lab, name="Demo Lab Main")["public_id"]
for tech in TECHNICIANS:
    email = f"{tech.lower()}@example.org"
    login(lab, lab_site, email, "facility_user", "R05")
    name(LAB, email, tech)

# The partner pharmacy
pharmacy = call("tenant", name=PHARMACY, type="partner")["public_id"]
pharmacy_site = call("organization", tenant=pharmacy, name="Demo Pharmacy Main")["public_id"]
login(pharmacy, pharmacy_site, "pharmacist@example.org", "facility_user", "R06")
name(PHARMACY, "pharmacist@example.org", "Demo Pharmacist")

print(f'Created "{CLINIC}", "{LAB}" and "{PHARMACY}". Password for all: {PASSWORD}')
print("  Demo Clinic  venky@example.org   patient        http://localhost:5174/")
print("  Demo Clinic  kavya@example.org   doctor         http://localhost:5176/")
print("  Demo Clinic  ashraf@example.org  receptionist   http://localhost:5173/")
print("  Demo Clinic  admin@example.org   clinic admin   http://localhost:5173/")
for tech in TECHNICIANS:
    print(f"  Demo Lab     {tech.lower()}@example.org".ljust(36) + "lab technician http://localhost:5177/")
print("  Demo Pharmacy pharmacist@example.org pharmacist  http://localhost:5177/")
