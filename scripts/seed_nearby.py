"""Put Demo Clinic's places on the map so nearby search has something to show. DEVELOPMENT ONLY.

    Demo Clinic, Main Block      Banjara Hills, Hyderabad   (already exists: given a map position)
    Demo Clinic, Lake Branch     Tank Bund, about 3 km away  (created here)
    Demo Clinic, Airport Branch  Shamshabad, about 20 km away (created here)

Each new branch gets six free General Physician times, three days from now at 10:00, so the
patient app's Find Care shows each service's nearest branch with a free time. Everything goes
through the real staff API as the clinic administrator. Running it again changes nothing new.

    python scripts/seed_nearby.py

Then sign in to the patient app as patient@example.org / demo@123, open Find Care and click
"Use my location". Distances are worked out from wherever your browser says you are.
"""
import datetime as dt
import json
import urllib.error
import urllib.request

API = "http://127.0.0.1:8000/api/v1/"
ORG, ADMIN, PASSWORD = "Demo Clinic", "clinicadmin@example.org", "demo@123"
SERVICE = "General Physician"
MAIN = (17.4126, 78.4482)                                   # the existing site
BRANCHES = (
    # name, address, latitude, longitude
    ("Demo Clinic, Lake Branch", "Tank Bund Road, Hyderabad", 17.4239, 78.4738),
    ("Demo Clinic, Airport Branch", "Shamshabad, Hyderabad", 17.2403, 78.4294),
)


def call(method, path, body=None, token=None):
    req = urllib.request.Request(
        API + path, json.dumps(body).encode() if body is not None else None, method=method,
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req) as res:
            return res.status, json.load(res)
    except urllib.error.HTTPError as err:
        return err.code, json.load(err)


status, body = call("POST", "auth/login", {"organization": ORG, "login": ADMIN, "password": PASSWORD})
token = body.get("token")
if not token:
    raise SystemExit(f"cannot sign in as {ADMIN} at {ORG} ({status}): run the demo seed first")

places = {p["name"]: p for p in call("GET", "locations", token=token)[1]["locations"]}
services = call("GET", "services?all=1", token=token)[1]["services"]
service = next((s for s in services if s["name"] == SERVICE), None)
if service is None:
    raise SystemExit(f'"{SERVICE}" is not a service at {ORG}: run the demo seed first')
org = service["organization"]["id"]

# The existing site keeps its phone and address; only its map position is set.
main = next((p for p in places.values() if p["name"] not in {b[0] for b in BRANCHES}), None)
if main is not None:
    status, _ = call("POST", f"locations/{main['id']}/contact", {
        "phone": main["phone"], "address": main["address"],
        "latitude": MAIN[0], "longitude": MAIN[1]}, token)
    print(f'{main["name"]}: {"placed on the map" if status == 200 else f"not changed ({status})"}')

first = (dt.datetime.now() + dt.timedelta(days=3)).replace(hour=10, minute=0, second=0, microsecond=0)
for name, address, lat, lng in BRANCHES:
    if name in places:
        place_id = places[name]["id"]
        print(f"{name}: already exists")
    else:
        status, made = call("POST", "locations", {
            "organization": org, "name": name, "time_zone": "Asia/Kolkata", "address": address,
            "latitude": lat, "longitude": lng}, token)
        if status != 201:
            print(f"{name}: not created ({status} {made.get('code', '')})")
            continue
        place_id = made["location"]["id"]
        print(f"{name}: created")
    status, _ = call("POST", f"services/{service['id']}/slots", {
        "location": place_id, "first_local": first.isoformat(timespec="seconds"), "count": 6}, token)
    print(f'  {"added 6 free times" if status == 201 else f"free times not added ({status}, probably already there)"}')
