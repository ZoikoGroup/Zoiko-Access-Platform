"""Patients find the nearest site: staff give each site a map position, and the service search can
sort by, and limit by, distance from where the patient is (within their organization only)."""

import pytest

from tests.conftest import publish_service
from tests.test_api import Web

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def web():
    w = Web()
    w.staff()
    w.patient()
    return w


def _place(web, name, lat=None, lng=None):
    body = {"organization": web.clinic.org, "name": name, "time_zone": "Asia/Kolkata"}
    if lat is not None:
        body.update(latitude=lat, longitude=lng)
    r = web.post("locations", body, subject="staffer")
    assert r.status_code == 201, r.content
    return r.json()["location"]


def _service(web, name, location, mode="in_person"):
    r = web.post("services", {"organization": web.clinic.org, "name": name, "category": "ortho",
                              "duration_minutes": 20, "mode": mode}, subject="staffer")
    assert r.status_code == 201, r.content
    service = r.json()["service"]["id"]
    made = web.post(f"services/{service}/slots", {
        "location": location, "first_local": "2027-08-02T09:00:00", "count": 2}, subject="staffer")
    assert made.status_code == 201, made.content
    publish_service(web.clinic.ctx, service)
    return service


# On the equator one degree of longitude is about 111.2 km, so the distances are easy to check.
NEAR = "near_lat=0&near_lng=0"


@pytest.fixture
def town(web):
    """The clinic's own Main site is 55.6 km away; Annex is 3.3 km away; Unmapped has no
    position."""
    main = web.get("locations", subject="staffer").json()["locations"][0]
    moved = web.post(f"locations/{main['id']}/contact",
                     {"phone": "", "address": "", "latitude": 0, "longitude": 0.5},
                     subject="staffer")
    assert moved.status_code == 200
    annex = _place(web, "Annex", 0, 0.03)
    unmapped = _place(web, "Unmapped")
    return {
        "knee": _service(web, "Knee clinic", annex["id"]),
        "video": _service(web, "Video advice", annex["id"], mode="video"),
        "physio": _service(web, "Physio", unmapped["id"]),
    }


def test_staff_set_change_and_clear_a_sites_map_position(web):
    made = _place(web, "Lakeside", 17.43215678, 78.4512)
    assert (made["latitude"], made["longitude"]) == (17.43216, 78.4512)   # kept to 5 places
    path = f"locations/{made['id']}/contact"
    same = web.post(path, {"phone": "+91 98765 43210", "address": "1 Lake Rd"}, subject="staffer")
    assert same.json()["location"]["latitude"] == 17.43216                # not sent: left alone
    moved = web.post(path, {"phone": "", "address": "", "latitude": -33.9, "longitude": 151.2},
                     subject="staffer").json()["location"]
    assert (moved["latitude"], moved["longitude"]) == (-33.9, 151.2)
    cleared = web.post(path, {"phone": "", "address": "", "latitude": None, "longitude": None},
                       subject="staffer").json()["location"]
    assert (cleared["latitude"], cleared["longitude"]) == (None, None)
    listed = {x["name"]: x for x in web.get("locations", subject="staffer").json()["locations"]}
    assert listed["Lakeside"]["latitude"] is None and listed["Main"]["latitude"] is None


@pytest.mark.parametrize("position", [
    {"latitude": 17.4},                                  # only one of the two
    {"latitude": 17.4, "longitude": None},
    {"latitude": 91, "longitude": 78},                   # off the globe
    {"latitude": 17.4, "longitude": -180.5},
    {"latitude": "17.4", "longitude": "78.4"},           # text, not numbers
    {"latitude": True, "longitude": 78},
])
def test_a_bad_map_position_is_refused_and_nothing_is_saved(web, position):
    body = {"organization": web.clinic.org, "name": "Bad", "time_zone": "Asia/Kolkata", **position}
    r = web.post("locations", body, subject="staffer")
    assert r.status_code == 422 and "position" in r.json()["fields"]
    main = web.get("locations", subject="staffer").json()["locations"][0]
    edit = web.post(f"locations/{main['id']}/contact", {"phone": "", "address": "", **position},
                    subject="staffer")
    assert edit.status_code == 422
    names = [x["name"] for x in web.get("locations", subject="staffer").json()["locations"]]
    assert names == ["Main"]


def test_a_patient_cannot_set_a_sites_position(web):
    main = web.get("locations", subject="staffer").json()["locations"][0]
    r = web.post(f"locations/{main['id']}/contact",
                 {"phone": "", "address": "", "latitude": 1, "longitude": 1}, subject="pat")
    assert r.status_code == 403
    body = {"organization": web.clinic.org, "name": "Mine", "time_zone": "Asia/Kolkata",
            "latitude": 1, "longitude": 1}
    assert web.post("locations", body, subject="pat").status_code == 403


def test_nearest_first_with_the_closest_site_that_has_a_free_time(web, town):
    found = web.get(f"services?{NEAR}&sort=nearest").json()["services"]
    assert [s["name"] for s in found] == [
        "Knee clinic", "General check-up", "Physio", "Video advice"]   # unknown distances last
    by_name = {s["name"]: s for s in found}
    assert by_name["Knee clinic"]["nearest_place"] == {
        "id": by_name["Knee clinic"]["nearest_place"]["id"], "name": "Annex", "distance_km": 3.3}
    assert by_name["General check-up"]["nearest_place"]["distance_km"] == 55.6
    assert by_name["Physio"]["nearest_place"] is None          # its only site has no position
    assert by_name["Video advice"]["nearest_place"] is None    # a video visit has no site


def test_within_keeps_close_in_person_services_and_every_video_one(web, town):
    found = web.get(f"services?{NEAR}&within_km=10").json()["services"]
    assert sorted(s["name"] for s in found) == ["Knee clinic", "Video advice"]
    wider = web.get(f"services?{NEAR}&within_km=100").json()["services"]
    assert sorted(s["name"] for s in wider) == ["General check-up", "Knee clinic", "Video advice"]


def test_without_a_position_the_search_is_unchanged(web, town):
    found = web.get("services").json()["services"]
    assert [s["name"] for s in found] == ["General check-up", "Knee clinic", "Physio",
                                         "Video advice"]
    assert all("nearest_place" not in s for s in found)


def test_free_times_show_how_far_their_site_is(web, town):
    slots = web.get(f"services/{town['knee']}/slots?{NEAR}").json()["slots"]
    assert {s["distance_km"] for s in slots} == {3.3}
    assert {s["distance_km"] for s in web.get(f"services/{town['knee']}/slots").json()["slots"]} \
        == {None}
    unmapped = web.get(f"services/{town['physio']}/slots?{NEAR}").json()["slots"]
    assert {s["distance_km"] for s in unmapped} == {None}
    video = web.get(f"services/{town['video']}/slots?{NEAR}").json()["slots"]
    assert {s["distance_km"] for s in video} == {None}


@pytest.mark.parametrize("query, field", [
    ("sort=nearest", "near"),                     # nearest needs a position
    ("within_km=10", "near"),                     # so does a distance limit
    ("near_lat=17.4", "near"),                    # both numbers or neither
    ("near_lat=abc&near_lng=78", "near"),
    ("near_lat=95&near_lng=78", "near"),
    ("near_lat=nan&near_lng=78", "near"),
    (f"{NEAR}&within_km=0", "within_km"),
    (f"{NEAR}&within_km=501", "within_km"),
    (f"{NEAR}&within_km=far", "within_km"),
])
def test_bad_nearby_searches_get_clean_errors(web, query, field):
    r = web.get(f"services?{query}")
    assert r.status_code == 422 and field in r.json()["fields"]
