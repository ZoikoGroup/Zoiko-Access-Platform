"""The /api/v1 endpoints used by the web apps.

Each one: logged-in actor -> tenant bound -> policy decision (recorded, even when denied) ->
domain function -> JSON. Errors come out as problem+json from the middleware.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import secrets
from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from foundation import fhir, metrics, pagination, synthetic
from foundation.cell_context import bind_context, require_context, tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from foundation.idempotency import IdempotentOutcome
from foundation.idempotency import run as run_once
from foundation.lifecycles import booking_lifecycle, referral_lifecycle, referral_timeline
from foundation.mail import mail_stats
from foundation.outbox import backlog_stats
from foundation.push import available as push_available
from foundation.push import public_key as push_public_key
from foundation.timeutil import get_zone, utc_now
from modules.ai import api as ai
from modules.billing import api as billing
from modules.bookingflow import api as bookingflow
from modules.catalog import api as catalog
from modules.claim import api as claim
from modules.codemap import api as codemap
from modules.comms import api as comms
from modules.consent import api as consent
from modules.coverage import api as coverage
from modules.evidence import api as evidence
from modules.exchange import api as exchange
from modules.inquiry import api as inquiry
from modules.integration import api as integration
from modules.jurisdiction import api as jurisdiction
from modules.messaging import api as messaging
from modules.orchestration import api as orchestration
from modules.policy import api as policy
from modules.programme import api as programme
from modules.readiness import api as readiness
from modules.referral import api as referral
from modules.rights import api as rights
from modules.safety import api as safety
from modules.scheduling import api as scheduling
from modules.sponsor import api as sponsor
from modules.traceability import api as traceability
from modules.trust import api as trust
from modules.waitlist import api as waitlist
from modules.workflow import api as workflow

from . import result_checks
from .result_holds import (
    IDENTITY_CHECK,
    UNVERIFIED,
    identity_held,
    refuse_if_identity_held,
    unverified_held,
)
from .support import (
    allowed_among,
    endpoint,
    held_organizations,
    home_for,
    is_allowed,
    json_body,
    purpose_for,
    require_feature,
    require_patient_age,
    require_recent_second_step,
    require_user_fit,
    text,
)

IDEMPOTENCY_RETENTION = dt.timedelta(days=1)


def _authorize(auth: trust.Authenticated, operation: str, **kwargs: Any) -> policy.Decision:
    return policy.authorize(
        actor_public_id=auth.actor_public_id,
        operation=operation,
        purpose_code=purpose_for(auth),
        **kwargs,
    )


def _catalog_org(auth: trust.Authenticated) -> str | None:
    orgs = held_organizations(auth)
    return orgs[0] if orgs else None


def _names(auth: trust.Authenticated, refs: set[str]) -> dict[str, str]:
    """Display names for the patients THIS login may read (the policy engine decides for each).
    Anyone else's name is simply absent, and the apps then show the patient's id."""
    org = _catalog_org(auth)
    allowed = sorted(allowed_among(auth, "read:person", refs, organization_public_id=org))
    if not allowed:
        return {}
    with tenant_transaction():
        return trust.profile_summary_for(allowed)


def _add_names(
    auth: trust.Authenticated, rows: list[dict[str, Any]], key: str = "person"
) -> list[dict[str, Any]]:
    """Add `patient_name` to each row whose patient (under `key`) this login may read."""
    names = _names(auth, {str(r[key]) for r in rows if r.get(key)})
    for row in rows:
        row["patient_name"] = names.get(str(row.get(key, ""))) or None
    if any(row.get("followup_by") for row in rows):      # T-57: the clinician who took it on
        labels = trust.actor_labels()
        for row in rows:
            if row.get("followup_by"):
                row["followup_by_name"] = labels.get(row["followup_by"], "")
    return rows


def _provider_json(
    slot: dict[str, Any], labels: dict[str, str] | None, verified: set[str] | None = None
) -> dict[str, Any] | None:
    """The doctor on a time, with whether their current name has been checked by the clinic."""
    ref = slot.get("provider_ref")
    if not ref:
        return None
    names = labels if labels is not None else trust.actor_labels()
    checked = verified if verified is not None else trust.verified_providers()
    return {"id": ref, "name": names.get(ref, ""), "verified": ref in checked}


def _booking_json(
    booking: dict[str, Any],
    services: dict[str, Any],
    locations: dict[str, Any],
    orgs: dict[str, str],
    labels: dict[str, str] | None = None,
    verified: set[str] | None = None,
) -> dict[str, Any]:
    slot = booking["slot"]
    service = services.setdefault(slot["service_ref"], catalog.get_service(slot["service_ref"]))
    location = locations.setdefault(
        slot["location_ref"], catalog.get_location(slot["location_ref"])
    )
    return {
        "id": booking["public_id"],
        "status": booking["status"],
        "person": booking["person_ref"],
        "created_at": booking["created_at"],
        "service": {"id": service["public_id"], "name": service["name"], "mode": service["mode"]},
        "organization": {
            "id": slot["organization_ref"],
            "name": orgs.get(slot["organization_ref"], ""),
        },
        "location": {
            "id": location["public_id"],
            "name": location["name"],
            "address": location["address"],
            "phone": location["phone"],
        },
        "starts_at": slot["starts_at"],
        "ends_at": slot["ends_at"],
        "local_start": slot["local_start"],
        "local_zone": slot["local_zone"],
        "provider": _provider_json(slot, labels, verified),
        "rescheduled_from": booking.get("rescheduled_from_ref") or None,
        "follow_up_note": booking.get("follow_up_note_ref") or None,          # DEV-812
        "attendance": booking.get("attendance") or None,
        "cancel_reason": booking.get("cancel_reason") or None,
        "pending_change": booking.get("pending_change") or None,
        # DEV-900: the service is suspended for safety and not yet cleared: the appointment is
        # held. Never the reason (that is between the clinic and Zoiko's safety officer).
        "held": bool(booking["status"] != "cancelled" and not booking.get("attendance")
                     and service.get("listing_state") == "suspended"
                     and (service.get("safety_hold") or {}).get("held_at")
                     and not (service.get("safety_hold") or {}).get("cleared_at")),
        "late": _waiting_too_long(booking),
        "checked_in_at": booking.get("checked_in_at"),                  # DEV-901
        # DEV-895: the patient said they will be about this many minutes late, and when.
        "running_late": ({"minutes": booking["running_late_minutes"],
                          "said_at": booking.get("running_late_at")}
                         if booking.get("running_late_minutes") else None),
        # DEV-902: the doctor said they are running about this many minutes behind today.
        "clinic_delay": ({"minutes": booking["clinic_delay_minutes"],
                          "said_at": booking.get("clinic_delay_at")}
                         if booking.get("clinic_delay_minutes") else None),
        "provider_stage": booking.get("provider_stage"),
        # The standard lifecycle (GHE-14): the one vocabulary for where a booking stands.
        "lifecycle": booking_lifecycle(
            status=booking["status"], attendance=booking.get("attendance") or None,
            pending_change=booking.get("pending_change") or None,
            rescheduled_from=booking.get("rescheduled_from_ref") or None,
            provider_stage=booking.get("provider_stage")),
    }


def _waiting_too_long(booking: dict[str, Any]) -> bool:
    """A booking still waiting for confirmation after the clinic's response target."""
    if booking["status"] != "requested":
        return False
    return catalog.is_late(          # counting only the clinic's opening hours when set (DEV-367)
        booking["slot"]["organization_ref"], dt.datetime.fromisoformat(booking["created_at"]))


def _switched_off(auth: trust.Authenticated) -> list[str]:
    from .capability_gate import switched_off  # noqa: PLC0415 - capability_gate imports support

    return switched_off(auth)


@endpoint("GET", during_set_up=True, while_suspended=True)
def me(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    with tenant_transaction():
        orgs = trust.organization_names()
        roles = trust.active_roles(auth.actor_public_id)
        persons = trust.reachable_persons(auth.actor_public_id, everyone=True)   # DEV-443
        email = trust.email_status(auth.actor_public_id)
        display_name = trust.display_name_of(auth.actor_public_id)
        check = trust.name_check_states(only=auth.actor_public_id).get(
            auth.actor_public_id, {"state": "none"}
        )
    return JsonResponse(
        {
            "actor": auth.actor_public_id,
            "type": auth.actor_type,
            "tenant": auth.tenant_name,
            "cell": auth.context.cell_id,
            "purpose": purpose_for(auth),
            "persons": persons,
            "suspended": auth.restricted,          # data rights only (AT-30, DEV-603)
            "home": home_for(auth.actor_type, [r for r, _ in roles], auth.tenant_type),
            "email": email,
            "display_name": display_name,
            # Only the state and what was checked: the administrator's note stays with the clinic.
            "name_check": {
                k: check[k] for k in ("state", "basis_text", "checked_on", "reason") if k in check
            },
            "roles": [
                {"role": r, "organization": {"id": o, "name": orgs.get(o, "")}} for r, o in roles
            ],
            # Features this customer's market has not switched on (DEV-383): the apps hide them.
            "switched_off": _switched_off(auth),
        }
    )


def _service_json(s: dict[str, Any], orgs: dict[str, str]) -> dict[str, Any]:
    upcoming = scheduling.list_open_slots(s["public_id"], limit=1)
    return {
        "id": s["public_id"],
        "name": s["name"],
        "category": s["category"],
        "description": s["description"],
        "duration_minutes": s["duration_minutes"],
        "mode": s["mode"],
        "status": s["status"],
        "listing_state": s["listing_state"],
        "safety_hold": s.get("safety_hold"),        # DEV-886: suspended for safety, and cleared?
        "organization": {"id": s["organization_ref"], "name": orgs.get(s["organization_ref"], "")},
        "next_slot": upcoming[0]["starts_at"] if upcoming else None,
        "next_slot_local": upcoming[0]["local_start"] if upcoming else None,
        "next_slot_zone": upcoming[0]["local_zone"] if upcoming else None,
    }


@endpoint("GET", "POST")
def services(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    if request.method == "POST":
        return _create_service(request, auth)
    if request.GET.get("all"):
        # Staff view: includes inactive services. Needs the right to change the catalog.
        org = _catalog_org(auth)
        _authorize(auth, "write:catalog", organization_public_id=org)
        with tenant_transaction():
            orgs = trust.organization_names()
            rows = [
                s for s in catalog.list_services(active_only=False) if s["organization_ref"] == org
            ]
            waiting = waitlist.waiting_counts(org or "")
            labels = trust.actor_labels()
            return JsonResponse(
                {
                    "services": [
                        {
                            **_service_json(s, orgs),
                            "waiting": waiting.get(s["public_id"], 0),
                            "listing": {
                                "evidence_note": s["evidence_note"],
                                "requested_by": labels.get(s["requested_by_ref"], ""),
                                "reviewed_by": labels.get(s["reviewed_by_ref"], ""),
                                "you_requested": s["requested_by_ref"] == auth.actor_public_id,
                                "can_approve": "R13" in auth.roles,
                            },
                        }
                        for s in rows
                    ]
                }
            )
    _authorize(auth, "read:catalog", organization_public_id=_catalog_org(auth))
    near = _near(request)
    within = _within_km(request, near)
    with tenant_transaction():
        orgs = trust.organization_names()
        mode = request.GET.get("mode", "")
        if mode and mode not in ("in_person", "video"):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["mode"])
        sort = request.GET.get("sort", "name")
        if sort not in ("name", "soonest", "nearest"):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["sort"])
        if sort == "nearest" and near is None:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["near"])
        rows = catalog.list_services(
            query=request.GET.get("q", "")[:100],
            category=request.GET.get("category", "")[:64],
            mode=mode,
            organization_ref=request.GET.get("organization", ""),
        )
        usual = scheduling.usual_confirmation_hours()
        out = [
            {**_service_json(s, orgs), "usual_confirmation_hours": usual.get(s["organization_ref"])}
            for s in rows
        ]
        if request.GET.get("available"):
            out = [s for s in out if s["next_slot"]]  # only services with a free time
        if near is not None:
            distances = catalog.place_distances(near)
            places = scheduling.open_slot_places()
            for s in out:
                # A video visit happens wherever the patient is: it has no nearest site.
                s["nearest_place"] = (
                    None if s["mode"] == "video"
                    else _nearest_place(places.get(s["id"], set()), distances))
            if within is not None:
                # Video visits stay; an in-person service stays only if a site with a free time is
                # known to be that close (a site without a map position cannot be shown as near).
                out = [s for s in out if s["mode"] == "video" or (
                    s["nearest_place"] is not None
                    and s["nearest_place"]["distance_km"] <= within)]
        if sort == "soonest":
            # Free times first, the nearest first; services with none go last, by name.
            out.sort(key=lambda s: (s["next_slot"] is None, s["next_slot"] or "", s["name"]))
        elif sort == "nearest":
            # The closest site with a free time first; services with no known distance go last.
            out.sort(key=lambda s: (
                s["nearest_place"] is None,
                s["nearest_place"]["distance_km"] if s["nearest_place"] else 0.0, s["name"]))
        categories = catalog.list_categories()
    return JsonResponse({"services": out, "categories": categories})


def _near(request: HttpRequest) -> catalog.Position | None:
    """Where the patient is, for a nearby search (`near_lat` and `near_lng`, both or neither). It is
    used only to work out distances in this request: never stored, and request logs keep only the
    path. Rounded to 2 decimal places (about 1 km), so a precise position is never used."""
    lat, lng = request.GET.get("near_lat"), request.GET.get("near_lng")
    if lat is None and lng is None:
        return None
    try:
        values = (float(lat or ""), float(lng or ""))
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["near"]) from None
    position = catalog.clean_position(*values, field="near")
    if position is None:                   # both were given, so this cannot happen; be safe
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["near"])
    return round(position[0], 2), round(position[1], 2)


def _within_km(request: HttpRequest, near: catalog.Position | None) -> float | None:
    """The `within_km` distance limit: more than 0 and at most 500 km, and only with a position."""
    raw = request.GET.get("within_km")
    if raw is None:
        return None
    try:
        km = float(raw)
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["within_km"]) from None
    if not 0 < km <= 500:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["within_km"])
    if near is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["near"])
    return km


def _nearest_place(
    location_refs: set[str], distances: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    """The closest of these sites that has a map position, or None when none of them has one."""
    known = [(distances[ref]["distance_km"], distances[ref]["name"], ref)
             for ref in location_refs if ref in distances]
    if not known:
        return None
    km, name, ref = min(known)
    return {"id": ref, "name": name, "distance_km": km}


NEARBY_DEFAULT_KM = 10.0     # DEV-893: the patient's "care near you" map, unless they ask wider
NEARBY_MAX_PLACES = 20


@endpoint("GET")
def nearby(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The sites near the patient, for the "Care near you" map and list (DEV-893): each site with
    its map position and distance, and the services that have a free time THERE, with the first.

    The position comes in rounded to about 1 km (`_near`) and is used only for this answer: never
    stored, never logged. The patient's exact position stays on their own device; the app places
    the sites around it itself, from the site positions answered here (public listing facts: the
    clinic's own address, nothing about any patient). Only sites with a map position can be near;
    a video service has no site and is left to Find care."""
    near = _near(request)
    if near is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["near"])
    within = _within_km(request, near) or NEARBY_DEFAULT_KM
    _authorize(auth, "read:catalog", organization_public_id=_catalog_org(auth))
    with tenant_transaction():
        orgs = trust.organization_names()
        distances = catalog.place_distances(near)
        sites = {loc["public_id"]: loc for loc in catalog.list_locations()
                 if loc["public_id"] in distances
                 and distances[loc["public_id"]]["distance_km"] <= within}
        offered: dict[str, list[dict[str, Any]]] = {ref: [] for ref in sites}
        for s in catalog.list_services():
            if s["mode"] == "video":
                continue
            first_here: dict[str, dict[str, Any]] = {}
            for slot in scheduling.list_open_slots(s["public_id"], limit=200):
                if slot["location_ref"] in sites:
                    first_here.setdefault(slot["location_ref"], slot)
            for ref, slot in first_here.items():
                offered[ref].append({
                    "id": s["public_id"], "name": s["name"], "category": s["category"],
                    "duration_minutes": s["duration_minutes"],
                    "next_slot": slot["starts_at"], "next_slot_local": slot["local_start"],
                    "next_slot_zone": slot["local_zone"],
                })
    places = sorted(
        ({
            "id": ref, "name": loc["name"], "address": loc["address"], "phone": loc["phone"],
            "organization": {"id": loc["organization_ref"],
                             "name": orgs.get(loc["organization_ref"], "")},
            "latitude": loc["latitude"], "longitude": loc["longitude"],
            "distance_km": distances[ref]["distance_km"],
            "services": sorted(offered[ref], key=lambda x: (x["next_slot"], x["name"])),
        } for ref, loc in sites.items()),
        key=lambda p: (p["distance_km"], p["name"]))[:NEARBY_MAX_PLACES]
    response = JsonResponse({"within_km": within, "places": places})
    response["Cache-Control"] = "no-store"          # it answers for one place at one moment
    return response


def _body_position(body: dict[str, Any]) -> tuple[bool, catalog.Position | None]:
    """Whether the request sets a site's map position (`latitude` and `longitude`), and the
    position (None clears it). Both are refused unless both are numbers in range or both null."""
    if "latitude" not in body and "longitude" not in body:
        return False, None
    return True, catalog.clean_position(body.get("latitude"), body.get("longitude"))


def _create_service(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    body = json_body(request)
    org = text(body, "organization")
    duration = body.get("duration_minutes")
    if not isinstance(duration, int) or isinstance(duration, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["duration_minutes"])
    decision = _authorize(auth, "write:catalog", organization_public_id=org)
    with tenant_transaction():
        row = catalog.create_service(
            organization_ref=org,
            name=text(body, "name"),
            category=text(body, "category"),
            duration_minutes=duration,
            mode=text(body, "mode", False) or "in_person",
            description=text(body, "description", False),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
        out = _service_json(row, trust.organization_names())
    return JsonResponse({"service": out}, status=201)


@endpoint("GET", "POST")
def locations(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    if request.method == "POST":
        body = json_body(request)
        org = text(body, "organization")
        decision = _authorize(auth, "write:catalog", organization_public_id=org)
        _, position = _body_position(body)
        with tenant_transaction():
            row = catalog.create_location(
                organization_ref=org,
                name=text(body, "name"),
                time_zone=text(body, "time_zone"),
                address=text(body, "address", False),
                phone=text(body, "phone", False),
                position=position,
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
        return JsonResponse({"location": _location_json(row)}, status=201)
    wanted = request.GET.get("organization") or _catalog_org(auth)
    _authorize(auth, "read:catalog", organization_public_id=wanted)
    with tenant_transaction():
        rows = catalog.list_locations(organization_ref=wanted or "")
    return JsonResponse({"locations": [_location_json(r) for r in rows]})


@endpoint("POST")
def location_contact(
    request: HttpRequest, auth: trust.Authenticated, location_id: str
) -> HttpResponse:
    """Staff change how patients reach a site: its phone number, address and, when `latitude` and
    `longitude` are sent, its map position (both null clears it)."""
    _staff_only(auth)
    body = json_body(request)
    with tenant_transaction():
        current = catalog.get_location(location_id)
    decision = _authorize(auth, "write:catalog", organization_public_id=current["organization_ref"])
    change_position, position = _body_position(body)
    with tenant_transaction():
        row = catalog.update_location_contact(
            location_ref=location_id,
            phone=text(body, "phone", False),
            address=text(body, "address", False),
            change_position=change_position,
            position=position,
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"location": _location_json(row)})


def _location_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["public_id"],
        "name": row["name"],
        "address": row["address"],
        "phone": row["phone"],
        "time_zone": row["time_zone"],
        "organization": row["organization_ref"],
        "latitude": row["latitude"],
        "longitude": row["longitude"],
    }


@endpoint("POST")
def service_listing(
    request: HttpRequest, auth: trust.Authenticated, service_id: str
) -> HttpResponse:
    """Ask for a listing, review it, publish it or withdraw it (GHE-14 WF-04). A service can be
    booked only once it is published. Reviewing, publishing and withdrawing are for a clinic
    administrator, and never for the person who asked for the listing."""
    body = json_body(request)
    with tenant_transaction():
        org = catalog.get_service(service_id)["organization_ref"]
    decision = _authorize(auth, "write:catalog", organization_public_id=org)
    with tenant_transaction():
        row = catalog.change_listing(
            service_id,
            text(body, "action"),
            note=text(body, "note", False),
            actor_public_id=auth.actor_public_id,
            decision=decision,
            for_safety=body.get("for_safety", False),        # DEV-886: Zoiko's CSO must clear it
        )
        out = _service_json(row, trust.organization_names())
    return JsonResponse({"service": out})


@endpoint("POST")
def service_status(
    request: HttpRequest, auth: trust.Authenticated, service_id: str
) -> HttpResponse:
    body = json_body(request)
    with tenant_transaction():
        org = catalog.get_service(service_id)["organization_ref"]
    decision = _authorize(auth, "write:catalog", organization_public_id=org)
    with tenant_transaction():
        row = catalog.set_service_status(
            service_id,
            text(body, "status"),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
        out = _service_json(row, trust.organization_names())
    return JsonResponse({"service": out})


def _add_slots(request: HttpRequest, auth: trust.Authenticated, service_id: str) -> HttpResponse:
    body = json_body(request)
    count = body.get("count")
    step = body.get("step_minutes")
    if not isinstance(count, int) or isinstance(count, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["count"])
    if step is not None and (not isinstance(step, int) or isinstance(step, bool)):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["step_minutes"])
    days = body.get("days", 1)
    weekdays_only = body.get("weekdays_only", False)
    if not isinstance(days, int) or isinstance(days, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["days"])
    if not isinstance(weekdays_only, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["weekdays_only"])
    try:
        first = dt.datetime.fromisoformat(text(body, "first_local"))
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["first_local"]) from None
    with tenant_transaction():
        org = catalog.get_service(service_id)["organization_ref"]
    decision = _authorize(auth, "write:catalog", organization_public_id=org)
    with tenant_transaction():
        provider = text(body, "provider", False)
        if provider and not trust.privilege_allows(provider, org, service_id, first.date()):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["provider"])     # DEV-366
        made = scheduling.create_slots(
            service_ref=service_id,
            location_ref=text(body, "location"),
            first_local=first,
            count=count,
            step_minutes=step,
            provider_ref=text(body, "provider", False),
            days=days,
            weekdays_only=weekdays_only,
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"created": len(made)}, status=201)


@endpoint("POST")
def slot_withdraw(request: HttpRequest, auth: trust.Authenticated, slot_id: str) -> HttpResponse:
    """Take one free future time off the calendar. Refused if it has a booking."""
    with tenant_transaction():
        org = scheduling.get_slot(slot_id)["organization_ref"]
    decision = _authorize(auth, "write:catalog", organization_public_id=org)
    with tenant_transaction():
        scheduling.withdraw_slot(
            slot_ref=slot_id, actor_public_id=auth.actor_public_id, decision=decision
        )
    return JsonResponse({"withdrawn": True})


@endpoint("POST")
def service_slots_withdraw(
    request: HttpRequest, auth: trust.Authenticated, service_id: str
) -> HttpResponse:
    """Take free future times off the calendar for a range of days, for one doctor if given.
    `dry_run: true` only counts. Times with a booking are never touched."""
    body = json_body(request)
    dry_run = body.get("dry_run", False)
    if not isinstance(dry_run, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["dry_run"])
    try:
        first = dt.date.fromisoformat(text(body, "first_day"))
        last = dt.date.fromisoformat(text(body, "last_day"))
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["first_day", "last_day"]) from None
    with tenant_transaction():
        org = catalog.get_service(service_id)["organization_ref"]
    decision = _authorize(auth, "write:catalog", organization_public_id=org)
    with tenant_transaction():
        count = scheduling.withdraw_slots(
            service_ref=service_id,
            first_day=first,
            last_day=last,
            provider_ref=text(body, "provider", False),
            dry_run=dry_run,
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"count": count, "dry_run": dry_run})


@endpoint("GET", "POST")
def service_slots(request: HttpRequest, auth: trust.Authenticated, service_id: str) -> HttpResponse:
    if request.method == "POST":
        return _add_slots(request, auth, service_id)
    _authorize(auth, "read:catalog", organization_public_id=_catalog_org(auth))
    near = _near(request)
    with tenant_transaction():
        service = catalog.get_service(service_id)
        slots = scheduling.list_open_slots(service_id)
        names = {s["location_ref"]: catalog.get_location(s["location_ref"])["name"] for s in slots}
        people = trust.actor_labels()
        checked = trust.verified_providers()
        # How far each site is from the patient, when they shared where they are (not for video).
        distances = (catalog.place_distances(near)
                     if near is not None and service["mode"] != "video" else {})
    return JsonResponse(
        {
            "service": {
                "id": service["public_id"],
                "name": service["name"],
                "duration_minutes": service["duration_minutes"],
            },
            "slots": [
                {
                    "id": s["public_id"],
                    "starts_at": s["starts_at"],
                    "ends_at": s["ends_at"],
                    "local_start": s["local_start"],
                    "local_zone": s["local_zone"],
                    "location": names[s["location_ref"]],
                    "distance_km": distances.get(s["location_ref"], {}).get("distance_km"),
                    "provider": _provider_json(s, people, checked),
                }
                for s in slots
            ],
        }
    )


@endpoint("GET", "POST")
def bookings(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    if request.method == "POST":
        require_feature("booking")              # a new booking needs the market on (DEV-645)
        require_user_fit("booking", auth)       # and the statement's roles, specialties and ages
        return _create_booking(request, auth)
    return _list_bookings(auth)


def _list_bookings(auth: trust.Authenticated) -> HttpResponse:
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    persons = [p for p in reachable if is_allowed(auth, "read:booking", subject_ref=p)]
    seen: dict[str, dict[str, Any]] = {}
    with tenant_transaction():
        if persons:
            for b in scheduling.list_bookings(person_refs=persons):
                seen[b["public_id"]] = b
    for org in held_organizations(auth):
        if is_allowed(auth, "read:booking", organization_public_id=org):
            with tenant_transaction():
                for b in scheduling.list_bookings(organization_ref=org):
                    seen[b["public_id"]] = b
    with tenant_transaction():
        orgs = trust.organization_names()
        svc: dict[str, Any] = {}
        loc: dict[str, Any] = {}
        names = trust.actor_labels()
        checked = trust.verified_providers()
        rows = [_booking_json(b, svc, loc, orgs, names, checked) for b in seen.values()]
        stages = bookingflow.stages([r["id"] for r in rows])
    mine = {o for o in held_organizations(auth)
            if is_allowed(auth, "read:booking", organization_public_id=o)}   # staff, not patients
    with tenant_transaction():          # TC39, DEV-867: the clinic sees who needs an interpreter
        interpreters = comms.interpreters_for(
            [r["person"] for r in rows if r["organization"]["id"] in mine])
    for row in rows:
        stage = stages.get(row["id"])
        if stage:                       # the clinic sees the detail; a patient only the stage
            row["provider_stage"] = stage if row["organization"]["id"] in mine else {
                "stage": stage["stage"], "operation": ""}
        if row["organization"]["id"] in mine and row["person"] in interpreters:
            row["interpreter"] = interpreters[row["person"]]
    rows.sort(key=lambda r: r["starts_at"])
    if _support_only(auth):
        # Support (R11) reads booking metadata to help a clinic, never whose booking it is
        # (GHE-18 AT-25, DEV-885): no patient record id, name or interpreter need.
        for row in rows:
            row.update(person=None, patient_name=None)
            row.pop("interpreter", None)
        return JsonResponse({"bookings": rows})
    return JsonResponse({"bookings": _add_names(auth, rows)})


def _support_only(auth: trust.Authenticated) -> bool:
    """A platform support login (R11, perhaps also R12) holding no clinic or patient role."""
    return "R11" in auth.roles and not set(auth.roles) - {"R11", "R12"}


def _create_booking(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    body = json_body(request)
    slot_ref = text(body, "slot")
    key = request.headers.get("Idempotency-Key", "")
    with tenant_transaction():
        person = text(body, "person", required=False)
        if not person:
            mine = trust.reachable_persons(auth.actor_public_id)
            if len(mine) != 1:  # none, or several: the caller must say which
                raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["person"])
            person = mine[0]
        slot = scheduling.get_slot(slot_ref)
        # DEV-366: where the clinic enforces privileges, a time with a named doctor is bookable
        # only while that doctor holds a privilege for the service on that day.
        if slot["provider_ref"] and not trust.privilege_allows(
                slot["provider_ref"], slot["organization_ref"], slot["service_ref"],
                dt.date.fromisoformat(slot["local_start"][:10])):
            raise ZoikoError(ErrorCode.POLICY_DENIED)
    decision = _authorize(
        auth, "write:booking", organization_public_id=slot["organization_ref"], subject_ref=person
    )
    require_patient_age("booking", person)          # AT07: the patient's age (DEV-704)
    follow_up_note = text(body, "follow_up_note", required=False)
    if follow_up_note:
        with tenant_transaction():
            _check_follow_up_booking(follow_up_note, person, slot)
    with tenant_transaction():
        outcome = run_once(
            scope=f"actor:{auth.actor_public_id} POST /bookings",
            key=key,
            payload=body,
            retain_for=IDEMPOTENCY_RETENTION,
            work=lambda: {
                "booking": scheduling.book(
                    slot_ref=slot_ref,
                    person_ref=person,
                    actor_public_id=auth.actor_public_id,
                    decision=decision,
                    follow_up_note_ref=follow_up_note,
                )["public_id"]
            },
        )
        booking = scheduling.get_booking(str(outcome.result["booking"]))
        orgs = trust.organization_names()
        out = _booking_json(booking, {}, {}, orgs)
    response = JsonResponse({"booking": out}, status=200 if outcome.replayed else 201)
    response["Idempotent-Replayed"] = "true" if outcome.replayed else "false"
    return response


def _check_follow_up_booking(note_ref: str, person: str, slot: dict[str, Any]) -> None:
    """DEV-812: a booking may say it is the follow-up of a note only when that note asks this
    patient to come back to this clinic, is still open (signed, not closed), and names this
    service or none."""
    from modules.clinicalnote import api as clinicalnote

    found = clinicalnote.follow_up_summary(note_ref) if clinicalnote.enabled() else None
    if found is not None and scheduling.follow_up_booking(note_ref) is not None:
        # One follow-up, one booking (DEV-818): move the booked visit instead of booking again.
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["follow_up_note"])
    if (found is None or found["person"] != person
            or found["organization"] != slot["organization_ref"]
            or (found["service"] and found["service"] != slot["service_ref"])):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["follow_up_note"])


def _act_on_booking(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str, verb: str
) -> HttpResponse:
    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    org = booking["slot"]["organization_ref"]
    decision = _authorize(
        auth, "write:booking", organization_public_id=org, subject_ref=booking["person_ref"]
    )
    with tenant_transaction():
        if verb == "confirm":
            done = scheduling.confirm(
                booking_ref=booking_id, actor_public_id=auth.actor_public_id, decision=decision
            )
        elif verb == "keep":     # the patient takes back a cancel request (DEV-390)
            done = scheduling.keep(
                booking_ref=booking_id, actor_public_id=auth.actor_public_id, decision=decision
            )
        else:
            reason = text(json_body(request), "reason", required=False)
            done = scheduling.cancel(
                booking_ref=booking_id,
                actor_public_id=auth.actor_public_id,
                decision=decision,
                reason=reason,
            )
        out = _booking_json(done, {}, {}, trust.organization_names())
    return JsonResponse({"booking": out})


@endpoint("POST")
def booking_confirm(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    return _act_on_booking(request, auth, booking_id, "confirm")


@endpoint("POST")
def booking_cancel(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    return _act_on_booking(request, auth, booking_id, "cancel")


@endpoint("POST")
def booking_doctor(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """Reception chooses or changes the doctor of a booking that has not started (DEV-803): body
    {"doctor": <a doctor's public id>}. The booking moves to that doctor's schedule."""
    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    decision = _authorize(auth, "write:booking",
                          organization_public_id=booking["slot"]["organization_ref"],
                          subject_ref=booking["person_ref"])
    doctor = text(json_body(request), "doctor")
    with tenant_transaction():
        done = scheduling.assign_doctor(booking_ref=booking_id, provider_ref=doctor,
                                        actor_public_id=auth.actor_public_id, decision=decision)
        out = _booking_json(done, {}, {}, trust.organization_names())
    return JsonResponse({"booking": out})


@endpoint("POST")
def booking_keep(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """The patient takes back their request to cancel, before the clinic answers (DEV-390)."""
    return _act_on_booking(request, auth, booking_id, "keep")


def _ics_text(value: str) -> str:
    """Escape text for an iCalendar line (RFC 5545): backslash, semicolon, comma, line breaks."""
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r", " ")
        .replace("\n", " ")
    )


_EVENT_WORDS = {  # what the step is called, the same for everyone
    "requested": "Requested",
    "confirmed": "Confirmed",
    "cancelled": "Cancelled",
    "moved_away": "Moved to another time",
    "moved_here": "Booked as the new time",
    "attended": "Attended",
    "no_show": "Did not attend",
    "reminder_sent": "Reminder sent",
    "cancel_requested": "Cancellation asked for: waiting for the clinic",
    "change_requested": "New time asked for: waiting for the clinic",
    "change_withdrawn": "Change not made: this appointment stays",
    "doctor_assigned": "Doctor chosen by the clinic",
    "running_late": "Said they are running late",                       # DEV-895
    "running_late_off": "No longer running late",
    "checked_in": "Checked in at the front desk",                       # DEV-901
    "clinic_delay": "The doctor said they are running behind",          # DEV-902
    "clinic_delay_off": "The doctor is on time again",
}


def _who(source: str, actor: str, patient_side: bool, labels: dict[str, str]) -> str:
    """Who acted, in words the reader may see. A patient never sees which staff member acted,
    and clinic staff see the patient side only as "the patient or family", never a name."""
    if source == "system":
        return "Automatic"
    if source == "patient":
        return "You or your family" if patient_side else "The patient or family"
    return "The clinic" if patient_side else labels.get(actor, "Clinic staff")


def _history_payload(auth: trust.Authenticated, booking_id: str) -> dict[str, Any]:
    """The steps of one appointment as THIS reader may see them (checks the right to read it)."""
    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    org = booking["slot"]["organization_ref"]
    _authorize(auth, "read:booking", organization_public_id=org, subject_ref=booking["person_ref"])
    patient_side = bool(set(auth.roles) & {"R01", "R02"})
    with tenant_transaction():
        data = scheduling.booking_history(booking_id)
        labels = {} if patient_side else trust.actor_labels()
    return {
        "chain_ok": data["chain_ok"],
        "events": [
            {
                "seq": e["seq"],
                "event": e["event_type"],
                "text": _EVENT_WORDS[e["event_type"]],
                "from": e["state_from"],
                "to": e["state_to"],
                "reason": e["reason_code"],
                "who": _who(e["source"], e["actor_ref"], patient_side, labels),
                "at": e["occurred_at"],
            }
            for e in data["events"]
        ],
    }


@endpoint("GET")
def booking_history(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """Every step of an appointment, oldest first, and whether the record still checks out.
    Bookings made before the history was kept have none."""
    return JsonResponse(_history_payload(auth, booking_id))


@endpoint("GET")
def booking_intent(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """The booking intent (GHE-14 section 06): where a booking request stands in the standard
    lifecycle and, once the clinic (or its booking system) has answered, who confirmed it. Gated
    like the booking itself (the person, a guardian, or the clinic's staff). A request nobody has
    answered shows `source_confirmation` null: it is never worded as confirmed until then."""
    from modules.bookingflow import api as bookingflow

    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    org = booking["slot"]["organization_ref"]
    _authorize(auth, "read:booking", organization_public_id=org, subject_ref=booking["person_ref"])
    with tenant_transaction():
        stage = bookingflow.stages([booking_id]).get(booking_id)
    life = booking_lifecycle(
        status=booking["status"], attendance=booking.get("attendance") or None,
        pending_change=booking.get("pending_change") or None,
        rescheduled_from=booking.get("rescheduled_from_ref") or None, provider_stage=stage)
    confirmed = life["state"] in ("CONFIRMED", "SOURCE_CONFIRMED_NEW", "ATTENDED", "MISSED")
    return JsonResponse({
        "intent_id": booking["public_id"], "status": life["state"], "label": life["label"],
        "final": life["final"], "next": life["next"],
        "source_confirmation": (
            {"by": "booking_system" if stage is not None else "clinic"} if confirmed else None),
    })


@endpoint("GET")
def booking_stages(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """The stages this booking has been through, as written down when each was seen (DEV-360).
    Gated like the booking itself."""
    from modules.stages import api as stages

    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    org = booking["slot"]["organization_ref"]
    _authorize(auth, "read:booking", organization_public_id=org, subject_ref=booking["person_ref"])
    with tenant_transaction():
        stages.note_booking(booking_id)              # catches a stage no event announced
        rows = stages.steps(stages.Subject.BOOKING, booking_id)
    return JsonResponse({"stages": rows})


@endpoint("GET")
def booking_calendar(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """The appointment as a calendar file (.ics) the patient can add to any calendar app. It holds
    the service, the clinic, the place and the time: no patient name or any other personal data."""
    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    org = booking["slot"]["organization_ref"]
    _authorize(auth, "read:booking", organization_public_id=org, subject_ref=booking["person_ref"])
    if booking["status"] == "cancelled":
        raise ZoikoError(ErrorCode.NOT_FOUND)  # nothing to add to a calendar
    with tenant_transaction():
        row = _booking_json(booking, {}, {}, trust.organization_names())
    stamp = "%Y%m%dT%H%M%SZ"
    start = dt.datetime.fromisoformat(row["starts_at"]).astimezone(dt.timezone.utc)
    end = dt.datetime.fromisoformat(row["ends_at"]).astimezone(dt.timezone.utc)
    place = (row["location"]["name"] + " " + row["location"]["address"]).strip()
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Zoiko Access//Appointments//EN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{row['id']}@zoikoaccess",
        f"DTSTAMP:{utc_now().strftime(stamp)}",
        f"DTSTART:{start.strftime(stamp)}",
        f"DTEND:{end.strftime(stamp)}",
        f"SUMMARY:{_ics_text(row['service']['name'] + ' at ' + row['organization']['name'])}",
        f"LOCATION:{_ics_text(place)}",
        "STATUS:" + ("CONFIRMED" if row["status"] == "confirmed" else "TENTATIVE"),
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    response = HttpResponse("\r\n".join(lines) + "\r\n", content_type="text/calendar")
    response["Content-Disposition"] = 'attachment; filename="appointment.ics"'
    return response


@endpoint("POST")
def booking_reschedule(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """Move an appointment to another free time of the same service and organization."""
    body = json_body(request)
    new_slot = text(body, "slot")
    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    org = booking["slot"]["organization_ref"]
    decision = _authorize(
        auth, "write:booking", organization_public_id=org, subject_ref=booking["person_ref"]
    )
    with tenant_transaction():
        done = scheduling.reschedule(
            booking_ref=booking_id,
            new_slot_ref=new_slot,
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
        out = _booking_json(done, {}, {}, trust.organization_names(), trust.actor_labels())
    return JsonResponse({"booking": out})


@endpoint("POST")
def booking_attendance(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """Clinic staff record whether the patient attended a confirmed appointment."""
    body = json_body(request)
    outcome = text(body, "outcome")
    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    decision = _authorize(
        auth,
        "write:booking",
        organization_public_id=booking["slot"]["organization_ref"],
        subject_ref=booking["person_ref"],
    )
    with tenant_transaction():
        done = scheduling.mark_attendance(
            booking_ref=booking_id,
            outcome=outcome,
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
        out = _booking_json(done, {}, {}, trust.organization_names(), trust.actor_labels())
    return JsonResponse({"booking": out})


@endpoint("POST")
def booking_running_late(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """"I'm running late" (DEV-895): {minutes} of 10, 20, 30, 45 or 60, or 0 to take it back. The
    patient or a guardian says it from three hours before a confirmed appointment until an hour
    after; clinic staff may record it for a patient who phoned. The time is kept: the clinic sees it
    on its Today board and decides."""
    body = json_body(request)
    minutes = body.get("minutes")
    if not isinstance(minutes, int) or isinstance(minutes, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["minutes"])
    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    decision = _authorize(
        auth, "write:booking", organization_public_id=booking["slot"]["organization_ref"],
        subject_ref=booking["person_ref"])
    with tenant_transaction():
        done = scheduling.say_running_late(
            booking_ref=booking_id, minutes=minutes, actor_public_id=auth.actor_public_id,
            decision=decision)
        out = _booking_json(done, {}, {}, trust.organization_names(), trust.actor_labels())
    return JsonResponse({"booking": out})


@endpoint("POST")
def appointment_link_open(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Open the link in an appointment message (DEV-898): {token} gives {booking, person} once the
    signed-in patient or guardian may see that booking; anyone else is refused as for the booking
    itself. A forged or broken link is not found; a genuine one past its 14 days says `expired`."""
    token = json_body(request).get("token")
    if not isinstance(token, str) or len(token) > 120:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["token"])
    booking_id = scheduling.open_appointment_link(token)
    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    _authorize(auth, "read:booking", organization_public_id=booking["slot"]["organization_ref"],
               subject_ref=booking["person_ref"])
    response = JsonResponse({"booking": booking["public_id"], "person": booking["person_ref"]})
    response["Cache-Control"] = "no-store"
    return response


CHECK_IN_STAFF = frozenset({"R04", "R13"})       # reception and clinic administrators (DEV-901)


@endpoint("GET")
def location_check_in_code(
    request: HttpRequest, auth: trust.Authenticated, location_id: str
) -> HttpResponse:
    """Today's front-desk check-in QR for one of the clinic's places (DEV-901), for reception to
    show on a screen at the desk. The code names the place and the day only; it changes daily."""
    import segno

    with tenant_transaction():
        location = catalog.get_location(location_id)
    decision = _authorize(auth, "write:booking",
                          organization_public_id=location["organization_ref"])
    if decision.role_code not in CHECK_IN_STAFF:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    code = scheduling.desk_code(location["public_id"], location["time_zone"])
    url = f"{settings.PATIENT_APP_URL}/c/{code}"
    svg = segno.make(url, error="m").svg_inline(scale=6, border=2)
    response = JsonResponse({
        "location": location["public_id"], "name": location["name"], "url": url, "svg": svg,
        "day": scheduling.local_day(location["time_zone"]).isoformat()})
    response["Cache-Control"] = "no-store"
    return response


@endpoint("POST")
def check_in(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """"I'm here" (DEV-901): {code} from the desk QR, and {booking} when several appointments could
    be meant. Checks in the signed-in patient's (or a guardian's) confirmed appointment at that
    place, from an hour before it starts until an hour after. Not attendance: reception confirms."""
    body = json_body(request)
    code, chosen = body.get("code"), body.get("booking")
    if not isinstance(code, str) or len(code) > 80:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["code"])
    if chosen is not None and not isinstance(chosen, str):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["booking"])
    place, day = scheduling.read_desk_code(code)
    with tenant_transaction():
        location = catalog.get_location(place)          # another clinic's place: not found
        if day != scheduling.local_day(location["time_zone"]):
            raise ZoikoError(ErrorCode.NOT_FOUND, fields=["expired"])
        reachable = trust.reachable_persons(auth.actor_public_id)
    persons = [p for p in reachable if is_allowed(auth, "write:booking", subject_ref=p)]
    with tenant_transaction():
        found = scheduling.check_in_candidates(person_refs=persons, location_ref=place)
    if chosen:
        found = [b for b in found if b["public_id"] == chosen]
    if not found:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["appointment"])
    if len(found) > 1:
        with tenant_transaction():
            svc: dict[str, Any] = {}
            loc: dict[str, Any] = {}
            orgs = trust.organization_names()
            rows = [_booking_json(b, svc, loc, orgs) for b in found]
        return JsonResponse({"choose": rows})
    booking = found[0]
    decision = _authorize(
        auth, "write:booking", organization_public_id=booking["slot"]["organization_ref"],
        subject_ref=booking["person_ref"])
    with tenant_transaction():
        done = scheduling.check_in(
            booking_ref=booking["public_id"], location_ref=place,
            actor_public_id=auth.actor_public_id, decision=decision)
        out = _booking_json(done, {}, {}, trust.organization_names())
    return JsonResponse({"booking": out})


# ------------------------------------------------------------------ sign in and out
@csrf_exempt
@require_POST
def login(request: HttpRequest) -> HttpResponse:
    """Organization + login + password -> a signed token and where this person belongs.
    Every failure is the same 401, whatever the reason."""
    body = json_body(request)
    password = body.get("password")
    if not isinstance(password, str):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["password"])
    result = trust.login(
        tenant_name=text(body, "organization"),
        login=text(body, "login"),
        password=password,
        remember=body.get("remember") is True,
    )
    if result.second_step_ticket:
        # Two-step sign-in (DEV-380): the password was right, the code is still to come. No
        # session, no roles: only a 5-minute ticket for POST auth/login/second-step.
        response = JsonResponse({
            "second_step": True, "ticket": result.second_step_ticket,
            "expires_at": result.expires_at.isoformat()})
    else:
        response = JsonResponse(_login_json(result))
    response["Cache-Control"] = "no-store"
    return response


def _signed_in(result: trust.LoginResult) -> HttpResponse:
    """A session, or (two-step on) only the ticket the authenticator code is entered with."""
    if result.second_step_ticket:
        response = JsonResponse({
            "second_step": True, "ticket": result.second_step_ticket,
            "expires_at": result.expires_at.isoformat()})
    else:
        response = JsonResponse(_login_json(result))
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def auth_code(request: HttpRequest) -> HttpResponse:
    """DEV-896: a patient or guardian asks for a sign-in code by email address or phone number
    (with its country code). Always 202, whether or not anyone has that address or number."""
    trust.request_sign_in_code(json_body(request).get("contact"),
                               phone_owners=comms.logins_with_proven_phone)
    response = JsonResponse({"sent": True}, status=202)
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def auth_code_verify(request: HttpRequest) -> HttpResponse:
    """DEV-896: the code typed back. Signs in, or, when the address or number belongs to more than
    one account (two clinics, a family phone), lists them to choose from. Wrong: 401."""
    body = json_body(request)
    done = trust.verify_sign_in_code(
        body.get("contact"), body.get("code"), remember=body.get("remember") is True,
        phone_owners=comms.logins_with_proven_phone)
    if done.login is not None:
        return _signed_in(done.login)
    response = JsonResponse({"choose": [
        {"ticket": c.ticket, "clinic": c.clinic, "login": c.login} for c in done.choices]})
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def auth_code_choose(request: HttpRequest) -> HttpResponse:
    """DEV-896: the account chosen after the right code (good for 5 minutes)."""
    return _signed_in(trust.choose_code_account(json_body(request).get("ticket")))


def _login_json(result: trust.LoginResult) -> dict[str, Any]:
    return {
        "token": result.token,
        "must_set_up_two_step": result.must_set_up_two_step,
        "expires_at": result.expires_at.isoformat(),
        "remembered": result.remembered,
        "home": home_for(result.actor_type, [r for r, _, _ in result.roles], result.tenant_type),
        "actor": {"id": result.actor_public_id, "type": result.actor_type, "login": result.login},
        "tenant": {"id": result.tenant_public_id, "name": result.tenant_name},
        "roles": [{"role": r, "organization": {"id": o, "name": n}} for r, o, n in result.roles],
    }


@csrf_exempt
@require_POST
def register(request: HttpRequest) -> HttpResponse:
    """A patient asks for their own account, if the organization allows it. Always the same
    answer, "check your email", whether or not the address already has an account (GHE-06 AT-28,
    DEV-669): the sign-up is finished, and the password chosen, from the link sent to it. A
    `password` sent by an older app is not used. It answers 201, as released (2026.12.10), for
    every address alike."""
    body = json_body(request)
    trust.register_patient(tenant_name=text(body, "organization"), login=text(body, "login"))
    response = JsonResponse({"sent": True}, status=201)
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def public_inquiry(request: HttpRequest) -> HttpResponse:
    """The public website's "talk to us" form (DEV-451): no account needed. Stores the request
    in Zoiko's own space and answers with a reference for the receipt page. Limited per network
    address like sign-in; the hidden `website` field catches robots."""
    done = inquiry.submit(json_body(request))
    response = JsonResponse(done, status=201)
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_GET
def public_clinics(request: HttpRequest) -> HttpResponse:
    """Clinics where a patient may create their own account (DEV-451), for the sign-up page's
    picker: names only, the same name `auth/register` takes."""
    clinics = [{"name": t["name"], "country": t["country"]} for t in trust.list_tenants()
               if t["type"] == "provider_org" and t["status"] == "active"
               and t["self_registration"] == "true"]
    return JsonResponse({"clinics": sorted(clinics, key=lambda c: c["name"].lower())})


@csrf_exempt
@require_GET
def public_capabilities(request: HttpRequest) -> HttpResponse:
    """GHE-14 AT-34 (DEV-456): what the public website may claim. The capabilities switched on by
    signed, current country packs, by country, and all of them together. A claim on the website
    names the capability it depends on and is shown only when it is here. No customer, no person,
    no pack details."""
    plat = next((t for t in trust.list_tenants()
                 if t["type"] == "platform" and t["status"] == "active"), None)
    markets: list[dict[str, Any]] = []
    if plat is not None:
        with tenant_transaction(trust.context_for(plat["public_id"])):
            markets = jurisdiction.approved_markets()
    approved = sorted({c for m in markets for c in m["capabilities"]})
    response = JsonResponse({"approved": approved, "markets": markets})
    response["Cache-Control"] = "public, max-age=300"
    return response


@endpoint("GET")
def platform_inquiries(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Website demo and partnership requests, for Zoiko support (DEV-451).
    ?status=new|contacted|closed"""
    org = _platform_only(auth)
    _authorize(auth, "write:platform", organization_public_id=org)
    with tenant_transaction():
        items = inquiry.list_inquiries(status=request.GET.get("status") or None,
                                       actor_ref=auth.actor_public_id)
    return JsonResponse({"items": items, "kinds": list(inquiry.KINDS)})


@endpoint("POST")
def platform_inquiry_step(
    request: HttpRequest, auth: trust.Authenticated, inquiry_id: str, step: str
) -> HttpResponse:
    """Mark a website request contacted, close it, or reopen it, with a note (DEV-451)."""
    org = _platform_only(auth)
    _authorize(auth, "write:platform", organization_public_id=org)
    with tenant_transaction():
        done = inquiry.step(inquiry_id, step, note=json_body(request).get("note"),
                            actor_ref=auth.actor_public_id)
    return JsonResponse({"item": done})


@csrf_exempt
@require_GET
def openapi_document(request: HttpRequest) -> HttpResponse:
    """The OpenAPI description of this API (open to read; it holds no data)."""
    from .openapi import build_spec

    return JsonResponse(build_spec())


@csrf_exempt
@require_GET
def asyncapi_document(request: HttpRequest) -> HttpResponse:
    """The AsyncAPI description of the events Zoiko publishes (open to read; it holds no data)."""
    from foundation.event_catalog import build_asyncapi

    return JsonResponse(build_asyncapi())


@csrf_exempt
@require_GET
def providers(request: HttpRequest) -> HttpResponse:
    """Which sign-in options this server offers (so the page shows only real ones)."""
    sso = trust.sso_providers()
    google = next((p for p in sso if p["key"] == "google"), None)
    return JsonResponse({
        # `google` is kept for pages written before several providers were supported.
        "google": {"enabled": google is not None, "client_id": None},
        "sso": sso,
    })


@endpoint("POST", during_set_up=True, while_suspended=True)
def logout(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Sign out everywhere: every token this person was ever issued stops working."""
    with tenant_transaction():
        trust.revoke_sessions(auth.actor_public_id, by=auth.actor_public_id)
    return JsonResponse({"signed_out": True})



def _pack_gating_enforced() -> bool:
    """Whether features a customer's country pack has not switched on are refused (DEV-383)."""
    from . import capability_gate  # noqa: PLC0415 - capability_gate imports support

    return capability_gate.mode() == capability_gate.ENFORCE


# ------------------------------------------------------------------ staff screens
def _staff_only(auth: trust.Authenticated, *extra_areas: str) -> str | None:
    """These endpoints serve the staff console: only operations-area accounts may use them,
    whatever else the policy table would allow. Returns the organization to check against."""
    area = home_for(auth.actor_type, list(auth.roles), auth.tenant_type)
    if area not in ("operations", "platform", *extra_areas):  # platform staff see their own tenant
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return _catalog_org(auth)


def _evidence_block(auth: trust.Authenticated, org: str | None) -> dict[str, Any]:
    """Recent access decisions, audit entries and the chain check. Empty if not permitted."""
    if not is_allowed(auth, "read:evidence", organization_public_id=org):
        return {"evidence": False, "decisions": [], "events": [], "chain": None}
    with tenant_transaction():
        labels = trust.actor_labels()
        decisions = [
            {
                "at": d["at"],
                "actor": labels.get(str(d["actor"]), str(d["actor"])),
                "operation": d["operation"],
                "purpose": d["purpose"],
                "allowed": d["allowed"],
                "reason": d["reason"],
            }
            for d in policy.recent_decisions()
        ]
        events = [
            {**e, "actor": labels.get(e["actor"], e["actor"])} for e in evidence.recent_events()
        ]
        # The fast check every screen uses (DEV-414): the proven point, then only newer events.
        # The whole chain is checked daily by the worker; a failure there shows here too.
        report = evidence.verify_since_checkpoint()
        length = evidence.chain_length()
    return {
        "evidence": True,
        "decisions": decisions,
        "events": events,
        "chain": {
            "ok": report.ok,
            "checked": length,
            "problem": report.problem,
            "bad_seq": report.first_bad_seq,
        },
    }


@endpoint("GET")
def staff_dashboard(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _staff_only(auth)
    _authorize(auth, "read:analytics", organization_public_id=org)
    # results to review (DEV-165); held requests (DEV-169); held too long, for the administrator
    partner_results = partner_on_hold = partner_held_mine = partner_escalated = 0
    critical_overdue = 0            # critical results chased and still unreviewed (DEV-853)
    if org is not None and any(
        t["type"] == "platform" and t["status"] == "active" for t in trust.list_tenants()
    ):
        with tenant_transaction(_platform_context()):
            mine = exchange.clinic_counts(_my_customer(auth))
            partner_results, partner_on_hold = mine["to_review"], mine["on_hold"]
            critical_overdue = mine["critical_overdue"]
            partner_held_mine = exchange.clinic_counts(_my_customer(auth), auth.actor_public_id)[
                "on_hold_mine"
            ]
            if "R13" in auth.roles:  # the administrator's own number (DEV-303)
                partner_escalated = mine["escalated"]
    claims = None                      # only for someone who may read this clinic's claims
    if org is not None and is_allowed(auth, "read:coverage", organization_public_id=org) and any(
        t["type"] == "platform" and t["status"] == "active" for t in trust.list_tenants()
    ):
        with tenant_transaction(_platform_context()):
            claims = claim.clinic_counts(_my_customer(auth))
    with tenant_transaction():
        numbers = trust.counts()
        attention = {
            "bookings_to_confirm": scheduling.booking_counts()["requested"],
            "family_requests": trust.pending_family_count(),
            "waiting_list": sum(waitlist.waiting_counts(org or "").values()),
            "messages": 0 if org is None else messaging.unread_threads_for_staff(org),
            "referrals_to_decide": 0
            if org is None
            else sum(
                1
                for r in referral.list_referrals(destination_organization_ref=org)
                if r["state"] == "issued"
            ),
            "data_requests": 0 if org is None else rights.open_count(org),
            "workflows_without_owner": 0 if org is None else orchestration.ownerless_count(org),
            "partner_results": partner_results,
            "partner_on_hold": partner_on_hold,
            "partner_held_mine": partner_held_mine,
            "partner_hold_escalated": partner_escalated,
            "partner_critical_overdue": critical_overdue,
            # an administrator's number: webhook deliveries that gave up and need a person
            "webhooks_gave_up": integration.gave_up_count() if "R13" in auth.roles else 0,
        }
        today = (
            scheduling.today_counts(org)
            if org
            else {"confirmed": 0, "waiting": 0, "still_to_come": 0}
        )
        target = trust.response_target_hours(org) if org else settings.RESPONSE_TARGET_HOURS
        # The clinic's own "late" line, counting only its opening hours when set (DEV-367).
        cutoff = catalog.late_cutoff(org) if org else None
        late = {
            "hours": target,
            "bookings": scheduling.overdue_requests(target, organization_ref=org or "",
                                                    cutoff=cutoff),
            "messages": 0 if org is None else messaging.overdue_threads_for_staff(
                org, target, cutoff=cutoff),
            "data_requests": 0 if org is None else rights.overdue_count(
                org, target, cutoff=cutoff),
        }
        # Counts only, for the administrator (DEV-368): never a name or a list of patients.
        regions = trust.patients_by_region() if "R13" in auth.roles else None
        # DEV-380, DEV-381: handoffs nobody took, critical results nobody could deliver, and
        # whether the clinic's urgent contact is current.
        labels = trust.actor_labels()
        urgent = [{**u, "doctor": labels.get(u["orderer"], "a doctor")}
                  for u in comms.open_urgent_failures()] if org else []
        attention["handoffs_timed_out"] = workflow.handoffs.stuck_count(org) if org else 0
        from modules.careplan import api as careplan

        attention["care_tasks_overdue"] = careplan.overdue_count(org) if org else 0
        attention["urgent_unreached"] = len(urgent)
        attention["on_call_gap"] = int(bool(org) and trust.clinic_rota()["stale"])   # TC45
        urgent_contact = trust.urgent_contact_of(org) if org else None
        # AT-20, AT-29: while the market is off, what is still in this clinic's hands and who to
        # call to carry it on (the clinic's own urgent contact), counts only.
        from . import capability_gate  # noqa: PLC0415 - capability_gate imports support

        market_hold = None
        if org and "booking" in capability_gate.switched_off(auth):
            market_hold = {"capability": "booking", **scheduling.in_flight_counts(org),
                           "contact": urgent_contact}
    return JsonResponse(
        {
            "tenant": auth.tenant_name,
            "patients_by_region": regions,
            "urgent": urgent,
            "urgent_contact": urgent_contact,
            "market_hold": market_hold,
            "counts": numbers,
            "attention": attention,
            "late": late,
            "today": today,
            "claims": claims,
            **_evidence_block(auth, org),
        }
    )


def _forecast(weeks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The next weeks: what is already booked and what to expect (DEV-375). The expectation is the
    average of the last four complete weeks, never less than what is already booked. A plain
    average, stated as such: not a prediction about any patient."""
    past = [w["booked"] for w in weeks if not w["future"]][-4:]
    usual = round(sum(past) / len(past)) if past else 0
    return [{"week": w["week"], "booked": w["booked"], "expected": max(usual, w["booked"])}
            for w in weeks if w["future"]]


def _missed_rate(weeks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for w in weeks:
        if w["future"]:
            continue
        recorded = w["attended"] + w["missed"]
        out.append({"week": w["week"], "recorded": recorded, "missed": w["missed"],
                    "rate": round(100 * w["missed"] / recorded) if recorded else None})
    return out


@endpoint("GET")
def staff_forecast(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The next four weeks of appointments, the missed-visit rate of the last eight, and the
    waiting list's flow (DEV-375). Counts only."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    with tenant_transaction():
        weeks = scheduling.weekly_activity(org)
        flow = waitlist.weekly_flow(org)
    return JsonResponse({"method": "average of the last four complete weeks",
                         "ahead": _forecast(weeks), "missed": _missed_rate(weeks),
                         "waitlist": flow})


@endpoint("GET")
def platform_forecast(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The same, added up over every active clinic customer (DEV-375). Counts only."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    total: list[dict[str, Any]] = []
    waiting = 0
    for t in trust.list_tenants():
        if t["type"] != "provider_org" or t["status"] != "active":
            continue
        with tenant_transaction(trust.context_for(t["public_id"])):
            weeks = scheduling.weekly_activity(None)
            waiting += waitlist.weekly_flow(None)["waiting_now"]
        if not total:
            total = [dict(w) for w in weeks]
        else:
            for mine, theirs in zip(total, weeks, strict=True):
                for key in ("booked", "attended", "missed"):
                    mine[key] += theirs[key]
    return JsonResponse({"method": "average of the last four complete weeks",
                         "ahead": _forecast(total), "missed": _missed_rate(total),
                         "waiting_now": waiting})


@endpoint("GET")
def platform_completeness(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """What each customer still has to set up (DEV-376): a country, a signed country pack for it,
    a region and opening hours on each site, and roles that do not fit its kind (DEV-374). Names
    of customers and counts only."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    rows: list[dict[str, Any]] = []
    customers = [t for t in trust.list_tenants() if t["type"] != "platform"
                 and t["status"] == "active"]
    with tenant_transaction():
        packed = {t["public_id"]: bool(t.get("country")) and bool(
            jurisdiction.enabled_capabilities(t["country"])) for t in customers}
    for t in customers:
        with tenant_transaction(trust.context_for(t["public_id"])):
            sites = trust.site_setup()
            fits = trust.ROLES_BY_CUSTOMER_TYPE.get(t["type"])
            outside = trust.role_counts_outside(fits) if fits else 0
        missing: list[str] = []
        if not t.get("country"):
            missing.append("country")
        elif not packed[t["public_id"]]:
            missing.append("signed_pack")
        if sites["without_region"]:
            missing.append("region")
        if t["type"] == "provider_org" and sites["without_hours"]:
            missing.append("opening_hours")
        if outside:
            missing.append("roles_outside_table")
        rows.append({"id": t["public_id"], "name": t["name"], "type": t["type"],
                     "country": t.get("country") or "", "sites": sites["sites"],
                     "sites_without_region": sites["without_region"],
                     "sites_without_hours": sites["without_hours"],
                     "roles_outside_table": outside, "missing": missing})
    rows.sort(key=lambda r: (-len(r["missing"]), r["name"]))
    return JsonResponse({"customers": rows,
                         "complete": sum(1 for r in rows if not r["missing"])})


def _work_json(rows: list[dict[str, Any]], labels: dict[str, str]) -> list[dict[str, Any]]:
    return [
        {
            "id": r["public_id"],
            "kind": r["kind"],
            "label": r["label"],
            "subject": r["subject_ref"],
            "created_at": r["created_at"],
            "due_at": r["due_at"],
            "status": r["status"],
            "closed_at": r["closed_at"],
            "overdue": r["overdue"],
            "assigned_to": r["assigned_to_ref"],
            "assigned_to_name": labels.get(r["assigned_to_ref"], "")
            if r["assigned_to_ref"]
            else "",
        }
        for r in rows
    ]


@endpoint("GET")
def staff_work(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The clinic's open work, the one due first at the top. `?mine=1` or `?unassigned=1` narrows
    it. `?closed=<days>` (1 to 30) lists work closed in that many days instead, newest first. Kinds
    of work and times only: nothing about the patient."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    if "closed" in request.GET:
        try:
            days = int(request.GET["closed"])
        except ValueError:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["closed"]) from None
        if not 1 <= days <= workflow.MAX_CLOSED_DAYS:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["closed"])
        with tenant_transaction():
            closed = workflow.list_closed(org, days)
            labels = trust.actor_labels()
        return JsonResponse(
            {"me": auth.actor_public_id, "closed_days": days, "items": _work_json(closed, labels)}
        )
    with tenant_transaction():
        rows = workflow.list_items(
            org,
            assigned_to_ref=auth.actor_public_id if request.GET.get("mine") else "",
            unassigned=bool(request.GET.get("unassigned")),
        )
        labels = trust.actor_labels()
        appointments = _appointments_to_tell(rows)
    items = _work_json(rows, labels)
    for item in items:
        if item["id"] in appointments:
            item["appointment"] = appointments[item["id"]]
    return JsonResponse({"me": auth.actor_public_id, "items": items})


def _appointments_to_tell(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """For "cancel it in the booking system" work: which appointment, by time, service and the
    system's own reference. Never who it was for. Call inside the tenant's transaction."""
    from modules.connector import api as connector

    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["kind"] != "tell_cancelled":
            continue
        op = connector.get_operation(r["subject_ref"])
        slot = scheduling.get_booking(op["subject_ref"])["slot"]
        # The system was asked to cancel it and did not (DEV-615).
        asked = bool(op["retracts"])
        out[r["public_id"]] = {
            "when": slot["local_start"], "zone": slot["local_zone"],
            "service": catalog.get_service(slot["service_ref"])["name"],
            "partner_ref": op["partner_ref"], "asked": asked}
    return out


@endpoint("POST")
def staff_work_partner_told(request: HttpRequest, auth: trust.Authenticated, item_id: str
                            ) -> HttpResponse:
    """Reception or an administrator has cancelled the appointment in the booking system."""
    org = _staff_only(auth)
    if org is None or not set(auth.roles) & {"R04", "R13"}:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    with tenant_transaction():
        done = workflow.partner_told(item_id, org, auth.actor_public_id)
        labels = trust.actor_labels()
    return JsonResponse({"item": _work_json([done], labels)[0]})





def _work_action(auth: trust.Authenticated, item_id: str, verb: str) -> HttpResponse:
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    act = workflow.claim if verb == "claim" else workflow.release
    with tenant_transaction():
        done = act(item_id, org, auth.actor_public_id)
        labels = trust.actor_labels()
    return JsonResponse({"item": _work_json([done], labels)[0]})


@endpoint("POST")
def staff_work_claim(request: HttpRequest, auth: trust.Authenticated, item_id: str) -> HttpResponse:
    return _work_action(auth, item_id, "claim")


@endpoint("POST")
def staff_work_release(
    request: HttpRequest, auth: trust.Authenticated, item_id: str
) -> HttpResponse:
    return _work_action(auth, item_id, "release")


_WORK_WORDS = {
    "opened": "Work arrived",
    "claimed": "Taken",
    "released": "Given back",
    "done": "Done",
    "cancelled": "No longer needed",
}


@endpoint("GET")
def staff_work_history(
    request: HttpRequest, auth: trust.Authenticated, item_id: str
) -> HttpResponse:
    """Every step of one work item of this clinic, oldest first, and whether the record still
    checks out. Kinds of work and who acted: nothing about a patient."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    with tenant_transaction():
        data = workflow.item_history(item_id, org)
        labels = trust.actor_labels()
    return JsonResponse(
        {
            "chain_ok": data["chain_ok"],
            "status": data["status"],
            "events": [
                {
                    "seq": e["seq"],
                    "event": e["event_type"],
                    "text": _WORK_WORDS[e["event_type"]],
                    "who": (
                        "Automatic"
                        if e["actor_ref"] == "system"
                        else "The patient or family"
                        if e["actor_ref"] == "patient"
                        else labels.get(e["actor_ref"], "Clinic staff")
                    ),
                    "at": e["occurred_at"],
                }
                for e in data["events"]
            ],
        }
    )


DIRECTORY_DISCLAIMER = (
    "A listing is not proof of a current licence, the quality of care, or that a time is still "
    "free. Each doctor's name check says who checked it and when; times are the clinic's own "
    "calendar as of the moment shown."
)
DIRECTORY_LIMIT = 100


@endpoint("GET")
def directory_doctors(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The provider directory: the doctors patients can book with, with what is known about each.

    Every claim says where it comes from and when: the name check (who it was checked against and
    on what day), the services and places (the clinic's own listing), the booking method (the
    clinic confirms, or its booking system does) and how fresh the times are. Only doctors with a
    free future time are listed. `q` matches a doctor, service or place name; `service` and
    `organization` narrow by id."""
    from modules.bookingflow import api as bookingflow

    org = _catalog_org(auth)
    _authorize(auth, "read:catalog", organization_public_id=org)
    needle = request.GET.get("q", "").strip().lower()
    want_service = request.GET.get("service", "").strip()
    want_org = request.GET.get("organization", "").strip()
    if len(needle) > 100 or len(want_service) > 40 or len(want_org) > 40:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["q"])
    now = utc_now()
    with tenant_transaction():
        slots = scheduling.open_slots_with_doctor()
        labels = trust.actor_labels()
        checks = trust.name_check_states()
        held = trust.patient_qualifications()
        orgs = trust.organization_names()
        services = {s["public_id"]: s for s in catalog.list_services(active_only=True)}
        places = {p["public_id"]: p for p in catalog.list_locations()}
        by_org: dict[str, bool] = {}
        found: dict[str, dict[str, Any]] = {}
        for slot in slots:
            service = services.get(slot["service_ref"])
            place = places.get(slot["location_ref"])
            if service is None or place is None or not catalog.is_offered(service):
                continue
            if want_service and slot["service_ref"] != want_service:
                continue
            if want_org and slot["organization_ref"] != want_org:
                continue
            row = found.setdefault(slot["provider_ref"], {
                "id": slot["provider_ref"], "name": labels.get(slot["provider_ref"], ""),
                "organization": {"id": slot["organization_ref"],
                                 "name": orgs.get(slot["organization_ref"], "")},
                "services": {}, "places": {}, "free_times": 0, "next_free": None})
            row["services"][service["public_id"]] = {
                "id": service["public_id"], "name": service["name"]}
            row["places"][place["public_id"]] = {
                "id": place["public_id"], "name": place["name"], "address": place["address"],
                "phone": place["phone"]}
            row["free_times"] += 1
            if row["next_free"] is None:                       # slots arrive soonest first
                row["next_free"] = {"local_start": slot["local_start"],
                                    "zone": slot["local_zone"], "service": service["name"]}
        for row in found.values():
            org_ref = row["organization"]["id"]
            if org_ref not in by_org:
                by_org[org_ref] = bookingflow.partner_decides(org_ref)
            row["booking_method"] = "booking_system" if by_org[org_ref] else "clinic"
    out = []
    for ref, row in found.items():
        check = checks.get(ref, {"state": "none"})
        row["verified"] = check["state"] == "verified"
        # Only what a patient may know: who checked and when, never the reviewer's note.
        row["name_check"] = (
            {"state": "verified", "basis": check["basis_text"], "checked_on": check["checked_on"]}
            if row["verified"] else {"state": "none"})
        row["qualifications"] = held.get(ref, [])           # checked and unexpired only
        row["services"] = sorted(row["services"].values(), key=lambda s: s["name"])
        row["places"] = sorted(row["places"].values(), key=lambda p: p["name"])
        haystack = " ".join(
            [row["name"], row["organization"]["name"]] + [s["name"] for s in row["services"]]
            + [p["name"] for p in row["places"]]).lower()
        if needle and needle not in haystack:
            continue
        out.append(row)
    out.sort(key=lambda r: (not r["verified"], r["next_free"]["local_start"], r["name"]))
    return JsonResponse({
        "doctors": out[:DIRECTORY_LIMIT],
        "availability": {"as_of": now.isoformat(), "source": "the clinic's own calendar"},
        "disclaimer": DIRECTORY_DISCLAIMER,
    })


@endpoint("GET")
def staff_providers(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The clinic's doctors with their load for the next 14 days. Numbers and times only."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    with tenant_transaction():
        refs = trust.clinicians_at(org)
        labels = trust.actor_labels()
        load = scheduling.provider_load(org, refs)
        checks = trust.name_check_states()
    return JsonResponse(
        {
            "days": 14,
            "can_manage": "R13" in auth.roles,
            "bases": trust.NAME_CHECK_BASES,
            "providers": [
                {
                    "id": ref,
                    "name": labels.get(ref, ""),
                    "name_check": checks.get(ref, {"state": "none"}),
                    **load[ref],
                }
                for ref in refs
            ],
        }
    )


def _name_check_admin(auth: trust.Authenticated) -> str:
    """TEMPORARY RULE (DEV-095): one organization administrator (R13) may verify or withdraw the
    name check of a doctor at their own organization. Open question 25 (backlog B7)."""
    org = _staff_only(auth)
    if org is None or "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("POST")
def staff_provider_verify(
    request: HttpRequest, auth: trust.Authenticated, provider_id: str
) -> HttpResponse:
    org = _name_check_admin(auth)
    body = json_body(request)
    with tenant_transaction():
        done = trust.verify_name(
            provider_id,
            by_ref=auth.actor_public_id,
            organization_ref=org,
            basis=text(body, "basis"),
            note=text(body, "note", False),
        )
    return JsonResponse({"name_check": done})


@endpoint("POST")
def staff_provider_unverify(
    request: HttpRequest, auth: trust.Authenticated, provider_id: str
) -> HttpResponse:
    org = _name_check_admin(auth)
    body = json_body(request)
    with tenant_transaction():
        done = trust.withdraw_check(
            provider_id,
            by_ref=auth.actor_public_id,
            organization_ref=org,
            reason=text(body, "reason"),
        )
    return JsonResponse({"name_check": done})


# ------------------------------------------------------------------ qualifications (DEV-357)
def _named_privileges(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add each service's name. Call inside a tenant transaction."""
    names = {s["public_id"]: s["name"] for s in catalog.list_services(active_only=False)}
    return [{**r, "service_name": names.get(r["service"], "A removed service")} for r in rows]


def _new_qualification(body: dict[str, Any]) -> dict[str, Any]:
    return {k: body.get(k) for k in (
        "kind", "title", "issuer", "reference", "obtained_on", "expires_on", "area")}


@endpoint("GET", "POST")
def clinician_qualifications(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """My own qualifications and what my clinics let me do. POST writes one down, unchecked."""
    _clinician_only(auth)
    me = auth.actor_public_id
    status = 200
    if request.method == "POST":
        body = json_body(request)
        with tenant_transaction():
            trust.add_qualification(me, by_ref=me, **_new_qualification(body))
        status = 201
    with tenant_transaction():
        org = _clinic_org(auth)
        found = {"qualifications": trust.qualifications_for(me),
                 # AT11: this clinic enforces credentials and the doctor has none in force here
                 "blocked": org is not None and trust.registration_lapsed(me, org),
                 "privileges": _named_privileges(trust.privileges_for(me)),
                 "registration_in_force": trust.registration_in_force(me),
                 "registration_expires_soon": trust.registration_expiring(me)}
    return JsonResponse(found, status=status)


def _doctor_here(auth: trust.Authenticated, provider_id: str) -> str:
    """The clinic, after checking this login is its staff and the doctor works there."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    with tenant_transaction():
        if provider_id not in trust.clinicians_at(org):
            raise ZoikoError(ErrorCode.NOT_FOUND)
    return org


@endpoint("GET", "POST")
def staff_provider_qualifications(
    request: HttpRequest, auth: trust.Authenticated, provider_id: str
) -> HttpResponse:
    """One doctor's qualifications and this clinic's privileges for them. POST (administrator
    only) writes a qualification down for them, unchecked."""
    org = _doctor_here(auth, provider_id)
    status = 200
    if request.method == "POST":
        _name_check_admin(auth)
        body = json_body(request)
        with tenant_transaction():
            trust.add_qualification(
                provider_id, by_ref=auth.actor_public_id, organization_ref=org,
                **_new_qualification(body))
        status = 201
    with tenant_transaction():
        services = [{"id": s["public_id"], "name": s["name"]}
                    for s in catalog.list_services(active_only=False, organization_ref=org)]
        found = {
            "qualifications": trust.qualifications_for(provider_id),
            "privileges": _named_privileges(trust.privileges_for(provider_id, org)),
            "services": services, "can_manage": "R13" in auth.roles,
        }
    return JsonResponse(found, status=status)


@endpoint("POST")
def staff_provider_qualification_step(
    request: HttpRequest, auth: trust.Authenticated, provider_id: str, qualification_id: str,
    step: str,
) -> HttpResponse:
    """verify {note: what was checked} or withdraw {note: why}. The clinic administrator."""
    org = _name_check_admin(auth)
    body = json_body(request)
    with tenant_transaction():
        done = trust.decide_qualification(
            provider_id, qualification_id, step, text=body.get("note"),
            by_ref=auth.actor_public_id, organization_ref=org)
    return JsonResponse({"qualification": done})


@endpoint("POST")
def staff_provider_privileges(
    request: HttpRequest, auth: trust.Authenticated, provider_id: str
) -> HttpResponse:
    """{service, valid_from?, valid_until?, note?}: this clinic allows the doctor to do one of
    its services. The clinic administrator."""
    org = _name_check_admin(auth)
    body = json_body(request)
    service = text(body, "service")
    with tenant_transaction():
        if catalog.get_service(service)["organization_ref"] != org:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        trust.grant_privilege(
            provider_id, organization_ref=org, service_ref=service,
            valid_from=body.get("valid_from"), valid_until=body.get("valid_until"),
            note=body.get("note"), by_ref=auth.actor_public_id)
        rows = _named_privileges(trust.privileges_for(provider_id, org))
    return JsonResponse({"privileges": rows}, status=201)


@endpoint("POST")
def staff_provider_privilege_withdraw(
    request: HttpRequest, auth: trust.Authenticated, provider_id: str, privilege_id: str
) -> HttpResponse:
    org = _name_check_admin(auth)
    body = json_body(request)
    with tenant_transaction():
        trust.withdraw_privilege(
            provider_id, privilege_id, organization_ref=org, reason=body.get("reason"),
            by_ref=auth.actor_public_id)
        rows = _named_privileges(trust.privileges_for(provider_id, org))
    return JsonResponse({"privileges": rows})


@endpoint("GET", "POST")
def staff_settings(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The rules this deployment runs by (read only), and how many people would get the daily
    late-work email, so staff can see when nobody would. Numbers only: no addresses."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    if request.method == "POST":
        # Only the clinic's administrator sets its own response target (1 to 168 hours, or null
        # to go back to the service default).
        if "R13" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "write:staff", organization_public_id=org)
        sent = json_body(request)
        with tenant_transaction():
            # The clinic's own waiting-list offer window (DEV-366), and/or its response target.
            if "waitlist_offer_hours" in sent:
                waitlist.set_offer_hours(
                    org, sent["waitlist_offer_hours"], by=auth.actor_public_id)
            # The clinic's weekly summary email to its administrators (DEV-392).
            if "weekly_report" in sent:
                comms.set_weekly_report(org, sent["weekly_report"], by=auth.actor_public_id)
            if "region" in sent:
                trust.set_region(org, sent["region"], by=auth.actor_public_id)
            if "nation" in sent:
                # The UK nation the site is in: a registration limited to a nation counts only
                # there (DEV-884).
                trust.set_nation(org, sent["nation"], by=auth.actor_public_id)
            if "urgent_contact" in sent:
                trust.confirm_urgent_contact(org, sent["urgent_contact"], by=auth.actor_public_id)
            if "privileges_enforced" in sent:
                if "R13" not in auth.roles:
                    raise ZoikoError(ErrorCode.POLICY_DENIED)
                trust.set_privileges_enforced(org, sent["privileges_enforced"],
                                              by_ref=auth.actor_public_id)
            if "hours" in sent or not {"waitlist_offer_hours", "weekly_report", "region",
                                       "nation", "privileges_enforced", "urgent_contact"
                                       } & set(sent):
                trust.set_response_target(org, sent.get("hours"), by=auth.actor_public_id)
    with tenant_transaction():
        recipients = len(trust.verified_emails_for_role(org, "R04"))
        target = trust.response_target_hours(org)
        offer_hours = waitlist.offer_hours_for(org)
        weekly = comms.weekly_report_enabled(org)
        admins = len(trust.verified_emails_for_role(org, "R13"))
        region = trust.region_of(org)
        nation = trust.nation_of(org)
        urgent_contact = trust.urgent_contact_of(org)
        enforced_privileges = trust.privileges_enforced(org)
    market = {"enforced": _pack_gating_enforced(),
              "country": trust.tenant_country(auth.context.tenant_id),
              "on": sorted(_enabled_capabilities(auth)),
              "all": list(jurisdiction.CAPABILITIES)}
    return JsonResponse(
        {
            "region": region,
            "nation": nation,
            "nations": [{"code": n.value, "name": n.label} for n in trust.Nation],
            "urgent_contact": urgent_contact,
            "privileges_enforced": enforced_privileges,
            "market": market,
            "response_target_hours": target,
            "response_target_default": settings.RESPONSE_TARGET_HOURS,
            "can_set_target": "R13" in auth.roles,
            "reminder_lead_hours": settings.REMINDER_LEAD_HOURS,
            "waitlist_offer_hours": offer_hours,
            "waitlist_offer_default": settings.WAITLIST_OFFER_HOURS,
            "late_email_recipients": recipients,
            "weekly_report": weekly,
            "weekly_report_recipients": admins,
        }
    )


@endpoint("GET", "POST")
def staff_business_hours(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the clinic's working days and opening times (or null when not set), and the clock they
    are read on. POST {"business_hours": {...} | null}: set or clear them (the clinic administrator
    only). Every late flag, work-queue deadline and late count then counts only open hours
    (DEV-367, from the maruthi branch)."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    if request.method == "POST":
        if "R13" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "write:staff", organization_public_id=org)
        body = json_body(request)
        if "business_hours" not in body and "quiet_hours" not in body and (
                "urgent_channels" not in body):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["business_hours"])
        with tenant_transaction():
            if "business_hours" in body:
                trust.set_business_hours(org, body["business_hours"], by=auth.actor_public_id)
            if "quiet_hours" in body:           # GHE-16 TC30: the clinic's own quiet hours
                trust.set_clinic_quiet_hours(org, body["quiet_hours"], by=auth.actor_public_id)
            if "urgent_channels" in body:       # GHE-13 T-59: what counts for an urgent alert
                trust.set_urgent_channels(org, body["urgent_channels"], by=auth.actor_public_id)
    with tenant_transaction():
        current = trust.business_hours_of(org)
        zone = catalog.organization_zone(org)
        quiet = trust.clinic_quiet_hours_of(org)
        urgent = trust.urgent_channels_of(org)
        country_quiet = jurisdiction.customer_quiet_hours(auth.context.tenant_id)
    return JsonResponse({
        "business_hours": current, "zone": zone["zone"], "zone_source": zone["source"],
        "quiet_hours": quiet, "country_quiet_hours": country_quiet, "urgent_channels": urgent,
        "can_set": "R13" in auth.roles})


@endpoint("GET")
def staff_compliance(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _staff_only(auth)
    _authorize(auth, "read:evidence", organization_public_id=org)
    with tenant_transaction():
        labels = trust.actor_labels()
        summary = policy.denial_summary()
    summary["by_person"] = [
        {**p, "actor": labels.get(str(p["actor"]), str(p["actor"]))} for p in summary["by_person"]
    ]
    return JsonResponse({**_evidence_block(auth, org), "refused": summary})


def _audit_day(request: HttpRequest, key: str, *, end: bool = False) -> dt.datetime | None:
    raw = request.GET.get(key, "")
    if not raw:
        return None
    try:
        day = dt.date.fromisoformat(raw[:10])
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[key]) from None
    start = dt.datetime.combine(day, dt.time.min, tzinfo=dt.timezone.utc)
    return start + dt.timedelta(days=1) if end else start      # "until" includes that whole day


@endpoint("GET")
def staff_audit(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The whole audit trail of this customer, newest first, searched by who, what, result,
    record and day, a page at a time (DEV-445). Needs the evidence right. Looking is recorded."""
    org = _staff_only(auth)
    _authorize(auth, "read:evidence", organization_public_id=org)
    q = request.GET
    before = q.get("before", "")
    if before and not before.isdigit():
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["before"])
    since, until = _audit_day(request, "since"), _audit_day(request, "until", end=True)
    with tenant_transaction():
        try:
            found = evidence.search_events(
                actor=q.get("actor", "")[:64], action=q.get("action", "")[:100],
                outcome=q.get("outcome", ""), object_ref=q.get("object", "")[:64],
                since=since, until=until, before_seq=int(before) if before else None)
        except ValueError as bad:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[str(bad)]) from None
        labels = trust.actor_labels()
        families = evidence.action_families()
        if not before:                       # one record per search, not per page
            evidence.record(actor_ref=auth.actor_public_id, action="evidence.audit_searched",
                            object_type="audit", object_ref="search",
                            outcome=evidence.AuditOutcome.ALLOWED)
    for row in found["events"]:
        row["actor_label"] = labels.get(row["actor"], row["actor"])
    return JsonResponse({**found, "next": str(found["next"]) if found["next"] else None,
                         "families": families})


@endpoint("GET")
def staff_audit_event(request: HttpRequest, auth: trust.Authenticated, seq: int) -> HttpResponse:
    """One audit entry with everything stored on it and whether its seal still holds."""
    org = _staff_only(auth)
    _authorize(auth, "read:evidence", organization_public_id=org)
    with tenant_transaction():
        event = evidence.event_detail(seq)
        if event is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        event["actor_label"] = trust.actor_labels().get(event["actor"], event["actor"])
        evidence.record(actor_ref=auth.actor_public_id, action="evidence.audit_entry_viewed",
                        object_type="audit", object_ref=str(seq),
                        outcome=evidence.AuditOutcome.ALLOWED)
    return JsonResponse({"event": event})


@endpoint("GET", "POST")
def staff_on_call(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The clinic's on-call rota (TC45). POST {owner, starts_at, ends_at} adds a shift; the
    clinic's administrator only."""
    org = _staff_only(auth)
    if request.method == "POST":
        _authorize(auth, "write:staff", organization_public_id=org)
        body = json_body(request)
        with tenant_transaction():
            shift = trust.add_clinic_shift(
                owner_ref=text(body, "owner"), starts_at=body.get("starts_at"),
                ends_at=body.get("ends_at"), actor_ref=auth.actor_public_id)
        return JsonResponse({"shift": shift}, status=201)
    _authorize(auth, "read:directory", organization_public_id=org)
    with tenant_transaction():
        rota = trust.clinic_rota()
        people = [{"id": k, "name": v} for k, v in trust.clinic_people().items()]
    return JsonResponse({**rota, "people": people, "can_manage": "R13" in auth.roles})


@endpoint("POST")
def staff_on_call_end(
    request: HttpRequest, auth: trust.Authenticated, shift_id: str
) -> HttpResponse:
    """End a shift now, or take a coming one off the rota."""
    org = _staff_only(auth)
    _authorize(auth, "write:staff", organization_public_id=org)
    with tenant_transaction():
        shift = trust.end_on_call_shift(shift_ref=shift_id, actor_ref=auth.actor_public_id)
    return JsonResponse({"shift": shift})


@endpoint("GET")
def staff_directory(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _staff_only(auth)
    _authorize(auth, "read:directory", organization_public_id=org)
    with tenant_transaction():
        data = trust.staff_directory()
    # Only a hint for the screen (whether to show the buttons). The server enforces every change.
    data["can_manage"] = "R13" in auth.roles
    data["me"] = auth.actor_public_id
    with tenant_transaction():
        here = trust.roles_allowed_here()
    # What each role may do, from the same rules the server decides with (DEV-444).
    data["grantable_roles"] = [
        {"code": code, "label": label.removeprefix("a ").removeprefix("an "),
         "login_kind": kind, "can": policy.role_capabilities(code)}
        for code, (kind, label) in trust.INVITABLE_ROLES.items() if code in here
    ]
    return JsonResponse(data)


@endpoint("POST")
def staff_member_role_add(
    request: HttpRequest, auth: trust.Authenticated, member_id: str
) -> HttpResponse:
    """An administrator gives a team member one more role here (DEV-444)."""
    body = json_body(request)
    org = _staff_only(auth)
    decision = _authorize(auth, "write:staff", organization_public_id=org)
    require_recent_second_step(auth)
    with tenant_transaction():
        done = trust.add_member_role(
            member_id, text(body, "role"), organization_public_id=str(org),
            actor_public_id=auth.actor_public_id, decision=decision)
    return JsonResponse({"member": done}, status=201)


@endpoint("POST")
def staff_member_role_end(
    request: HttpRequest, auth: trust.Authenticated, member_id: str, role_code: str
) -> HttpResponse:
    """An administrator ends one of a team member's roles here, with a reason (DEV-444)."""
    body = json_body(request)
    org = _staff_only(auth)
    decision = _authorize(auth, "write:staff", organization_public_id=org)
    require_recent_second_step(auth)
    with tenant_transaction():
        done = trust.end_member_role(
            member_id, role_code, reason=str(body.get("reason") or ""),
            organization_public_id=str(org), actor_public_id=auth.actor_public_id,
            decision=decision)
    return JsonResponse({"member": done})


@endpoint("GET")
def staff_patients(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    _authorize(auth, "read:person", organization_public_id=_staff_only(auth))
    with tenant_transaction():
        registry = trust.patient_registry()
    _add_names(auth, registry["patients"], "id")
    return JsonResponse(registry)


@endpoint("GET")
def staff_reports(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Operational numbers for this organization over the last 7 to 90 days. Counts only: no
    patient, name or message is identified. Needs the analytics right."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    try:
        days = int(request.GET.get("days", "30"))
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["days"]) from None
    if not 7 <= days <= 90:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["days"])
    with tenant_transaction():
        clock = catalog.organization_zone(org)
    # Days run midnight to midnight on the clinic's own clock (UTC when it has no single one).
    zone = get_zone(clock["zone"])
    today = utc_now().astimezone(zone).date()
    midnight = dt.time.min
    since = dt.datetime.combine(today - dt.timedelta(days=days - 1), midnight, tzinfo=zone)
    until = dt.datetime.combine(today + dt.timedelta(days=1), midnight, tzinfo=zone)
    since, until = since.astimezone(dt.timezone.utc), until.astimezone(dt.timezone.utc)
    with tenant_transaction():
        bookings = scheduling.report(org, since, until, clock["zone"])
        people = trust.actor_labels()
        names = {s["public_id"]: s["name"] for s in catalog.list_services(active_only=False)}
        out = {
            "days": days,
            "from": since.astimezone(zone).date().isoformat(),
            "to": (until - dt.timedelta(seconds=1)).astimezone(zone).date().isoformat(),
            "zone": clock["zone"],
            "zone_source": clock["source"],
            "bookings": {
                **bookings,
                "busiest_services": [
                    {"name": names.get(b["service_ref"], "A service"), "count": b["count"]}
                    for b in bookings["busiest_services"]
                ],
                "by_doctor": [
                    {
                        **d,
                        "name": people.get(d["provider_ref"], "A doctor")
                        if d["provider_ref"]
                        else "No doctor chosen",
                    }
                    for d in bookings["by_doctor"]
                ],
            },
            "forecast": scheduling.forecast_week(org),
            "referrals": referral.report(org, since, until),
            "waiting_list": waitlist.report(org, since, until),
            "messages": messaging.report(org, since, until),
        }
    # Approved measures only, small numbers suppressed, the run recorded (DEV-389).
    from .report_measures import measured

    return JsonResponse(measured(auth, org, out))


# ------------------------------------------------------------------ platform console (Zoiko staff)
def _platform_only(auth: trust.Authenticated) -> str | None:
    """Only Zoiko's own staff: an account in a tenant of type `platform` (customers cannot create
    one) holding R11 or R12. The policy engine is asked as well; all three must agree."""
    if auth.tenant_type != "platform":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if not set(auth.roles) & {"R11", "R12"}:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return _catalog_org(auth)


@endpoint("GET")
def platform_delivery_attempts(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Regional support's view of delivery attempts across every customer in this region (GHE-13
    T-54, DEV-328): per customer, counts by state and the attempts not yet delivered, STATUS ONLY:
    never a message, its fingerprint, the receiving address or a person. Only Zoiko's own staff
    (R11, R12). Each look is recorded in the platform's audit chain."""
    from modules.integration import api as integration

    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    tenants = [t for t in trust.list_tenants() if t["type"] != "platform"]
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action="platform.delivery_attempts_viewed",
            object_type="platform",
            object_ref="delivery_attempts",
            outcome=evidence.AuditOutcome.ALLOWED,
            details={"tenants": len(tenants)},
        )
    out = []
    for t in tenants:
        with tenant_transaction(trust.context_for(t["public_id"])):
            seen = integration.support_attempts()
        if any(seen["counts"].values()) or seen["fhir_held"]:
            out.append({"id": t["public_id"], "name": t["name"], "status": t["status"], **seen})
    out.sort(key=lambda r: (-r["counts"].get("dead_letter", 0), -r["counts"].get("retrying", 0),
                            r["name"]))
    return JsonResponse({"customers": out})


@endpoint("GET")
def platform_overview(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """One row per customer tenant with AGGREGATE numbers only: no patient rows, names or emails.
    Each view is recorded in the platform tenant's own audit chain."""
    from .capability_gate import all_capabilities
    from .capability_gate import mode as gating_mode

    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    tenants = trust.list_tenants()
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action="platform.overview",
            object_type="platform",
            object_ref="overview",
            outcome=evidence.AuditOutcome.ALLOWED,
            details={"tenants": len(tenants)},
        )
    all_caps = all_capabilities()
    with tenant_transaction():
        incidents = [i for i in trust.list_incidents() if i["status"] == "open"]
        waiting = [s for s in trust.list_changes() if s["status"] == "pending"]
        latest = trust.list_releases(limit=1)
        hazard_gaps = safety.trace()["gaps"]
        caps_by_country = {
            c: jurisdiction.enabled_capabilities(c)
            for c in {t["country"] for t in tenants if t.get("country")}
        }
    platform_work = {
        "open_incidents": len(incidents),
        # Open incidents that are SEV-0 or SEV-1 (the key keeps its older name "high").
        "high_incidents": sum(1 for i in incidents if i["severity"] in ("sev0", "sev1")),
        "suspensions_waiting": len(waiting),
        "missing_control_tests": hazard_gaps["tests_missing"],
        "unverified_controls": hazard_gaps["controls_waiting"],
        "latest_release": (
            {"version": latest[0]["version"], "released_on": latest[0]["released_on"]}
            if latest
            else None
        ),
    }
    now = utc_now()
    since = now - dt.timedelta(hours=24)
    rows: list[dict[str, Any]] = []
    for t in tenants:
        on = (
            caps_by_country.get(t["country"], frozenset()) & all_caps
            if t["type"] != "platform" and t.get("country")
            else frozenset()
        )
        caps = (
            {"on": sorted(on), "off": sorted(all_caps - on)}
            if t["type"] != "platform"
            else {"on": [], "off": []}
        )
        with tenant_transaction(trust.context_for(t["public_id"])):
            rows.append(
                {
                    "id": t["public_id"],
                    "name": t["name"],
                    "type": t["type"],
                    "status": t["status"],
                    "self_registration": t["self_registration"] == "true",
                    "country": t["country"],
                    "capabilities": caps,
                    "created_at": t["created_at"],
                    "counts": trust.counts(),
                    "services": catalog.service_counts(),
                    "bookings": scheduling.booking_counts(),
                    "audit": evidence.activity_summary(since),
                    "decisions": policy.decision_counts(since),
                }
            )
    broken = [
        (r["id"], r["audit"]["chain_bad_seq"]) for r in rows if not r["audit"]["chain_ok"]
    ]
    if broken:
        with tenant_transaction():
            open_titles = {i["title"] for i in incidents}
            for tid, bad_seq in broken:
                title = f"Audit chain integrity failure ({tid})"
                if title not in open_titles:
                    trust.record_system_incident(
                        title=title,
                        details=(
                            f"Tenant {tid} audit chain failed verification at entry #{bad_seq}."
                        ),
                        safety_impact=True,
                    )
                    open_titles.add(title)
                    platform_work["open_incidents"] = int(platform_work["open_incidents"]) + 1
                    platform_work["high_incidents"] = int(platform_work["high_incidents"]) + 1
    return JsonResponse(
        {
            "cell": auth.context.cell_id,
            "generated_at": now.isoformat(),
            "pack_gating": gating_mode(),
            "outbox": backlog_stats(),
            "mail": mail_stats(),
            "work": platform_work,
            "tenants": rows,
        }
    )


@endpoint("GET", "POST")
def platform_releases(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The platform's release log. Zoiko support and safety staff may read it; only those who may
    write the platform (support) may add an entry."""
    org = _platform_only(auth)
    if request.method == "POST":
        body = json_body(request)
        try:
            day = dt.date.fromisoformat(text(body, "released_on"))
        except ValueError:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["released_on"]) from None
        decision = _authorize(auth, "write:platform", organization_public_id=org)
        with tenant_transaction():
            made = trust.add_release(
                version=body.get("version"),
                summary=body.get("summary"),
                details=body.get("details", ""),
                released_on=day,
                actor_public_id=auth.actor_public_id,
                decision=decision,
                organization_public_id=org,
            )
        return JsonResponse({"release": made}, status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = trust.list_releases()
        labels = trust.actor_labels()
    return JsonResponse(
        {
            "releases": [
                {
                    "id": r["public_id"],
                    "version": r["version"],
                    "summary": r["summary"],
                    "details": r["details"],
                    "released_on": r["released_on"],
                    "recorded_by": labels.get(r["recorded_by_ref"], "Zoiko staff"),
                }
                for r in rows
            ]
        }
    )


# ------------------------------------------------------------------ service levels (DEV-130)
def texts_health() -> dict[str, Any]:
    from foundation.texts import circuit_state

    return circuit_state()


@endpoint("GET")
def platform_slo(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """How the service is doing against its two proposed targets, as seen by THIS web process.
    Route patterns and counts only: no tenant, person or address ever appears."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    return JsonResponse(
        {
            "windows": [metrics.slo(5), metrics.slo(60)],
            "routes": metrics.routes_summary(),
            "targets": {
                "availability": metrics.AVAILABILITY_TARGET,
                "latency_seconds": metrics.LATENCY_THRESHOLD,
                "latency_share": metrics.LATENCY_TARGET,
            },
            "texts": texts_health(),
            "limits": [
                "One web process only; a restart resets the numbers.",
                "The longest window is one hour: the 30-day budget needs a metrics store.",
                "Counts requests, not whether a booking or handoff was actually correct.",
            ],
        }
    )


# ------------------------------------------------------------------ fees and invoices (DEV-139)
@endpoint("GET", "POST")
def staff_billing_fees(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: each service and its price today. POST {service, currency, amount_minor, from}."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:billing", organization_public_id=org)
        with tenant_transaction():
            made = billing.set_fee(
                organization_ref=org,
                service_ref=text(body, "service"),
                currency=text(body, "currency"),
                amount_minor=body.get("amount_minor"),
                effective_from=body.get("effective_from"),
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
        return JsonResponse({"fee": made}, status=201)
    _authorize(auth, "read:billing", organization_public_id=org)
    with tenant_transaction():
        rows = billing.list_fees(org)
    return JsonResponse({"fees": rows, "can_set": "R13" in auth.roles})


@endpoint("GET", "POST")
def staff_billing_invoices(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: invoices, newest first. Filters: ?status= ?person=<id> ?q=<part of a bill number>
    ?since= ?until= (YYYY-MM-DD, the day the bill was made); ?limit= and ?cursor= page them.
    POST {person, lines: [{service, quantity}], due_days, booking}."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if request.method == "POST":
        body = json_body(request)
        person = text(body, "person")
        decision = _authorize(auth, "write:billing", organization_public_id=org, subject_ref=person)
        with tenant_transaction():
            made = billing.create_invoice(
                organization_ref=org,
                person_ref=person,
                lines=body.get("lines"),
                due_days=body.get("due_days"),
                booking_ref=text(body, "booking", required=False),
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
        return JsonResponse({"invoice": made}, status=201)
    _authorize(auth, "read:billing", organization_public_id=org)
    q = request.GET
    person, number = q.get("person", "")[:22], q.get("q", "").strip()
    since, until = q.get("since", ""), q.get("until", "")
    if person:                      # one patient's bills: only a patient this login may read
        _authorize(auth, "read:billing", organization_public_id=org, subject_ref=person)
    wanted = "|".join((q.get("status", ""), person, number, since, until))
    pg = _page_req(request, auth, f"invoices:{wanted}")
    with tenant_transaction():
        rows = billing.list_invoices(
            org, q.get("status") or None, page=pg, person_ref=person, number=number,
            since=since, until=until)
    _add_names(auth, rows, "person_ref")
    return JsonResponse(_with_cursor({"invoices": rows, "can_admin": "R13" in auth.roles}, pg))


@endpoint("GET")
def staff_billing_invoice(
    request: HttpRequest, auth: trust.Authenticated, invoice_id: str
) -> HttpResponse:
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:billing", organization_public_id=org)
    with tenant_transaction():
        one = billing.get_invoice(invoice_id, org)
        labels = trust.actor_labels()
    _add_names(auth, [one], "person_ref")
    for h in one["history"]:
        h["actor"] = labels.get(h["actor"], h["actor"])
    return JsonResponse({"invoice": one})


@endpoint("POST")
def staff_billing_action(
    request: HttpRequest, auth: trust.Authenticated, invoice_id: str, action: str
) -> HttpResponse:
    """issue | pay {payment_ref} | void {reason} | credit {amount_minor, reason}."""
    org = _staff_only(auth)
    if org is None or action not in ("issue", "pay", "void", "credit"):
        raise ZoikoError(ErrorCode.NOT_FOUND if org else ErrorCode.POLICY_DENIED)
    body = json_body(request)
    decision = _authorize(auth, "write:billing", organization_public_id=org)
    me = auth.actor_public_id
    with tenant_transaction():
        if action == "credit":
            done = billing.credit_note(
                invoice_ref=invoice_id,
                organization_ref=org,
                amount_minor=body.get("amount_minor"),
                reason=text(body, "reason"),
                actor_public_id=me,
                decision=decision,
            )
        else:
            done = billing.step(
                invoice_ref=invoice_id,
                organization_ref=org,
                action=action,
                payment_ref=text(body, "payment_ref", required=False),
                reason=text(body, "reason", required=False),
                actor_public_id=me,
                decision=decision,
            )
    _add_names(auth, [done], "person_ref")
    return JsonResponse({"invoice": done})


@endpoint("GET")
def my_invoices(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """A patient's own issued, paid and cancelled invoices (never drafts, never a guardian's)."""
    org = _catalog_org(auth)
    with tenant_transaction():
        person = trust.own_person_of(auth.actor_public_id)
    if not person or org is None:
        return JsonResponse({"invoices": [], "online_payment": billing.online_payment()})
    _authorize(auth, "read:billing", organization_public_id=org, subject_ref=person)
    with tenant_transaction():
        rows = billing.patient_invoices(person)
    return JsonResponse({"invoices": rows, "online_payment": billing.online_payment()})


# ------------------------------------------------------------------ requirements matrix (DEV-138)
@endpoint("GET")
def platform_traceability(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        out = traceability.list_requirements(
            request.GET.get("source") or None, request.GET.get("status") or None
        )
    return JsonResponse({**out, "can_write": "R11" in auth.roles})


@endpoint("POST")
def platform_traceability_import(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """{rows: [...]} adds or updates requirements; {seed: true} loads the developer's readings."""
    org = _platform_only(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    rows = traceability.seed_rows() if body.get("seed") is True else body.get("rows")
    with tenant_transaction():
        counts = traceability.import_rows(
            rows=rows, actor_public_id=auth.actor_public_id, decision=decision, organization_ref=org
        )
    return JsonResponse(counts)


@endpoint("POST")
def platform_traceability_update(
    request: HttpRequest, auth: trust.Authenticated, requirement_id: str
) -> HttpResponse:
    org = _platform_only(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    with tenant_transaction():
        done = traceability.update_requirement(
            requirement_ref=requirement_id,
            status=text(body, "status"),
            evidence=text(body, "evidence", required=False),
            actor_public_id=auth.actor_public_id,
            decision=decision,
            organization_ref=org,
        )
    return JsonResponse({"requirement": done})


# ------------------------------------------------------------------ go-live readiness (DEV-137)
def _release_json(r: dict[str, Any], labels: dict[str, str]) -> dict[str, Any]:
    out = dict(r)
    out["author"] = labels.get(r["author"], "Zoiko staff")
    out["requirements"] = [
        {**q, "signer": labels.get(q["signer"], "Zoiko staff") if q["signer"] else ""}
        for q in r["requirements"]
    ]
    return out


@endpoint("GET", "POST")
def platform_readiness(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: releases and where each stands. POST {release_ref, build, cell, country, caps}."""
    org = _platform_only(auth)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:platform", organization_public_id=org)
        with tenant_transaction():
            made = readiness.create_release(
                release_ref=text(body, "release_ref"),
                build=text(body, "build"),
                cell=text(body, "cell"),
                country=text(body, "country"),
                capabilities=body.get("capabilities"),
                actor_public_id=auth.actor_public_id,
                decision=decision,
                organization_ref=org,
            )
            labels = trust.actor_labels()
        return JsonResponse({"release": _release_json(made, labels)}, status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = readiness.list_releases()
        labels = trust.actor_labels()
    return JsonResponse(
        {
            "releases": [_release_json(r, labels) for r in rows],
            "can_write": "R11" in auth.roles,
            "can_attest": "R12" in auth.roles,
        }
    )


@endpoint("GET")
def platform_readiness_one(
    request: HttpRequest, auth: trust.Authenticated, release_id: str
) -> HttpResponse:
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        one = readiness.get_release(release_id)
        labels = trust.actor_labels()
    out = _release_json(one, labels)
    out["history"] = [{**h, "actor": labels.get(h["actor"], "Zoiko staff")} for h in one["history"]]
    out["safety_record"] = one["safety_record"]          # GHE-08 AT41 (DEV-494): one chain
    return JsonResponse({"release": out})


@endpoint("POST")
def platform_readiness_step(
    request: HttpRequest, auth: trust.Authenticated, release_id: str, step: str
) -> HttpResponse:
    """sign {requirement, reference, expires_on, note} | veto {requirement, note} | evaluate."""
    org = _platform_only(auth)
    if step not in ("sign", "veto", "evaluate"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body = json_body(request)
    safety = "R12" in auth.roles and "R11" not in auth.roles
    op = "attest:platform" if (step == "sign" or safety) else "write:platform"
    decision = _authorize(auth, op, organization_public_id=org)
    me = auth.actor_public_id
    with tenant_transaction():
        if step == "sign":
            done = readiness.sign(
                release_ref=release_id,
                requirement=text(body, "requirement"),
                reference=text(body, "reference"),
                expires_on=body.get("expires_on"),
                note=text(body, "note", required=False),
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
        elif step == "veto":
            done = readiness.veto(
                release_ref=release_id,
                requirement=text(body, "requirement"),
                note=text(body, "note", required=False),
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
        else:
            done = readiness.re_evaluate(
                release_ref=release_id, actor_public_id=me, decision=decision, organization_ref=org
            )
        labels = trust.actor_labels()
    return JsonResponse({"release": _release_json(done, labels)})


# ------------------------------------------------------------------ named people (DEV-396, DEV-397)
def _named_json(n: dict[str, Any], labels: dict[str, str]) -> dict[str, Any]:
    return {**n, "holder_name": labels.get(n["holder"], "Zoiko staff"),
            "appointed_by_name": labels.get(n["appointed_by"], "Zoiko staff")}


@endpoint("GET", "POST")
def platform_named_roles(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: who holds the master key's recovery copies and who signs releases. POST {title,
    holder, envelope_code}: name someone (support officer, never yourself)."""
    org = _platform_only(auth)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:platform", organization_public_id=org)
        with tenant_transaction():
            made = readiness.appoint(
                title=body.get("title"), holder_ref=body.get("holder"),
                envelope_code=body.get("envelope_code", ""),
                actor_public_id=auth.actor_public_id, decision=decision, organization_ref=org)
            labels = trust.actor_labels()
        return JsonResponse({"named": _named_json(made, labels)}, status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = readiness.list_named()
        holders = readiness.key_holders()
        labels = trust.actor_labels()
    return JsonResponse({"named": [_named_json(r, labels) for r in rows],
                         "key_holders_confirmed": len(holders), "key_holders_needed": 2,
                         "can_name": "R11" in auth.roles, "me": auth.actor_public_id})


@endpoint("POST")
def platform_named_role_step(
    request: HttpRequest, auth: trust.Authenticated, named_id: str, step: str
) -> HttpResponse:
    """confirm (only the person named) | withdraw (a support officer, or the person)."""
    org = _platform_only(auth)
    if step not in ("confirm", "withdraw"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    json_body(request)
    _authorize(auth, "read:platform", organization_public_id=org)
    decision = (_authorize(auth, "write:platform", organization_public_id=org)
                if step == "withdraw" and "R11" in auth.roles else None)
    with tenant_transaction():
        if step == "confirm":
            done = readiness.confirm(named_ref=named_id, actor_public_id=auth.actor_public_id)
        else:
            done = readiness.withdraw(named_ref=named_id, actor_public_id=auth.actor_public_id,
                                      decision=decision, organization_ref=org)
        labels = trust.actor_labels()
    return JsonResponse({"named": _named_json(done, labels)})


# ------------------------------------------------------------------ country packs (DEV-128)
def _pack_json(p: dict[str, Any], labels: dict[str, str]) -> dict[str, Any]:
    return {
        "id": p["public_id"],
        "pack_ref": p["pack_ref"],
        "country": p["country"],
        "service": p["service"],
        "revision": p["revision"],
        "status": p["status"],
        "manifest": p["manifest"],
        "content_hash": p["content_hash"],
        "note": p["note"],
        "author": labels.get(p["author"], "Zoiko staff"),
        "created_at": p["created_at"],
        "approvals": {
            r: {"by": labels.get(a["by"], "Zoiko staff"), "at": a["at"]}
            for r, a in p["approvals"].items()
        },
        "missing": p["missing"],
        "no_purpose": p["no_purpose"],
        "expired": p["expired"],
        "days_left": p["days_left"],                                        # AT-28
        "owner": labels.get(p["owner"], "Zoiko staff") if p["owner"] else "",
        "owner_id": p["owner"],
        "signature": p["signature"],  # DEV-210: null unless signed; "valid" is checked now
    }


def _pack_countries(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per country with a pack: what is switched on right now and how many customers it applies
    to (DEV-364). Call with the platform tenant bound."""
    customers: dict[str, int] = {}
    for t in trust.list_tenants():
        if t.get("country") and t["type"] != "platform":
            customers[t["country"]] = customers.get(t["country"], 0) + 1
    return [{"country": c, "on": sorted(jurisdiction.enabled_capabilities(c)),
             "customers": customers.get(c, 0)}
            for c in sorted({r["country"] for r in rows})]


@endpoint("GET", "POST")
def platform_packs(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the country packs. POST {pack_ref, country, service, manifest}: a draft (support)."""
    org = _platform_only(auth)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:platform", organization_public_id=org)
        manifest = body.get("manifest")
        with tenant_transaction():
            made = jurisdiction.create_pack(
                pack_ref=text(body, "pack_ref"),
                country=text(body, "country"),
                service=text(body, "service"),
                manifest=manifest if manifest is not None else {},
                actor_public_id=auth.actor_public_id,
                decision=decision,
                organization_ref=org,
            )
            labels = trust.actor_labels()
        return JsonResponse({"pack": _pack_json(made, labels)}, status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = jurisdiction.list_packs()
        labels = trust.actor_labels()
        countries = _pack_countries(rows)
    return JsonResponse(
        {
            "packs": [_pack_json(r, labels) for r in rows],
            "can_write": "R11" in auth.roles,
            "can_attest": "R12" in auth.roles,
            "enforced": _pack_gating_enforced(),
            "countries": countries,
        }
    )


_PACK_STEPS = (
    "edit",
    "validate",
    "submit",
    "reject",
    "approve-legal",
    "approve-clinical",
    "suspend",
    "retire",
    "revalidate",
    "restore",
    "owner",
)


@endpoint("GET", "POST")
def platform_transfers(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Corridors for moving patient data between two countries (GHE-04 AT-23, DEV-751)."""
    org = _platform_only(auth)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:platform", organization_public_id=org)
        with tenant_transaction():
            made = jurisdiction.transfers.request(
                source=body.get("source"), receiving=body.get("receiving"),
                purpose=body.get("purpose"), reason=body.get("reason"),
                actor_public_id=auth.actor_public_id, decision=decision, organization_ref=org)
            labels = trust.actor_labels()
        return JsonResponse({"corridor": _corridor_json(made, labels)}, status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = jurisdiction.transfers.listing()
        labels = trust.actor_labels()
    return JsonResponse({
        "corridors": [_corridor_json(r, labels) for r in rows],
        "purposes": list(jurisdiction.transfers.PURPOSES),
        "can_write": "R11" in auth.roles, "can_attest": "R12" in auth.roles})


def _corridor_json(row: dict[str, Any], labels: dict[str, str]) -> dict[str, Any]:
    def name(ref: Any) -> str | None:
        return labels.get(ref, "someone") if ref else None
    return {**row, "requested_by": name(row["requested_by"]),
            "source_approved_by": name(row["source_approved_by"]),
            "receiving_approved_by": name(row["receiving_approved_by"])}


@endpoint("POST")
def platform_transfer_step(
    request: HttpRequest, auth: trust.Authenticated, corridor_id: str, step: str
) -> HttpResponse:
    org = _platform_only(auth)
    if step not in ("approve-source", "approve-receiving", "end"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body = json_body(request)
    decision = _authorize(
        auth, "attest:platform" if "R12" in auth.roles and "R11" not in auth.roles
        else "write:platform", organization_public_id=org)
    with tenant_transaction():
        if step == "end":
            done = jurisdiction.transfers.end(
                corridor_ref=corridor_id, reason=body.get("reason"),
                actor_public_id=auth.actor_public_id, decision=decision, organization_ref=org)
        else:
            done = jurisdiction.transfers.approve(
                corridor_ref=corridor_id, side=step.split("-")[1],
                actor_public_id=auth.actor_public_id, decision=decision, organization_ref=org)
        labels = trust.actor_labels()
    return JsonResponse({"corridor": _corridor_json(done, labels)})


@endpoint("GET")
def platform_pack_preflight(
    request: HttpRequest, auth: trust.Authenticated, pack_id: str
) -> HttpResponse:
    """A dry run: what signing this pack would switch on. It changes nothing (AT-14)."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        return JsonResponse({"preflight": jurisdiction.preflight(pack_id)})


@endpoint("POST")
def platform_pack_step(
    request: HttpRequest, auth: trust.Authenticated, pack_id: str, step: str
) -> HttpResponse:
    org = _platform_only(auth)
    if step not in _PACK_STEPS:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body = json_body(request)
    safety = "R12" in auth.roles and "R11" not in auth.roles
    attesting = step.startswith("approve-") or (
        step in ("reject", "suspend", "restore", "owner") and safety)
    decision = _authorize(
        auth, "attest:platform" if attesting else "write:platform", organization_public_id=org
    )
    me = auth.actor_public_id
    note = text(body, "note", required=False)
    with tenant_transaction():
        if step == "edit":
            done = jurisdiction.edit_pack(
                pack_ref=pack_id,
                manifest=body.get("manifest"),
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
        elif step == "owner":
            done = jurisdiction.set_owner(
                pack_ref=pack_id, owner_public_id=text(body, "owner", required=False),
                actor_public_id=me,
                decision=decision, organization_ref=org)
        elif step == "reject":
            done = jurisdiction.reject(
                pack_ref=pack_id,
                note=note,
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
        elif step == "suspend":
            done = jurisdiction.suspend(
                pack_ref=pack_id,
                note=note,
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
        elif step.startswith("approve-"):
            done = jurisdiction.approve(
                pack_ref=pack_id,
                role=step.removeprefix("approve-"),
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
        else:
            action = {
                "validate": jurisdiction.validate,
                "submit": jurisdiction.submit,
                "retire": jurisdiction.retire,
                "revalidate": jurisdiction.revalidate,
                "restore": jurisdiction.restore_approved,
            }[step]
            done = action(
                pack_ref=pack_id, actor_public_id=me, decision=decision, organization_ref=org
            )
        labels = trust.actor_labels()
    return JsonResponse({"pack": _pack_json(done, labels)})


def _incident_json(r: dict[str, Any], labels: dict[str, str]) -> dict[str, Any]:
    return {
        "id": r["public_id"],
        "title": r["title"],
        "severity": r["severity"],
        "happened_on": r["happened_on"],
        "details": r["details"],
        "status": r["status"],
        "resolution": r["resolution"],
        "resolved_on": r["resolved_on"],
        "recorded_by": labels.get(r["recorded_by_ref"], "Zoiko staff"),
        "resolved_by": labels.get(r["resolved_by_ref"], "Zoiko staff")
        if r["resolved_by_ref"]
        else "",
        "assessed_by": labels.get(r["assessed_by_ref"], "Zoiko staff")
        if r["assessed_by_ref"]
        else "",
        "assessment_note": r["assessment_note"],
        "safety_impact": r["safety_impact"],
        "handoff_note": r["handoff_note"],
        "handoff_by": labels.get(r["handoff_by_ref"], "Zoiko staff") if r["handoff_by_ref"] else "",
        "handoff_by_ref": r["handoff_by_ref"], "handoff_evidence": r["handoff_evidence"],
        "handoff_control": r.get("handoff_control"),                 # DEV-888
        "handoff_checked_by": (labels.get(r["handoff_checked_by_ref"], "Zoiko staff")
                               if r["handoff_checked_by_ref"] else ""),
        "handoff_checked_at": r["handoff_checked_at"], "all_paged_at": r["all_paged_at"],
        # DEV-202: who is on call for it, and whether anyone has said "I have it".
        "owner": labels.get(r["owner_ref"], "Zoiko staff") if r["owner_ref"] else "",
        "deputy": labels.get(r["deputy_ref"], "Zoiko staff") if r["deputy_ref"] else "",
        "owner_ref": r["owner_ref"], "deputy_ref": r["deputy_ref"],
        "acknowledged_at": r["acknowledged_at"], "escalated_at": r["escalated_at"],
        "restoration_notice": r["restoration_notice"],
        # G-10 (DEV-889): who it affected, and who was told the service is back
        "affected": r.get("affected", []), "restoration_sent_at": r.get("restoration_sent_at"),
        "restoration_organizations": r.get("restoration_organizations", 0),
        "restoration_addresses": r.get("restoration_addresses", 0),
        # AT37 (DEV-452): the regulator's country, the deadline and whether it was met.
        "country": r["country"], "report_due_at": r["report_due_at"],
        "reported_at": r["reported_at"], "report_number": r["report_number"],
        "report_overdue": r["report_overdue"],
        # G-09 (DEV-463): the partner address it is about, reported apart from the platform's own.
        "partner_ref": r["partner_ref"],
        # G-06 (DEV-470): a security incident; joint when it also touches patient safety.
        "security": r["security"], "joint": r["joint"],
        "co_acknowledged_at": r["co_acknowledged_at"],
        "co_acknowledged_by": labels.get(r["co_acknowledged_by_ref"], "Zoiko staff")
        if r["co_acknowledged_by_ref"] else "",
        # G-04 (DEV-479): 1 patient safety, 2 data isolation, 3 severity; null once resolved.
        "priority": r["priority"], "priority_reason": r["priority_reason"],
        # AT54 (DEV-484): the post-market follow-up a closed safety incident needs.
        "followup_due_on": r["followup_due_on"], "followup_note": r["followup_note"],
        "followup_by": labels.get(r["followup_by_ref"], "Zoiko staff")
        if r["followup_by_ref"] else "",
        "followup_at": r["followup_at"], "followup_overdue": r["followup_overdue"],
        # AT38 (DEV-495): severity still unknown after the time a clinician has to evaluate it.
        "assessment_overdue": r["assessment_overdue"],
    }


@endpoint("GET", "POST")
def platform_incidents(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The platform's incident log. Support and safety staff may read it; only those who may
    write the platform (support) may add an entry. It must never hold patient details."""
    org = _platform_only(auth)
    if request.method == "POST":
        body = json_body(request)
        try:
            day = dt.date.fromisoformat(text(body, "happened_on"))
        except ValueError:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["happened_on"]) from None
        decision = _authorize(auth, "write:platform", organization_public_id=org)
        with tenant_transaction():
            made = trust.add_incident(
                title=body.get("title"),
                severity=body.get("severity"),
                happened_on=day,
                details=body.get("details", ""),
                safety_impact=body.get("safety_impact", False),
                country=body.get("country", ""),
                security=body.get("security", False),
                actor_public_id=auth.actor_public_id,
                decision=decision,
                organization_public_id=org,
            )
            labels = trust.actor_labels()
        return JsonResponse({"incident": _incident_json(made, labels)}, status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = trust.list_incidents()
        labels = trust.actor_labels()
        # G-08 (DEV-888): the verified risk controls a safety incident's hand-off can rest on.
        controls = safety.verified_controls()
    return JsonResponse({"incidents": [_incident_json(r, labels) for r in rows],
                         "at_once": trust.incidents_at_once(rows), "controls": controls})


def _safety_officer(auth: trust.Authenticated) -> str | None:
    """TEMPORARY RULE (DEV-103): hazards are decided only by a safety officer (R12); support (R11)
    may read. The module makes sure whoever assesses a hazard never reviews or accepts it."""
    org = _platform_only(auth)
    if "R12" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("GET", "POST")
def platform_purposes(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the intended-purpose statements. POST {capability, statement, classification,
    intended_users, legal_manufacturer}: propose a new version (support or safety staff).
    TEMPORARY RULE (DEV-184): only a safety officer who did not write it may approve."""
    org = _platform_only(auth)
    if request.method == "POST":
        body = json_body(request)
        safety_only = "R12" in auth.roles and "R11" not in auth.roles
        _authorize(
            auth,
            "attest:platform" if safety_only else "write:platform",
            organization_public_id=org,
        )
        capability = text(body, "capability")
        if capability not in jurisdiction.CAPABILITIES:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["capability"])
        with tenant_transaction():
            made = safety.propose(
                capability=capability,
                statement=body.get("statement"),
                classification=body.get("classification"),
                intended_users=body.get("intended_users"),
                legal_manufacturer=body.get("legal_manufacturer", ""),
                actor_ref=auth.actor_public_id,
                rto_minutes=body.get("rto_minutes"),
                allowed_roles=body.get("allowed_roles"),
                allowed_specialties=body.get("allowed_specialties"),
                min_age=body.get("min_age"),
                max_age=body.get("max_age"),
                care_operator_required=body.get("care_operator_required", False),
                care_operator=body.get("care_operator", ""),
                marketing_claim=body.get("marketing_claim", ""),
            )
        return JsonResponse({"purpose": made}, status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = safety.list_purposes()
    return JsonResponse({"purposes": rows, "capabilities": list(jurisdiction.CAPABILITIES)})


@endpoint("GET")
def platform_purpose_claims(
    request: HttpRequest, auth: trust.Authenticated, capability: str
) -> HttpResponse:
    """The marketing claim of each version of one capability's statement, oldest first, and who
    proposed, reviewed and approved each (support and safety staff read it; GHE-08 AT02)."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    if capability not in jurisdiction.CAPABILITIES:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction():
        history = safety.claim_history(capability)
        labels = trust.actor_labels()
    for version in history:
        for step in version["trail"]:
            step["by"] = labels.get(step["by"], "Zoiko staff")
    return JsonResponse({"capability": capability, "versions": history})


@endpoint("POST")
def platform_purpose_step(
    request: HttpRequest, auth: trust.Authenticated, purpose_id: str, step: str
) -> HttpResponse:
    """approve | retire {reason}: safety officers only."""
    _safety_officer(auth)
    if step not in ("approve", "retire"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body = json_body(request)
    with tenant_transaction():
        if step == "approve":
            made = safety.approve_purpose(purpose_id, actor_ref=auth.actor_public_id)
        else:
            made = safety.retire_purpose(
                purpose_id, actor_ref=auth.actor_public_id, reason=body.get("reason")
            )
    return JsonResponse({"purpose": made})


@endpoint("GET", "POST")
def platform_manufacturers(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the register of legal manufacturers (support and safety staff read it). POST {name}: a
    safety officer adds one they have checked (GHE-08 AT05, DEV-703)."""
    if request.method == "POST":
        _safety_officer(auth)
        body = json_body(request)
        with tenant_transaction():
            made = safety.add_manufacturer(body.get("name"), actor_ref=auth.actor_public_id)
        return JsonResponse({"manufacturer": made}, status=201)
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = safety.list_manufacturers()
    return JsonResponse({"manufacturers": rows, "can_decide": "R12" in auth.roles})


@endpoint("POST")
def platform_manufacturer_retire(
    request: HttpRequest, auth: trust.Authenticated, manufacturer_id: str
) -> HttpResponse:
    """A safety officer takes a name off the register. Statements already approved stay."""
    _safety_officer(auth)
    with tenant_transaction():
        made = safety.retire_manufacturer(manufacturer_id, actor_ref=auth.actor_public_id)
    return JsonResponse({"manufacturer": made})


@endpoint("GET", "POST")
def platform_escalation_protocols(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the escalation protocols, newest first, and the wait in force (support and safety staff
    read it). POST {wait_hours, basis}: a safety officer proposes how long a clinical handoff may
    wait unaccepted before the clinic administrator is told; another safety officer must approve
    it (GHE-18 E-10, DEV-741)."""
    if request.method == "POST":
        _safety_officer(auth)
        body = json_body(request)
        with tenant_transaction():
            made = safety.propose_escalation(
                wait_hours=body.get("wait_hours"), basis=body.get("basis"),
                actor_ref=auth.actor_public_id)
        return JsonResponse({"protocol": made}, status=201)
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = safety.list_escalation_protocols()
        now_in_force = safety.escalation_wait_hours()
    return JsonResponse({"protocols": rows, "can_decide": "R12" in auth.roles,
                         "wait_hours": now_in_force[0] if now_in_force else None,
                         "me": auth.actor_public_id})


@endpoint("POST")
def platform_escalation_decide(
    request: HttpRequest, auth: trust.Authenticated, protocol_id: str, decision: str
) -> HttpResponse:
    """A second safety officer approves a proposed protocol (it takes effect at once and replaces
    the one in force) or rejects it with a reason. Never the person who proposed it."""
    _safety_officer(auth)
    if decision not in ("approve", "reject"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction():
        if decision == "approve":
            made = safety.approve_escalation(protocol_id, actor_ref=auth.actor_public_id)
        else:
            made = safety.reject_escalation(
                protocol_id, reason=json_body(request).get("reason"),
                actor_ref=auth.actor_public_id)
    return JsonResponse({"protocol": made})


@endpoint("GET", "POST")
def platform_care_operators(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the register of care operators (support and safety staff read it). POST {name}: a
    safety officer adds one they have checked (GHE-08 AT06, DEV-707)."""
    if request.method == "POST":
        _safety_officer(auth)
        body = json_body(request)
        with tenant_transaction():
            made = safety.add_care_operator(body.get("name"), actor_ref=auth.actor_public_id)
        return JsonResponse({"care_operator": made}, status=201)
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = safety.list_care_operators()
    return JsonResponse({"care_operators": rows, "can_decide": "R12" in auth.roles})


@endpoint("POST")
def platform_care_operator_retire(
    request: HttpRequest, auth: trust.Authenticated, operator_id: str
) -> HttpResponse:
    """A safety officer takes a name off the register. Statements already approved stay."""
    _safety_officer(auth)
    with tenant_transaction():
        made = safety.retire_care_operator(operator_id, actor_ref=auth.actor_public_id)
    return JsonResponse({"care_operator": made})


@endpoint("GET")
def platform_hazards(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The hazard register (support and safety staff read it). Seeded hazards appear on use."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        safety.ensure_seed(auth.actor_public_id)
        rows = safety.list_hazards()
        labels = trust.actor_labels()
    for row in rows:
        for key in ("assessed_by", "reviewer", "owner"):
            row[key] = labels.get(row[key], "") if row[key] else ""
    return JsonResponse(
        {"me": auth.actor_public_id, "can_decide": "R12" in auth.roles, "hazards": rows}
    )


@endpoint("GET")
def platform_hazard_history(
    request: HttpRequest, auth: trust.Authenticated, hazard_id: str
) -> HttpResponse:
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        steps = safety.history(hazard_id)
        labels = trust.actor_labels()
    return JsonResponse({"steps": [{**s, "by": labels.get(s["by"], "")} for s in steps]})


@endpoint("POST")
def platform_hazard_assess(
    request: HttpRequest, auth: trust.Authenticated, hazard_id: str
) -> HttpResponse:
    _safety_officer(auth)
    body = json_body(request)
    with tenant_transaction():
        made = safety.assess(
            hazard_id,
            actor_ref=auth.actor_public_id,
            severity=body.get("severity"),
            probability=body.get("probability"),
            basis_method=body.get("basis_method"),
            residual_risk=body.get("residual_risk"),
            owner_ref=auth.actor_public_id,
            hazardous_situation=body.get("hazardous_situation", ""),
            exposure_path=body.get("exposure_path", ""),
            affected_groups=body.get("affected_groups", ""),
            linked_build=body.get("linked_build", ""),
        )
    return JsonResponse({"hazard": made})


@endpoint("POST")
def platform_hazard_review(
    request: HttpRequest, auth: trust.Authenticated, hazard_id: str
) -> HttpResponse:
    _safety_officer(auth)
    body = json_body(request)
    with tenant_transaction():
        made = safety.review(
            hazard_id,
            actor_ref=auth.actor_public_id,
            verdict=body.get("verdict"),
            note=body.get("note", ""),
        )
    return JsonResponse({"hazard": made})


@endpoint("POST")
def platform_hazard_accept(
    request: HttpRequest, auth: trust.Authenticated, hazard_id: str
) -> HttpResponse:
    _safety_officer(auth)
    body = json_body(request)
    with tenant_transaction():
        made = safety.accept(hazard_id, actor_ref=auth.actor_public_id, note=body.get("note", ""),
                             ci_result=readiness.latest_safety_result)       # T-45, DEV-656
    return JsonResponse({"hazard": made})


@endpoint("POST")
def platform_hazard_retire(
    request: HttpRequest, auth: trust.Authenticated, hazard_id: str
) -> HttpResponse:
    _safety_officer(auth)
    body = json_body(request)
    with tenant_transaction():
        made = safety.retire(hazard_id, actor_ref=auth.actor_public_id, reason=body.get("reason"))
    return JsonResponse({"hazard": made})


@endpoint("POST")
def platform_incident_resolve(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """Close an open incident with a note on how it ended (support only; once)."""
    org = _platform_only(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    with tenant_transaction():
        made = trust.resolve_incident(
            incident_ref=incident_id,
            resolution=body.get("resolution"),
            actor_public_id=auth.actor_public_id,
            decision=decision,
            organization_public_id=org,
            restoration_notice=body.get("restoration_notice", ""),   # G-10, DEV-202
            control_in_force=safety.control_in_force,                 # G-08, DEV-888
        )
        labels = trust.actor_labels()
    # G-10: closing a SEV-0 or SEV-1 emails the administrators of who it affected, once, in the
    # same transaction (DEV-889, which also covers DEV-873's "everyone": affected ["*"]).
    told = made["restoration_addresses"] or 0
    return JsonResponse({"incident": _incident_json(made, labels), "told": told})


@endpoint("GET")
def service_notices(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """What Zoiko has said about serious problems it has fixed (G-10), for staff, doctors and
    partners."""
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) not in (
            "operations", "clinician", "partner"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    notices: list[dict[str, str]] = []
    if platform is not None:
        with tenant_transaction(trust.context_for(platform["public_id"])):
            notices = trust.recent_restorations()
    return JsonResponse({"notices": notices})


@endpoint("POST")
def platform_incident_assess(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """TEMPORARY RULE (DEV-176): an incident logged with an unknown severity stays open until a
    safety officer (R12) evaluates it and gives it a level with a note (AT38)."""
    _safety_officer(auth)
    body = json_body(request)
    with tenant_transaction():
        made = trust.assess_incident(
            incident_ref=incident_id,
            severity=body.get("severity"),
            note=body.get("note"),
            actor_public_id=auth.actor_public_id,
        )
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(made, labels)})


@endpoint("POST")
def platform_incident_handoff(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """TEMPORARY RULE (DEV-191): an incident that touches patient safety cannot be closed until a
    safety officer (R12) records the hand-off or fallback that covers it, with what shows it is in
    place (G-08). A second person then checks it (DEV-590)."""
    _safety_officer(auth)
    body = json_body(request)
    control = body.get("control")
    with tenant_transaction():
        # DEV-888: the hand-off rests on a verified risk control of the hazard register.
        if not isinstance(control, str) or not safety.control_in_force(control):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["control"])
        made = trust.record_handoff(
            incident_ref=incident_id, note=body.get("note"), evidence=body.get("evidence"),
            actor_public_id=auth.actor_public_id, control_ref=control,
            control_in_force=safety.control_in_force,
        )
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(made, labels)})


def _support_or_safety(auth: trust.Authenticated) -> str | None:
    org = _platform_only(auth)
    if not {"R11", "R12"} & set(auth.roles):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("POST")
def platform_incident_handoff_check(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """{in_place, note}: someone other than whoever recorded the hand-off says whether it really is
    in place (DEV-590)."""
    _support_or_safety(auth)
    body = json_body(request)
    with tenant_transaction():
        made = trust.check_handoff(
            incident_ref=incident_id, in_place=body.get("in_place"), note=body.get("note"),
            actor_public_id=auth.actor_public_id,
        )
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(made, labels)})


@endpoint("POST")
def platform_incident_safety(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """Mark an open incident as touching patient safety (DEV-590)."""
    _support_or_safety(auth)
    with tenant_transaction():
        made = trust.flag_safety(incident_ref=incident_id, actor_public_id=auth.actor_public_id)
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(made, labels)})


@endpoint("POST")
def platform_incident_affected(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """Which customers and partners an open incident affects {affected: [tenant ids] or ["*"]}
    (G-10, DEV-889). Support or safety staff. When a SEV-0 or SEV-1 incident closes, their
    administrators are emailed that the service is restored."""
    _support_or_safety(auth)
    body = json_body(request)
    with tenant_transaction():
        made = trust.set_affected(incident_ref=incident_id, affected=body.get("affected"),
                                  actor_public_id=auth.actor_public_id)
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(made, labels)})


@endpoint("POST")
def platform_incident_followup(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """A safety officer (R12) records the post-market follow-up of a closed incident that touched
    patient safety: what was checked once the fix had been in use (AT54, DEV-484)."""
    _safety_officer(auth)
    body = json_body(request)
    with tenant_transaction():
        made = trust.record_followup(
            incident_ref=incident_id, note=body.get("note"), actor_public_id=auth.actor_public_id
        )
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(made, labels)})


def _requalification_json(r: dict[str, Any], labels: dict[str, str]) -> dict[str, Any]:
    return {
        "id": r["public_id"], "subject_kind": r["subject_kind"], "subject": r["subject"],
        "subject_version": r["subject_version"], "outcome": r["outcome"], "trigger": r["trigger"],
        "incident": r["incident_ref"] or None, "note": r["note"],
        "recorded_by": labels.get(r["recorded_by_ref"], "Zoiko staff"),
        "recorded_at": r["created_at"], "standing_failure": r["standing_failure"],
        "followup_due_on": r["followup_due_on"], "followup_note": r["followup_note"],
        "followup_by": labels.get(r["followup_by_ref"], "Zoiko staff")
        if r["followup_by_ref"] else "",
        "followup_at": r["followup_at"], "followup_overdue": r["followup_overdue"],
    }


def _requalified_subject(kind: object, subject: str) -> tuple[str, str]:
    """The stable name and the version of what is being requalified, after checking it exists:
    a real partner adapter installed here (its key), or a country pack (its id)."""
    if kind == "connector":
        from modules.connector import api as connector

        if subject not in connector.registered() or connector.is_simulated(subject):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subject"])
        cert = connector.certification
        return subject, f"{cert.profile_of(subject)} {cert.auth_of(subject)}".strip()[:40]
    if kind == "country_pack":
        try:
            pack = jurisdiction.get_pack(subject)
        except ZoikoError:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subject"]) from None
        return (f"{pack['country']}/{pack['pack_ref']}"[:64], f"revision {pack['revision']}")
    raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subject_kind"])


@endpoint("GET", "POST")
def platform_requalifications(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: requalifications, newest first (support or safety staff). POST {subject_kind
    (connector | country_pack), subject, outcome (passed | failed), trigger (change | incident),
    note, incident?}: a safety officer (R12) records one. A passed one starts the post-market
    follow-up; a failed one starts nothing, clears nothing and holds releases until the same thing
    passes (AT54, DEV-866). A partner recertified and put live is recorded by itself."""
    org = _platform_only(auth)
    if request.method == "POST":
        _safety_officer(auth)
        _authorize(auth, "attest:platform", organization_public_id=org)
        body = json_body(request)
        with tenant_transaction():
            subject, version = _requalified_subject(
                body.get("subject_kind"), text(body, "subject"))
            made = trust.record_requalification(
                subject_kind=body.get("subject_kind"), subject=subject, subject_version=version,
                outcome=body.get("outcome"), trigger=body.get("trigger"), note=body.get("note"),
                incident_ref=body.get("incident") or "", actor_public_id=auth.actor_public_id)
            labels = trust.actor_labels()
        return JsonResponse({"requalification": _requalification_json(made, labels)},
                            status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = trust.list_requalifications()
        labels = trust.actor_labels()
    return JsonResponse({"requalifications": [_requalification_json(r, labels) for r in rows]})


@endpoint("POST")
def platform_requalification_followup(
    request: HttpRequest, auth: trust.Authenticated, requalification_id: str
) -> HttpResponse:
    """A safety officer (R12) records the post-market follow-up of a passed requalification: what
    was checked once the requalified thing had been in use (AT54, DEV-866)."""
    _safety_officer(auth)
    body = json_body(request)
    with tenant_transaction():
        made = trust.record_requalification_followup(
            requalification_ref=requalification_id, note=body.get("note"),
            actor_public_id=auth.actor_public_id)
        labels = trust.actor_labels()
    return JsonResponse({"requalification": _requalification_json(made, labels)})


def _shift_json(shift: dict[str, Any], labels: dict[str, str]) -> dict[str, Any]:
    return {
        "id": shift["public_id"],
        "owner": labels.get(shift["owner_ref"], "Zoiko staff"),
        "deputy": labels.get(shift["deputy_ref"], "Zoiko staff"),
        "starts_at": shift["starts_at"], "ends_at": shift["ends_at"],
    }


@endpoint("GET", "POST")
def platform_on_call(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the on-call rota. POST {owner, deputy, starts_at?, ends_at}: add a shift (support).
    DEV-590."""
    org = _platform_only(auth)
    if request.method == "POST":
        _authorize(auth, "write:platform", organization_public_id=org)
        body = json_body(request)
        with tenant_transaction():
            shift = trust.add_on_call_shift(
                owner_ref=text(body, "owner"), deputy_ref=text(body, "deputy"),
                starts_at=body.get("starts_at"), ends_at=body.get("ends_at"),
                actor_ref=auth.actor_public_id,
            )
            labels = trust.actor_labels()
        return JsonResponse({"shift": _shift_json(shift, labels)}, status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rota = trust.on_call_rota()
        labels = trust.actor_labels()
    return JsonResponse({
        "covered_now": rota["covered_now"], "me": auth.actor_public_id,
        "shifts": [_shift_json(s, labels) for s in rota["shifts"]],
    })


@endpoint("POST")
def platform_on_call_end(
    request: HttpRequest, auth: trust.Authenticated, shift_id: str
) -> HttpResponse:
    """End a shift early, or take a coming one off the rota (support). DEV-590."""
    org = _platform_only(auth)
    _authorize(auth, "write:platform", organization_public_id=org)
    with tenant_transaction():
        shift = trust.end_on_call_shift(shift_ref=shift_id, actor_ref=auth.actor_public_id)
        labels = trust.actor_labels()
    return JsonResponse({"shift": _shift_json(shift, labels)})


@endpoint("GET")
def platform_incident_on_call_staff(
    request: HttpRequest, auth: trust.Authenticated
) -> HttpResponse:
    """Who may be named owner or deputy: active support and safety staff (DEV-202)."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        labels = trust.actor_labels()
        staff = [
            {"id": ref, "name": labels.get(ref, ref)}
            for ref in sorted(trust.on_call_staff())
        ]
    return JsonResponse({"staff": staff})


@endpoint("GET")
def platform_incident_timeline(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """The unchangeable timeline of one incident (DEV-202)."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        entries = trust.incident_timeline(incident_id)
        labels = {**trust.actor_labels(), "system": "Zoiko system"}
    return JsonResponse({"timeline": [
        {"kind": e["kind"], "by": labels.get(e["actor_ref"], "Zoiko staff"), "note": e["note"],
         "at": e["at"]}
        for e in entries
    ]})


@endpoint("GET", "POST")
def platform_reporting_limits(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """AT37 (DEV-452): how long there is to report an incident to each country's regulator, by
    severity. Support and safety staff may read; only a safety officer (R12) sets one. POST
    {country, severity, hours} (hours 0 removes it)."""
    if request.method == "POST":
        _safety_officer(auth)
        body = json_body(request)
        with tenant_transaction():
            made = trust.set_reporting_limit(
                country=body.get("country"), severity=body.get("severity"),
                hours=body.get("hours"), actor_public_id=auth.actor_public_id)
        return JsonResponse(made)
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = trust.list_reporting_limits()
    return JsonResponse({"limits": rows})


@endpoint("POST")
def platform_incident_country(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """AT37: a safety officer names the country whose regulator must hear of an incident."""
    _safety_officer(auth)
    body = json_body(request)
    with tenant_transaction():
        made = trust.set_incident_country(
            incident_ref=incident_id, country=body.get("country", ""),
            actor_public_id=auth.actor_public_id)
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(made, labels)})


@endpoint("POST")
def platform_incident_reported(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """AT37: a safety officer records that the regulator was told, with its reference."""
    _safety_officer(auth)
    body = json_body(request)
    with tenant_transaction():
        made = trust.mark_reported(
            incident_ref=incident_id, report_number=body.get("report_number"),
            actor_public_id=auth.actor_public_id)
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(made, labels)})


@endpoint("GET", "POST")
def platform_incident_notices(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """AT40 (DEV-452): notices to the clinics an incident affects, each of which the clinic's
    administrator must acknowledge. POST {clinic, message} sends one (support, write:platform)."""
    org = _platform_only(auth)
    if request.method == "POST":
        _authorize(auth, "write:platform", organization_public_id=org)
        body = json_body(request)
        with tenant_transaction():
            made = trust.send_notice(
                incident_ref=incident_id, clinic_tenant_ref=body.get("clinic"),
                message=body.get("message"), actor_public_id=auth.actor_public_id)
        return JsonResponse({"notice": made}, status=201)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = trust.list_sent_notices(incident_id)
    return JsonResponse({"notices": rows})


def _clinic_admin(auth: trust.Authenticated) -> str | None:
    """A clinic's administrator (R13) in a clinic's own tenant."""
    org = _staff_only(auth)
    if auth.tenant_type != "provider_org" or "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("GET")
def staff_incident_notices(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """AT40: what Zoiko told this clinic about incidents that affect it, waiting ones first."""
    _clinic_admin(auth)
    with tenant_transaction():
        rows = trust.list_received_notices()
    return JsonResponse({"notices": rows})


@endpoint("POST")
def staff_incident_notice_acknowledge(
    request: HttpRequest, auth: trust.Authenticated, notice_id: str
) -> HttpResponse:
    """AT40: the clinic's administrator acknowledges a notice, once, with an optional note."""
    _clinic_admin(auth)
    body = json_body(request)
    with tenant_transaction():
        made = trust.acknowledge_notice(
            notice_ref=notice_id, note=body.get("note", ""),
            actor_public_id=auth.actor_public_id)
    return JsonResponse({"notice": made})


@endpoint("POST")
def platform_incident_assign(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """Name an owner and a different deputy from the on-call staff (DEV-202)."""
    org = _platform_only(auth)
    _authorize(auth, "write:platform", organization_public_id=org)
    body = json_body(request)
    with tenant_transaction():
        made = trust.assign_incident(
            incident_ref=incident_id,
            owner_ref=text(body, "owner"),
            deputy_ref=text(body, "deputy"),
            actor_ref=auth.actor_public_id,
        )
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(trust.incident_dict(made), labels)})


@endpoint("POST")
def platform_incident_acknowledge(
    request: HttpRequest, auth: trust.Authenticated, incident_id: str
) -> HttpResponse:
    """The named owner or deputy says "I have it" (DEV-202)."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        made = trust.acknowledge_incident(
            incident_ref=incident_id, actor_ref=auth.actor_public_id
        )
        labels = trust.actor_labels()
    return JsonResponse({"incident": _incident_json(trust.incident_dict(made), labels)})


@endpoint("POST")
def platform_customer_sign_up(
    request: HttpRequest, auth: trust.Authenticated, customer_id: str
) -> HttpResponse:
    """Support opens or closes a customer's patient self-sign-up (`enabled`: true or false)."""
    org = _platform_only(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    made = trust.set_customer_sign_up(
        customer_public_id=customer_id,
        enabled=body.get("enabled"),
        actor_public_id=auth.actor_public_id,
        platform_organization_public_id=org,
        decision=decision,
    )
    return JsonResponse({"customer": made})


@endpoint("POST")
def platform_customer_country(
    request: HttpRequest, auth: trust.Authenticated, customer_id: str
) -> HttpResponse:
    """Support records the country a customer operates in (`country`: "GB", or "" to clear it)."""
    org = _platform_only(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    made = trust.set_customer_country(
        customer_public_id=customer_id,
        country=body.get("country"),
        actor_public_id=auth.actor_public_id,
        platform_organization_public_id=org,
        decision=decision,
    )
    return JsonResponse({"customer": made})


def _suspension_json(
    r: dict[str, Any], labels: dict[str, str], names: dict[str, str], me: str
) -> dict[str, Any]:
    return {
        "id": r["public_id"],
        "customer": r["customer_ref"],
        "customer_name": names.get(r["customer_ref"], "A customer"),
        "kind": r["kind"],
        "reason": r["reason"],
        "status": r["status"],
        "requested_by": labels.get(r["requested_by_ref"], "Zoiko staff"),
        "decided_by": labels.get(r["decided_by_ref"], "Zoiko staff") if r["decided_by_ref"] else "",
        "decision_note": r["decision_note"],
        "decided_at": r["decided_at"],
        "created_at": r["created_at"],
        "mine": r["requested_by_ref"] == me,
        "continuity_plan": r["continuity_plan"],
        "open_items": r["open_items"],
        "open_items_now": r.get("open_items_now"),
    }


def _open_items_for(customer_id: str) -> int:
    """Patients still in the middle of something with a customer: referrals inside it, and partner
    requests in the platform's shared space (H-05, DEV-193, DEV-867). An unknown customer counts
    nothing here and is refused by the caller."""
    count = 0
    try:
        with tenant_transaction(trust.context_for(customer_id)):
            count += referral.referral_counts()["open"]
    except ZoikoError:
        pass
    with tenant_transaction():
        count += exchange.open_count_for(customer_id)
    return count


def _suspensions_for(auth: trust.Authenticated) -> list[dict[str, Any]]:
    with tenant_transaction():
        rows = trust.list_changes()
        labels = trust.actor_labels()
    tenants = trust.list_tenants()
    names = {t["public_id"]: t["name"] for t in tenants}
    # Is the continuity plan being carried out? For a waiting request, and for a suspension still
    # in force, show how much is open NOW next to what was open when it was asked (H-05).
    suspended = {t["public_id"] for t in tenants if t["status"] == "suspended"}
    now: dict[str, int] = {}
    for r in rows:
        live = r["status"] == "pending" or (
            r["status"] == "applied" and r["kind"] == "suspend" and r["customer_ref"] in suspended)
        if live:
            if r["customer_ref"] not in now:
                now[r["customer_ref"]] = _open_items_for(r["customer_ref"])
            r["open_items_now"] = now[r["customer_ref"]]
    return [_suspension_json(r, labels, names, auth.actor_public_id) for r in rows]


@endpoint("GET")
def platform_suspensions(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Requests to suspend, reinstate or end customers: waiting ones first, then the newest.
    `open_items_now` is null except for a waiting request and a suspension still in force."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    return JsonResponse({"suspensions": _suspensions_for(auth)})


@endpoint("POST")
def platform_customer_suspension(
    request: HttpRequest, auth: trust.Authenticated, customer_id: str
) -> HttpResponse:
    """Support asks to suspend, reinstate or end the contract of a customer (`action`: suspend,
    reinstate or end). Nothing changes until a DIFFERENT support person approves."""
    org = _platform_only(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    open_items = 0
    if body.get("action") in ("suspend", "end"):
        open_items = _open_items_for(customer_id)    # read before the request (H-05)
    made = trust.request_change(
        customer_public_id=customer_id,
        kind=body.get("action"),
        reason=body.get("reason"),
        actor_public_id=auth.actor_public_id,
        platform_organization_public_id=org,
        decision=decision,
        open_items=open_items,
        continuity_plan=body.get("continuity_plan", ""),
    )
    return JsonResponse({"id": made["public_id"], "status": made["status"]}, status=201)


def _decide_suspension(
    request: HttpRequest, auth: trust.Authenticated, suspension_id: str, approve: bool
) -> HttpResponse:
    org = _platform_only(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    open_now = 0
    if approve:
        with tenant_transaction():
            target = trust.change_target(suspension_id)
        if target is not None and target[1] == "end":
            open_now = _open_items_for(target[0])   # the plan must be carried out first (H-05)
    made = trust.decide_change(
        request_ref=suspension_id,
        approve=approve,
        note=body.get("note", ""),
        actor_public_id=auth.actor_public_id,
        platform_organization_public_id=org,
        decision=decision,
        open_items_now=open_now,
    )
    return JsonResponse({"id": made["public_id"], "status": made["status"]})


@endpoint("POST")
def platform_suspension_approve(
    request: HttpRequest, auth: trust.Authenticated, suspension_id: str
) -> HttpResponse:
    return _decide_suspension(request, auth, suspension_id, True)


@endpoint("POST")
def platform_suspension_reject(
    request: HttpRequest, auth: trust.Authenticated, suspension_id: str
) -> HttpResponse:
    return _decide_suspension(request, auth, suspension_id, False)


@endpoint("POST")
def platform_suspension_cancel(
    request: HttpRequest, auth: trust.Authenticated, suspension_id: str
) -> HttpResponse:
    org = _platform_only(auth)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    made = trust.cancel_change(
        request_ref=suspension_id,
        actor_public_id=auth.actor_public_id,
        platform_organization_public_id=org,
        decision=decision,
    )
    return JsonResponse({"id": made["public_id"], "status": made["status"]})


@endpoint("POST")
def platform_customers(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Zoiko support adds a customer: its first site and an administrator who is emailed an
    invitation to choose their own password. Needs the right to WRITE the platform (R11)."""
    org = _platform_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    made = trust.onboard_customer(
        customer_name=text(body, "customer"),
        site_name=text(body, "site"),
        admin_email=text(body, "admin_email"),
        actor_public_id=auth.actor_public_id,
        platform_organization_public_id=org,
        decision=decision,
        kind=text(body, "kind", required=False) or "provider",
    )
    return JsonResponse({"customer": made}, status=201)


# -------------------------------------------------------------- partner, payer, employer portal
PORTAL_AREAS = ("partner", "payer", "employer", "developer")

# What is really connected for each kind of login today, and what is not, said plainly so a screen
# never implies more or less than is true (TEMPORARY, DEV-158, brought up to date by DEV-353).
_PORTAL_CONNECTED = {
    "partner": [
        "Your organisation's service listings (add, request a listing, a colleague reviews it)",
        "Requests clinics send you: accept or decline, do the work and report a result",
        "The system you receive coded orders in, from those Zoiko has put live",
        "Your team (add colleagues of your own kind)",
    ],
    "payer": [
        "Plans, members and entitlement checks",
        "Claims clinics send you: check cover, approve or decline, record your payment",
        "Your team (add colleagues)",
    ],
    "employer": [
        "Programme counts (small groups hidden)",
        "One-time codes a member uses to agree to be counted",
        "Your team (add colleagues)",
    ],
    "developer": [
        "Applying for certification of your system, and following it",
        "Your API keys, webhooks and delivery log",
        "The API and event documents",
        "A sandbox with synthetic patients that checks your messages",
        "Your team (add colleagues)",
    ],
}
_PORTAL_WAITING = {
    "developer": [
        "Production patient data: only after Zoiko certifies your system and puts it live."
    ],
    "partner": [
        "Results in a format other than FHIR R4 or HL7 v2 ORU: not taken in; use the partner app.",
    ],
    "payer": [
        "Moving money: you record the reference of a payment you made elsewhere.",
    ],
    "employer": [
        "Costs of care: not built. You see counts only, never an individual (GHE-17)."
    ],
}


@endpoint("GET")
def portal_overview(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """For a partner, payer or employer login: who you are here, what your role may reach (from
    the same rules the server enforces) and what is and is not connected yet."""
    area = home_for(auth.actor_type, list(auth.roles), auth.tenant_type)
    if area not in PORTAL_AREAS:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction():
        held = trust.active_roles(auth.actor_public_id)
        orgs = trust.organization_names()
    roles = []
    for code, org in held:
        info = trust.role_info(code)
        if info is not None:
            roles.append(
                {
                    **info,
                    "organization": {"id": org, "name": orgs.get(org, "")},
                    "can": policy.role_capabilities(code),
                }
            )
    return JsonResponse(
        {
            "area": area,
            "tenant": auth.tenant_name,
            "roles": roles,
            "connected": _PORTAL_CONNECTED[area],
            "waiting": _PORTAL_WAITING[area],
        }
    )


@endpoint("GET")
def portal_dashboard(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The numbers on a partner, payer, employer or developer's home screen. Numbers only."""
    org = _portal_org(auth, *PORTAL_AREAS)
    area = home_for(auth.actor_type, list(auth.roles), auth.tenant_type)
    me = auth.actor_public_id
    with tenant_transaction():
        team = sum(
            1
            for m in trust.staff_directory()["staff"]
            if m["status"] == "active" and any(r["organization_id"] == org for r in m["roles"])
        )
    out: dict[str, Any] = {"area": area, "team": team}
    if area == "partner":
        _authorize(auth, "read:catalog", organization_public_id=org)
        with tenant_transaction():
            rows = [
                s for s in catalog.list_services(active_only=False) if s["organization_ref"] == org
            ]
        state = lambda s: s["listing_state"]  # noqa: E731
        out["services"] = {
            "total": len(rows),
            "listed": sum(state(s) == "published" for s in rows),
            "waiting_review": sum(state(s) == "evidence_pending" for s in rows),
            "not_listed": sum(state(s) == "draft" for s in rows),
        }
        out["to_review"] = sum(
            state(s) == "evidence_pending" and s["requested_by_ref"] != me for s in rows
        )
        out["requests"] = {"new": 0, "in_progress": 0, "delivered": 0}
        if any(t["type"] == "platform" and t["status"] == "active" for t in trust.list_tenants()):
            with tenant_transaction(_platform_context()):
                out["requests"] = exchange.partner_counts(_my_customer(auth))
    elif area == "payer":
        decision = _authorize(auth, "read:coverage", organization_public_id=org)
        with tenant_transaction():
            out["plans"] = sponsor.payer_summary(
                organization_ref=org, actor_public_id=me, decision=decision
            )
    elif area == "employer":
        decision = _authorize(auth, "read:program", organization_public_id=org)
        with tenant_transaction():
            out["programme"] = sponsor.program_summary(
                organization_ref=org, actor_public_id=me, decision=decision
            )
    else:
        _authorize(auth, "read:integration", organization_public_id=org)
        with tenant_transaction():
            keys = integration.list_clients()
            hooks = integration.list_endpoints()
            recent = integration.list_deliveries(None)
            gave_up = integration.gave_up_count()
        out["keys"] = {"active": sum(k["state"] == "active" for k in keys), "total": len(keys)}
        out["webhooks"] = {
            "active": sum(h["state"] == "active" for h in hooks),
            "total": len(hooks),
        }
        out["deliveries"] = {
            "recent": len(recent),
            "delivered": sum(d["state"] == "delivered" for d in recent),
            "retrying": sum(d["state"] in ("pending", "retrying") for d in recent),
            "gave_up": gave_up,
        }
    return JsonResponse(out)


def _portal_org(auth: trust.Authenticated, *areas: str) -> str:
    """The organisation a partner, payer or employer login works for; refuses any other kind."""
    area = home_for(auth.actor_type, list(auth.roles), auth.tenant_type)
    org = _catalog_org(auth)
    if area not in areas or org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("GET", "POST")
def portal_team(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the people in this organisation. POST {email}: add a colleague of your own kind."""
    org = _portal_org(auth, *PORTAL_AREAS)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:staff", organization_public_id=org)
        with tenant_transaction():
            member = trust.invite_colleague(
                email=text(body, "email"),
                organization_public_id=org,
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
        return JsonResponse({"member": member}, status=201)
    _authorize(auth, "read:staff", organization_public_id=org)
    with tenant_transaction():
        listing = trust.staff_directory()
    people = [
        {
            "id": m["id"],
            "login": m["login"],
            "status": m["status"],
            "pending_invite": m["pending_invite"],
            "you": m["id"] == auth.actor_public_id,
            "roles": [r["role"] for r in m["roles"]],
        }
        for m in listing["staff"]
        if any(r["organization_id"] == org for r in m["roles"])
    ]
    return JsonResponse({"team": people})


@endpoint("POST")
def portal_team_member(
    request: HttpRequest, auth: trust.Authenticated, member_id: str, step: str
) -> HttpResponse:
    """suspend | reinstate | resend: for someone in your own organisation, never yourself."""
    org = _portal_org(auth, *PORTAL_AREAS)
    if step not in ("suspend", "reinstate", "resend"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    decision = _authorize(auth, "write:staff", organization_public_id=org)
    with tenant_transaction():
        if step == "resend":
            trust.resend_invitation(
                member_id,
                organization_public_id=org,
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
            return JsonResponse({"sent": True}, status=202)
        done = trust.set_member_status(
            member_id,
            "suspended" if step == "suspend" else "active",
            organization_public_id=org,
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"member": done})


@endpoint("GET")
def portal_program(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The employer's programme: counts only, small groups hidden."""
    org = _portal_org(auth, "employer")
    decision = _authorize(auth, "read:program", organization_public_id=org)
    with tenant_transaction():
        return JsonResponse(
            sponsor.program_summary(
                organization_ref=org, actor_public_id=auth.actor_public_id, decision=decision
            )
        )


@endpoint("POST")
def portal_program_members(
    request: HttpRequest, auth: trust.Authenticated, step: str
) -> HttpResponse:
    """enrol | withdraw {refs: [...]}: opaque references, never names."""
    org = _portal_org(auth, "employer")
    if step not in ("enrol", "withdraw"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body = json_body(request)
    decision = _authorize(auth, "write:program", organization_public_id=org)
    call = sponsor.add_members if step == "enrol" else sponsor.withdraw_members
    with tenant_transaction():
        done = call(
            organization_ref=org,
            refs=body.get("refs"),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse(done)


@endpoint("GET", "POST")
def portal_plans(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The payer's plans. POST {code, name, covered_categories, copay_percent}."""
    org = _portal_org(auth, "payer")
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:coverage", organization_public_id=org)
        with tenant_transaction():
            made = sponsor.create_plan(
                organization_ref=org,
                code=body.get("code"),
                name=body.get("name"),
                covered_categories=body.get("covered_categories"),
                copay_percent=body.get("copay_percent"),
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
        return JsonResponse({"plan": made}, status=201)
    decision = _authorize(auth, "read:coverage", organization_public_id=org)
    with tenant_transaction():
        rows = sponsor.list_plans(
            organization_ref=org, actor_public_id=auth.actor_public_id, decision=decision
        )
    return JsonResponse({"plans": rows})


@endpoint("POST")
def portal_plan_update(
    request: HttpRequest, auth: trust.Authenticated, plan_id: str
) -> HttpResponse:
    org = _portal_org(auth, "payer")
    body = json_body(request)
    decision = _authorize(auth, "write:coverage", organization_public_id=org)
    with tenant_transaction():
        done = sponsor.update_plan(
            plan_ref=plan_id,
            organization_ref=org,
            covered_categories=body.get("covered_categories"),
            copay_percent=body.get("copay_percent"),
            active=body.get("active"),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"plan": done})


@endpoint("GET", "POST")
def portal_members(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The payer's members, numbers shown masked.
    POST {plan, member_id, valid_from?, valid_until?}."""
    org = _portal_org(auth, "payer")
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:coverage", organization_public_id=org)
        with tenant_transaction():
            made = sponsor.add_plan_member(
                organization_ref=org,
                plan_code=body.get("plan"),
                member_id=body.get("member_id"),
                valid_from=body.get("valid_from"),
                valid_until=body.get("valid_until"),
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
        return JsonResponse({"member": made}, status=201)
    decision = _authorize(auth, "read:coverage", organization_public_id=org)
    with tenant_transaction():
        rows = sponsor.list_plan_members(
            organization_ref=org, actor_public_id=auth.actor_public_id, decision=decision
        )
    return JsonResponse({"members": rows})


@endpoint("POST")
def portal_member_end(
    request: HttpRequest, auth: trust.Authenticated, member_id: str
) -> HttpResponse:
    org = _portal_org(auth, "payer")
    decision = _authorize(auth, "write:coverage", organization_public_id=org)
    with tenant_transaction():
        done = sponsor.end_plan_member(
            member_ref=member_id,
            organization_ref=org,
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"member": done})


@endpoint("POST")
def portal_entitlement(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Is this member covered for this kind of service? {member_id, category, on?}."""
    org = _portal_org(auth, "payer")
    body = json_body(request)
    decision = _authorize(auth, "read:coverage", organization_public_id=org)
    with tenant_transaction():
        answer = sponsor.check_entitlement(
            organization_ref=org,
            member_id=body.get("member_id"),
            category=body.get("category"),
            on=body.get("on"),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse(answer)


# ------------------------------------------------------------------ the exchange with partners
def _page_req(request: HttpRequest, auth: trust.Authenticated, lst: str) -> Any:
    """The page asked for (`?limit=` and/or `?cursor=`), or None for the whole list as before
    (DEV-337). The cursor is tied to this login and this list."""
    if "limit" not in request.GET and "cursor" not in request.GET:
        return None
    return pagination.PageRequest(
        limit=pagination.limit_from(request.GET.get("limit")),
        cursor=request.GET.get("cursor") or None, actor=auth.actor_public_id, lst=lst)


def _with_cursor(body: dict[str, Any], pg: Any) -> dict[str, Any]:
    if pg is not None:
        body["next_cursor"] = pg.next_cursor
    return body


def _platform_context() -> Any:
    """The exchange lives in Zoiko's own platform space; this is the context to reach it, always
    used OUTSIDE the caller's own transaction (switching tenants inside one would lose it)."""
    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if platform is None:
        raise ZoikoError(ErrorCode.SERVICE_UNAVAILABLE)
    return trust.context_for(platform["public_id"])


def _my_customer(auth: trust.Authenticated) -> str:
    return trust.tenant_public_id(auth.context.tenant_id)


def _clinic_org(auth: trust.Authenticated) -> str:
    """Clinic staff or a doctor, working for a clinic."""
    org = _catalog_org(auth)
    if not _clinic_side(auth) or org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


def _partner_tenants() -> list[dict[str, str]]:
    return [t for t in trust.list_tenants() if t["type"] == "partner" and t["status"] == "active"]


@endpoint("GET")
def exchange_partners(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The partners a clinic may send a request to (name and id only), and whether this clinic has
    disconnected from one (T-39, DEV-857): a disconnected partner takes no new requests."""
    _clinic_org(auth)
    with tenant_transaction(_platform_context()):
        off = exchange.disconnected_partners(_my_customer(auth))
    return JsonResponse(
        {
            "partners": [
                {"id": t["public_id"], "name": t["name"], "disconnected": t["public_id"] in off}
                for t in _partner_tenants()
            ],
            "can_disconnect": "R13" in auth.roles,
        }
    )


@endpoint("POST")
def exchange_partner_step(
    request: HttpRequest, auth: trust.Authenticated, partner_id: str, step: str
) -> HttpResponse:
    """disconnect {reason} | reconnect: this clinic stops, or starts again, working with one
    partner (T-39, DEV-857). Disconnecting holds every request still open with it for the person
    who sent it to decide; reconnecting lets them carry on. A clinic administrator only."""
    org = _clinic_org(auth)
    if step not in ("disconnect", "reconnect"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:referral", organization_public_id=org)
    partner = next(
        (t for t in trust.list_tenants()
         if t["type"] == "partner" and t["public_id"] == partner_id), None)
    if partner is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        if step == "disconnect":
            done = exchange.disconnect(
                clinic_ref=mine, partner_ref=partner_id,
                reason=json_body(request).get("reason"), actor_ref=auth.actor_public_id)
        else:
            done = exchange.reconnect(
                clinic_ref=mine, partner_ref=partner_id, actor_ref=auth.actor_public_id,
                partner_active=partner["status"] == "active")
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action=f"exchange.partner_{step}",
            object_type="exchange_partner",
            object_ref=partner_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
    return JsonResponse({"connection": {**done, "name": partner["name"]}})


@endpoint("GET", "POST")
def exchange_requests(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: requests this clinic sent (a doctor: only for their own patients).
    POST {partner, kind, label, token, urgency, patient}: send one. References and status only."""
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    if request.method == "POST":
        body = json_body(request)
        # DEV-365: a lab order is diagnostics; a pharmacy or home-care request sends a patient's
        # details to a partner, which is record exchange.
        kind = body.get("kind")
        exchange_capability = "diagnostics" if kind == "lab_order" else "record_exchange"
        require_feature(exchange_capability)
        require_user_fit(exchange_capability, auth)
        person = text(body, "patient")
        _authorize(auth, "write:referral", organization_public_id=org, subject_ref=person)
        require_patient_age(exchange_capability, person)    # AT07: the patient's age (DEV-704)
        if "R03" in auth.roles:
            _credentials_in_force(auth, org)
        target = next(
            (t for t in _partner_tenants() if t["public_id"] == body.get("partner")), None
        )
        if target is None:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["partner"])

        # Read here, not inside send(): the API description lists the fields read in this function.
        kind, token, label = body.get("kind"), body.get("token"), body.get("label")
        urgency, order_code = body.get("urgency") or "routine", body.get("order_code") or ""

        def send() -> dict[str, Any]:
            with tenant_transaction(_platform_context()):
                made = exchange.send(
                    from_tenant_ref=mine,
                    from_name=auth.tenant_name,
                    to_tenant_ref=target["public_id"],
                    to_name=target["name"],
                    kind=kind,
                    subject_token=token,
                    person_ref=person,
                    label=label,
                    urgency=urgency,
                    actor_ref=auth.actor_public_id,
                    order_code=order_code,
                )
            with tenant_transaction():
                evidence.record(
                    actor_ref=auth.actor_public_id,
                    action="exchange.send",
                    object_type="exchange_request",
                    object_ref=made["id"],
                    outcome=evidence.AuditOutcome.ALLOWED,
                )
                evidence.record_disclosure(
                    person_ref=person, kind="request", record_ref=made["id"],
                    recipient_ref=made["partner_ref"], recipient_name=made["partner"],
                    organization_ref=org, actor_ref=auth.actor_public_id)
                exchange.announce_consent_needed(
                    request_ref=made["id"], person_ref=person, kind=made["kind"]
                )
            return {"id": made["id"]}

        # AT24 (DEV-622): a retried send with the same Idempotency-Key makes no second order.
        with tenant_transaction():
            outcome = _once(request, auth, scope="POST /exchange/requests", body=body, work=send)
        with tenant_transaction(_platform_context()):
            out = [exchange.sent_one(str(outcome.result["id"]), mine)]
        _add_names(auth, out, "patient")  # runs a policy check: outside a transaction
        response = JsonResponse({"request": out[0]}, status=200 if outcome.replayed else 201)
        response["Idempotent-Replayed"] = "true" if outcome.replayed else "false"
        return response
    if not _is_doctor(auth):
        _authorize(auth, "read:referral", organization_public_id=org)
    persons = None
    if _is_doctor(auth):
        with tenant_transaction():
            mine_patients = sorted(
                {c["person_ref"] for c in trust.care_patients(auth.actor_public_id)}
            )
        persons = [
            p
            for p in mine_patients
            if is_allowed(  # outside a transaction
                auth, "read:referral", organization_public_id=org, subject_ref=p
            )
        ]
    only = request.GET.get("patient") or ""
    if only:            # DEV-814: one patient's requests (the doctor's episode view)
        if persons is None:
            _authorize(auth, "read:referral", organization_public_id=org, subject_ref=only)
            persons = [only]
        else:
            persons = [p for p in persons if p == only]
    paged = "limit" in request.GET or "cursor" in request.GET
    next_cursor: str | None = None
    with tenant_transaction(_platform_context()):
        if paged:
            rows, next_cursor = exchange.page_sent(
                tenant_ref=mine,
                person_refs=persons,
                state=request.GET.get("state") or None,
                limit=pagination.limit_from(request.GET.get("limit")),
                cursor=request.GET.get("cursor") or None,
                actor_ref=auth.actor_public_id,
            )
        else:
            rows = exchange.list_sent(
                tenant_ref=mine, person_refs=persons, state=request.GET.get("state") or None
            )
    _add_names(auth, rows, "patient")
    with tenant_transaction():
        labels = trust.actor_labels()
        handed = workflow.handoffs.for_results([r["id"] for r in rows])     # T-57, DEV-862
    checking = identity_held([r["patient"] for r in rows])     # DEV-385
    for row in rows:
        row["identity_check_open"] = row["patient"] in checking
        row["hold_owner_name"] = labels.get(row["hold_owner"], "") if row["hold_owner"] else ""
        row["hold_mine"] = bool(row["hold_owner"]) and row["hold_owner"] == auth.actor_public_id
        row["handoff"] = _handoff_summary(handed.get(row["id"]), labels)
    return JsonResponse({"requests": rows, **({"next_cursor": next_cursor} if paged else {})})


def _handoff_summary(h: dict[str, Any] | None, labels: dict[str, str]
                     ) -> dict[str, Any] | None:
    """Where a reviewed result's follow-up is (DEV-862): offered and waiting, accepted, or back
    with its sender (declined or timed out, and whether the administrator was told)."""
    if h is None:
        return None
    return {"id": h["id"], "state": h["state"], "holder_name": labels.get(h["holder"], ""),
            "to_name": labels.get(h["to"], ""), "decided_at": h["decided_at"],
            "due_at": h["due_at"], "escalated": h["escalated_at"] is not None}


def _patient_followup(h: dict[str, Any] | None, labels: dict[str, str]) -> dict[str, Any]:
    """What the patient may know (DEV-862): only an ACCEPTED follow-up, and by whom. An offer
    nobody has taken yet is not shown, so the patient is never told more than is true."""
    if h is None or h["state"] != "accepted":
        return {"followup_by": "", "followup_since": None}
    return {"followup_by": labels.get(h["holder"], ""), "followup_since": h["decided_at"]}


def _is_doctor(auth: trust.Authenticated) -> bool:
    return home_for(auth.actor_type, list(auth.roles), auth.tenant_type) == "clinician"


@endpoint("POST")
def exchange_request_step(
    request: HttpRequest, auth: trust.Authenticated, request_id: str, step: str
) -> HttpResponse:
    """cancel | review | followup. Reviewing is a clinician's own step: delivery is never review.
    followup: a clinician takes on the next step after a review (DEV-610)."""
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    if step not in ("cancel", "review", "followup"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    clinical = step in ("review", "followup")
    if clinical and "R03" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if clinical:
        _credentials_in_force(auth, org)
    with tenant_transaction(_platform_context()):
        person = exchange.person_of(request_id, mine)
    _authorize(
        auth,
        "attest:referral" if clinical else "write:referral",
        organization_public_id=org,
        subject_ref=person,
    )
    version: int | None = None
    message = ""
    if step == "review":
        # Never reviewed while it may belong to the other record of a duplicate pair (DEV-385).
        refuse_if_identity_held(person)
        # The version of the result the doctor read (DEV-373): a review of anything else is refused.
        sent = json_body(request).get("version")
        if isinstance(sent, bool) or not isinstance(sent, int) or sent < 1:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["version"])
        version = sent
        message = exchange.clean_patient_message(json_body(request).get("message"))  # DEV-811
    with tenant_transaction(_platform_context()):
        if step == "followup":
            refuse_if_identity_held(person)
            done = exchange.accept_followup(
                request_ref=request_id, tenant_ref=mine, actor_ref=auth.actor_public_id)
        else:
            done = exchange.clinic_step(
                request_ref=request_id, tenant_ref=mine, step=step,
                actor_ref=auth.actor_public_id, version=version, message=message,
            )
    changed = done.pop("changed", False)
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action=f"exchange.{step}",
            object_type="exchange_request",
            object_ref=request_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
        if step == "cancel" and changed:  # T-35 (DEV-856): an unsent order never goes
            _cancel_unsent_order(request_id, "request_cancelled", auth.actor_public_id)
        if step == "review" and changed:  # tell the patient once, in the clinic's own space
            exchange.announce_reviewed(request_ref=request_id, person_ref=person, kind=done["kind"])
    out = [done]
    _add_names(auth, out, "patient")
    return JsonResponse({"request": out[0]})


@endpoint("GET")
def exchange_history(
    request: HttpRequest, auth: trust.Authenticated, request_id: str
) -> HttpResponse:
    """The steps of one request, for the clinic that sent it or the partner it went to."""
    org = _catalog_org(auth)
    area = home_for(auth.actor_type, list(auth.roles), auth.tenant_type)
    if org is None or area not in ("operations", "clinician", "partner"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction(_platform_context()):
        steps = exchange.history(request_ref=request_id, tenant_ref=_my_customer(auth))
    return JsonResponse({"history": steps})


# What a patient may read, by the kind of request (the role table decides, per patient).
_EXCHANGE_READ = {
    "lab_order": "read:diagnostic",
    "pharmacy_request": "read:medication",
    "homecare_referral": "read:referral",
}


@endpoint("GET")
def exchange_mine(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The patient's (or guardian's) own requests: what was asked of whom and how far it has got.
    Shown only for people they may read; never an order number, a reference or a reason."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    mine = _my_customer(auth)
    pg = _page_req(request, auth, "exchange_mine")
    with tenant_transaction(_platform_context()):
        rows = exchange.list_for_patients(tenant_ref=mine, person_refs=reachable, page=pg)
    # Held while the patient is in an open duplicate-record case (DEV-385): no values shown.
    checking = identity_held([r["person"] for r in rows])
    unchecked = unverified_held(auth, [r["person"] for r in rows])    # AT-01 (DEV-671)
    for r in rows:
        if r["person"] in checking:
            r["values_ready"] = False
            r["held"] = r.get("held") or IDENTITY_CHECK
        elif r["person"] in unchecked:
            r["values_ready"] = False
            r["held"] = r.get("held") or UNVERIFIED
    readable = {
        operation: allowed_among(
            auth, operation,
            [r["person"] for r in rows if _EXCHANGE_READ[r["kind"]] == operation])
        for operation in sorted({_EXCHANGE_READ[r["kind"]] for r in rows})
    }
    out = [{k: v for k, v in r.items() if k != "person"}
           for r in rows if r["person"] in readable[_EXCHANGE_READ[r["kind"]]]]
    with tenant_transaction():
        handed = workflow.handoffs.for_results([r["id"] for r in out])     # T-57, DEV-862
        labels = trust.actor_labels()
    for r in out:
        r.update(_patient_followup(handed.get(r["id"]), labels))
    return JsonResponse(_with_cursor({"requests": out}, pg))


@endpoint("GET")
def exchange_mine_values(
    request: HttpRequest, auth: trust.Authenticated, request_id: str
) -> HttpResponse:
    """The measured values of one of the patient's own results, a day after a doctor reviewed it
    (DEV-332). Only the patient themselves (a guardian holds no "records" part, DEV-110)."""
    mine = _my_customer(auth)
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    with tenant_transaction(_platform_context()):
        rows = exchange.list_for_patients(tenant_ref=mine, person_refs=reachable)
    found = next((r for r in rows if r["id"] == request_id), None)
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if not is_allowed(auth, _EXCHANGE_READ[found["kind"]], subject_ref=found["person"]):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if identity_held([found["person"]]):        # held during a duplicate-record check (DEV-385)
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if unverified_held(auth, [found["person"]]):    # identity not checked yet (AT-01, DEV-671)
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction(_platform_context()):
        got = exchange.patient_values(
            request_ref=request_id, tenant_ref=mine, person_refs=[found["person"]],
            actor_ref=auth.actor_public_id,
        )
    return JsonResponse({"result": got})


@endpoint("GET")
def exchange_mine_detail(
    request: HttpRequest, auth: trust.Authenticated, request_id: str
) -> HttpResponse:
    """One of my results with where it came from (DEV-441): who asked, which lab sent it, each
    version and correction, who reviewed it and when, and its values once I may see them. The
    same checks as the values: the patient, or a guardian allowed this kind of record."""
    mine = _my_customer(auth)
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    with tenant_transaction(_platform_context()):
        rows = exchange.list_for_patients(tenant_ref=mine, person_refs=reachable)
    found = next((r for r in rows if r["id"] == request_id), None)
    if found is None or not is_allowed(auth, _EXCHANGE_READ[found["kind"]],
                                       subject_ref=found["person"]):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    held = identity_held([found["person"]])     # a duplicate-record check (DEV-385)
    with tenant_transaction(_platform_context()):
        got = exchange.patient_result_detail(
            request_ref=request_id, tenant_ref=mine, person_refs=[found["person"]],
            actor_ref=auth.actor_public_id)
    got = result_checks.checked(got, found["person"])    # a wrong answer is a failure (E-02)
    if held:
        got.update(held="identity_check", values=None)
    elif unverified_held(auth, [found["person"]]):     # identity not checked yet (DEV-671)
        got.update(held=UNVERIFIED, values=None)
    with tenant_transaction():
        labels = trust.actor_labels()
        got["reviewed_by"] = labels.get(got.pop("reviewed_by_ref"), "")
        got.update(_patient_followup(
            workflow.handoffs.for_results([request_id]).get(request_id), labels))
    got.pop("person", None)
    return JsonResponse({"result": got})


@endpoint("GET")
def exchange_mine_trend(
    request: HttpRequest, auth: trust.Authenticated, request_id: str
) -> HttpResponse:
    """The historical trend of one measured value across this patient's reviewed results, a day
    after a doctor reviewed them (DEV-372). Only the patient themselves (or an authorized guardian
    with records access)."""
    mine = _my_customer(auth)
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    with tenant_transaction(_platform_context()):
        rows = exchange.list_for_patients(tenant_ref=mine, person_refs=reachable)
    found = next((r for r in rows if r["id"] == request_id), None)
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if not is_allowed(auth, _EXCHANGE_READ[found["kind"]], subject_ref=found["person"]):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if (not found["values_ready"] or identity_held([found["person"]])
            or unverified_held(auth, [found["person"]])):          # AT-01 (DEV-671)
        # Asked from a result the patient may not see yet (as for its own values), or one held
        # during a duplicate-record check (DEV-385): not found.
        raise ZoikoError(ErrorCode.NOT_FOUND)
    key = request.GET.get("key")
    with tenant_transaction(_platform_context()):
        points = exchange.patient_value_trend(
            person_ref=found["person"], tenant_ref=mine, key=key,
            actor_ref=auth.actor_public_id,
        )
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id, action="exchange.patient_trend_read",
            object_type="exchange_request", object_ref=request_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
    return JsonResponse({"points": points})


@endpoint("POST")
def exchange_mine_step(
    request: HttpRequest, auth: trust.Authenticated, request_id: str, step: str
) -> HttpResponse:
    """The patient (or a guardian) answers a request made for them: agree (to tell the partner
    their name and birth date, for this order only), decline, or withdraw an agreement."""
    if step not in ("agree", "decline", "withdraw"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    mine = _my_customer(auth)
    with tenant_transaction():
        reachable = set(trust.reachable_persons(auth.actor_public_id))
    with tenant_transaction(_platform_context()):
        person = exchange.person_of(request_id, mine)
        kind = exchange.sent_kind_of(request_id, mine)
    if person not in reachable:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    decision = _authorize(auth, _EXCHANGE_READ[kind], subject_ref=person)
    profile: dict[str, str] = {}
    if step == "agree":
        # AT34 (DEV-608): agreeing sends details to the partner, so the market must still allow it.
        require_feature("diagnostics" if kind == "lab_order" else "record_exchange")
        with tenant_transaction():
            profile = trust.get_person_profiles([person]).get(person, {})
    with tenant_transaction(_platform_context()):
        if step == "agree":
            done = exchange.grant_consent(
                request_ref=request_id,
                tenant_ref=mine,
                actor_ref=auth.actor_public_id,
                name=profile.get("name", ""),
                birth_date=profile.get("birth_date", ""),
            )
        elif step == "decline":
            done = exchange.decline_consent(
                request_ref=request_id, tenant_ref=mine, actor_ref=auth.actor_public_id
            )
        else:
            done = exchange.withdraw_consent(
                request_ref=request_id, tenant_ref=mine, actor_ref=auth.actor_public_id
            )
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action=f"exchange.consent_{step}",
            object_type="exchange_request",
            object_ref=request_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
        if step != "decline":             # declining releases nothing
            evidence.record_disclosure(
                person_ref=person, kind="request", record_ref=request_id,
                stage="released" if step == "agree" else "withdrawn",
                recipient_name=done["partner"], actor_ref=auth.actor_public_id)
        if step == "withdraw":            # T-35 (DEV-856): an order not yet sent never goes
            _cancel_unsent_order(request_id, "consent_withdrawn", auth.actor_public_id)
    if step == "agree":
        _send_order(auth, request_id, mine, person, _EXCHANGE_READ[kind], decision)
    return JsonResponse({"request": {k: v for k, v in done.items() if k != "person"}})


def _cancel_unsent_order(request_id: str, reason: str, actor_ref: str) -> None:
    """T-35 (DEV-856): the order to the lab's own system is no longer wanted. If it was never
    sent, it never will be; if it may have arrived, it is left to reconciliation. Runs in the
    clinic's space, inside the caller's transaction."""
    from modules.connector import api as connector

    connector.cancel_unsent(subject_ref=request_id, operation_type="exchange.order",
                            reason=reason, actor_ref=actor_ref)


def _send_order(
    auth: trust.Authenticated, request_id: str, clinic_ref: str, person: str, operation: str,
    decision: policy.Decision,
) -> None:
    """The patient's agreement sends a coded order to the lab's own system, if it has chosen one
    that Zoiko has put live (DEV-323, FHIR step 3). The patient's own "I agree" is the authority:
    it is the receipt, so "who asked" stays true in the audit. Asking twice sends once (the key is
    per request and agreement). A failure never undoes the agreement: the lab still sees the order
    in the partner app."""
    from modules.connector import api as connector

    try:
        with tenant_transaction(_platform_context()):
            order = exchange.order_to_send(request_ref=request_id, tenant_ref=clinic_ref)
        if order is None:
            return
        # The lab's choice across ALL its organisations (DEV-341): the database gives them in no
        # fixed order, so "the first one" sent an order only some of the time. Exactly one
        # chosen system sends; two different choices are not guessed between.
        with tenant_transaction(trust.context_for(order["partner"])):
            chosen = {trust.booking_system_of(o) for o in trust.organization_names()} - {""}
        if len(chosen) != 1:
            if len(chosen) > 1:
                logging.getLogger("zoiko.orders").warning("lab has several order systems")
            return
        system = chosen.pop()
        # Live, and certified for this kind of order in the clinic's country (T-44, DEV-858).
        region = trust.tenant_country(require_context().tenant_id) or ""
        if not connector.is_live(system, region=region, use_case=order["payload"]["kind"]):
            return
        with tenant_transaction():
            clinic_orgs = sorted(trust.organization_names())
            connector.request_operation(
                connector_key=system, operation_type="exchange.order", subject_ref=request_id,
                organization_ref=clinic_orgs[0] if clinic_orgs else "",
                idempotency_key=order["key"], request=order["payload"],
                requested_by_ref=auth.actor_public_id, decision=decision,
                authorized_as=operation, receipt_subject_ref=person,
                receipt_without_organization=True,
            )
    except Exception as exc:  # noqa: BLE001 - the agreement stands; the lab still has the app
        logging.getLogger("zoiko.orders").warning("order send failed: %s", type(exc).__name__)


# ------------------------------------------------------------------ the lab's PDF (DEV-345)
@endpoint("POST")
def exchange_incoming_attachment(
    request: HttpRequest, auth: trust.Authenticated, request_id: str
) -> HttpResponse:
    """The lab attaches its PDF report to a delivered result: the raw file as the request body,
    `?filename=`. At most 5 MB; read here with that cap, not Django's general one."""
    org = _portal_org(auth, "partner")
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        kind = exchange.kind_of(request_id, mine)
    if exchange.role_for(kind) not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:partner", organization_public_id=org)
    data = request.read(5 * 1024 * 1024 + 1)
    with tenant_transaction(_platform_context()):
        done = exchange.attach_pdf(request_ref=request_id, tenant_ref=mine,
                                   actor_ref=auth.actor_public_id,
                                   filename=request.GET.get("filename"), data=data)
    return JsonResponse({"attachment": done}, status=201)


@endpoint("GET")
def exchange_request_attachments(
    request: HttpRequest, auth: trust.Authenticated, request_id: str
) -> HttpResponse:
    """The files on a result (names, sizes, scan state), for the ordering clinic's treating
    doctor or the lab that sent them."""
    mine = _my_customer(auth)
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) == "partner":
        org = _portal_org(auth, "partner")
        _authorize(auth, "read:partner", organization_public_id=org)
    else:
        org = _clinic_org(auth)
        _clinician_only(auth)
        with tenant_transaction(_platform_context()):
            person = exchange.person_of(request_id, mine)
        _authorize(auth, "read:diagnostic", organization_public_id=org, subject_ref=person)
    with tenant_transaction(_platform_context()):
        rows = exchange.list_attachments(request_ref=request_id, tenant_ref=mine)
    return JsonResponse({"attachments": rows})


@endpoint("GET")
def exchange_request_attachment_file(
    request: HttpRequest, auth: trust.Authenticated, request_id: str, attachment_id: str
) -> HttpResponse:
    """The PDF itself, for the ordering clinic's treating doctor only, and only once scanned
    clean. Recorded. Sent as a download, never shown inside the app."""
    org = _clinic_org(auth)
    _clinician_only(auth)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = exchange.person_of(request_id, mine)
    _authorize(auth, "read:diagnostic", organization_public_id=org, subject_ref=person)
    with tenant_transaction(_platform_context()):
        name, data = exchange.open_attachment(
            request_ref=request_id, attachment_ref=attachment_id, tenant_ref=mine,
            actor_ref=auth.actor_public_id)
    with tenant_transaction():
        evidence.record(actor_ref=auth.actor_public_id, action="exchange.attachment_opened",
                        object_type="exchange_request", object_ref=request_id,
                        outcome=evidence.AuditOutcome.ALLOWED)
    response = HttpResponse(data, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@endpoint("GET")
def exchange_request_trend(
    request: HttpRequest, auth: trust.Authenticated, request_id: str
) -> HttpResponse:
    """?key=<SNOMED code or value name>: that value across this patient's results at the clinic,
    oldest first (DEV-339). The same rule as reading a result: a treating doctor only."""
    org = _clinic_org(auth)
    _clinician_only(auth)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = exchange.person_of(request_id, mine)
    _authorize(auth, "read:diagnostic", organization_public_id=org, subject_ref=person)
    with tenant_transaction(_platform_context()):
        points = exchange.value_trend(
            person_ref=person, tenant_ref=mine, key=request.GET.get("key"),
            actor_ref=auth.actor_public_id)
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id, action="exchange.trend_read",
            object_type="exchange_request", object_ref=request_id,
            outcome=evidence.AuditOutcome.ALLOWED)
    return JsonResponse({"points": points})


@endpoint("GET")
def exchange_request_result(
    request: HttpRequest, auth: trust.Authenticated, request_id: str
) -> HttpResponse:
    """The lab's summary of a delivered result and its rating (normal, abnormal, critical). A
    treating doctor of that patient only: not clinic staff, not the patient. Every read is
    recorded."""
    org = _clinic_org(auth)
    _clinician_only(auth)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = exchange.person_of(request_id, mine)
    _authorize(auth, "read:diagnostic", organization_public_id=org, subject_ref=person)
    with tenant_transaction(_platform_context()):
        got = exchange.read_result(
            request_ref=request_id, tenant_ref=mine, actor_ref=auth.actor_public_id
        )
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action="exchange.result_read",
            object_type="exchange_request",
            object_ref=request_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
    return JsonResponse({"result": got})


@endpoint("GET")
def staff_held_results(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Results a partner sent that did not match their request (DEV-377): held, reaching nobody,
    until clinic staff release them (two people) or send them back."""
    org = _clinic_org(auth)
    if not _is_staff(auth):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:referral", organization_public_id=org)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        rows, closed = exchange.list_held(mine), exchange.list_closed_held(mine)
    return JsonResponse({"held": rows, "closed": closed})


@endpoint("POST")
def staff_held_result_step(
    request: HttpRequest, auth: trust.Authenticated, held_id: str, step: str
) -> HttpResponse:
    """propose | confirm (a different person) | reject {note}."""
    org = _clinic_org(auth)
    if not _is_staff(auth):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:referral", organization_public_id=org)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        done = exchange.decide_held(held_ref=held_id, tenant_ref=mine, step=step,
                                    actor_ref=auth.actor_public_id,
                                    note=json_body(request).get("note", ""))
    partner_ref = done.pop("partner_ref")
    if step == "confirm":           # DEV-581: a critical result held back must alert once filed
        _alert_critical(done["request"], partner_ref)
    return JsonResponse({"held": done})


def _credentials_in_force(auth: trust.Authenticated, org: str | None) -> None:
    """DEV-378: where the clinic enforces credentials, a doctor acts only while their checked
    registration is in force. Refused with POLICY_DENIED, field "credentials"."""
    if org is None:
        return
    with tenant_transaction():
        allowed = trust.credentials_allow(auth.actor_public_id, org)
    if not allowed:
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["credentials"])


# ------------------------------------------------------------------ care plans (DEV-386)
@endpoint("GET", "POST")
def clinician_patient_care_plans(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """GET: the patient's care plans, with earlier versions of the goals. POST {title, goals}:
    a new plan (a doctor with a care link)."""
    from modules.careplan import api as careplan

    org = _clinic_org(auth)
    if request.method == "POST":
        _clinician_only(auth)
        _authorize(auth, "write:note", organization_public_id=org, subject_ref=person_id)
        _credentials_in_force(auth, org)
        body = json_body(request)
        with tenant_transaction():
            made = careplan.create(person_ref=person_id, organization_ref=org or "",
                                   title=body.get("title"), goals=body.get("goals"),
                                   by=auth.actor_public_id)
        return JsonResponse({"plan": made}, status=201)
    _authorize(auth, "read:person", organization_public_id=org, subject_ref=person_id)
    with tenant_transaction():
        rows = careplan.for_person(person_id)
        labels = trust.actor_labels()
    for p in rows:
        p["changed_by_name"] = labels.get(p["changed_by"], "")
        for t in p["tasks"]:
            t["owner_name"] = labels.get(t["owner"], "") if t["owner"] else ""
    return JsonResponse({"plans": rows, "staff": [
        {"id": c, "name": labels.get(c, c)} for c in workflow.handoffs.recipients(org or "")]})


@endpoint("POST")
def clinician_care_plan_step(
    request: HttpRequest, auth: trust.Authenticated, plan_id: str, step: str
) -> HttpResponse:
    """goals {goals, version} (a doctor) | task {title, owner_kind, owner, due_on} | close."""
    from modules.careplan import api as careplan

    org = _clinic_org(auth)
    with tenant_transaction():
        person = careplan.person_of(plan_id)
    body = json_body(request)
    if step == "goals":
        _clinician_only(auth)
        _authorize(auth, "write:note", organization_public_id=org, subject_ref=person)
        _credentials_in_force(auth, org)
        with tenant_transaction():
            done = careplan.change_goals(plan_ref=plan_id, goals=body.get("goals"),
                                         expected_version=body.get("version"),
                                         by=auth.actor_public_id)
        return JsonResponse({"plan": done})
    # Doctors act on a plan as clinical work (write:note); clinic staff as administration.
    operation = "write:note" if "R03" in auth.roles else "write:person"
    _authorize(auth, operation, organization_public_id=org, subject_ref=person)
    with tenant_transaction():
        if step == "task":
            made = careplan.add_task(plan_ref=plan_id, title=body.get("title"),
                                     owner_kind=body.get("owner_kind"),
                                     owner_ref=body.get("owner"), due_on=body.get("due_on"),
                                     by=auth.actor_public_id)
            return JsonResponse({"task": made}, status=201)
        if step == "close":
            return JsonResponse({"plan": careplan.close(plan_ref=plan_id,
                                                        by=auth.actor_public_id)})
    raise ZoikoError(ErrorCode.NOT_FOUND)


@endpoint("POST")
def care_task_step(request: HttpRequest, auth: trust.Authenticated, task_id: str, status: str
                   ) -> HttpResponse:
    """done | cancelled | open. Clinic staff and doctors for any task; a patient (or guardian)
    marks their own task done."""
    from modules.careplan import api as careplan

    with tenant_transaction():
        person = careplan.task_person(task_id)
    patient_side = home_for(auth.actor_type, list(auth.roles), auth.tenant_type) == "patient"
    if patient_side:
        if person not in _my_people(auth, "read:person"):
            raise ZoikoError(ErrorCode.NOT_FOUND)
    else:
        _authorize(auth, "write:note" if "R03" in auth.roles else "write:person",
                   organization_public_id=_clinic_org(auth), subject_ref=person)
    with tenant_transaction():
        done = careplan.set_task(task_ref=task_id, status=status, by=auth.actor_public_id,
                                 as_patient=patient_side)
    return JsonResponse({"task": done})


@endpoint("POST")
def care_task_owner(request: HttpRequest, auth: trust.Authenticated, task_id: str
                    ) -> HttpResponse:
    """{owner}: give an open staff task to a colleague at this clinic (DEV-588)."""
    from modules.careplan import api as careplan

    with tenant_transaction():
        person = careplan.task_person(task_id)
    org = _clinic_org(auth)
    _authorize(auth, "write:note" if "R03" in auth.roles else "write:person",
               organization_public_id=org, subject_ref=person)
    body = json_body(request)
    with tenant_transaction():
        done = careplan.assign_task(
            task_ref=task_id, owner_ref=body.get("owner"),
            allowed=workflow.handoffs.recipients(org or ""), by=auth.actor_public_id)
    return JsonResponse({"task": done})


@endpoint("GET")
def my_care_plans(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The patient's own active care plans: goals as the clinic wrote them, and the tasks."""
    from modules.careplan import api as careplan

    people = _my_people(auth, "read:person")
    unchecked = unverified_held(auth, list(people))       # identity not checked yet (DEV-671)
    people = [p for p in people if p not in unchecked]
    with tenant_transaction():
        rows = careplan.for_people(people)
        labels = trust.actor_labels()
    for p in rows:
        for t in p["tasks"]:
            t["owner_name"] = labels.get(t["owner"], "the clinic") if t["owner"] else "you"
    return JsonResponse({"plans": rows, "held": UNVERIFIED if unchecked else None})


# ------------------------------------------------------------------ prescriptions (DEV-385)
@endpoint("GET", "POST")
def clinician_patient_prescriptions(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """GET: the patient's prescriptions with what each pharmacy says it dispensed (the
    reconciliation view). POST {medicine, code?, dose, quantity, source_ref}: record one the
    doctor issued in their own clinical system."""
    from modules.medication import api as medication

    _clinician_only(auth)
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    if request.method == "POST":
        _authorize(auth, "write:medication", organization_public_id=org, subject_ref=person_id)
        _credentials_in_force(auth, org)
        body = json_body(request)
        with tenant_transaction():
            made = medication.issue(
                person_ref=person_id, organization_ref=org or "",
                prescriber_ref=auth.actor_public_id, medicine=body.get("medicine"),
                code=body.get("code"), dose=body.get("dose"), quantity=body.get("quantity"),
                source_ref=body.get("source_ref"))
        return JsonResponse({"prescription": made}, status=201)
    _authorize(auth, "read:medication", organization_public_id=org, subject_ref=person_id)
    with tenant_transaction():
        rows = medication.for_person(person_id, with_dose=True)
        labels = trust.actor_labels()
    sent = {r["request_ref"] for r in rows if r["request_ref"]}
    with tenant_transaction(_platform_context()):
        requests = {r["id"]: r for r in exchange.list_sent(tenant_ref=mine)
                    if r["id"] in sent} if sent else {}
    for r in rows:
        r["prescriber_name"] = labels.get(r["prescriber"], "")
        found = requests.get(r["request_ref"])
        r["pharmacy"] = found["partner"] if found else None
        r["pharmacy_state"] = found["state"] if found else None
        r["fulfilment"] = found.get("fulfilment") if found else None
        r["pharmacy_note"] = found.get("decision_note") if found else None
    return JsonResponse({"prescriptions": rows})


@endpoint("POST")
def clinician_prescription_step(
    request: HttpRequest, auth: trust.Authenticated, prescription_id: str, step: str
) -> HttpResponse:
    """send {partner} (a pharmacy partner) | cancel (only before it is sent)."""
    from modules.medication import api as medication

    _clinician_only(auth)
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    if step not in ("send", "cancel"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction():
        found = medication.get(prescription_id)
    _authorize(auth, "write:medication", organization_public_id=org, subject_ref=found["person"])
    if step == "cancel":
        with tenant_transaction():
            done = medication.cancel(prescription_id, by=auth.actor_public_id)
        return JsonResponse({"prescription": done})   # stopping one is always allowed
    _credentials_in_force(auth, org)
    require_feature("record_exchange")
    target = next((t for t in _partner_tenants()
                   if t["public_id"] == json_body(request).get("partner")), None)
    if target is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["partner"])
    with tenant_transaction():      # before anything goes to the pharmacy (AT-04, DEV-672)
        medication.check_prescriber(auth.actor_public_id, org or "")
    with tenant_transaction(_platform_context()):
        sent = exchange.send(
            from_tenant_ref=mine, from_name=auth.tenant_name, to_tenant_ref=target["public_id"],
            to_name=target["name"], kind="pharmacy_request", subject_token=found["source_ref"],
            person_ref=found["person"], label=found["medicine"][:80], urgency="routine",
            actor_ref=auth.actor_public_id, order_code=found["code"])
    with tenant_transaction():
        done = medication.mark_sent(prescription_id, sent["id"], by=auth.actor_public_id)
    return JsonResponse({"prescription": done})


@endpoint("GET")
def my_prescriptions(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The patient's own prescriptions: the medicine and where it went, never the dose text."""
    from modules.medication import api as medication

    people = _my_people(auth, "read:medication")
    unchecked = unverified_held(auth, list(people))       # identity not checked yet (DEV-671)
    people = [p for p in people if p not in unchecked]
    mine = _my_customer(auth)
    with tenant_transaction():
        rows = medication.for_people(people)
    with tenant_transaction(_platform_context()):
        requests = {r["id"]: r for r in exchange.list_for_patients(tenant_ref=mine,
                                                                   person_refs=people)}
    out = []
    for r in rows:
        found = requests.get(r["request_ref"])
        out.append({"id": r["id"], "person": r["person"], "medicine": r["medicine"],
                    "quantity": r["quantity"], "created_at": r["created_at"],
                    "pharmacy": found["partner"] if found else None,
                    "state": found["state"] if found else r["state"],
                    "fulfilment": found.get("fulfilment") if found else None})
    return JsonResponse({"prescriptions": out, "held": UNVERIFIED if unchecked else None})


# ------------------------------------------------------------------ prior authorization (DEV-384)
@endpoint("GET", "POST")
def claim_authorizations(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: this clinic's authorization requests. POST {payer, patient, member_id, category,
    label}: ask a payer to approve a service before it happens."""
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    if request.method == "POST":
        body = json_body(request)
        person = text(body, "patient")
        _authorize(auth, "write:coverage", organization_public_id=org, subject_ref=person)
        target = next((t for t in trust.list_tenants() if t["type"] == "payer"
                       and t["status"] == "active" and t["public_id"] == body.get("payer")), None)
        if target is None:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["payer"])
        with tenant_transaction(_platform_context()):
            made = claim.authorizations.request(
                from_tenant_ref=mine, from_name=auth.tenant_name,
                to_tenant_ref=target["public_id"], to_name=target["name"], person_ref=person,
                member_id=body.get("member_id"), category=body.get("category"),
                label=body.get("label"), actor_ref=auth.actor_public_id)
        return JsonResponse({"authorization": made}, status=201)
    _authorize(auth, "read:coverage", organization_public_id=org)
    with tenant_transaction(_platform_context()):
        rows = claim.authorizations.for_clinic(mine)
    return JsonResponse({"authorizations": rows})


@endpoint("POST")
def claim_authorization_answer(
    request: HttpRequest, auth: trust.Authenticated, auth_id: str
) -> HttpResponse:
    """The clinic sent what the payer asked for: back to the payer."""
    org = _clinic_org(auth)
    _authorize(auth, "write:coverage", organization_public_id=org)
    with tenant_transaction(_platform_context()):
        done = claim.authorizations.clinic_answer(auth_ref=auth_id, tenant_ref=_my_customer(auth),
                                                  actor_ref=auth.actor_public_id)
    return JsonResponse({"authorization": done})


@endpoint("GET")
def payer_authorizations(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _portal_org(auth, "payer")
    _authorize(auth, "read:coverage", organization_public_id=org)
    with tenant_transaction(_platform_context()):
        rows = claim.authorizations.for_payer(_my_customer(auth))
    return JsonResponse({"authorizations": rows, "decline_reasons":
                         list(claim.authorizations.DECLINE_REASONS),
                         "info_needed": list(claim.authorizations.INFO_NEEDED)})


@endpoint("POST")
def payer_authorization_step(
    request: HttpRequest, auth: trust.Authenticated, auth_id: str, step: str
) -> HttpResponse:
    """approve {payer_ref, valid_until} | decline {reason} | ask {info_needed}."""
    org = _portal_org(auth, "payer")
    _authorize(auth, "attest:coverage", organization_public_id=org)
    body = json_body(request)
    with tenant_transaction(_platform_context()):
        done = claim.authorizations.payer_decide(
            auth_ref=auth_id, tenant_ref=_my_customer(auth), step=step,
            actor_ref=auth.actor_public_id, reason=body.get("reason", ""),
            payer_ref=body.get("payer_ref", ""), valid_until=body.get("valid_until"),
            info_needed=body.get("info_needed", ""))
    return JsonResponse({"authorization": done})


# ------------------------------------------------------------------ handoffs (DEV-380, DEV-383)
@endpoint("GET", "POST")
def clinician_handoffs(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: handoffs offered to me, the ones I sent, and who I may hand to. POST {person, kind,
    to, fallback, note, start_date?, safeguarding_contact?}: offer a patient to a colleague."""
    if not set(auth.roles) & {"R03", "R04", "R09", "R13"}:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    org = _clinic_org(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if request.method == "POST":
        body = json_body(request)
        person = text(body, "person")
        _authorize(auth, "write:referral", organization_public_id=org, subject_ref=person)
        with tenant_transaction():
            made = workflow.handoffs.offer(
                person_ref=person, organization_ref=org, kind=body.get("kind", "care"),
                to_ref=body.get("to"), fallback_ref=body.get("fallback", ""),
                note=body.get("note"), by=auth.actor_public_id,
                start_date=body.get("start_date"),
                safeguarding_contact=body.get("safeguarding_contact", ""))
        return JsonResponse({"handoff": made}, status=201)
    with tenant_transaction():
        lists = workflow.handoffs.mine(auth.actor_public_id)
        colleagues = workflow.handoffs.recipients(org)
        labels = trust.actor_labels()
        names = {p: v.get("name", "") for p, v in trust.get_person_profiles(
            [h["person"] for part in lists.values() for h in part]).items()}
    for part in lists.values():
        for h in part:
            for who in ("from", "to", "fallback", "holder"):
                h[f"{who}_name"] = labels.get(h[who], "") if h[who] else ""
            h["patient_name"] = names.get(h["person"], "")
    return JsonResponse({**lists, "colleagues": [
        {"id": c, "name": labels.get(c, c)} for c in colleagues if c != auth.actor_public_id]})


@endpoint("POST")
def clinician_handoff_step(
    request: HttpRequest, auth: trust.Authenticated, handoff_id: str, step: str
) -> HttpResponse:
    """accept | decline {reason} | cancel (the sender)."""
    if step not in ("accept", "decline", "cancel"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body = json_body(request)
    with tenant_transaction():
        if step == "accept":
            done = workflow.handoffs.accept(handoff_ref=handoff_id, by=auth.actor_public_id)
        elif step == "decline":
            done = workflow.handoffs.decline(handoff_ref=handoff_id, by=auth.actor_public_id,
                                             reason=body.get("reason"))
        else:
            done = workflow.handoffs.cancel(handoff_ref=handoff_id, by=auth.actor_public_id)
    return JsonResponse({"handoff": done})


def _handoff_names(rows: list[dict[str, Any]]) -> None:
    labels = trust.actor_labels()
    for h in rows:
        for who in ("from", "to", "fallback", "holder"):
            h[f"{who}_name"] = labels.get(h[who], "") if h[who] else ""


@endpoint("GET", "POST")
def exchange_request_handoff(
    request: HttpRequest, auth: trust.Authenticated, request_id: str
) -> HttpResponse:
    """The follow-up of a reviewed partner result, handed on to a named colleague who accepts it
    (GHE-13 T-57, DEV-862). GET: its handoffs, newest first, and who it may go to. POST {to,
    fallback?, note}: a doctor (R03), or the clinic administrator (R13) when nobody accepted it in
    time. Only once the current result is reviewed and final; one open or accepted at a time."""
    if not set(auth.roles) & {"R03", "R13"}:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction(_platform_context()):
        person = exchange.person_of(request_id, mine)
        reviewed = exchange.reviewed_for_handoff(request_id, mine)
    _authorize(auth, "write:referral" if request.method == "POST" else "read:referral",
               organization_public_id=org, subject_ref=person)
    if request.method == "POST":
        if not reviewed:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["state"])
        body = json_body(request)
        with tenant_transaction():
            made = workflow.handoffs.offer(
                person_ref=person, organization_ref=org, kind=workflow.handoffs.RESULT,
                to_ref=body.get("to"), fallback_ref=body.get("fallback", ""),
                note=body.get("note"), by=auth.actor_public_id, result_ref=request_id)
            _handoff_names([made])
        return JsonResponse({"handoff": made}, status=201)
    with tenant_transaction():
        rows = workflow.handoffs.of_result(request_id)
        _handoff_names(rows)
        colleagues = workflow.handoffs.recipients(org)
        labels = trust.actor_labels()
    return JsonResponse({"handoffs": rows, "reviewed": reviewed, "colleagues": [
        {"id": c, "name": labels.get(c, c)} for c in colleagues if c != auth.actor_public_id]})


@endpoint("GET")
def my_care_handoffs(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Who is looking after the people this login may read about, after a handoff."""
    people = _my_people(auth, "read:person")
    with tenant_transaction():
        rows = workflow.handoffs.for_people(people)
        labels = trust.actor_labels()
    return JsonResponse({"handoffs": [
        {"person": h["person"], "kind": h["kind"], "now_with": labels.get(h["to"] if h["holder"] in
         (h["to"], h["fallback"]) else h["holder"], "a colleague"),
         "since": h["decided_at"], "start_date": h["start_date"]} for h in rows]})


@endpoint("POST")
def staff_urgent_failure_resolve(
    request: HttpRequest, auth: trust.Authenticated, failure_id: str
) -> HttpResponse:
    """A person reached the doctor about a critical result nobody else could (DEV-381)."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:referral", organization_public_id=org)
    with tenant_transaction():
        comms.resolve_urgent_failure(failure_id, by=auth.actor_public_id,
                                     note=text(json_body(request), "note"))
    return JsonResponse({"resolved": True})


# ------------------------------------------------------------------ emergency access (DEV-379)
@endpoint("POST")
def clinician_emergency_search(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """{name, birth_date}: the one patient who matches exactly (reference and initials), or
    none. Only for a doctor, only where the country pack allows emergency access."""
    _clinician_only(auth)
    require_feature("emergency_access")
    _credentials_in_force(auth, _clinic_org(auth))
    body = json_body(request)
    with tenant_transaction():
        found = trust.emergency.find(name=body.get("name"), birth_date=body.get("birth_date"))
    return JsonResponse({"match": found})


@endpoint("POST")
def clinician_emergency_access(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """{person, reason, note, password}: open emergency access for an hour. Every use is reviewed
    by the clinic's administrator and shown to the patient."""
    _clinician_only(auth)
    require_feature("emergency_access")
    org = _clinic_org(auth)
    _credentials_in_force(auth, org)       # GHE-06 AT-34: a lapsed registration cannot break glass
    body = json_body(request)
    with tenant_transaction():
        done = trust.emergency.start(
            actor_public_id=auth.actor_public_id, person_public_id=text(body, "person"),
            organization_ref=org or "", reason=body.get("reason"), note=body.get("note"),
            password=body.get("password"))
    return JsonResponse({"access": done}, status=201)


@endpoint("POST")
def clinician_emergency_end(
    request: HttpRequest, auth: trust.Authenticated, access_id: str,
) -> HttpResponse:
    """End your own emergency access now. Never switched off by a market: closing access is
    always allowed."""
    _clinician_only(auth)
    with tenant_transaction():
        done = trust.emergency.end(access_ref=access_id, actor_public_id=auth.actor_public_id)
    return JsonResponse({"access": done})


@endpoint("GET")
def staff_emergency_access(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The clinic administrator's list of emergency access to review (`?all=1` for every one)."""
    org = _staff_only(auth)
    if org is None or "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:evidence", organization_public_id=org)
    with tenant_transaction():
        rows = trust.emergency.for_review(org, open_only=request.GET.get("all") != "1")
        labels = trust.actor_labels()
    for r in rows:
        r["doctor_name"] = labels.get(r["doctor"], "A doctor")
    return JsonResponse({"uses": rows})


@endpoint("POST")
def staff_emergency_review(
    request: HttpRequest, auth: trust.Authenticated, access_id: str
) -> HttpResponse:
    """{outcome: appropriate | not_appropriate, note}."""
    org = _staff_only(auth)
    if org is None or "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:staff", organization_public_id=org)
    body = json_body(request)
    with tenant_transaction():
        done = trust.emergency.review(access_ref=access_id, organization_ref=org,
                                      outcome=body.get("outcome"), note=body.get("note", ""),
                                      actor_public_id=auth.actor_public_id)
    return JsonResponse({"use": done})


@endpoint("GET")
def my_emergency_access(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Emergency access to the people this login may read about: who, when and why."""
    people = _my_people(auth, "read:evidence")
    with tenant_transaction():
        rows = trust.emergency.for_people(people)
        labels = trust.actor_labels()
    return JsonResponse({"uses": [
        {"doctor": labels.get(r["doctor"], "A doctor"), "person": r["person"],
         "reason": r["reason_text"], "started_at": r["started_at"], "expires_at": r["expires_at"],
         "reviewed": r["reviewed"]} for r in rows]})


def _file_response(meta: dict[str, Any], data: bytes) -> HttpResponse:
    """Always a download, never shown inside a page (as for message attachments)."""
    response = HttpResponse(data, content_type=meta["content_type"])
    safe = meta["name"].replace('"', "")
    response["Content-Disposition"] = f'attachment; filename="{safe}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    response["Cache-Control"] = "no-store"
    return response


# -------------------------------------------------------- employer programme links (DEV-312)
@endpoint("GET", "POST")
def programme_benefits(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GHE-15 benefits navigation (DEV-663). GET: what the employer's programme says it supports
    (null if nothing yet), and the clinics it may name for occupational health. POST {categories:
    [catalogue categories], note?, occupational_health?: a clinic's id} replaces it. Employees
    linked to the programme see it under programme/mine, never as a promise of availability."""
    org = _portal_org(auth, "employer")
    mine = _my_customer(auth)
    clinics = {t["public_id"]: t["name"] for t in trust.list_tenants()
               if t["type"] == "provider_org" and t["status"] == "active"}
    if request.method == "POST":
        body = json_body(request)
        _authorize(auth, "write:program", organization_public_id=org)
        provider = body.get("occupational_health")
        if provider not in (None, "") and provider not in clinics:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["occupational_health"])
        with tenant_transaction(_platform_context()):
            made = programme.set_benefits(
                employer_tenant_ref=mine, employer_name=auth.tenant_name,
                categories=body.get("categories"), note=body.get("note"),
                actor_ref=auth.actor_public_id,
                occupational_health=(provider, clinics[provider]) if provider else None)
        return JsonResponse({"benefits": made})
    _authorize(auth, "read:program", organization_public_id=org)
    with tenant_transaction(_platform_context()):
        shown = programme.benefits_for(employer_tenant_ref=mine)
    return JsonResponse({"benefits": shown, "clinics": sorted(
        ({"id": k, "name": v} for k, v in clinics.items()), key=lambda c: c["name"].lower())})


@endpoint("POST")
def programme_handoff_mine(
    request: HttpRequest, auth: trust.Authenticated, link_id: str, step: str
) -> HttpResponse:
    """GHE-15 occupational-health handoff (DEV-664, the employee starts it). request: ask to be
    handed to the occupational-health provider the programme names, agreeing to share name, birth
    date and confirmed email with it for this handoff only. withdraw: stop, erasing what was
    shared. The employer never sees either."""
    if step not in ("request", "withdraw"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction():
        person = trust.own_person_of(auth.actor_public_id)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        linked = programme.person_of(link_id, mine)
    if not person or linked != person:                       # only for the employee themselves
        raise ZoikoError(ErrorCode.NOT_FOUND)
    _authorize(auth, "write:person", subject_ref=person)
    profile: dict[str, str] = {}
    email = ""
    if step == "request":
        with tenant_transaction():
            profile = trust.get_person_profiles([person]).get(person, {})
            email = trust.verified_login_email_of_actor(auth.actor_public_id) or ""
    with tenant_transaction(_platform_context()):
        if step == "request":
            done = programme.request_handoff(
                link_ref=link_id, clinic_tenant_ref=mine, person_refs=[person],
                actor_ref=auth.actor_public_id, name=profile.get("name", ""),
                birth_date=profile.get("birth_date", ""), email=email)
        else:
            done = programme.withdraw_handoff(
                link_ref=link_id, clinic_tenant_ref=mine, person_refs=[person],
                actor_ref=auth.actor_public_id)
    with tenant_transaction():
        evidence.record_disclosure(
            person_ref=person, kind="request", record_ref=done["id"],
            stage="released" if step == "request" else "withdrawn",
            recipient_name=done["provider"], actor_ref=auth.actor_public_id)
    return JsonResponse({"handoff": done}, status=201 if step == "request" else 200)


def _handoff_provider(auth: trust.Authenticated) -> str:
    """Staff at a clinic customer who may answer referrals: the occupational-health side."""
    _staff_only(auth)
    if not any(is_allowed(auth, "read:referral", organization_public_id=o)
               for o in held_organizations(auth)):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return _my_customer(auth)


@endpoint("GET")
def programme_handoffs(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GHE-15 (DEV-664): occupational-health handoffs employees asked for, sent to this clinic."""
    provider = _handoff_provider(auth)
    with tenant_transaction(_platform_context()):
        rows = programme.handoffs_for_provider(provider_tenant_ref=provider)
    return JsonResponse({"handoffs": rows})


@endpoint("POST")
def programme_handoff_step(
    request: HttpRequest, auth: trust.Authenticated, handoff_id: str, step: str
) -> HttpResponse:
    """accept (the person accepting becomes its named owner) | decline {note}."""
    provider = _handoff_provider(auth)
    body = json_body(request)
    with tenant_transaction(_platform_context()):
        done = programme.decide_handoff(
            handoff_ref=handoff_id, provider_tenant_ref=provider, step=step,
            actor_ref=auth.actor_public_id, note=body.get("note"))
    return JsonResponse({"handoff": done})


@endpoint("GET", "POST")
def programme_codes(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: where each member's code stands (no codes, no people). POST {member_ref}: make a
    one-time code for an enrolled member; it is shown once."""
    org = _portal_org(auth, "employer")
    mine = _my_customer(auth)
    if request.method == "POST":
        body = json_body(request)
        _authorize(auth, "write:program", organization_public_id=org)
        member = text(body, "member_ref")
        with tenant_transaction():
            enrolled = sponsor.member_active(organization_ref=org, member_ref=member)
        if not enrolled:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["member_ref"])
        with tenant_transaction(_platform_context()):
            made = programme.issue(
                employer_tenant_ref=mine, employer_name=auth.tenant_name, member_ref=member,
                actor_ref=auth.actor_public_id,
            )
        with tenant_transaction():
            evidence.record(
                actor_ref=auth.actor_public_id,
                action="programme.code_issued",
                object_type="programme_link",
                object_ref=made["id"],
                outcome=evidence.AuditOutcome.ALLOWED,
            )
        return JsonResponse({"code": made}, status=201)
    _authorize(auth, "read:program", organization_public_id=org)
    paged = "limit" in request.GET or "cursor" in request.GET
    next_cursor: str | None = None
    with tenant_transaction(_platform_context()):
        if paged:
            rows, next_cursor = programme.page_for_employer(
                employer_tenant_ref=mine,
                limit=pagination.limit_from(request.GET.get("limit")),
                cursor=request.GET.get("cursor") or None,
                actor_ref=auth.actor_public_id,
            )
        else:
            rows = programme.list_for_employer(employer_tenant_ref=mine)
    return JsonResponse({"codes": rows, **({"next_cursor": next_cursor} if paged else {})})


@endpoint("POST")
def programme_code_revoke(
    request: HttpRequest, auth: trust.Authenticated, member_ref: str
) -> HttpResponse:
    """Cancel an unused code, or end a link. That person stops being counted at once."""
    org = _portal_org(auth, "employer")
    _authorize(auth, "write:program", organization_public_id=org)
    with tenant_transaction(_platform_context()):
        done = programme.revoke(
            employer_tenant_ref=_my_customer(auth), member_ref=member_ref,
            actor_ref=auth.actor_public_id,
        )
    return JsonResponse({"code": done})


@endpoint("GET")
def programme_activity(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Appointments and visits by month for the people linked to this programme: totals only. A
    month is shown only when at least the minimum group of DIFFERENT people contributed (10 by
    default); otherwise it is hidden, never shown as a small number. Never a person, a service or
    a clinic."""
    org = _portal_org(auth, "employer")
    _authorize(auth, "read:program", organization_public_id=org)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        linked = programme.linked_by_clinic(employer_tenant_ref=mine)
    months: dict[str, dict[str, Any]] = {}
    people: set[tuple[str, str]] = set()
    for clinic_ref, persons in linked.items():
        people |= {(clinic_ref, p) for p in persons}
        with tenant_transaction(trust.context_for(clinic_ref)):
            activity = scheduling.monthly_activity(persons)
        for month, per_person in activity.items():
            row = months.setdefault(month, {"who": set(), "bookings": 0, "visits": 0})
            for person, (bookings, visits) in per_person.items():
                row["who"].add((clinic_ref, person))
                row["bookings"] += bookings
                row["visits"] += visits
    with tenant_transaction():                  # the employer's own market sets it (TC55)
        k = sponsor.min_group()
    shown = [
        {
            "month": month,
            "bookings": row["bookings"] if len(row["who"]) >= k else None,
            "visits": row["visits"] if len(row["who"]) >= k else None,
            "hidden": len(row["who"]) < k,
        }
        for month, row in sorted(months.items(), reverse=True)[:12]
    ]
    return JsonResponse(
        {
            "min_group": k,
            "linked": len(people) if len(people) >= k else None,
            "linked_hidden": 0 < len(people) < k,
            "months": shown,
        }
    )


@endpoint("GET")
def programme_mine(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The employer programmes this patient is linked to."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        rows = programme.list_for_patients(clinic_tenant_ref=mine, person_refs=reachable)
    allowed = allowed_among(auth, "read:person", [r["person"] for r in rows])
    shown = [{k: v for k, v in r.items() if k != "person"} for r in rows if r["person"] in allowed]
    return JsonResponse({"programmes": shown})


@endpoint("POST")
def programme_redeem(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The patient types the one-time code their employer gave them and agrees to be counted. Only
    for their own record."""
    body = json_body(request)
    with tenant_transaction():
        person = trust.own_person_of(auth.actor_public_id)
    if not person:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:person", subject_ref=person)
    with tenant_transaction(_platform_context()):
        made = programme.redeem(
            code=body.get("code"), clinic_tenant_ref=_my_customer(auth), person_ref=person,
            actor_ref=auth.actor_public_id,
        )
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action="programme.linked",
            object_type="programme_link",
            object_ref=made["id"],
            outcome=evidence.AuditOutcome.ALLOWED,
        )
    return JsonResponse({"programme": {k: v for k, v in made.items() if k != "person"}}, status=201)


@endpoint("POST")
def programme_leave(
    request: HttpRequest, auth: trust.Authenticated, link_id: str
) -> HttpResponse:
    """The patient stops being counted for that employer."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = programme.person_of(link_id, mine)
    if person not in reachable:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    _authorize(auth, "write:person", subject_ref=person)
    with tenant_transaction(_platform_context()):
        done = programme.leave(
            link_ref=link_id, clinic_tenant_ref=mine, person_refs=[person],
            actor_ref=auth.actor_public_id,
        )
    return JsonResponse({"programme": {k: v for k, v in done.items() if k != "person"}})


# ------------------------------------------------------------------ claims to a payer (DEV-308)
@endpoint("GET")
def claim_payers(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The payers a clinic may send a claim to (name and id only)."""
    _clinic_org(auth)
    payers = [
        {"id": t["public_id"], "name": t["name"]}
        for t in trust.list_tenants()
        if t["type"] == "payer" and t["status"] == "active"
    ]
    return JsonResponse({"payers": payers})


def _add_bill_numbers(rows: list[dict[str, Any]]) -> None:
    """The number of the patient's bill a claim covers (the clinic's own record)."""
    with tenant_transaction():
        numbers = billing.bill_numbers([r["invoice_ref"] for r in rows if r.get("invoice_ref")])
    for r in rows:
        r["invoice_number"] = numbers.get(r.get("invoice_ref", ""), "")


@endpoint("GET", "POST")
def claims_sent(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the claims this clinic sent; ?state= ?payer= ?patient= ?q=<part of the claim number or
    of what was done> ?since= ?until= (service date) filter them, a page at a time.
    POST {payer, patient, member_id, category, label, amount, currency, service_date, invoice?}:
    send one; `invoice` names the patient's bill it covers.
    The payer sees the member id, the service, the amount and the date, and nothing about the
    patient."""
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    if request.method == "POST":
        body = json_body(request)
        person = text(body, "patient")
        _authorize(auth, "write:coverage", organization_public_id=org, subject_ref=person)
        bill = text(body, "invoice", required=False)
        if bill:                                    # DEV-578: the patient's bill it covers
            _authorize(auth, "read:billing", organization_public_id=org, subject_ref=person)
            with tenant_transaction():
                billing.claimable_bill(
                    invoice_ref=bill, organization_ref=org, person_ref=person,
                    currency=body.get("currency"), amount=body.get("amount"))
        target = next(
            (
                t
                for t in trust.list_tenants()
                if t["type"] == "payer"
                and t["status"] == "active"
                and t["public_id"] == body.get("payer")
            ),
            None,
        )
        if target is None:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["payer"])
        with tenant_transaction():                  # DEV-749: tied to the patient's own policy
            policy_used = coverage.claim_policy(
                person_ref=person, coverage_ref=text(body, "coverage", required=False),
                payer_name=target["name"], service_date=body.get("service_date"),
                member_id=body.get("member_id") if isinstance(body.get("member_id"), str) else None)
        with tenant_transaction(_platform_context()):
            made = claim.send(
                from_tenant_ref=mine,
                from_name=auth.tenant_name,
                to_tenant_ref=target["public_id"],
                to_name=target["name"],
                person_ref=person,
                coverage_ref=policy_used["coverage_ref"],
                member_id=(policy_used["member_id"] if policy_used["coverage_ref"]
                           else body.get("member_id")),
                category=body.get("category"),
                label=body.get("label"),
                amount_minor=body.get("amount"),
                currency=body.get("currency"),
                service_date=body.get("service_date"),
                actor_ref=auth.actor_public_id,
                authorization_ref=body.get("authorization", ""),
                organization_ref=org,
                invoice_ref=bill,
            )
        with tenant_transaction():
            evidence.record(
                actor_ref=auth.actor_public_id,
                action="claim.send",
                object_type="claim",
                object_ref=made["id"],
                outcome=evidence.AuditOutcome.ALLOWED,
            )
            evidence.record_disclosure(
                person_ref=person, kind="claim", record_ref=made["id"],
                recipient_ref=made["payer_ref"], recipient_name=made["payer"],
                organization_ref=org, actor_ref=auth.actor_public_id)
            claim.announce_consent_needed(claim_ref=made["id"], person_ref=person)
        out = [made]
        _add_bill_numbers(out)
        _add_names(auth, out, "patient")  # runs a policy check: outside a transaction
        return JsonResponse({"claim": out[0]}, status=201)
    _authorize(auth, "read:coverage", organization_public_id=org)
    q = request.GET
    wanted = {
        "state": q.get("state", ""), "payer_ref": q.get("payer", "")[:22],
        "person_ref": q.get("patient", "")[:22], "search": q.get("q", "").strip(),
        "since": q.get("since", ""), "until": q.get("until", ""),
    }
    if wanted["person_ref"]:        # one patient's claims: only a patient this login may read
        _authorize(auth, "read:coverage", organization_public_id=org,
                   subject_ref=wanted["person_ref"])
    paged = "limit" in q or "cursor" in q or any(wanted.values())
    next_cursor: str | None = None
    with tenant_transaction(_platform_context()):
        if paged:
            rows, next_cursor = claim.page_sent(
                tenant_ref=mine,
                limit=pagination.limit_from(q.get("limit")),
                cursor=q.get("cursor") or None,
                actor_ref=auth.actor_public_id,
                **wanted,
            )
        else:
            rows = claim.list_sent(tenant_ref=mine)
    _add_bill_numbers(rows)
    _add_names(auth, rows, "patient")
    return JsonResponse({"claims": rows, **({"next_cursor": next_cursor} if paged else {})})


@endpoint("POST")
def claim_withdraw(
    request: HttpRequest, auth: trust.Authenticated, claim_id: str
) -> HttpResponse:
    """The clinic takes back a claim the payer has not decided."""
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = claim.person_of(claim_id, mine)
    _authorize(auth, "write:coverage", organization_public_id=org, subject_ref=person)
    with tenant_transaction(_platform_context()):
        done = claim.withdraw(claim_ref=claim_id, tenant_ref=mine, actor_ref=auth.actor_public_id)
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action="claim.withdraw",
            object_type="claim",
            object_ref=claim_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
    return JsonResponse({"claim": done})


@endpoint("POST")
def claim_attachments_sent(
    request: HttpRequest, auth: trust.Authenticated, claim_id: str
) -> HttpResponse:
    """The clinic attaches a supporting document (PDF, PNG, JPEG, up to 10 MB) to an
    undecided claim."""
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = claim.person_of(claim_id, mine)
    _authorize(auth, "write:coverage", organization_public_id=org, subject_ref=person)
    filename = request.GET.get("filename") or ""
    data = request.read(10 * 1024 * 1024 + 1)
    with tenant_transaction(_platform_context()):
        att = claim.add_attachment(
            claim_ref=claim_id,
            tenant_ref=mine,
            filename=filename,
            data=data,
            actor_ref=auth.actor_public_id,
            side="clinic",
        )
    return JsonResponse({"attachment": att}, status=201)


@endpoint("GET", "DELETE")
def claim_attachment_sent_item(
    request: HttpRequest, auth: trust.Authenticated, claim_id: str, attachment_id: str
) -> HttpResponse:
    """The clinic downloads or deletes an attachment on a claim it sent."""
    org = _clinic_org(auth)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = claim.person_of(claim_id, mine)
    if request.method == "DELETE":
        _authorize(auth, "write:coverage", organization_public_id=org, subject_ref=person)
        with tenant_transaction(_platform_context()):
            claim.remove_attachment(
                claim_ref=claim_id,
                attachment_ref=attachment_id,
                tenant_ref=mine,
                actor_ref=auth.actor_public_id,
            )
        return JsonResponse({"deleted": True})
    _authorize(auth, "read:coverage", organization_public_id=org, subject_ref=person)
    with tenant_transaction(_platform_context()):
        name, ctype, data = claim.open_attachment(
            claim_ref=claim_id,
            attachment_ref=attachment_id,
            tenant_ref=mine,
            actor_ref=auth.actor_public_id,
        )
    response = HttpResponse(data, content_type=ctype)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@endpoint("GET")
def claim_history(request: HttpRequest, auth: trust.Authenticated, claim_id: str) -> HttpResponse:
    """The steps of a claim, for the clinic that sent it or the payer it went to."""
    area = home_for(auth.actor_type, list(auth.roles), auth.tenant_type)
    if area == "payer":
        org = _portal_org(auth, "payer")
    else:
        org = _clinic_org(auth)
    _authorize(auth, "read:coverage", organization_public_id=org)
    with tenant_transaction(_platform_context()):
        steps = claim.history(claim_ref=claim_id, tenant_ref=_my_customer(auth))
    return JsonResponse({"history": steps})


@endpoint("GET")
def claims_mine(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The claims made for the patient (or for a person a guardian acts for): what is claimed,
    from whom, how much and when, and whether they have agreed to it being sent."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    mine = _my_customer(auth)
    pg = _page_req(request, auth, "claims_mine")
    with tenant_transaction(_platform_context()):
        rows = claim.list_for_patients(tenant_ref=mine, person_refs=reachable, page=pg)
    allowed = allowed_among(auth, "read:coverage", [r["person"] for r in rows])
    out = [{k: v for k, v in r.items() if k != "person"} for r in rows if r["person"] in allowed]
    return JsonResponse(_with_cursor({"claims": out}, pg))


@endpoint("GET")
def authorizations_mine(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Approvals the clinic asked a payer for, before a service, for me or a person I act for
    (URL architecture /portal/patient/authorizations; DEV-442). As for my claims: read:coverage
    for each person."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    mine = _my_customer(auth)
    allowed = [p for p in reachable if is_allowed(auth, "read:coverage", subject_ref=p)]
    with tenant_transaction(_platform_context()):
        rows = claim.authorizations.for_patients(tenant_ref=mine, person_refs=allowed)
    return JsonResponse({"authorizations": [
        {k: v for k, v in r.items() if k != "person"} for r in rows]})


@endpoint("GET")
def authorization_mine(request: HttpRequest, auth: trust.Authenticated, auth_id: str
                       ) -> HttpResponse:
    """One approval, with the claims that used it. Not found for anyone else."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    mine = _my_customer(auth)
    allowed = [p for p in reachable if is_allowed(auth, "read:coverage", subject_ref=p)]
    with tenant_transaction(_platform_context()):
        got = claim.authorizations.for_patient_detail(auth_ref=auth_id, tenant_ref=mine,
                                                      person_refs=allowed)
    got.pop("person", None)
    return JsonResponse({"authorization": got})


@endpoint("POST")
def claim_mine_step(
    request: HttpRequest, auth: trust.Authenticated, claim_id: str, step: str
) -> HttpResponse:
    """agree | decline | withdraw. Only the patient, or a guardian acting for them."""
    if step not in ("agree", "decline", "withdraw"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = claim.person_of(claim_id, mine)
    if person not in reachable:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    _authorize(auth, "read:coverage", subject_ref=person)
    with tenant_transaction(_platform_context()):
        done = claim.answer(
            claim_ref=claim_id,
            tenant_ref=mine,
            person_refs=[person],
            step=step,
            actor_ref=auth.actor_public_id,
        )
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action=f"claim.consent_{step}",
            object_type="claim",
            object_ref=claim_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
        if step != "decline":             # declining releases nothing
            evidence.record_disclosure(
                person_ref=person, kind="claim", record_ref=claim_id,
                stage="released" if step == "agree" else "withdrawn",
                recipient_name=done["payer"], actor_ref=auth.actor_public_id)
    return JsonResponse({"claim": {k: v for k, v in done.items() if k != "person"}})


@endpoint("GET")
def claims_incoming(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The claims sent to this payer: member id, service, amount, date. Never the patient."""
    org = _portal_org(auth, "payer")
    _authorize(auth, "read:coverage", organization_public_id=org)
    paged = "limit" in request.GET or "cursor" in request.GET
    next_cursor: str | None = None
    with tenant_transaction(_platform_context()):
        if paged:
            rows, next_cursor = claim.page_incoming(
                tenant_ref=_my_customer(auth),
                state=request.GET.get("state") or None,
                limit=pagination.limit_from(request.GET.get("limit")),
                cursor=request.GET.get("cursor") or None,
                actor_ref=auth.actor_public_id,
            )
        else:
            rows = claim.list_incoming(
                tenant_ref=_my_customer(auth), state=request.GET.get("state") or None
            )
    return JsonResponse({"claims": rows, **({"next_cursor": next_cursor} if paged else {})})


@endpoint("GET")
def claim_cover_check(
    request: HttpRequest, auth: trust.Authenticated, claim_id: str
) -> HttpResponse:
    """Is the claim's member covered for that kind of service on that day? Uses the payer's own
    plans and members, and always answers with a reason."""
    org = _portal_org(auth, "payer")
    decision = _authorize(auth, "read:coverage", organization_public_id=org)
    with tenant_transaction(_platform_context()):
        found = claim.member_of(claim_id, _my_customer(auth))
    with tenant_transaction():
        answer = sponsor.check_entitlement(
            organization_ref=org,
            member_id=found["member_id"],
            category=found["category"],
            on=found["service_date"],
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"check": answer})


@endpoint("GET")
def claim_attachment_incoming_item(
    request: HttpRequest, auth: trust.Authenticated, claim_id: str, attachment_id: str
) -> HttpResponse:
    """The payer downloads a clean supporting attachment on a claim sent to them."""
    org = _portal_org(auth, "payer")
    _authorize(auth, "read:coverage", organization_public_id=org)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        name, ctype, data = claim.open_attachment(
            claim_ref=claim_id,
            attachment_ref=attachment_id,
            tenant_ref=mine,
            actor_ref=auth.actor_public_id,
        )
    response = HttpResponse(data, content_type=ctype)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@endpoint("POST")
def claim_payer_step(
    request: HttpRequest, auth: trust.Authenticated, claim_id: str, step: str
) -> HttpResponse:
    """approve | decline {reason} | pay {payment_ref}. Reasons: not_covered, member_not_found,
    duplicate, missing_information, other."""
    org = _portal_org(auth, "payer")
    _authorize(auth, "attest:coverage", organization_public_id=org)
    body = json_body(request)
    with tenant_transaction(_platform_context()):
        done = claim.payer_step(
            claim_ref=claim_id,
            tenant_ref=_my_customer(auth),
            step=step,
            actor_ref=auth.actor_public_id,
            reason=body.get("reason"),
            payment_ref=body.get("payment_ref"),
            amount_paid_minor=body.get("amount_paid_minor"),
            paid_on=body.get("paid_on"),
            remittance_advice=body.get("remittance_advice"),
            approved_amount=body.get("approved_amount"),
        )
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action=f"claim.{step}",
            object_type="claim",
            object_ref=claim_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
    if step in ("approve", "pay"):
        _post_claim_to_ledger(claim_id)
    return JsonResponse({"claim": done})


def _post_claim_to_ledger(claim_id: str) -> None:
    """Write an approved or paid claim into the sending clinic's ledger (DEV-577). The insurer's
    step is already saved: if this fails it is logged, the clinic's ledger checks report the claim
    as missing, and "bring in" posts it."""
    try:
        with tenant_transaction(_platform_context()):
            found = claim.money_fact(claim_id)
        if found is None or not found["organization_ref"]:
            return                       # an older claim with no site: the clinic brings it in
        with tenant_transaction(trust.context_for(found["from_tenant_ref"])):
            if billing.post_claim(found["organization_ref"], found):
                evidence.record(
                    actor_ref="system", action="billing.claim_posted", object_type="claim",
                    object_ref=claim_id, outcome=evidence.AuditOutcome.ALLOWED)
    except Exception:                    # never undo or hide the insurer's saved step
        logging.getLogger("zoiko.claims").exception(
            "claim %s was not posted to the clinic's ledger", claim_id)


SANDBOX_MAX_BYTES = 64 * 1024


def _developer(auth: trust.Authenticated) -> str:
    """A partner developer (R10) of a partner customer; returns their organisation."""
    org = _portal_org(auth, "developer")
    if "R10" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:integration", organization_public_id=org)
    return org


@endpoint("GET")
def portal_sandbox(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """A developer's sandbox (DEV-329): fixed synthetic patients, each with the FHIR order Zoiko
    would send and an example report back, and whether the intake would accept or hold it.
    Nothing here is real or stored."""
    _developer(auth)
    return JsonResponse({"patients": synthetic.sandbox()})


@endpoint("POST")
def portal_sandbox_check(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Check a developer's own FHIR resource against the intake's rules (UK Core). Says whether it
    would be accepted or held, and why. Nothing is kept or logged except that a check was made."""
    _developer(auth)
    if len(request.body) > SANDBOX_MAX_BYTES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["body"])
    try:  # FHIR JSON, or an HL7 v2 ORU^R01 message read the same way as the intake (DEV-340)
        resource = integration.parse_payload((request.body or b"null").decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        text = str(exc)[:200] if (request.body or b"").startswith(b"MSH") else "not valid JSON"
        return JsonResponse({"result": "held", "issues": [
            {"path": "", "code": "invalid", "text": text}]})
    return JsonResponse(synthetic.check(resource))


@endpoint("GET", "POST")
def portal_sandbox_orders(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the sandbox orders Pretend Clinic UK has sent this partner.
    POST {patient, kind, test_code, urgency}: Pretend Clinic UK sends a synthetic order
    (DEV-404)."""
    _developer(auth)
    mine = _my_customer(auth)
    if request.method == "POST":
        body = json_body(request)
        with tenant_transaction(_platform_context()):
            created = exchange.create_sandbox_order(
                to_tenant_ref=mine,
                to_name=auth.tenant_name,
                patient_id=body.get("patient") or "synthetic-001",
                kind=body.get("kind") or "lab_order",
                test_code=body.get("test_code"),
                urgency=body.get("urgency") or "routine",
                actor_ref=auth.actor_public_id,
            )
        return JsonResponse(created, status=201)
    with tenant_transaction(_platform_context()):
        orders = exchange.list_sandbox_orders(to_tenant_ref=mine)
    return JsonResponse({"orders": orders})


@endpoint("POST")
def portal_sandbox_order_review(
    request: HttpRequest, auth: trust.Authenticated, order_id: str
) -> HttpResponse:
    """Simulate Pretend Clinic UK reviewing a delivered result (DEV-404)."""
    _developer(auth)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        order = exchange.simulate_sandbox_review(
            request_ref=order_id,
            to_tenant_ref=mine,
            actor_ref=auth.actor_public_id,
        )
    return JsonResponse({"order": order})


@endpoint("POST")
def portal_sandbox_order_cancel(
    request: HttpRequest, auth: trust.Authenticated, order_id: str
) -> HttpResponse:
    """Simulate Pretend Clinic UK cancelling an open sandbox order (DEV-404)."""
    _developer(auth)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        order = exchange.simulate_sandbox_cancel(
            request_ref=order_id,
            to_tenant_ref=mine,
            actor_ref=auth.actor_public_id,
        )
    return JsonResponse({"order": order})


@endpoint("GET", "POST")
def portal_certification(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """A partner developer's applications to have their system certified, and how far each has
    got (DEV-373). POST {connector_key, profile_version, note}: apply. Zoiko support decides."""
    from modules.connector import api as connector

    org = _developer(auth)
    mine = _my_customer(auth)
    if request.method == "POST":
        _authorize(auth, "write:integration", organization_public_id=org)
        body = json_body(request)
        with tenant_transaction(_platform_context()):
            made = connector.certification.apply(
                applicant_tenant_ref=mine, applicant_name=auth.tenant_name,
                actor_ref=auth.actor_public_id, connector_key=body.get("connector_key"),
                profile_version=body.get("profile_version"), note=body.get("note", ""))
        return JsonResponse({"application": made}, status=201)
    with tenant_transaction(_platform_context()):
        rows = connector.certification.applications_of(mine)
    return JsonResponse({"applications": rows})


@endpoint("GET", "POST")
def portal_order_system(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the system this lab, pharmacy or home-care partner receives orders in, and the ones it
    may choose. POST {system}: choose one ("" = work in the partner app only). Only a system Zoiko
    has certified and put live may be chosen (DEV-230); the pretend partner only in development
    (DEV-323)."""
    from modules.connector import api as connector

    org = _portal_org(auth, "partner")
    choices = [
        {"key": key, "simulated": connector.is_simulated(key)}
        for key in connector.registered()
        if connector.is_simulated(key) or connector.is_live(key)
    ]
    if request.method == "POST":
        _authorize(auth, "write:partner", organization_public_id=org)
        system = json_body(request).get("system", "")
        if system and system not in {c["key"] for c in choices}:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["system"])
        with tenant_transaction():
            trust.set_booking_system(org, system, by=auth.actor_public_id)
    else:
        _authorize(auth, "read:partner", organization_public_id=org)
    with tenant_transaction():
        current = trust.booking_system_of(org)
    return JsonResponse({"system": current, "choices": choices})


@endpoint("GET")
def exchange_incoming(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The requests sent to this partner. Never shows the clinic's patient reference."""
    org = _portal_org(auth, "partner")
    _authorize(auth, "read:partner", organization_public_id=org)
    paged = "limit" in request.GET or "cursor" in request.GET
    next_cursor: str | None = None
    with tenant_transaction(_platform_context()):
        if paged:
            rows, next_cursor = exchange.page_incoming(
                tenant_ref=_my_customer(auth),
                state=request.GET.get("state") or None,
                limit=pagination.limit_from(request.GET.get("limit")),
                cursor=request.GET.get("cursor") or None,
                actor_ref=auth.actor_public_id,
            )
        else:
            rows = exchange.list_incoming(
                tenant_ref=_my_customer(auth), state=request.GET.get("state") or None
            )
    return JsonResponse({"requests": rows, **({"next_cursor": next_cursor} if paged else {})})


def _alert_critical(request_id: str, partner_ref: str) -> None:
    """A critical result tells the person who ordered it, by email to a confirmed address. The
    delivery is already done: a failure here is logged by class only and never undoes it."""
    try:
        with tenant_transaction(_platform_context()):
            target = exchange.critical_target(request_ref=request_id, tenant_ref=partner_ref)
        if target is not None:
            with tenant_transaction(trust.context_for(target["clinic"])):
                comms.alert_critical_result(target["orderer"], request_ref=request_id)
                comms.alert_duty_doctors(target["partner"], target["orderer"])
    except Exception as exc:  # noqa: BLE001 - never let an alert undo a delivery
        logging.getLogger("zoiko.alerts").warning("critical alert failed: %s", type(exc).__name__)


@endpoint("POST")
def exchange_incoming_step(
    request: HttpRequest, auth: trust.Authenticated, request_id: str, step: str
) -> HttpResponse:
    """accept | decline {note} | start | deliver {result_ref} | correct {result_ref, summary,
    flag, correction}. Only the role that handles this kind of request (lab, pharmacy or home
    care) may answer it. A correction is a new version; the earlier one is kept (DEV-325)."""
    org = _portal_org(auth, "partner")
    mine = _my_customer(auth)
    body = json_body(request)
    with tenant_transaction(_platform_context()):
        kind = exchange.kind_of(request_id, mine)
    if exchange.role_for(kind) not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:partner", organization_public_id=org)
    with tenant_transaction(_platform_context()):
        if step == "correct":
            done = exchange.correct_result(
                request_ref=request_id,
                tenant_ref=mine,
                actor_ref=auth.actor_public_id,
                result_ref=body.get("result_ref"),
                summary=body.get("summary"),
                flag=body.get("flag"),
                correction=body.get("correction") or "corrected",
                values=body.get("values"),
                order_ref=body.get("order_ref"),
                patient_birth_date=body.get("patient_birth_date"),
            )
        else:
            done = exchange.partner_step(
                request_ref=request_id,
                tenant_ref=mine,
                step=step,
                actor_ref=auth.actor_public_id,
                note=body.get("note"),
                result_ref=body.get("result_ref"),
                summary=body.get("summary"),
                flag=body.get("flag"),
                values=body.get("values"),
                preliminary=bool(body.get("preliminary")),
                order_ref=body.get("order_ref"),
                patient_birth_date=body.get("patient_birth_date"),
                fulfilment=body.get("fulfilment"),
            )
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action=f"exchange.{step}",
            object_type="exchange_request",
            object_ref=request_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
    changed = done.pop("changed", True)
    if changed and step in ("deliver", "correct") and done.get("result_flag") == "critical":
        _alert_critical(request_id, mine)
    return JsonResponse({"request": done})


# ------------------------------------------------------------------ notifications (patients)
def _notification_json(n: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": n["public_id"],
        "person": n["person_ref"],
        "kind": n["kind"],
        "title": n["title"],
        "body": n["body"],
        "booking": n["booking_ref"],
        "created_at": n["created_at"],
        "read": n["read_at"] is not None,
    }


@endpoint("GET")
def notifications(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Notifications for every patient this login may read (own record, or a guardian's grant)."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    people = [p for p in reachable if is_allowed(auth, "read:comms", subject_ref=p)]
    with tenant_transaction():
        items = comms.list_for_persons(people)
        unread = comms.unread_count(people)
    return JsonResponse({"notifications": [_notification_json(n) for n in items], "unread": unread})


@endpoint("POST")
def notification_read(
    request: HttpRequest, auth: trust.Authenticated, notification_id: str
) -> HttpResponse:
    with tenant_transaction():
        person = comms.get_notification(notification_id)["person_ref"]
    decision = _authorize(auth, "write:comms", subject_ref=person)
    with tenant_transaction():
        done = comms.mark_read(
            notification_ref=notification_id,
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"notification": _notification_json(done)})


# ------------------------------------------------------------------ email links and reset
def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    return response


@csrf_exempt
@require_POST
def auth_verify_email(request: HttpRequest) -> HttpResponse:
    """Confirm an email address from the link we sent. One generic error for a bad link."""
    trust.verify_email(text(json_body(request), "token"))
    return _no_store(JsonResponse({"verified": True}))


@csrf_exempt
@require_POST
def auth_forgot_password(request: HttpRequest) -> HttpResponse:
    """Always the same answer, whether or not an email was sent."""
    body = json_body(request)
    trust.request_password_reset(tenant_name=text(body, "organization"), login=text(body, "login"))
    return _no_store(JsonResponse({"sent": True}, status=202))


@csrf_exempt
@require_POST
def auth_reset_password(request: HttpRequest) -> HttpResponse:
    body = json_body(request)
    password = body.get("password")
    if not isinstance(password, str):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["password"])
    trust.reset_password(text(body, "token"), password)
    return _no_store(JsonResponse({"reset": True}))


@endpoint("GET", during_set_up=True, while_suspended=True)
def auth_sessions(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Where I am signed in now (URL architecture /account/security; DEV-440): device, when it
    started and was last used, and which one is this. Never another person's."""
    with tenant_transaction():
        return JsonResponse({"sessions": trust.list_sessions(auth.actor_public_id,
                                                             current=auth.session_ref)})


@endpoint("POST", during_set_up=True, while_suspended=True)
def auth_session_end(request: HttpRequest, auth: trust.Authenticated, session_id: str
                     ) -> HttpResponse:
    """End one of my own sessions: that device is signed out at once, the others go on."""
    with tenant_transaction():
        trust.end_session(auth.actor_public_id, session_id, by=auth.actor_public_id)
    return JsonResponse({"ended": True, "was_this_device": session_id == auth.session_ref})


@endpoint("POST")
def auth_change_password(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The signed-in person changes their own password. Needs the current one. Every other device
    is signed out and this one gets a fresh token. A wrong current password is a 422, not a 401,
    so the app does not mistake it for an expired session."""
    body = json_body(request)
    current, new = body.get("current_password"), body.get("new_password")
    if not isinstance(current, str) or not isinstance(new, str):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["current_password", "new_password"])
    with tenant_transaction():
        result = trust.change_password(
            auth.actor_public_id, current_password=current, new_password=new,
            second_step_at=auth.second_step_at,
        )
    if not result.ok or result.expires_at is None:  # raised AFTER the transaction, so the
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["current_password"])  # counter stays
    return _no_store(
        JsonResponse({"token": result.token, "expires_at": result.expires_at.isoformat()})
    )


@endpoint("GET")
def auth_identities(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The outside sign-ins (Google, a company's own) linked to my login."""
    with tenant_transaction():
        rows = trust.my_identities(auth.actor_public_id)
    return JsonResponse({"identities": rows})


@endpoint("POST")
def auth_identity_step(
    request: HttpRequest, auth: trust.Authenticated, identity_id: str, step: str
) -> HttpResponse:
    """unlink | allow, one of my own outside sign-ins: {password}."""
    body = json_body(request)
    with tenant_transaction():
        done = trust.change_identity(
            auth.actor_public_id, identity_id, step, password=body.get("password"))
    return JsonResponse({"identity": done})


@endpoint("POST")
def auth_set_email(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The signed-in person sets or changes their email address. Needs the current password.
    The new address is unverified until its owner opens the emailed link. A wrong password is a
    422 (not a 401), and counts towards the same lockout as sign-in."""
    body = json_body(request)
    email, current = body.get("email"), body.get("current_password")
    if not isinstance(email, str) or not isinstance(current, str):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["email", "current_password"])
    with tenant_transaction():
        result = trust.set_email(auth.actor_public_id, new_email=email, current_password=current)
        status = trust.email_status(auth.actor_public_id)
    if not result.ok:  # raised AFTER the transaction, so the counter is kept
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["current_password"])
    return _no_store(JsonResponse({**status, "sent": result.sent}))


@endpoint("POST", "DELETE")
def auth_display_name(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """POST {name}: staff, doctors and platform users choose the name they are shown by (patients
    and guardians cannot: their name is a patient detail). DELETE: go back to the login. The name
    is the person's own choice and is NOT verified."""
    with tenant_transaction():
        if request.method == "DELETE":
            trust.clear_display_name(auth.actor_public_id)
            return JsonResponse({"name": ""})
        body = json_body(request)
        name = trust.set_display_name(auth.actor_public_id, body.get("name"))
    return JsonResponse({"name": name})


@endpoint("POST")
def auth_resend_verification(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    with tenant_transaction():
        sent = trust.send_verification(auth.actor_public_id)
    return _no_store(JsonResponse({"sent": sent}, status=202))


# ------------------------------------------------------------------ team management (admins)
@endpoint("POST")
def staff_invite(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    body = json_body(request)
    org = _staff_only(auth)
    decision = _authorize(auth, "write:staff", organization_public_id=org)
    require_recent_second_step(auth)          # a risky act: the code again if stale (DEV-380)
    with tenant_transaction():
        member = trust.invite_staff(
            email=text(body, "email"),
            role_code=text(body, "role"),
            organization_public_id=str(org),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"member": member}, status=201)


@endpoint("POST")
def staff_member_status(
    request: HttpRequest, auth: trust.Authenticated, member_id: str
) -> HttpResponse:
    body = json_body(request)
    org = _staff_only(auth)
    decision = _authorize(auth, "write:staff", organization_public_id=org)
    require_recent_second_step(auth)
    moved: dict[str, int] = {}
    with tenant_transaction():
        done = trust.set_member_status(
            member_id,
            text(body, "status"),
            organization_public_id=str(org),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
        if done["status"] == "suspended":
            # GHE-16 TC11 (DEV-436): open work back to the shared queue, a handoff offered to them
            # on to its fallback or back to the sender, each recorded as "member_left"
            released = workflow.release_all_held_by(done["id"], str(org), by=auth.actor_public_id)
            rerouted = workflow.handoffs.reroute_from(done["id"], str(org), by=auth.actor_public_id)
            moved = workflow.departures.release()      # and the rest: care tasks, inboxes (DEV-588)
            moved["work_items"] += released
            moved["handoffs"] += rerouted
            done["released"], done["rerouted"] = released, rerouted
    return JsonResponse({"member": done, "moved": moved})


def _cover_admin(auth: trust.Authenticated) -> str:
    """The clinic's administrator, for its own organization."""
    org = _staff_only(auth)
    if org is None or "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:staff", organization_public_id=org)
    return org


@endpoint("GET")
def staff_critical_cover(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The duty rota for critical results and the procedures agreed with partners (DEV-593)."""
    org = _cover_admin(auth)
    partners = [{"id": t["public_id"], "name": t["name"]} for t in _partner_tenants()]
    with tenant_transaction():
        found = workflow.critical_cover.overview(org)
        labels = trust.actor_labels()
    for shift in found["shifts"]:
        shift["doctor"] = labels.get(shift.pop("actor_ref"), "A doctor")
    found["doctors"] = [{"id": d, "name": labels.get(d, "A doctor")} for d in found["doctors"]]
    return JsonResponse({**found, "partners": partners})


@endpoint("POST")
def staff_critical_cover_shifts(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """{doctor, starts_at?, ends_at}: put a doctor on duty."""
    org = _cover_admin(auth)
    body = json_body(request)
    with tenant_transaction():
        made = workflow.critical_cover.add_shift(
            organization_ref=org, doctor_ref=text(body, "doctor"),
            starts_at=body.get("starts_at"), ends_at=body.get("ends_at"),
            actor_ref=auth.actor_public_id)
    return JsonResponse({"shift": made["id"]}, status=201)


@endpoint("POST")
def staff_critical_cover_shift_end(
    request: HttpRequest, auth: trust.Authenticated, shift_id: str
) -> HttpResponse:
    org = _cover_admin(auth)
    with tenant_transaction():
        workflow.critical_cover.end_shift(
            organization_ref=org, shift_ref=shift_id, actor_ref=auth.actor_public_id)
    return JsonResponse({"ended": True})


@endpoint("POST")
def staff_critical_cover_protocols(
    request: HttpRequest, auth: trust.Authenticated
) -> HttpResponse:
    """{partner, agreement, review_on}: record what was agreed. Refused with nobody on duty."""
    org = _cover_admin(auth)
    body = json_body(request)
    partner = next(
        (t for t in _partner_tenants() if t["public_id"] == body.get("partner")), None)
    if partner is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["partner"])
    with tenant_transaction():
        made = workflow.critical_cover.add_protocol(
            organization_ref=org, partner_ref=partner["public_id"], partner_name=partner["name"],
            agreement=body.get("agreement"), review_on=body.get("review_on"),
            actor_ref=auth.actor_public_id)
    return JsonResponse({"protocol": made}, status=201)


@endpoint("POST")
def staff_critical_cover_protocol_end(
    request: HttpRequest, auth: trust.Authenticated, protocol_id: str
) -> HttpResponse:
    org = _cover_admin(auth)
    with tenant_transaction():
        workflow.critical_cover.end_protocol(
            organization_ref=org, protocol_ref=protocol_id, actor_ref=auth.actor_public_id)
    return JsonResponse({"ended": True})


@endpoint("GET")
def staff_departed_work(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """What still needs a person because somebody left or was switched off (DEV-588). For the people
    who manage the team; no patient is named."""
    org = _staff_only(auth)
    _authorize(auth, "write:staff", organization_public_id=org)
    results: list[tuple[str, str]] = []
    if org is not None and any(
            t["type"] == "platform" and t["status"] == "active" for t in trust.list_tenants()):
        with tenant_transaction(_platform_context()):        # partner requests live there
            results = exchange.unreviewed(_my_customer(auth))
    with tenant_transaction():
        found = workflow.departures.waiting(str(org), results)
        labels = trust.actor_labels()
    for rows in found.values():
        for row in rows:
            if row.get("who"):
                row["who"] = labels.get(row["who"], "")
    return JsonResponse(found)


@endpoint("POST")
def staff_member_resend(
    request: HttpRequest, auth: trust.Authenticated, member_id: str
) -> HttpResponse:
    org = _staff_only(auth)
    decision = _authorize(auth, "write:staff", organization_public_id=org)
    with tenant_transaction():
        trust.resend_invitation(
            member_id,
            organization_public_id=str(org),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"sent": True}, status=202)


# ------------------------------------------------------------------ doctor (clinician) screens
def _clinician_only(auth: trust.Authenticated) -> None:
    """These endpoints serve the doctor app: doctors only, whatever the policy table allows."""
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) != "clinician":
        raise ZoikoError(ErrorCode.POLICY_DENIED)


@endpoint("GET")
def clinician_schedule(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The doctor's own confirmed appointments. Each patient is checked by the policy engine:
    a doctor sees a patient only through a care relationship."""
    _clinician_only(auth)
    with tenant_transaction():
        rows = scheduling.list_bookings_for_provider(auth.actor_public_id)
    allowed = allowed_among(auth, "read:booking", [r["person_ref"] for r in rows])
    with tenant_transaction():
        orgs, labels = trust.organization_names(), trust.actor_labels()
        svc: dict[str, Any] = {}
        loc: dict[str, Any] = {}
        checked = trust.verified_providers()
        out = [
            _booking_json(r, svc, loc, orgs, labels, checked)
            for r in rows
            if r["person_ref"] in allowed
        ]
        _add_follow_up_dates(out)
    return JsonResponse({"appointments": _add_names(auth, out)})


def _own_time_json(
    slot: dict[str, Any], services: dict[str, str], places: dict[str, str]
) -> dict[str, Any]:
    return {
        "id": slot["public_id"], "starts_at": slot["starts_at"], "ends_at": slot["ends_at"],
        "local_start": slot["local_start"], "local_zone": slot["local_zone"],
        "service": {"id": slot["service_ref"], "name": services.get(slot["service_ref"], "")},
        "location": {"id": slot["location_ref"], "name": places.get(slot["location_ref"], "")},
    }


@endpoint("GET", "POST")
def clinician_times(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """A doctor's OWN free times (DEV-736). GET lists them with what the doctor may offer; POST
    adds more. The doctor is always the signed-in one: nobody adds times for someone else here,
    and a clinic that enforces privileges only lets the doctor offer a service they hold."""
    _clinician_only(auth)
    if request.method == "POST":
        return _add_own_times(request, auth)
    orgs = held_organizations(auth)
    with tenant_transaction():
        slots = scheduling.open_slots_of_provider(auth.actor_public_id)
        offer = [s for o in orgs for s in catalog.list_services(organization_ref=o)]
        places = [p for o in orgs for p in catalog.list_locations(organization_ref=o)]
        service_names = {s["public_id"]: s["name"] for s in offer}
        for s in slots:             # a service no longer listed still needs a name
            if s["service_ref"] not in service_names:
                service_names[s["service_ref"]] = catalog.get_service(s["service_ref"])["name"]
        place_names = {p["public_id"]: p["name"] for p in places}
        for s in slots:
            if s["location_ref"] not in place_names:
                place_names[s["location_ref"]] = catalog.get_location(s["location_ref"])["name"]
    return JsonResponse({
        "times": [_own_time_json(s, service_names, place_names) for s in slots],
        "services": [{"id": s["public_id"], "name": s["name"],
                      "duration_minutes": s["duration_minutes"],
                      "organization": s["organization_ref"]} for s in offer],
        "locations": [{"id": p["public_id"], "name": p["name"],
                       "organization": p["organization_ref"]} for p in places],
    })


def _add_own_times(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    body = json_body(request)
    count, days = body.get("count"), body.get("days", 1)
    weekdays_only = body.get("weekdays_only", False)
    if not isinstance(count, int) or isinstance(count, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["count"])
    if not isinstance(days, int) or isinstance(days, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["days"])
    if not isinstance(weekdays_only, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["weekdays_only"])
    try:
        first = dt.datetime.fromisoformat(text(body, "first_local"))
    except ValueError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["first_local"]) from None
    service_id = text(body, "service")
    with tenant_transaction():
        org = catalog.get_service(service_id)["organization_ref"]
    decision = _authorize(auth, "write:schedule", organization_public_id=org)
    with tenant_transaction():
        if not trust.privilege_allows(auth.actor_public_id, org, service_id, first.date()):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["service"])
        made = scheduling.create_slots(
            service_ref=service_id, location_ref=text(body, "location"), first_local=first,
            count=count, provider_ref=auth.actor_public_id, days=days,
            weekdays_only=weekdays_only, actor_public_id=auth.actor_public_id,
            decision=decision, operation="write:schedule")
    return JsonResponse({"created": len(made)}, status=201)


@endpoint("POST")
def clinician_time_withdraw(request: HttpRequest, auth: trust.Authenticated,
                            slot_id: str) -> HttpResponse:
    """Take one of the doctor's OWN free times off the calendar. Someone else's time, or one that
    does not exist, is the same NOT_FOUND. A booked or past time is refused (409)."""
    _clinician_only(auth)
    with tenant_transaction():
        slot = scheduling.get_slot(slot_id)
    if slot["provider_ref"] != auth.actor_public_id:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    decision = _authorize(auth, "write:schedule", organization_public_id=slot["organization_ref"])
    with tenant_transaction():
        scheduling.withdraw_slot(slot_ref=slot_id, actor_public_id=auth.actor_public_id,
                                 decision=decision, operation="write:schedule")
    return JsonResponse({"withdrawn": True})


def _add_follow_up_dates(rows: list[dict[str, Any]]) -> None:
    """DEV-812: for the doctor, the date of the visit a follow-up booking came from."""
    from modules.clinicalnote import api as clinicalnote

    if not clinicalnote.enabled():
        return
    for row in rows:
        if row.get("follow_up_note"):
            try:
                row["follow_up_of"] = clinicalnote.get(row["follow_up_note"])["note_date"]
            except ZoikoError:
                row["follow_up_of"] = None


@endpoint("POST")
def clinician_running_behind(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """"I'm running behind" (DEV-902): {minutes} of 10, 20, 30, 45, 60 or 90, or 0 for on time
    again. It goes on the doctor's own confirmed appointments still to see today, for patients the
    policy engine lets them see. Times are kept; patients are told when the delay grows."""
    _clinician_only(auth)
    minutes = json_body(request).get("minutes")
    if not isinstance(minutes, int) or isinstance(minutes, bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["minutes"])
    with tenant_transaction():
        rows = scheduling.doctor_day_bookings(provider_ref=auth.actor_public_id)
    allowed = allowed_among(auth, "read:booking", [r["person_ref"] for r in rows])
    with tenant_transaction():
        changed = scheduling.say_doctor_behind(
            provider_ref=auth.actor_public_id, minutes=minutes,
            booking_refs=[r["public_id"] for r in rows if r["person_ref"] in allowed],
            actor_public_id=auth.actor_public_id)
    return JsonResponse({"minutes": minutes, "changed": len(changed)})


@endpoint("GET")
def clinician_patients(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The doctor's patients: people they hold an active care relationship with."""
    _clinician_only(auth)
    with tenant_transaction():
        links = trust.care_patients(auth.actor_public_id)
        visits = scheduling.list_bookings_for_provider(auth.actor_public_id)
    count: dict[str, int] = {}
    for v in visits:
        count[v["person_ref"]] = count.get(v["person_ref"], 0) + 1
    allowed = allowed_among(auth, "read:person", [link["person_ref"] for link in links])
    out = [
        {
            "id": link["person_ref"],
            "basis": link["basis"],
            "since": link["since"],
            "appointments": count.get(link["person_ref"], 0),
        }
        for link in links
        if link["person_ref"] in allowed
    ]
    return JsonResponse({"patients": _add_names(auth, out, "id")})


# ------------------------------------------------------------------ my care team, who looked at me
def _my_people(auth: trust.Authenticated, operation: str) -> list[str]:
    """The patients this login may use `operation` on (themselves, or people they act for)."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    return [p for p in reachable if is_allowed(auth, operation, subject_ref=p)]


def _section(view: Any, request: HttpRequest, auth: trust.Authenticated, key: str) -> Any:
    """What one of the patient's own screens returns, so the export holds exactly what the person
    can already see there (same rights checks), or says the section is not available."""
    try:
        response = view.__wrapped__(request, auth)
    except ZoikoError:
        return {"available": False}
    if response.status_code != 200:
        return {"available": False}
    return json.loads(response.content)[key]


@endpoint("GET")
def my_health(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The patient's health record in one place (DEV-362): signed visit notes (no text here),
    results that came back (and whether their values may be seen yet), and where clinics keep
    records. Built from the patient's own screens, so the same rights and delays apply. Patients
    and guardians only."""
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) != "patient":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    notes_answer = _section(my_notes, request, auth, "notes")
    notes = notes_answer if isinstance(notes_answer, list) else []
    from modules.clinicalnote import api as clinicalnote

    requests_answer = _section(exchange_mine, request, auth, "requests")
    results = [r for r in (requests_answer if isinstance(requests_answer, list) else [])
               if r.get("state") in ("result_available", "reviewed")
               # a dispensed prescription is under "My medicines", not a result a doctor
               # reviews: listed here it waited for a review forever (DEV-807)
               and r.get("kind") != "pharmacy_request"]
    references = _section(my_references, request, auth, "references")
    held = references if isinstance(references, list) else []
    return JsonResponse({
        "notes": notes, "notes_enabled": clinicalnote.enabled(),
        "results": results, "references": references,
        "counts": {
            "notes": len(notes), "results": len(results),
            "values_ready": sum(1 for r in results if r.get("values_ready")),
            "references": sum(1 for r in held if r.get("status") == "active"),
        },
    })


@endpoint("GET", "POST")
def my_language(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The language of the patient's own emails and texts (DEV-410). GET: `{"language",
    "available"}` ("" means not chosen: English). POST `{"language": "<code>"}`. Patients only."""
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) != "patient":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction():
        if request.method == "POST":
            trust.set_preferred_language(auth.actor_public_id, json_body(request).get("language"))
        chosen = trust.preferred_language(person_public_id=trust.own_person_of(
            auth.actor_public_id)) if trust.own_person_of(auth.actor_public_id) else ""
        return JsonResponse({"language": chosen, "available": trust.message_languages()})


@endpoint("GET", "POST")
def my_push(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Push notifications on a patient's own devices (A11). GET: `{"available", "public_key",
    "devices": [{"id", "label", "since"}]}`: available is false when this server has no push set
    up. POST `{"subscription": <PushSubscription JSON>, "label": "Chrome on Android"}` turns push
    on for this device (the answer adds `this_device`, its id); POST `{"off": "<device id>"}`
    turns one off. A push only ever carries a fixed line (an update, or something that needs a
    person), never what or about whom. Patients, doctors and clinic staff (their own devices, for
    urgent alerts): never partners or Zoiko's own staff."""
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) not in (
            "patient", "clinician", "operations"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    added: dict[str, Any] | None = None
    with tenant_transaction():
        if request.method == "POST":
            body = json_body(request)
            if "off" in body:
                comms.push.turn_off(auth.actor_public_id, body.get("off"))
            elif "subscription" in body:
                added = comms.push.subscribe(auth.actor_public_id, body.get("subscription"),
                                             body.get("label", ""))
            else:
                raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["subscription"])
        return JsonResponse({
            "available": push_available(), "public_key": push_public_key(),
            "devices": comms.push.devices(auth.actor_public_id),
            **({"this_device": added["id"]} if added else {}),
        })


@endpoint("GET", "POST")
def my_email_notices(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """A patient's own switch for short emails about their care (off until they turn it on).
    GET: `{"enabled", "can_email"}`: can_email says whether they have a CONFIRMED address, since
    nothing is ever sent to an unconfirmed one. POST `{"enabled": true|false}` changes it.
    Patients only: guardians are not emailed about someone else's care."""
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) != "patient":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if request.method == "POST":
        body = json_body(request)
        if "enabled" not in body and "quiet" not in body and "texts" not in body:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["enabled"])
        if "texts" in body:
            texts = body.get("texts")
            if not isinstance(texts, bool):
                raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["texts"])
            with tenant_transaction():
                comms.set_texts(auth.actor_public_id, texts)
        if "enabled" in body:
            enabled = body.get("enabled")
            if not isinstance(enabled, bool):
                raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["enabled"])
            with tenant_transaction():
                comms.set_email_notices(auth.actor_public_id, enabled)
        if "quiet" in body:  # {"start": "22:00", "end": "07:00", "zone": "Europe/London"} or null
            window = body.get("quiet")
            if window is not None and not isinstance(window, dict):
                raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["quiet"])
            with tenant_transaction():
                comms.set_quiet_hours(
                    auth.actor_public_id,
                    (window or {}).get("start") if window else None,
                    (window or {}).get("end") if window else None,
                    (window or {}).get("zone") if window else None,
                )
    with tenant_transaction():
        persons = trust.reachable_persons(auth.actor_public_id)
        own = [
            p
            for p in persons
            if (trust.verified_login_email_of_person(p) or ("",))[0] == auth.actor_public_id
        ]
        return JsonResponse(
            {
                "enabled": comms.email_notices_enabled(auth.actor_public_id),
                "can_email": bool(own),
                "market_open": comms.emails_allowed(),                       # TC01 (DEV-601)
                "quiet": comms.quiet_hours_of(auth.actor_public_id),
                "texts": comms.texts_enabled(auth.actor_public_id),
                "phone_verified": comms.phone_verified(
                    auth.actor_public_id, _own_phone(auth.actor_public_id)
                ),
            }
        )


def _own_phone(actor_ref: str) -> str:
    """The phone number on this login's own patient profile ("" if none). Bound tenant needed."""
    own = trust.own_person_of(actor_ref)
    if not own:
        return ""
    return (trust.get_person_profiles([own]).get(own) or {}).get("phone", "")


def _patient_only(auth: trust.Authenticated) -> None:
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) != "patient":
        raise ZoikoError(ErrorCode.POLICY_DENIED)


@endpoint("POST")
def my_phone_check(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Text a six-digit code to the number on the patient's own profile (DEV-198). It must start
    with + and the country code. At most three codes an hour."""
    _patient_only(auth)
    with tenant_transaction():
        phone = _own_phone(auth.actor_public_id)
        if not phone:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["phone"])
        sent = comms.send_code(auth.actor_public_id, phone)
    return JsonResponse({"sent": True, **sent}, status=201)


@endpoint("GET", "POST")
def staff_alert_phone(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """A clinician's (or clinic staff member's) own mobile number for urgent alerts (DEV-334).
    GET: masked number, whether it is proved, whether critical-result texts are on.
    POST {number}: save it and text a code. POST {critical_texts: bool}: turn the texts on or off
    (on only once the number is proved)."""
    area = home_for(auth.actor_type, list(auth.roles), auth.tenant_type)
    if area not in ("clinician", "operations"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    alerts = comms.alert_phone
    if request.method == "POST":
        body = json_body(request)
        with tenant_transaction():
            if "number" in body:
                return JsonResponse({"alert_phone": alerts.set_number(
                    auth.actor_public_id, body.get("number"))}, status=201)
            if "hold_texts" in body:
                if "R13" not in auth.roles:
                    raise ZoikoError(ErrorCode.POLICY_DENIED)  # administrators only
                if body.get("hold_texts") is True and not alerts.status(
                        auth.actor_public_id)["verified"]:
                    raise ZoikoError(ErrorCode.CONFLICT_VERSION)
                return JsonResponse({"alert_phone": alerts.set_hold_texts(
                    auth.actor_public_id, body.get("hold_texts"))})
            if "critical_texts" in body:
                if body.get("critical_texts") is True and not alerts.status(
                        auth.actor_public_id)["verified"]:
                    raise ZoikoError(ErrorCode.CONFLICT_VERSION)  # prove the number first
                return JsonResponse({"alert_phone": alerts.set_critical_texts(
                    auth.actor_public_id, body.get("critical_texts"))})
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["number"])
    with tenant_transaction():
        return JsonResponse({"alert_phone": alerts.status(auth.actor_public_id)})


@endpoint("POST")
def staff_alert_phone_confirm(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The clinician types back the code texted to their alert number."""
    area = home_for(auth.actor_type, list(auth.roles), auth.tenant_type)
    if area not in ("clinician", "operations"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction():
        right = comms.alert_phone.confirm(auth.actor_public_id, json_body(request).get("code"))
    if not right:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["code"])
    with tenant_transaction():
        return JsonResponse({"alert_phone": comms.alert_phone.status(auth.actor_public_id)})


@endpoint("POST")
def my_phone_confirm(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The patient types the code back: their number is then verified for texts."""
    _patient_only(auth)
    body = json_body(request)
    with tenant_transaction():
        right = comms.confirm_code(
            auth.actor_public_id, _own_phone(auth.actor_public_id), body.get("code")
        )
    if not right:  # raised only now, so the used-up try stays counted
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["code"])
    return JsonResponse({"phone_verified": True})


# ------------------------------------------------------------------ contact problems (TC15, TC46)
def _wrong_recipient_incident(auth: trust.Authenticated, channel: str) -> str:
    """Open the platform's safety incident for a message that reached the wrong person. No patient
    details: only which clinic and which channel. Returns the incident reference."""
    with tenant_transaction(_platform_context()):
        inc = trust.record_system_incident(
            title="A message may have reached the wrong person",
            details=(f"The clinic {auth.tenant_name} reported that a {channel} message "
                     "reached someone it was not meant for. The address is withdrawn and queued "
                     "messages to it were stopped; see the clinic's contact problem reports."),
            safety_impact=True,
        )
    return str(inc["public_id"])


@endpoint("GET", "POST")
def person_contact_problems(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """GET: the contact problems reported for this patient. POST {channel, kind, note}: clinic
    staff report that the patient's confirmed phone or email reaches the wrong person ("recycled",
    or "wrong_recipient", which needs a note and opens a safety incident)."""
    org = _staff_only(auth)
    if request.method == "GET":
        _authorize(auth, "read:person", organization_public_id=org)
        with tenant_transaction():
            return JsonResponse({"problems": comms.list_contact_problems(person_ref=person_id)})
    # A clinic duty, like deciding a patient match: the clinic's own staff, for a patient of this
    # customer (row-level security keeps every other customer's patients out of reach).
    _authorize(auth, "write:person", organization_public_id=org)
    body = json_body(request)
    channel, kind = body.get("channel"), body.get("kind")
    note = comms.check_report(channel=channel, kind=kind, note=body.get("note", ""),
                              source="staff")
    with tenant_transaction():
        login = trust.own_login_of_person(person_id)
    if not login:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["person"])
    incident = _wrong_recipient_incident(auth, str(channel)) if kind == "wrong_recipient" else ""
    with tenant_transaction():
        done = comms.report_contact_problem(
            actor_ref=login, person_ref=person_id, channel=str(channel), kind=str(kind),
            source="staff", reported_by=auth.actor_public_id, note=note, incident_ref=incident)
    return JsonResponse({"problem": done}, status=201)


def _contact_choices() -> dict[str, Any]:
    return {"ways": list(comms.CONTACT_WAYS), "needs": list(comms.CONTACT_NEEDS)}


@endpoint("GET", "POST")
def person_contact_needs(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """How this patient needs to be contacted (GHE-16 TC39, DEV-449). GET: their choice. POST
    {preferred_way, needs, note}: set it: the patient, someone who acts for them, or their clinic
    (the same rights as their details)."""
    org = _catalog_org(auth)
    if request.method == "GET":
        _authorize(auth, "read:person", organization_public_id=org, subject_ref=person_id)
        with tenant_transaction():
            return JsonResponse({"contact": comms.needs_of(person_id), **_contact_choices()})
    body = json_body(request)
    _authorize(auth, "write:person", organization_public_id=org, subject_ref=person_id)
    with tenant_transaction():
        saved = comms.set_needs(person_id, preferred_way=body.get("preferred_way"),
                                needs=body.get("needs"), note=body.get("note", ""),
                                language=body.get("language"),        # DEV-867
                                by=auth.actor_public_id)
    return JsonResponse({"contact": saved, **_contact_choices()})


@endpoint("GET")
def staff_contact_needs(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The clinic's patients with contact or access needs (GHE-16 TC39, DEV-864): who needs a
    letter, a call, an interpreter, large print... ?need= or ?way= narrows it to one. Clinic staff
    only; each patient is shown only if this login may read them. ?limit= and ?cursor= page it
    (DEV-867), and every look at the list is audited as `comms.contact_needs_listed`."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:directory", organization_public_id=org)
    need = request.GET.get("need") or None
    way = request.GET.get("way") or None
    pg = _page_req(request, auth, f"contact_needs:{need or ''}:{way or ''}")
    with tenant_transaction():
        rows = comms.with_needs(need=need, way=way, page=pg)
        evidence.record(actor_ref=auth.actor_public_id, action="comms.contact_needs_listed",
                        object_type="organization", object_ref=org,
                        outcome=evidence.AuditOutcome.ALLOWED,
                        details={"need": need or "", "way": way or "", "rows": len(rows)})
    readable = allowed_among(auth, "read:person", [r["person"] for r in rows],
                             organization_public_id=org)
    rows = [r for r in rows if r["person"] in readable]
    with tenant_transaction():
        profiles = trust.get_person_profiles([r["person"] for r in rows])
    for r in rows:
        r["name"] = (profiles.get(r["person"]) or {}).get("name", "")
    return JsonResponse(_with_cursor({"patients": rows, **_contact_choices()}, pg))


@endpoint("GET", "POST")
def staff_contact_task(
    request: HttpRequest, auth: trust.Authenticated, task_id: str
) -> HttpResponse:
    """A "contact this patient another way" follow-up of this clinic (TC39). GET: who, why, their
    contact needs and the number on their record. POST {outcome, note}: what was done; anything
    but "not_reached" closes it."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if request.method == "GET":
        with tenant_transaction():
            task = comms.get_fallback(task_id, org)
        _authorize(auth, "read:person", organization_public_id=org, subject_ref=task["person"])
        with tenant_transaction():
            profile = trust.get_person_profiles([task["person"]]).get(task["person"], {})
            labels = trust.actor_labels()
        task["name"] = profile.get("name", "")
        task["phone"] = profile.get("phone", "")
        task["recorded_by"] = labels.get(task["recorded_by"], task["recorded_by"])
        return JsonResponse({"task": task, "outcomes": list(comms.CONTACT_OUTCOMES)})
    body = json_body(request)
    with tenant_transaction():
        task = comms.get_fallback(task_id, org)
    _authorize(auth, "write:person", organization_public_id=org, subject_ref=task["person"])
    with tenant_transaction():
        done = comms.record_contact(task_id, org, outcome=body.get("outcome"),
                                    note=body.get("note", ""), by=auth.actor_public_id)
    return JsonResponse({"task": done})


@endpoint("GET")
def staff_contact_letter(
    request: HttpRequest, auth: trust.Authenticated, task_id: str
) -> HttpResponse:
    """A printable letter for a "contact this patient another way" task (GHE-16 TC39, DEV-867):
    Zoiko's fixed wording for the update, in large print or easy read when the patient needs it.
    Braille and interpreters are flagged on screen for a person to arrange. The same staff as the
    task; making it is audited as `comms.contact_letter_made`. HTML with print styles, no
    scripts."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction():
        task = comms.get_fallback(task_id, org)
    _authorize(auth, "read:person", organization_public_id=org, subject_ref=task["person"])
    with tenant_transaction():
        name = (trust.get_person_profiles([task["person"]]).get(task["person"]) or {}).get(
            "name", "")
        clinic = trust.organization_names().get(org, "")
        html, _ = comms.make_contact_letter(task_id, org, name=name, clinic=clinic,
                                            by=auth.actor_public_id)
    response = HttpResponse(html, content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'")
    return response


@endpoint("GET", "POST")
def clinic_notices(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the notices a clinic may send to many patients at once. POST {notice, people}: send
    one to each listed patient (up to 500). Each is checked on its own: one who is not approved
    (not this clinic's patient, not an active record, or deceased) is held back with a reason,
    and the rest still get it (GHE-16 TC16). The clinic's administrator only. With an
    Idempotency-Key header, sending the same request again sends nothing twice: the repeat
    answers 200 with the first send's counts (`result`) and no `withheld` list."""
    org = _staff_only(auth)
    if request.method == "GET":
        _authorize(auth, "read:analytics", organization_public_id=org)
        with tenant_transaction():
            sent_before = comms.list_notice_batches(org) if org else []
        return JsonResponse({"notices": [
            {"code": code, "title": title, "body": body}
            for code, (title, body) in comms.CLINIC_NOTICES.items()], "batches": sent_before})
    _authorize(auth, "write:staff", organization_public_id=org)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    notice, people = comms.check_clinic_notice(body.get("notice"), body.get("people"))

    held: list[dict[str, str]] = []

    def work() -> dict[str, Any]:
        with tenant_transaction():
            done = comms.send_clinic_notice(
                organization_ref=org, notice=notice, people=people, by=auth.actor_public_id)
        held.extend(done["withheld"])
        # Kept for a repeat of this request: flat counts only (the list is in the audit).
        return {"batch": done["batch"], "notice": notice, "sent": done["sent"],
                "withheld": len(done["withheld"])}

    outcome = _once(request, auth, scope="POST /staff/clinic-notices", body=body, work=work)
    return JsonResponse({"result": outcome.result, "withheld": held},
                        status=200 if outcome.replayed else 201)


@endpoint("POST")
def recall_clinic_notice(
    request: HttpRequest, auth: trust.Authenticated, batch_id: str
) -> HttpResponse:
    """Recall a notice batch sent by mistake (GHE-16 TC24): its in-app notices are removed and
    anything not yet sent is stopped; what already left by email, text or push cannot be taken
    back and is counted in the answer (`already_out`). Once only: a second recall is a conflict.
    The clinic's administrator only."""
    org = _staff_only(auth)
    _authorize(auth, "write:staff", organization_public_id=org)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction():
        done = comms.recall_notice_batch(
            organization_ref=org, batch_ref=batch_id, by=auth.actor_public_id)
    return JsonResponse({"batch": done})


@endpoint("POST")
def my_contact_problem(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """{channel}: "this number (or address) is no longer mine". It stops counting as confirmed,
    and nothing waiting for it is sent; the person confirms a new one when they are ready."""
    body = json_body(request)
    channel = body.get("channel")
    comms.check_report(channel=channel, kind="recycled", source="self")
    with tenant_transaction():
        person = trust.own_person_of(auth.actor_public_id)
        done = comms.report_contact_problem(
            actor_ref=auth.actor_public_id, person_ref=person, channel=str(channel),
            kind="recycled", source="self", reported_by=auth.actor_public_id)
    return JsonResponse({"problem": done}, status=201)


def _export_history(auth: trust.Authenticated, booking_id: str) -> dict[str, Any]:
    try:
        return {"appointment": booking_id, **_history_payload(auth, booking_id)}
    except ZoikoError:
        return {"appointment": booking_id, "available": False}


@endpoint("GET", while_suspended=True)
def my_export(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """A patient's (or guardian's) data as one JSON file: the same information the app shows them,
    gathered from the same screens so the same rights apply, with the message texts included.
    Only for patient accounts: a staff account would otherwise receive the clinic's records."""
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) != "patient":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    out: dict[str, Any] = {
        "exported_at": utc_now().isoformat(),
        "format": "zoiko-access-export-1",
        "note": "Everything here is information you can already see in the app.",
        "appointments": _section(bookings, request, auth, "bookings"),
        "referrals": _section(my_referrals, request, auth, "referrals"),
        "care_team": _section(my_care_team, request, auth, "people"),
        "access_log": _section(my_access_log, request, auth, "entries"),
        "profiles": _section(my_profiles, request, auth, "profiles"),
        "family": _section(family_members, request, auth, "family"),
        "insurance": _section(coverage_entries, request, auth, "coverage"),
        "waiting_list": _section(waitlist_entries, request, auth, "entries"),
        "notifications": _section(notifications, request, auth, "notifications"),
        # DEV-362: the health record sections (notes without their text: reading one is recorded).
        "visit_notes": _section(my_notes, request, auth, "notes"),
        "tests_and_results": _section(exchange_mine, request, auth, "requests"),
        "records_held_by_clinics": _section(my_references, request, auth, "references"),
    }
    # The steps of each appointment, worded as the app shows them to the patient (never which staff
    # member acted). Appointments made before steps were recorded simply have an empty list.
    appointments = out["appointments"]
    if isinstance(appointments, list):
        out["appointment_history"] = [_export_history(auth, b["id"]) for b in appointments]
    else:
        out["appointment_history"] = appointments
    threads = _section(message_threads, request, auth, "threads")
    conversations: Any = threads
    if isinstance(threads, list):
        conversations = []
        for t in threads:
            with tenant_transaction():
                messages = messaging.read_messages(t["id"])
            conversations.append(
                {
                    **t,
                    "messages": [
                        {"side": m["side"], "at": m["at"], "body": m["body"]} for m in messages
                    ],
                }
            )
    out["conversations"] = conversations
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action="data.export",
            object_type="actor",
            object_ref=auth.actor_public_id,
            outcome=evidence.AuditOutcome.ALLOWED,
        )
    response = JsonResponse(out, json_dumps_params={"indent": 2})
    response["Content-Disposition"] = 'attachment; filename="my-zoiko-data.json"'
    return response


@endpoint("GET")
def my_care_team(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Who is treating each patient this login may read."""
    people = _my_people(auth, "read:person")
    with tenant_transaction():
        labels = trust.actor_labels()
        out = [
            {
                "person": p,
                "team": [
                    {
                        "clinician": labels.get(m["actor_ref"], ""),
                        "basis": m["basis"],
                        "since": m["since"],
                        "until": m["until"] or None,
                    }
                    for m in trust.care_team_of(p)
                ],
            }
            for p in people
        ]
    return JsonResponse({"people": out})


@endpoint("GET")
def my_access_log(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Who looked at (or tried to look at) the information of each patient this login may read,
    newest first. The patient's own looks are left out: this is about OTHER people."""
    people = _my_people(auth, "read:evidence")
    with tenant_transaction():
        labels = trust.actor_labels()
        rows = policy.decisions_about(people, exclude_actors=[auth.actor_public_id], limit=100)
    return JsonResponse(
        {
            "entries": [
                {
                    "at": r["at"],
                    "who": labels.get(str(r["actor"]), "The system"),
                    "role": r["role"] or None,
                    "operation": r["operation"],
                    "purpose": r["purpose"],
                    "allowed": r["allowed"],
                    "person": r["subject"],
                }
                for r in rows
            ]
        }
    )


# ------------------------------------------------------------------ messages
def _is_staff(auth: trust.Authenticated) -> bool:
    return home_for(auth.actor_type, list(auth.roles), auth.tenant_type) == "operations"


def _clinic_side(auth: trust.Authenticated) -> bool:
    """On the clinic's side of a conversation: clinic staff, or a doctor (DEV-162)."""
    return home_for(auth.actor_type, list(auth.roles), auth.tenant_type) in (
        "operations",
        "clinician",
    )


def _thread_json(t: dict[str, Any], staff: bool) -> dict[str, Any]:
    return {
        "id": t["public_id"],
        "subject": t["subject"],
        "erased": t["erased"],
        "status": t["status"],
        "patient": t["person_ref"],
        "last_message_at": t["last_message_at"],
        "created_at": t["created_at"],
        "unread": t["staff_unread"] if staff else t["patient_unread"],
        # What THIS login has not opened (others' replies or openings never clear it for them).
        "unread_for_me": t.get(
            "unread_for_me", t["staff_unread"] if staff else t["patient_unread"]
        ),
    }


def _once(
    request: HttpRequest,
    auth: trust.Authenticated,
    scope: str,
    body: dict[str, Any],
    work: Callable[[], dict[str, Any]],
) -> IdempotentOutcome:
    """With an Idempotency-Key header, do the work once however often it is sent (DEV-148); with
    none, just do it, so older clients keep working."""
    key = request.headers.get("Idempotency-Key", "")
    if not key:
        return IdempotentOutcome(replayed=False, result=work())
    return run_once(
        scope=f"actor:{auth.actor_public_id} {scope}",
        key=key,
        payload=body,
        retain_for=IDEMPOTENCY_RETENTION,
        work=work,
    )


@endpoint("GET", "POST")
def message_threads(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the threads this login may see (a clinic: its own; a patient: their people's). A
    clinic may filter: ?person=<id> ?status=open|closed ?since= ?until= (day of the newest
    message). POST: a patient or guardian writes to their clinic."""
    _message_party(auth)
    org = _catalog_org(auth)
    staff = _is_staff(auth)
    if request.method == "POST":
        body = json_body(request)
        if staff or org is None or not set(auth.roles) & {"R01", "R02"}:
            raise ZoikoError(ErrorCode.POLICY_DENIED)  # only patients and guardians start threads
        require_feature("messaging")            # a new thread needs the market on (DEV-688)
        require_user_fit("messaging", auth)
        with tenant_transaction():
            person = text(body, "person", required=False)
            if not person:
                mine = trust.reachable_persons(auth.actor_public_id)
                if len(mine) != 1:
                    own = trust.own_person_of(auth.actor_public_id)
                    if not own:
                        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["person"])
                    person = own
                else:
                    person = mine[0]
        decision = _authorize(auth, "write:comms", organization_public_id=org, subject_ref=person)
        require_patient_age("messaging", person)        # AT07: the patient's age (DEV-704)
        with tenant_transaction():
            outcome = _once(
                request,
                auth,
                "POST /messages/threads",
                body,
                lambda: {
                    "thread": messaging.start_thread(
                        person_ref=person,
                        organization_ref=org,
                        subject=text(body, "subject"),
                        body=text(body, "body"),
                        actor_public_id=auth.actor_public_id,
                        decision=decision,
                        attachments=body.get("attachments"),
                    )["public_id"]
                },
            )
            made = messaging.get_thread(str(outcome.result["thread"]))
        return JsonResponse(
            {"thread": _thread_json(made, False)}, status=200 if outcome.replayed else 201
        )
    q = request.GET
    person, status = q.get("person", "")[:22], q.get("status", "")
    since, until = q.get("since", ""), q.get("until", "")
    wanted = "|".join((person, status, since, until)) if staff else ""
    pg = _page_req(request, auth, f"messages.threads:{wanted}" if wanted.strip("|")
                   else "messages.threads")
    if staff:
        _staff_only(auth)
        if person and org is not None:      # one patient's: only a patient this login may read
            _authorize(auth, "read:comms", organization_public_id=org, subject_ref=person)
        if org is None or not is_allowed(auth, "read:comms", organization_public_id=org):
            return JsonResponse(_with_cursor({"threads": []}, pg))
        with tenant_transaction():
            rows = messaging.list_threads(
                organization_ref=org, viewer_ref=auth.actor_public_id, viewer_side="staff", page=pg,
                person_refs=[person] if person else None, status=status, since=since, until=until,
            )
    else:
        with tenant_transaction():
            reachable = trust.reachable_persons(auth.actor_public_id)
        persons = [p for p in reachable if is_allowed(auth, "read:comms", subject_ref=p)]
        with tenant_transaction():
            rows = (
                messaging.list_threads(
                    person_refs=persons, viewer_ref=auth.actor_public_id,
                    viewer_side="patient", page=pg,
                )
                if persons
                else []
            )
    out = [_thread_json(t, staff) for t in rows]
    if staff:
        _add_names(auth, out, "patient")  # staff see the name where allowed
    return JsonResponse(_with_cursor({"threads": out}, pg))


DOCTOR_MESSAGES = "doctor_messages"     # the patient's choice in the consent register (DEV-358)


MESSAGE_PARTIES = ("patient", "operations", "clinician")


def _message_party(auth: trust.Authenticated) -> None:
    """Only the patient's side (a patient or guardian) and the clinic's side (its staff, or a
    doctor) take part in a patient's conversation. An employer, payer, partner or developer login
    never does, whatever its organization-wide right to communications (GHE-16 TC12, DEV-631)."""
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) not in MESSAGE_PARTIES:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


def _thread_access(
    auth: trust.Authenticated, thread_id: str, operation: str
) -> tuple[dict[str, Any], str | None, policy.Decision]:
    _message_party(auth)
    org = _catalog_org(auth)
    with tenant_transaction():
        thread = messaging.get_thread(thread_id)
    if _clinic_side(auth) and thread["organization_ref"] != org:
        raise ZoikoError(ErrorCode.NOT_FOUND)  # another organization's thread
    if _is_doctor(auth):
        with tenant_transaction():
            allowed = consent.is_granted(thread["person_ref"], DOCTOR_MESSAGES)
        if not allowed:
            raise ZoikoError(ErrorCode.NOT_FOUND)  # the patient keeps it to the clinic's desk
    decision = _authorize(
        auth, operation, organization_public_id=org, subject_ref=thread["person_ref"]
    )
    return thread, org, decision


@endpoint("GET")
def message_thread(request: HttpRequest, auth: trust.Authenticated, thread_id: str) -> HttpResponse:
    """One thread with its messages. Opening it marks it read for the side that opened it."""
    staff = _clinic_side(auth)
    _thread_access(auth, thread_id, "read:comms")
    with tenant_transaction():
        opened = messaging.open_thread(
            thread_id, side="staff" if staff else "patient", viewer_ref=auth.actor_public_id
        )
        labels = trust.actor_labels()
    out = _thread_json(opened["thread"], staff)
    if staff:
        _add_names(auth, [out], "patient")
    out["messages"] = [
        {
            "id": m["public_id"],
            "side": m["side"],
            "body": m["body"],
            "at": m["at"],
            "mine": m["author_ref"] == auth.actor_public_id,
            # When the OTHER side first opened a message written by this reader's own side. It says
            # a person opened it: not that it was understood, and never a clinical review.
            "seen_at": m["seen_at"] if m["side"] == ("staff" if staff else "patient") else None,
            "from": labels.get(m["author_ref"], "") if m["side"] == "staff" else "",
            "attachments": m["attachments"],
        }
        for m in opened["messages"]
    ]
    return JsonResponse({"thread": out})


@endpoint("GET")
def message_evidence(
    request: HttpRequest, auth: trust.Authenticated, thread_id: str
) -> HttpResponse:
    """GHE-16 TC53 (DEV-822): a conversation taken out as evidence, as a JSON file. Only the
    clinic administrator, with a recent second step and a reason from the fixed list (`?reason=`);
    a request without one is refused. Audited either way, the reason included."""
    if not _clinic_side(auth):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _thread_access(auth, thread_id, "read:comms")
    require_recent_second_step(auth)
    with tenant_transaction():
        done = messaging.message_evidence(
            thread_id, actor_public_id=auth.actor_public_id,
            reason=request.GET.get("reason", ""), roles=set(auth.roles))
    if done.get("refused") == "reason":            # audited and committed first, then refused
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reason"])
    if done.get("refused"):
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["exporter"])
    response = JsonResponse(done)
    response["Content-Disposition"] = f'attachment; filename="messages-{thread_id}.json"'
    response["Cache-Control"] = "no-store"
    return response


@endpoint("GET")
def message_attachment(
    request: HttpRequest, auth: trust.Authenticated, attachment_id: str
) -> HttpResponse:
    """Download one attached file. Only people who may read the conversation may open it. It is
    always a download, never shown inside a page: the kind was read from the file itself when it
    was attached, and the answer says so plainly so a browser never guesses otherwise."""
    with tenant_transaction():
        meta = messaging.find(attachment_id)
    _thread_access(auth, meta["thread_ref"], "read:comms")
    with tenant_transaction():
        data = messaging.content_of(attachment_id)
    response = HttpResponse(data, content_type=meta["content_type"])
    safe = meta["name"].replace('"', "")
    response["Content-Disposition"] = f'attachment; filename="{safe}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    response["Cache-Control"] = "no-store"
    return response


@endpoint("POST")
def message_reply(request: HttpRequest, auth: trust.Authenticated, thread_id: str) -> HttpResponse:
    body = json_body(request)
    _, org, decision = _thread_access(auth, thread_id, "write:comms")
    with tenant_transaction():
        _once(
            request,
            auth,
            f"POST /messages/{thread_id}/reply",
            body,
            lambda: {
                "thread": messaging.reply(
                    thread_ref=thread_id,
                    body=text(body, "body"),
                    actor_public_id=auth.actor_public_id,
                    decision=decision,
                    organization_public_id=org,
                    attachments=body.get("attachments"),
                )["public_id"]
            },
        )
        done = messaging.get_thread(thread_id)
    return JsonResponse({"thread": _thread_json(done, _clinic_side(auth))})


@endpoint("POST")
def message_close(request: HttpRequest, auth: trust.Authenticated, thread_id: str) -> HttpResponse:
    org = _staff_only(auth)
    _, _, decision = _thread_access(auth, thread_id, "write:comms")
    with tenant_transaction():
        done = messaging.close_thread(
            thread_ref=thread_id,
            actor_public_id=auth.actor_public_id,
            decision=decision,
            organization_public_id=org or "",
        )
    return JsonResponse({"thread": _thread_json(done, True)})


@endpoint("GET")
def clinician_messages(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The doctor's conversations: only those of patients they have a care relationship with,
    and only in their own organisation. Each patient is checked by the policy engine."""
    _clinician_only(auth)
    org = _catalog_org(auth)
    with tenant_transaction():  # a doctor's patients come from care relationships
        mine = sorted({c["person_ref"] for c in trust.care_patients(auth.actor_public_id)})
    persons = sorted(allowed_among(auth, "read:comms", mine, organization_public_id=org))
    pg = _page_req(request, auth, "clinician.messages")
    with tenant_transaction():           # a patient may keep their messages to the desk (DEV-358)
        persons = sorted(consent.allowed_for(persons, DOCTOR_MESSAGES))
    if org is None or not persons:
        return JsonResponse(_with_cursor({"threads": []}, pg))
    with tenant_transaction():
        rows = messaging.list_threads(
            person_refs=persons,
            organization_ref=org,
            viewer_ref=auth.actor_public_id,
            viewer_side="staff",
            page=pg,
        )
    out = [_thread_json(t, True) for t in rows]
    _add_names(auth, out, "patient")
    return JsonResponse(_with_cursor({"threads": out}, pg))


# ------------------------------------------------------------------ family members
def _family_json(g: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": g["public_id"],
        "status": g["status"],
        "relationship": g["relationship"],
        "person": g["person_ref"],
        "name": g["name"],
        "birth_date": g["birth_date"],
        "scopes": g.get("scopes", []),
        "proof_kind": g.get("proof_kind", ""),
        "review_reason": g.get("review_reason", ""),
        "valid_until": g["valid_until"],
        "requested_at": g["created_at"],
    }


@endpoint("GET", "POST")
def family_members(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the people this patient has asked to act for (waiting or approved). POST: ask to act
    for a new person: nothing is allowed until clinic staff approve."""
    if request.method == "GET":
        with tenant_transaction():
            rows = trust.list_family(auth.actor_public_id)
        return JsonResponse({"family": [_family_json(g) for g in rows]})
    body = json_body(request)
    org = _catalog_org(auth)
    with tenant_transaction():
        own = trust.own_person_of(auth.actor_public_id)
    if not own:
        raise ZoikoError(ErrorCode.POLICY_DENIED)  # only a patient with their own record
    decision = _authorize(auth, "write:person", organization_public_id=org, subject_ref=own)
    with tenant_transaction():
        made = trust.request_family_member(
            requester_public_id=auth.actor_public_id,
            own_person_ref=own,
            relationship=text(body, "relationship"),
            name=text(body, "name"),
            birth_date=text(body, "birth_date"),
            decision=decision,
            organization_public_id=org,
        )
    return JsonResponse({"request": _family_json(made)}, status=201)


@endpoint("POST")
def family_withdraw(request: HttpRequest, auth: trust.Authenticated, grant_id: str) -> HttpResponse:
    """Withdraw a waiting request, or stop acting for someone. Only your own."""
    with tenant_transaction():
        done = trust.withdraw_family_member(
            grant_ref=grant_id, requester_public_id=auth.actor_public_id
        )
    return JsonResponse({"request": _family_json(done)})


@endpoint("GET")
def staff_family_requests(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Waiting requests, oldest first, for clinic staff to check and decide."""
    org = _staff_only(auth)
    _authorize(auth, "read:person", organization_public_id=org)
    with tenant_transaction():
        rows = trust.pending_family_requests()
        labels = trust.actor_labels()
        owns = {g["delegate_ref"]: trust.own_person_of(g["delegate_ref"]) for g in rows}
        approved = trust.approved_family_grants()
        for g in approved:
            owns.setdefault(g["delegate_ref"], trust.own_person_of(g["delegate_ref"]))
    names = _names(auth, {p for p in owns.values() if p})

    def shown(g: dict[str, Any]) -> dict[str, Any]:
        return {
            **_family_json(g),
            "proof_ref": g.get("proof_ref", ""),
            "child_proof": g.get("child_proof"),        # AT-15: what counts for a child (DEV-667)
            "requested_by": labels.get(g["delegate_ref"], ""),
            "requested_by_name": names.get(owns.get(g["delegate_ref"], "")) or None,
        }

    return JsonResponse(
        {"requests": [shown(g) for g in rows], "approved": [shown(g) for g in approved]}
    )


def _decide_family(
    request: HttpRequest, auth: trust.Authenticated, grant_id: str, approve: bool
) -> HttpResponse:
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    with tenant_transaction():
        grant = trust.get_family_grant(grant_id)
    decision = _authorize(
        auth, "write:person", organization_public_id=org, subject_ref=grant["person_ref"]
    )
    with tenant_transaction():
        if approve:
            done = trust.approve_family_member(
                grant_ref=grant_id,
                approver_public_id=auth.actor_public_id,
                decision=decision,
                organization_public_id=org,
                verified=body.get("verified") is True,
                proof_kind=text(body, "proof_kind", False),
                proof_ref=text(body, "proof_ref", False),
                scopes=[s for s in body.get("scopes", []) if isinstance(s, str)]
                if isinstance(body.get("scopes"), list)
                else None,
                valid_until=text(body, "valid_until", False),
            )
        else:
            done = trust.reject_family_member(
                grant_ref=grant_id,
                approver_public_id=auth.actor_public_id,
                decision=decision,
                organization_public_id=org,
            )
    return JsonResponse({"request": _family_json(done)})


@endpoint("POST")
def staff_family_approve(
    request: HttpRequest, auth: trust.Authenticated, grant_id: str
) -> HttpResponse:
    return _decide_family(request, auth, grant_id, approve=True)


def _family_step(
    request: HttpRequest, auth: trust.Authenticated, grant_id: str, step: str
) -> HttpResponse:
    """A staff step on a guardian request or link: ask for proof, mark it in, pause, resume."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    with tenant_transaction():
        grant = trust.get_family_grant(grant_id)
    decision = _authorize(
        auth, "write:person", organization_public_id=org, subject_ref=grant["person_ref"]
    )
    me = auth.actor_public_id
    with tenant_transaction():
        if step == "proof-needed":
            done = trust.ask_for_proof(
                grant_ref=grant_id,
                approver_public_id=me,
                decision=decision,
                organization_public_id=org,
            )
        elif step == "proof-received":
            done = trust.mark_proof_received(
                grant_ref=grant_id,
                approver_public_id=me,
                decision=decision,
                organization_public_id=org,
            )
        elif step == "review":  # DEV-352: the yearly review of an adult's attorney or deputy
            done = trust.review_adult_grant(
                grant_ref=grant_id,
                approver_public_id=me,
                decision=decision,
                organization_public_id=org,
                still_in_force=body.get("still_in_force"),
            )
        elif step == "suspend":
            done = trust.suspend_family_member(
                grant_ref=grant_id,
                approver_public_id=me,
                decision=decision,
                organization_public_id=org,
                reason=text(body, "reason", False),
            )
        else:
            done = trust.resume_family_member(
                grant_ref=grant_id,
                approver_public_id=me,
                decision=decision,
                organization_public_id=org,
            )
    return JsonResponse({"request": _family_json(done)})


@endpoint("POST")
def staff_family_proof_needed(
    request: HttpRequest, auth: trust.Authenticated, grant_id: str
) -> HttpResponse:
    return _family_step(request, auth, grant_id, "proof-needed")


@endpoint("POST")
def staff_family_proof_received(
    request: HttpRequest, auth: trust.Authenticated, grant_id: str
) -> HttpResponse:
    return _family_step(request, auth, grant_id, "proof-received")


@endpoint("POST")
def staff_family_review(
    request: HttpRequest, auth: trust.Authenticated, grant_id: str
) -> HttpResponse:
    return _family_step(request, auth, grant_id, "review")


@endpoint("POST")
def staff_family_suspend(
    request: HttpRequest, auth: trust.Authenticated, grant_id: str
) -> HttpResponse:
    return _family_step(request, auth, grant_id, "suspend")


@endpoint("POST")
def staff_family_resume(
    request: HttpRequest, auth: trust.Authenticated, grant_id: str
) -> HttpResponse:
    return _family_step(request, auth, grant_id, "resume")


@endpoint("POST")
def staff_family_reject(
    request: HttpRequest, auth: trust.Authenticated, grant_id: str
) -> HttpResponse:
    return _decide_family(request, auth, grant_id, approve=False)


# ------------------------------------------------------------------ patient details (encrypted)
@endpoint("GET")
def my_profiles(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The details (name, birth date, phone) of every patient this login may read, decrypted
    only for people the policy engine allows."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    persons = [p for p in reachable if is_allowed(auth, "read:person", subject_ref=p)]
    with tenant_transaction():
        found = trust.get_person_profiles(persons)
    editable = {p for p in persons if is_allowed(auth, "write:person", subject_ref=p)}
    with tenant_transaction():
        own = trust.own_person_of(auth.actor_public_id)
        orgs = trust.organization_names()
        identity = {p: trust.identity_status_of(p) for p in persons}
    return JsonResponse(
        {
            "profiles": [
                {
                    "person": p,
                    "own": p == own,
                    "editable": p in editable,
                    "name": found.get(p, {}).get("name", ""),
                    "birth_date": found.get(p, {}).get("birth_date", ""),
                    "phone": found.get(p, {}).get("phone", ""),
                    # Whether a clinic has checked who this patient is. Never whether a
                    # possible duplicate is being reviewed: a patient is not told while it is
                    # unresolved (GHE-06).
                    "identity": {
                        "status": identity[p]["status"],
                        "checked_on": identity[p]["checked_on"],
                        "valid_until": identity[p]["valid_until"],
                        "clinic": orgs.get(identity[p]["clinic_ref"], ""),
                        "why_not": identity[p]["why_not"],
                    },
                }
                for p in persons
            ]
        }
    )


@endpoint("GET", "POST")
def person_profile(request: HttpRequest, auth: trust.Authenticated, person_id: str) -> HttpResponse:
    """GET: one patient's details, if this login may read that patient. POST: save them (the
    patient themselves, or clinic staff for their patient)."""
    org = _catalog_org(auth)
    if request.method == "GET":
        _authorize(auth, "read:person", organization_public_id=org, subject_ref=person_id)
        with tenant_transaction():
            found = trust.get_person_profiles([person_id]).get(person_id, {})
        return JsonResponse(
            {
                "profile": {
                    "person": person_id,
                    "name": found.get("name", ""),
                    "birth_date": found.get("birth_date", ""),
                    "phone": found.get("phone", ""),
                }
            }
        )
    body = json_body(request)
    decision = _authorize(auth, "write:person", organization_public_id=org, subject_ref=person_id)
    with tenant_transaction():
        saved = trust.set_person_profile(
            person_id,
            legal_name=text(body, "name"),
            birth_date=text(body, "birth_date", False),
            phone=text(body, "phone", False),
            actor_public_id=auth.actor_public_id,
            decision=decision,
            organization_public_id=org,
        )
    _share_for_matching(auth, person_id, saved)
    return JsonResponse(
        {
            "profile": {
                "person": person_id,
                "name": saved["legal_name"],
                "birth_date": saved["birth_date"],
                "phone": saved["phone"],
            }
        }
    )


# ------------------------------------------------------------------ matching between customers
CROSS_MATCHING = "cross_matching"      # the patient's choice in the consent register (DEV-363)


def _share_for_matching(auth: trust.Authenticated, person: str, saved: dict[str, Any]) -> None:
    """After a patient's details are saved: give the platform this patient's fingerprints, if the
    customer takes part and the patient did not say no. Never fails the save."""
    from modules.crossmatch import api as crossmatch

    try:
        customer = _my_customer(auth)
        with tenant_transaction():
            allowed = consent.is_granted(person, CROSS_MATCHING)
        with tenant_transaction(_platform_context()):
            if allowed:
                crossmatch.share(customer_ref=customer, person_ref=person,
                                 name=saved.get("legal_name", ""),
                                 birth_date=saved.get("birth_date", ""),
                                 phone=saved.get("phone", ""))
            else:
                crossmatch.forget(customer, person)
    except ZoikoError as exc:
        if exc.code != ErrorCode.SERVICE_UNAVAILABLE:
            raise


def _cross_staff(auth: trust.Authenticated) -> str:
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:person", organization_public_id=org)
    return org


def _masked(person: str) -> dict[str, str]:
    """All a reviewer sees of their own patient here: initials and birth year."""
    found = trust.get_person_profiles([person]).get(person, {})
    name = found.get("name", "")
    return {"initials": " ".join(f"{w[0].upper()}." for w in name.split() if w),
            "birth_year": (found.get("birth_date") or "")[:4]}


@endpoint("GET", "POST")
def staff_cross_matching(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Whether this customer takes part in matching with other customers, and the possible
    matches about its patients. POST {active} (the clinic administrator) joins or leaves; leaving
    removes every fingerprint of this customer at once."""
    from modules.crossmatch import api as crossmatch

    org = _cross_staff(auth)
    customer = _my_customer(auth)
    if request.method == "POST":
        if "R13" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "write:staff", organization_public_id=org)
        active: Any = json_body(request).get("active")      # checked to be a bool there
        with tenant_transaction(_platform_context()):
            crossmatch.set_participation(customer_ref=customer, customer_name=auth.tenant_name,
                                         active=active, by=auth.actor_public_id)
    with tenant_transaction(_platform_context()):
        on = crossmatch.participating(customer)
        cases = crossmatch.list_for(customer)
    with tenant_transaction():
        for c in cases:
            c["patient"] = _masked(c["person"])
    return JsonResponse({"active": on, "can_set": "R13" in auth.roles, "cases": cases})


@endpoint("POST")
def staff_cross_match_answer(
    request: HttpRequest, auth: trust.Authenticated, case_id: str, answer: str
) -> HttpResponse:
    """same | not_same, for this customer's own patient in one possible match."""
    from modules.crossmatch import api as crossmatch

    org = _cross_staff(auth)
    customer = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = crossmatch.get_case(case_id, customer)["person"]
    _authorize(auth, "write:person", organization_public_id=org, subject_ref=person)
    with tenant_transaction(_platform_context()):
        done = crossmatch.answer(case_ref=case_id, customer_ref=customer, answer=answer,
                                 by=auth.actor_public_id)
    if done.get("refused"):
        # Already answered "not the same" (DEV-621): refused after the audit is committed.
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction():
        done["patient"] = _masked(person)
    return JsonResponse({"case": done})


# ------------------------------------------------------------------ insurance coverage
def _coverage_json(c: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": c["public_id"],
        "person": c["person_ref"],
        "insurer": c["insurer_name"],
        "plan": c["plan_name"],
        "member_last4": c["member_last4"],
        "valid_from": c["valid_from"],
        "valid_until": c["valid_until"],
        "status": c["status"],
        "in_force": c["in_force"],
        "added_at": c["created_at"],
    }


@endpoint("GET", "POST")
def coverage_entries(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the insurance of every patient this login may read. POST: record a new coverage."""
    org = _catalog_org(auth)
    if request.method == "POST":
        body = json_body(request)
        with tenant_transaction():
            person = text(body, "person", required=False)
            if not person:
                mine = trust.reachable_persons(auth.actor_public_id)
                if len(mine) != 1:
                    raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["person"])
                person = mine[0]
        decision = _authorize(
            auth, "write:coverage", organization_public_id=org, subject_ref=person
        )
        with tenant_transaction():
            made = coverage.add_coverage(
                person_ref=person,
                insurer_name=text(body, "insurer"),
                plan_name=text(body, "plan", False),
                member_id=text(body, "member_id"),
                valid_from=text(body, "valid_from", False),
                valid_until=text(body, "valid_until", False),
                actor_public_id=auth.actor_public_id,
                decision=decision,
                organization_public_id=org,
            )
        return JsonResponse({"coverage": _coverage_json(made)}, status=201)
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    persons = [p for p in reachable if is_allowed(auth, "read:coverage", subject_ref=p)]
    pg = _page_req(request, auth, "coverage_mine")
    with tenant_transaction():
        rows = coverage.list_coverage(persons, page=pg)
    return JsonResponse(_with_cursor({"coverage": [_coverage_json(c) for c in rows]}, pg))


@endpoint("GET")
def person_coverage(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """One patient's insurance. The patient (or someone acting for them) always sees their own.
    Clinic staff see it only if the patient has chosen to share it (`shared` says which)."""
    org = _catalog_org(auth)
    _authorize(auth, "read:coverage", organization_public_id=org, subject_ref=person_id)
    with tenant_transaction():
        own = person_id in trust.reachable_persons(auth.actor_public_id)
        shared = own or coverage.shared_with_staff([person_id])[person_id]
        rows = (
            coverage.list_coverage([person_id], include_ended=bool(request.GET.get("ended")))
            if shared
            else []
        )
    return JsonResponse({"coverage": [_coverage_json(c) for c in rows], "shared": shared})


@endpoint("GET", "POST")
def coverage_sharing(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: for each patient this login may manage, whether staff may see their insurance.
    POST {person?, share, days?}: the patient (or someone acting for them) chooses, for good or for
    a number of days. Default: not shared."""
    org = _catalog_org(auth)
    if request.method == "POST":
        body = json_body(request)
        share = body.get("share")
        if not isinstance(share, bool):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["share"])
        with tenant_transaction():
            person = text(body, "person", required=False)
            if not person:
                mine = trust.reachable_persons(auth.actor_public_id)
                if len(mine) != 1:
                    raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["person"])
                person = mine[0]
        with tenant_transaction():
            reachable = trust.reachable_persons(auth.actor_public_id)
        if person not in reachable:  # staff may record insurance, never decide who sees it
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        decision = _authorize(
            auth, "write:coverage", organization_public_id=org, subject_ref=person
        )
        with tenant_transaction():
            done = coverage.set_sharing(
                person_ref=person,
                share=share,
                actor_public_id=auth.actor_public_id,
                decision=decision,
                organization_public_id=org,
                days=body.get("days"),
            )
        return JsonResponse({"sharing": done})
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    persons = [p for p in reachable if is_allowed(auth, "read:coverage", subject_ref=p)]
    with tenant_transaction():
        chosen = coverage.shared_with_staff(persons)
    return JsonResponse(
        {"sharing": [{"person": p, "share_with_staff": chosen[p]} for p in persons]}
    )


@endpoint("POST")
def coverage_end(request: HttpRequest, auth: trust.Authenticated, coverage_id: str) -> HttpResponse:
    org = _catalog_org(auth)
    with tenant_transaction():
        current = coverage.get_coverage(coverage_id)
    decision = _authorize(
        auth, "write:coverage", organization_public_id=org, subject_ref=current["person_ref"]
    )
    with tenant_transaction():
        done = coverage.end_coverage(
            coverage_ref=coverage_id,
            actor_public_id=auth.actor_public_id,
            decision=decision,
            organization_public_id=org,
        )
        person = current["person_ref"]
        own = person in trust.reachable_persons(auth.actor_public_id)
        shared = own or coverage.shared_with_staff([person])[person]
    if not shared:  # staff may remove it, but may not read it: no details in the answer
        return JsonResponse({"coverage": {"id": done["public_id"], "status": done["status"]}})
    return JsonResponse({"coverage": _coverage_json(done)})


def _may_see_cover(auth: trust.Authenticated, person: str) -> bool:
    """The patient (or someone acting for them) always; clinic staff only while the patient shares
    their insurance with the clinic (the same rule as reading the policy itself)."""
    return person in trust.reachable_persons(auth.actor_public_id) or (
        coverage.shared_with_staff([person])[person])


@endpoint("POST")
def coverage_check(
    request: HttpRequest, auth: trust.Authenticated, coverage_id: str
) -> HttpResponse:
    """Ask the policy's insurer whether it covers something today: {"category"?}. The answer is what
    the insurer said at that moment (eligible, not eligible or unknown, with a reason in words), not
    a promise that a claim will be paid. Staff may ask only for a patient who shares their
    insurance with the clinic."""
    org = _catalog_org(auth)
    with tenant_transaction():
        current = coverage.get_coverage(coverage_id)
        person = current["person_ref"]
        allowed = _may_see_cover(auth, person)
    decision = _authorize(
        auth, "write:coverage", organization_public_id=org, subject_ref=person)
    if not allowed:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    category = body.get("category", "")
    if not isinstance(category, str):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["category"])
    with tenant_transaction():
        made = coverage.check_cover(
            coverage_ref=coverage_id, category=category, actor_public_id=auth.actor_public_id,
            decision=decision, organization_public_id=org)
    return JsonResponse({"check": made}, status=201)


@endpoint("GET")
def coverage_checks(
    request: HttpRequest, auth: trust.Authenticated, coverage_id: str
) -> HttpResponse:
    """What the insurer said each time this policy was checked, newest first."""
    org = _catalog_org(auth)
    with tenant_transaction():
        current = coverage.get_coverage(coverage_id)
        person = current["person_ref"]
        allowed = _may_see_cover(auth, person)
    _authorize(auth, "read:coverage", organization_public_id=org, subject_ref=person)
    if not allowed:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction():
        rows = coverage.list_checks(coverage_id)
    return JsonResponse({"checks": rows})


# ------------------------------------------------------------------ waiting list
def _waitlist_json(
    rows: list[dict[str, Any]], auth: trust.Authenticated, *, staff: bool = False
) -> list[dict[str, Any]]:
    """A patient never sees where the clinic ranks them: priority is for staff screens only."""
    with tenant_transaction():
        orgs = trust.organization_names()
        cache: dict[str, Any] = {}
        out = []
        for e in rows:
            service = cache.setdefault(e["service_ref"], catalog.get_service(e["service_ref"]))
            out.append(
                {
                    "id": e["public_id"],
                    "state": e["state"],
                    "patient": e["person_ref"],
                    "joined_at": e["created_at"],
                    "offered_at": e["offered_at"],
                    "service": {"id": service["public_id"], "name": service["name"]},
                    "organization": {
                        "id": e["organization_ref"],
                        "name": orgs.get(e["organization_ref"], ""),
                    },
                    **(
                        {"priority": e["priority"], "priority_reason": e["priority_reason"],
                         "from_referral": bool(e.get("referral_ref"))}
                        if staff
                        else {}
                    ),
                }
            )
    return _add_names(auth, out, "patient")


@endpoint("GET", "POST")
def waitlist_entries(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the waiting lists a patient (or guardian) is on. POST: join one."""
    if request.method == "POST":
        body = json_body(request)
        service_ref = text(body, "service")
        with tenant_transaction():
            person = text(body, "person", required=False)
            if not person:
                mine = trust.reachable_persons(auth.actor_public_id)
                if len(mine) != 1:
                    raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["person"])
                person = mine[0]
            service = catalog.get_service(service_ref)
        decision = _authorize(
            auth,
            "write:booking",
            organization_public_id=service["organization_ref"],
            subject_ref=person,
        )
        require_patient_age("waiting_list", person)      # AT07, AT08: the patient's age (DEV-705)
        with tenant_transaction():
            made = waitlist.join(
                person_ref=person,
                service_ref=service_ref,
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
        return JsonResponse({"entry": _waitlist_json([made], auth)[0]}, status=201)
    pg = _page_req(request, auth, "waitlist.entries")
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    persons = [p for p in reachable if is_allowed(auth, "read:booking", subject_ref=p)]
    rows: list[dict[str, Any]] = []
    if persons:
        with tenant_transaction():
            rows = waitlist.list_entries(person_refs=persons, page=pg)
    return JsonResponse(_with_cursor({"entries": _waitlist_json(rows, auth)}, pg))


@endpoint("GET")
def staff_waitlist(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Everyone waiting for this organization's services, in queue order, with their place."""
    _staff_only(auth)
    rows: list[dict[str, Any]] = []
    for org in held_organizations(auth):
        if is_allowed(auth, "read:booking", organization_public_id=org):
            with tenant_transaction():
                rows += waitlist.list_entries(organization_ref=org)
    # The order times are offered in (DEV-366): most urgent first, then longest waiting.
    rows.sort(key=lambda e: (-e["priority"], e["created_at"]))
    place: dict[str, int] = {}
    entries = _waitlist_json(rows, auth, staff=True)
    for item in entries:
        place[item["service"]["id"]] = place.get(item["service"]["id"], 0) + 1
        item["place"] = place[item["service"]["id"]]
    return JsonResponse({"entries": entries})


@endpoint("GET", "POST")
def staff_waitlist_rules(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """How long a person has to use an offered time, for each of this clinic's services. POST
    {service, hours}: that service's own window (1 to 168 hours), or null to follow the clinic's.
    Only the clinic's administrator changes it."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:booking", organization_public_id=org)
    if request.method == "POST":
        if "R13" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "write:staff", organization_public_id=org)
        body = json_body(request)
        service = text(body, "service")
        with tenant_transaction():
            if catalog.get_service(service)["organization_ref"] != org:
                raise ZoikoError(ErrorCode.NOT_FOUND)          # another clinic's service
            waitlist.set_offer_hours(
                org, body.get("hours"), by=auth.actor_public_id, service_ref=service)
    with tenant_transaction():
        own = waitlist.service_rules(org)
        rows = [
            {"id": s["public_id"], "name": s["name"], "hours": own.get(s["public_id"]),
             "effective_hours": waitlist.offer_hours_for(org, s["public_id"])}
            for s in catalog.list_services(active_only=False, organization_ref=org)
        ]
        clinic = waitlist.offer_hours_for(org)
    return JsonResponse({"services": rows, "clinic_hours": clinic,
                         "can_set": "R13" in auth.roles})


@endpoint("POST")
def staff_waitlist_priority(
    request: HttpRequest, auth: trust.Authenticated, entry_id: str
) -> HttpResponse:
    """Clinic staff set how soon someone is offered a time (DEV-366):
    {"priority": 0|1|2, "reason": a PriorityReason code, needed above 0}. Staff only: a patient or
    guardian cannot rank themselves."""
    _staff_only(auth)
    body = json_body(request)
    with tenant_transaction():
        entry = waitlist.get_entry(entry_id)
    decision = _authorize(
        auth, "write:booking", organization_public_id=entry["organization_ref"],
        subject_ref=entry["person_ref"])
    with tenant_transaction():
        done = waitlist.set_priority(
            entry_ref=entry_id, priority=body.get("priority"), reason=body.get("reason", ""),
            actor_public_id=auth.actor_public_id, decision=decision)
    return JsonResponse({"entry": _waitlist_json([done], auth, staff=True)[0]})


@endpoint("POST")
def waitlist_leave(request: HttpRequest, auth: trust.Authenticated, entry_id: str) -> HttpResponse:
    with tenant_transaction():
        entry = waitlist.get_entry(entry_id)
    decision = _authorize(
        auth,
        "write:booking",
        organization_public_id=entry["organization_ref"],
        subject_ref=entry["person_ref"],
    )
    with tenant_transaction():
        done = waitlist.leave(
            entry_ref=entry_id, actor_public_id=auth.actor_public_id, decision=decision
        )
    return JsonResponse({"entry": _waitlist_json([done], auth)[0]})


# ------------------------------------------------------------------ referrals
def _referral_json(
    r: dict[str, Any],
    services: dict[str, Any],
    orgs: dict[str, str],
    labels: dict[str, str],
) -> dict[str, Any]:
    service = services.setdefault(r["service_ref"], catalog.get_service(r["service_ref"]))
    dest = r["destination_organization_ref"]
    return {
        "id": r["public_id"],
        "patient": r["person_ref"],
        "state": r["state"],
        "urgency": r["urgency"],
        "reason": r["reason"],
        "decision_reason": r["decision_reason"],
        "decided_at": r["decided_at"],
        "created_at": r["created_at"],
        "acknowledged_at": r["acknowledged_at"],
        "escalated": r["escalated"],
        # The standard lifecycle (GHE-14 WF-17) and the steps this referral has been through.
        "lifecycle": referral_lifecycle(
            state=r["state"], acknowledged=bool(r["acknowledged_at"]),
            escalated=bool(r["escalated"])),
        "timeline": referral_timeline(
            state=r["state"], created_at=r["created_at"], acknowledged_at=r["acknowledged_at"],
            decided_at=r["decided_at"], escalated=bool(r["escalated"])),
        "owner": (
            {"id": r["owner_ref"], "name": labels.get(r["owner_ref"], "")}
            if r["owner_ref"]
            else None
        ),
        "responsible": {"id": r["responsible_ref"], "name": labels.get(r["responsible_ref"], "")},
        "referrer": {"id": r["referrer_ref"], "name": labels.get(r["referrer_ref"], "")},
        "from_organization": {
            "id": r["from_organization_ref"],
            "name": orgs.get(r["from_organization_ref"], ""),
        },
        "service": {"id": service["public_id"], "name": service["name"]},
        "organization": {"id": dest, "name": orgs.get(dest, "")},
        "on_waiting_list": bool(r.get("waitlist_ref")),
    }


def _referrals_out(rows: list[dict[str, Any]], auth: trust.Authenticated) -> list[dict[str, Any]]:
    with tenant_transaction():
        orgs, labels = trust.organization_names(), trust.actor_labels()
        cache: dict[str, Any] = {}
        out = [_referral_json(r, cache, orgs, labels) for r in rows]
    return _add_names(auth, out, "patient")


@endpoint("GET", "POST")
def clinician_referrals(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """A doctor sends a patient to another service, and sees what became of their referrals."""
    _clinician_only(auth)
    if request.method == "GET":
        pg = _page_req(request, auth, "referrals_sent")
        with tenant_transaction():
            rows = referral.list_referrals(referrer_ref=auth.actor_public_id, page=pg)
        allowed = {
            p
            for p in sorted({r["person_ref"] for r in rows})
            if is_allowed(auth, "read:referral", subject_ref=p)
        }
        return JsonResponse(_with_cursor(
            {"referrals": _referrals_out([r for r in rows if r["person_ref"] in allowed], auth)},
            pg))
    body = json_body(request)
    person, service = text(body, "patient"), text(body, "service")
    org = _catalog_org(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    require_feature("referrals")            # a new referral needs the market on (DEV-688)
    require_user_fit("referrals", auth)
    decision = _authorize(auth, "write:referral", organization_public_id=org, subject_ref=person)
    require_patient_age("referrals", person)        # AT07: the patient's age (DEV-704)
    _credentials_in_force(auth, org)
    with tenant_transaction():
        made = referral.issue(
            person_ref=person,
            service_ref=service,
            reason=text(body, "reason"),
            urgency=text(body, "urgency", required=False) or "routine",
            actor_public_id=auth.actor_public_id,
            from_organization_ref=org,
            decision=decision,
        )
        to = made["destination_organization_ref"]
        if to != org:                     # inside one organization, nothing is disclosed
            evidence.record_disclosure(
                person_ref=person, kind="referral", record_ref=made["public_id"],
                recipient_ref=to, recipient_name=trust.organization_names().get(to, ""),
                organization_ref=org, actor_ref=auth.actor_public_id)
    return JsonResponse({"referral": _referrals_out([made], auth)[0]}, status=201)


@endpoint("GET")
def referrals_incoming(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Referrals sent TO this organization's services, for its operations staff to decide."""
    _staff_only(auth)
    seen: dict[str, dict[str, Any]] = {}
    for org in held_organizations(auth):
        if is_allowed(auth, "read:referral", organization_public_id=org):
            with tenant_transaction():
                for r in referral.list_referrals(destination_organization_ref=org):
                    seen[r["public_id"]] = r
    rows = _referrals_out(list(seen.values()), auth)
    return JsonResponse({"referrals": rows})


@endpoint("POST")
def referral_decide(
    request: HttpRequest, auth: trust.Authenticated, referral_id: str
) -> HttpResponse:
    """Accept, ask for more, or decline. Only the named owner of the receiving inbox, or the
    fallback, who is a doctor (the domain re-checks all of this)."""
    _clinician_only(auth)
    body = json_body(request)
    if body.get("decision") == "accepted":
        require_feature("referrals")        # taking on new care needs the market on; asking or
        #                                     declining never does (DEV-688)
        require_user_fit("referrals", auth)
    with tenant_transaction():
        current = referral.get_referral(referral_id)
    decision = _authorize(
        auth,
        "write:referral",
        organization_public_id=current["destination_organization_ref"],
        subject_ref=current["person_ref"],
    )
    if body.get("decision") == "accepted":
        require_patient_age("referrals", current["person_ref"])     # AT07 (DEV-704)
    _credentials_in_force(auth, current["destination_organization_ref"])
    with tenant_transaction():
        done = referral.decide(
            referral_ref=referral_id,
            outcome=text(body, "decision"),
            reason=text(body, "reason", required=False),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"referral": _referrals_out([done], auth)[0]})


@endpoint("GET")
def referral_stages(
    request: HttpRequest, auth: trust.Authenticated, referral_id: str
) -> HttpResponse:
    """The stages this referral has been through (DEV-360): for the sending or receiving clinic,
    the referring doctor and the patient, as the policy engine allows each."""
    from modules.stages import api as stages

    with tenant_transaction():
        current = referral.get_referral(referral_id)
    person = current["person_ref"]
    orgs = [current["destination_organization_ref"], current["from_organization_ref"]]
    if not any(is_allowed(auth, "read:referral", organization_public_id=o, subject_ref=person)
               for o in orgs):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction():
        stages.note_referral(referral_id)
        rows = stages.steps(stages.Subject.REFERRAL, referral_id)
    return JsonResponse({"stages": rows})


@endpoint("POST")
def referral_acknowledge(
    request: HttpRequest, auth: trust.Authenticated, referral_id: str
) -> HttpResponse:
    """Receiving staff mark a referral as received. This does not accept care."""
    _staff_only(auth)
    with tenant_transaction():
        current = referral.get_referral(referral_id)
    decision = _authorize(
        auth,
        "write:referral",
        organization_public_id=current["destination_organization_ref"],
        subject_ref=current["person_ref"],
    )
    with tenant_transaction():
        done = referral.acknowledge(
            referral_ref=referral_id, actor_public_id=auth.actor_public_id, decision=decision
        )
    return JsonResponse({"referral": _referrals_out([done], auth)[0]})


@endpoint("GET")
def clinician_referral_inbox(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Referrals this doctor is named to answer, as owner or as the fallback."""
    _clinician_only(auth)
    pg = _page_req(request, auth, "referrals_to_answer")
    with tenant_transaction():
        rows = referral.list_for_answerer(auth.actor_public_id, page=pg)
    allowed = {
        p
        for p in sorted({r["person_ref"] for r in rows})
        if is_allowed(auth, "read:referral", subject_ref=p)
    }
    return JsonResponse(_with_cursor(
        {"referrals": _referrals_out([r for r in rows if r["person_ref"] in allowed], auth)}, pg))


# ------------------------------------------------------------------ data-rights requests (DEV-126)
def _rights_json(c: dict[str, Any], staff: bool = False) -> dict[str, Any]:
    out = {
        "id": c["public_id"],
        "ref": c["ref_no"],
        "type": c["request_type"],
        "state": c["state"],
        "note": c["note"],
        "created_at": c["created_at"],
        "identity_checked_at": c["identity_checked_at"],
        "decision_note": c["decision_note"],
        "decided_at": c["decided_at"],
        "patient": c["person_ref"],
        "due_at": c["due_at"],
        "due_basis": c["due_basis"],
        # The patient is told only THAT some data is kept for a legal reason; why is for staff.
        "lawful_hold": c["lawful_hold"],
    }
    if staff:
        out["hold_reason"] = c["hold_reason"]
    return out


def _enabled_capabilities(auth: trust.Authenticated) -> frozenset[str]:
    """What the signed country packs for this customer's country switch on (none if no country or
    no pack). Read in the platform tenant, outside the customer's own transaction."""
    return jurisdiction.customer_capabilities(auth.context.tenant_id)


def _data_request_deadline(
    auth: trust.Authenticated, org: str | None = None
) -> tuple[int, str] | None:
    """The deadline (days, pack) a signed country pack gives this customer's data requests, or None.
    Packs live in Zoiko's platform tenant, so this reads them there, OUTSIDE the customer's own
    transaction (switching tenants inside one would lose the first context)."""
    country = trust.tenant_country(auth.context.tenant_id)
    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    if not country or platform is None:
        return None
    nation = ""
    if org:             # AT-03 (DEV-740): a pack for the clinic's own UK nation may be stricter
        with tenant_transaction():
            nation = trust.nation_of(org)
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return jurisdiction.data_request_days(country, region=nation)


@endpoint("GET", while_suspended=True)
def my_emergency(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The local emergency number for this patient's country, only when a signed, current country
    pack states one (DEV-185). Otherwise `number` is null and the app says nothing more than its
    general wording: a number is never invented or guessed. `?language=` takes the person's
    languages, best first; `text` is the pack's approved emergency wording in one of them
    (`{"language", "wording"}`) or null: nothing is ever translated here (DEV-591).
    `alternatives` lists who else to call if that number cannot be reached (`{"name", "phone"}`,
    DEV-606). Patients only, also while their clinic is suspended."""
    if home_for(auth.actor_type, list(auth.roles), auth.tenant_type) != "patient":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    country = trust.tenant_country(auth.context.tenant_id)
    platform = next(
        (t for t in trust.list_tenants() if t["type"] == "platform" and t["status"] == "active"),
        None,
    )
    wanted = [tag.strip().lower().split("-")[0]
              for tag in request.GET.get("language", "")[:200].split(",") if tag.strip()]
    found, wording = None, None
    others: list[dict[str, str]] = []
    if country and platform is not None:
        with tenant_transaction(trust.context_for(platform["public_id"])):
            found = jurisdiction.emergency_number(country)
            wording = jurisdiction.emergency_text(country, wanted)
            others = jurisdiction.emergency_alternatives(country)
    return JsonResponse({
        "number": found[0] if found else None,
        "text": {"language": wording[0], "wording": wording[1]} if wording else None,
        "alternatives": others,
    })


@endpoint("GET", "POST", while_suspended=True)
def rights_requests(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: this patient's own data-rights requests. POST {type, note?}: ask their clinic.
    Only the patient themselves (a guardian's request needs proof of authority we do not hold)."""
    org = _catalog_org(auth)
    with tenant_transaction():
        person = trust.own_person_of(auth.actor_public_id)
    if not person or org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:rights", organization_public_id=org, subject_ref=person)
        deadline = _data_request_deadline(auth, org)
        with tenant_transaction():
            made = rights.file_request(
                person_ref=person,
                organization_ref=org,
                request_type=text(body, "type"),
                note=text(body, "note", required=False),
                actor_public_id=auth.actor_public_id,
                decision=decision,
                deadline=deadline,
            )
        return JsonResponse({"request": _rights_json(made)}, status=201)
    _authorize(auth, "read:rights", organization_public_id=org, subject_ref=person)
    with tenant_transaction():
        rows = rights.list_cases(person_refs=[person])
    return JsonResponse({"requests": [_rights_json(c) for c in rows]})


@endpoint("POST", while_suspended=True)
def rights_withdraw(request: HttpRequest, auth: trust.Authenticated, case_id: str) -> HttpResponse:
    with tenant_transaction():
        current = rights.get_case(case_id)
    decision = _authorize(
        auth,
        "write:rights",
        organization_public_id=current["organization_ref"],
        subject_ref=current["person_ref"],
    )
    with tenant_transaction():
        done = rights.withdraw(
            case_ref=case_id, actor_public_id=auth.actor_public_id, decision=decision
        )
    return JsonResponse({"request": _rights_json(done)})


@endpoint("GET", while_suspended=True)
def staff_rights(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Data-rights requests sent to this clinic, newest first. The patient's own words are shown to
    the clinic staff who must act on them."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:rights", organization_public_id=org)
    with tenant_transaction():
        rows = rights.list_cases(organization_ref=org)
    out = [_rights_json(c, staff=True) for c in rows]
    _add_names(auth, out, "patient")
    return JsonResponse({"requests": out, "can_close": "R13" in auth.roles})


@endpoint("POST", while_suspended=True)
def staff_rights_step(
    request: HttpRequest, auth: trust.Authenticated, case_id: str, step: str
) -> HttpResponse:
    """A staff step: start, verify (the identity check), complete or decline (administrator)."""
    _staff_only(auth)
    if step not in ("start", "verify", "complete", "decline", "hold", "release"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body = json_body(request)
    with tenant_transaction():
        current = rights.get_case(case_id)
    decision = _authorize(
        auth,
        "write:rights",
        organization_public_id=current["organization_ref"],
        subject_ref=current["person_ref"],
    )
    me = auth.actor_public_id
    with tenant_transaction():
        if step == "start":
            done = rights.start(case_ref=case_id, actor_public_id=me, decision=decision)
        elif step == "verify":
            done = rights.confirm_identity(case_ref=case_id, actor_public_id=me, decision=decision)
        elif step == "hold":
            done = rights.place_hold(
                case_ref=case_id,
                reason=text(body, "note", required=False),
                actor_public_id=me,
                decision=decision,
            )
        elif step == "release":
            done = rights.lift_hold(
                case_ref=case_id,
                note=text(body, "note", required=False),
                actor_public_id=me,
                decision=decision,
            )
        else:
            done = rights.close(
                case_ref=case_id,
                outcome="completed" if step == "complete" else "declined",
                note=text(body, "note", required=False),
                actor_public_id=me,
                decision=decision,
            )
    return JsonResponse({"request": _rights_json(done, staff=True)})


@endpoint("GET", "POST")
def person_legal_hold(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """GET: the clinic's legal holds on this patient (newest first). POST {reason}: place one
    (GHE-16 TC54): while it stands, no retention batch anonymises anything of theirs and no
    erasure request of theirs can be completed. The clinic's administrator only; the reason is for
    staff and is never shown to the patient."""
    org = _staff_only(auth)
    if request.method == "GET":
        _authorize(auth, "read:rights", organization_public_id=org, subject_ref=person_id)
        with tenant_transaction():
            return JsonResponse({"holds": rights.legal_holds.holds_of(person_id)})
    decision = _authorize(auth, "write:rights", organization_public_id=org, subject_ref=person_id)
    if org is None or decision.role_code != "R13":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    with tenant_transaction():
        if not trust.person_exists(person_id):
            raise ZoikoError(ErrorCode.NOT_FOUND)
        done = rights.legal_holds.place(person_ref=person_id, organization_ref=org,
                                        reason=body.get("reason"), by=auth.actor_public_id)
    return JsonResponse({"hold": done}, status=201)


@endpoint("POST")
def person_legal_hold_lift(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """{note}: lift the standing hold, with a reason. The clinic's administrator only."""
    org = _staff_only(auth)
    decision = _authorize(auth, "write:rights", organization_public_id=org, subject_ref=person_id)
    if org is None or decision.role_code != "R13":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    with tenant_transaction():
        done = rights.legal_holds.lift(person_ref=person_id, note=body.get("note"),
                                       by=auth.actor_public_id)
    return JsonResponse({"hold": done})


# ------------------------------------------------------------------ workflow engine (DEV-132)
def _owners(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    labels = trust.actor_labels()
    for r in rows:
        r["owner_name"] = labels.get(r["owner"], "")
    return rows


@endpoint("GET", "POST")
def staff_workflow_definitions(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: definitions and standard journeys. POST: a draft (admin), own or {template}."""
    org = _staff_only(auth)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:workflow", organization_public_id=org)
        if "template" in body:            # one of the standard journeys (DEV-394)
            with tenant_transaction():
                made = orchestration.create_from_template(
                    template=body.get("template"), actor_public_id=auth.actor_public_id,
                    decision=decision, organization_ref=org)
            return JsonResponse({"definition": made}, status=201)
        with tenant_transaction():
            made = orchestration.create_definition(
                key=text(body, "key"),
                journey=text(body, "journey"),
                path=body.get("path"),
                timer_policies=body.get("timer_policies"),
                actor_public_id=auth.actor_public_id,
                decision=decision,
                organization_ref=org,
                required_capabilities=body.get("required_capabilities"),
            )
        return JsonResponse({"definition": made}, status=201)
    _authorize(auth, "read:workflow", organization_public_id=org)
    with tenant_transaction():
        rows = orchestration.list_definitions()
    return JsonResponse({"definitions": rows, "templates": orchestration.templates(),
                         "can_write": "R13" in auth.roles})


@endpoint("POST")
def staff_workflow_definition_step(
    request: HttpRequest, auth: trust.Authenticated, definition_id: str, step: str
) -> HttpResponse:
    """edit | publish | version | retire | plan {plan} | approve-plan | withdraw-plan {reason}.

    A safety-critical journey (one with a clinical review or handoff step) is published, started
    and moved on only with a written safety plan that a second administrator approved (TC32)."""
    org = _staff_only(auth)
    if step not in ("edit", "publish", "version", "retire", "plan", "approve-plan",
                    "withdraw-plan"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    body = json_body(request)
    decision = _authorize(auth, "write:workflow", organization_public_id=org)
    me = auth.actor_public_id
    with tenant_transaction():
        if step == "edit":
            done = orchestration.edit_definition(
                definition_ref=definition_id,
                path=body.get("path"),
                timer_policies=body.get("timer_policies"),
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
                required_capabilities=body.get("required_capabilities"),
            )
        elif step == "plan":
            done = orchestration.write_plan(
                definition_ref=definition_id, plan=body.get("plan"), actor_public_id=me,
                decision=decision, organization_ref=org)
        elif step == "withdraw-plan":
            done = orchestration.withdraw_plan(
                definition_ref=definition_id, reason=body.get("reason"), actor_public_id=me,
                decision=decision, organization_ref=org)
        else:
            action = {
                "approve-plan": orchestration.approve_plan,
                "publish": orchestration.publish_definition,
                "version": orchestration.new_version,
                "retire": orchestration.retire_definition,
            }[step]
            done = action(
                definition_ref=definition_id,
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
            if step == "retire":        # WF-T59: what is still running goes to a person
                orchestration.hand_over_retired(definition_id)
    return JsonResponse({"definition": done})


@endpoint("GET", "POST")
def staff_workflows(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: running workflows (?view=workbench for the ones needing a person). POST: start one."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:workflow", organization_public_id=org)
        enabled = _enabled_capabilities(auth)
        with tenant_transaction():
            made = orchestration.start(
                definition_key=text(body, "definition"),
                subject_ref=text(body, "subject"),
                organization_ref=org,
                owner_ref=text(body, "owner"),
                evidence=body.get("evidence"),
                purpose=text(body, "purpose", required=False),
                idempotency_key=text(body, "idempotency_key", required=False),
                actor_public_id=auth.actor_public_id,
                decision=decision,
                enabled_capabilities=enabled,
            )
            _owners([made])
        return JsonResponse({"instance": made}, status=200 if made["replayed"] else 201)
    _authorize(auth, "read:workflow", organization_public_id=org)
    with tenant_transaction():
        rows = _owners(
            orchestration.list_instances(
                org,
                workbench=request.GET.get("view") == "workbench",
                state=request.GET.get("state") or None,
            )
        )
    return JsonResponse({"instances": rows})


@endpoint("GET")
def staff_workflow_history(
    request: HttpRequest, auth: trust.Authenticated, instance_id: str
) -> HttpResponse:
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:workflow", organization_public_id=org)
    with tenant_transaction():
        out = orchestration.history(instance_id, org)
        labels = trust.actor_labels()
    out["instance"]["owner_name"] = labels.get(out["instance"]["owner"], "")
    for s in out["steps"]:
        s["actor_name"] = labels.get(s["actor"], s["actor"])
    return JsonResponse(out)


@endpoint("GET")
def staff_workflow_closure_export(
    request: HttpRequest, auth: trust.Authenticated, instance_id: str
) -> HttpResponse:
    """GHE-12 WF-T34 (DEV-453): a closed workflow's record without clinical disclosure: states,
    times, roles and the closure digest; no notes and no clinical evidence. Clinic staff who may
    read workflows. A programme administrator (an employer, R08) never reads workflows at all."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:workflow", organization_public_id=org)
    with tenant_transaction():
        out = orchestration.closure_export(instance_id, org, auth.actor_public_id)
    response = JsonResponse(out)
    if request.GET.get("download") == "1":
        response["Content-Disposition"] = f'attachment; filename="closure-{instance_id}.json"'
    return response


@endpoint("POST")
def staff_workflow_step(
    request: HttpRequest, auth: trust.Authenticated, instance_id: str, step: str
) -> HttpResponse:
    """advance | resume | overlay | reassign. Every one names the version it expects."""
    org = _staff_only(auth)
    if org is None or step not in ("advance", "resume", "overlay", "reassign"):
        raise ZoikoError(ErrorCode.NOT_FOUND if org else ErrorCode.POLICY_DENIED)
    body = json_body(request)
    version = body.get("expected_version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["expected_version"])
    decision = _authorize(auth, "write:workflow", organization_public_id=org)
    me = auth.actor_public_id
    note = text(body, "note", required=False)
    enabled = _enabled_capabilities(auth) if step == "advance" else frozenset()
    with tenant_transaction():
        if step == "advance":
            done = orchestration.advance(
                instance_ref=instance_id,
                organization_ref=org,
                expected_version=version,
                to_state=text(body, "to_state"),
                evidence=body.get("evidence"),
                idempotency_key=text(body, "idempotency_key"),
                purpose=text(body, "purpose", required=False),
                note=note,
                actor_public_id=me,
                decision=decision,
                incident_owner_ref=text(body, "incident_owner", required=False),
                enabled_capabilities=enabled,
            )
        elif step == "resume":
            done = orchestration.resume(
                instance_ref=instance_id,
                organization_ref=org,
                expected_version=version,
                evidence=body.get("evidence"),
                note=note,
                actor_public_id=me,
                decision=decision,
            )
        elif step == "overlay":
            done = orchestration.set_overlay(
                instance_ref=instance_id,
                organization_ref=org,
                expected_version=version,
                overlay=text(body, "overlay"),
                note=note,
                actor_public_id=me,
                decision=decision,
                evidence=body.get("evidence"),
            )
        else:
            done = orchestration.reassign(
                instance_ref=instance_id,
                organization_ref=org,
                expected_version=version,
                new_owner_ref=text(body, "owner"),
                actor_public_id=me,
                decision=decision,
            )
        _owners([done])
    return JsonResponse({"instance": done})


@endpoint("GET")
def staff_workflow_escalations(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:workflow", organization_public_id=org)
    with tenant_transaction():
        rows = orchestration.list_escalations(org, open_only=request.GET.get("all") != "1")
    return JsonResponse({"escalations": rows})


@endpoint("POST")
def staff_workflow_escalation_record(
    request: HttpRequest, auth: trust.Authenticated, escalation_id: str
) -> HttpResponse:
    """A person says whether a human was reached. {reached, note, fallback_owner?}"""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    if not isinstance(body.get("reached"), bool):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reached"])
    decision = _authorize(auth, "write:workflow", organization_public_id=org)
    with tenant_transaction():
        done = orchestration.record_escalation(
            escalation_ref=escalation_id,
            organization_ref=org,
            reached=body["reached"],
            note=text(body, "note", required=False),
            fallback_owner_ref=text(body, "fallback_owner", required=False),
            actor_public_id=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"escalation": done})


# ------------------------------------------------------------------ outbound webhooks (DEV-127)
def _manager(auth: trust.Authenticated) -> str | None:
    """Only a clinic administrator or a partner developer (R10) may use these; returns the
    organization."""
    org = _staff_only(auth, "developer")
    if not {"R13", "R10"} & set(auth.roles):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("GET", "POST")
def staff_webhooks(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: the registered addresses. POST {label, url, topics, receiver_kind?}: add one (secret
    shown once). receiver_kind: clinic_system (default), employer or payer (DEV-843)."""
    org = _manager(auth)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:integration", organization_public_id=org)
        topics = body.get("topics")
        with tenant_transaction():
            made = integration.create_endpoint(
                label=text(body, "label"),
                url=text(body, "url"),
                topics=topics if isinstance(topics, list) else [],
                organization_ref=org,
                actor_public_id=auth.actor_public_id,
                decision=decision,
                receiver_kind=body.get("receiver_kind", "clinic_system"),
                partner_client=body.get("partner_client", ""),          # DEV-827
            )
        return JsonResponse({"endpoint": made}, status=201)
    _authorize(auth, "read:integration", organization_public_id=org)
    with tenant_transaction():
        rows = integration.list_endpoints()
    return JsonResponse({"endpoints": rows})


@endpoint("POST")
def staff_webhook_step(
    request: HttpRequest, auth: trust.Authenticated, endpoint_id: str, step: str
) -> HttpResponse:
    """verify | pause | resume | revoke | rotate-secret."""
    org = _manager(auth)
    if step not in ("verify", "pause", "resume", "revoke", "rotate-secret"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    decision = _authorize(auth, "write:integration", organization_public_id=org)
    me = auth.actor_public_id
    if step == "verify":
        # the network call must not hold a database transaction open longer than it has to
        with tenant_transaction():
            done = integration.verify_endpoint(
                endpoint_ref=endpoint_id,
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
    elif step == "rotate-secret":
        with tenant_transaction():
            done = integration.rotate_secret(
                endpoint_ref=endpoint_id,
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
    else:
        with tenant_transaction():
            done = integration.set_state(
                endpoint_ref=endpoint_id,
                step=step,
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
    return JsonResponse({"endpoint": done})


@endpoint("GET")
def staff_webhook_deliveries(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _manager(auth)
    _authorize(auth, "read:integration", organization_public_id=org)
    pg = _page_req(request, auth, f"deliveries:{request.GET.get('state') or ''}")
    with tenant_transaction():
        rows = integration.list_deliveries(request.GET.get("state") or None, page=pg)
        labels = trust.actor_labels()
    for r in rows:
        r["owner_name"] = labels.get(r["owner"], "")
    return JsonResponse(_with_cursor({"deliveries": rows}, pg))


@endpoint("GET", "POST")
def staff_partners(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: partners allowed to send to us. POST {label, allowed_types, speaks_for}: add one
    (secret once); speaks_for names the partner organisation whose results it sends."""
    org = _manager(auth)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:integration", organization_public_id=org)
        with tenant_transaction():
            made = integration.create_client(
                label=text(body, "label"),
                allowed_types=body.get("allowed_types"),
                scopes=body.get("scopes"),                      # DEV-393
                environment=body.get("environment", "live"),
                speaks_for=body.get("speaks_for", ""),          # DEV-851
                organization_ref=org,
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
        return JsonResponse({"client": made}, status=201)
    _authorize(auth, "read:integration", organization_public_id=org)
    with tenant_transaction():
        rows = integration.list_clients()
    return JsonResponse({"clients": rows})


@endpoint("POST")
def staff_integrations_offboard(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """POST {reason, confirm: "END ALL CONNECTIONS"}: revoke every partner key and webhook address
    and destroy their secrets; everything received and sent is kept as evidence (T-56, DEV-594).
    A customer administrator, with a recent second step."""
    org = _manager(auth)
    require_recent_second_step(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:integration", organization_public_id=org)
    with tenant_transaction():
        done = integration.offboard(
            reason=body.get("reason"), confirm=body.get("confirm"),
            actor_public_id=auth.actor_public_id, decision=decision, organization_ref=org)
    return JsonResponse({"offboarding": done})


@endpoint("POST")
def staff_partner_step(
    request: HttpRequest, auth: trust.Authenticated, client_id: str, step: str
) -> HttpResponse:
    """suspend | resume | revoke | rotate-secret | issue-secret (after Zoiko's three checks) |
    patient-authority {authority}: who issues the patient numbers it sends |
    speaks-for {speaks_for}: the partner whose results it sends (DEV-826)."""
    org = _manager(auth)
    if step not in ("suspend", "resume", "revoke", "rotate-secret", "issue-secret",
                    "patient-authority", "approve-subprocessors", "speaks-for"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    decision = _authorize(auth, "write:integration", organization_public_id=org)
    me = auth.actor_public_id
    with tenant_transaction():
        if step == "rotate-secret":
            done = integration.rotate_client_secret(
                client_ref=client_id, actor_public_id=me, decision=decision, organization_ref=org,
                overlap_hours=json_body(request).get("overlap_hours", 0),  # T-14 (DEV-503)
            )
        elif step == "issue-secret":
            done = integration.issue_client_secret(
                client_ref=client_id, actor_public_id=me, decision=decision, organization_ref=org
            )
        elif step == "patient-authority":
            done = integration.set_patient_id_authority(
                client_ref=client_id, authority=json_body(request).get("authority"),
                actor_public_id=me, decision=decision, organization_ref=org
            )
        elif step == "speaks-for":                            # DEV-826
            done = integration.set_speaks_for(
                client_ref=client_id, speaks_for=json_body(request).get("speaks_for"),
                actor_public_id=me, decision=decision, organization_ref=org)
        elif step == "approve-subprocessors":                 # TC56 (DEV-459)
            done = integration.subprocessors.approve(
                client_ref=client_id, actor_public_id=me, decision=decision,
                organization_ref=org)
        else:
            done = integration.set_client_state(
                client_ref=client_id,
                step=step,
                actor_public_id=me,
                decision=decision,
                organization_ref=org,
            )
    return JsonResponse({"client": done})


@endpoint("GET")
def platform_partner_checks(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Partners of customers that still wait for Zoiko's identity, legal and security checks."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    return JsonResponse({"partners": integration.pending_for_platform()})


@endpoint("POST")
def platform_partner_check(
    request: HttpRequest, auth: trust.Authenticated, customer_id: str, client_id: str, check: str
) -> HttpResponse:
    """A support person records one check (identity | legal | security) with a note."""
    org = _platform_only(auth)
    body = json_body(request)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    done = integration.record_check(
        customer_ref=customer_id,
        client_ref=client_id,
        check=check,
        note=body.get("note"),
        actor_public_id=auth.actor_public_id,
        decision=decision,
        platform_organization_ref=org,
    )
    return JsonResponse({"client": done})


@endpoint("GET")
def staff_inbound_events(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _manager(auth)
    _authorize(auth, "read:integration", organization_public_id=org)
    pg = _page_req(request, auth, f"inbound:{request.GET.get('state') or ''}")
    with tenant_transaction():
        rows = integration.list_events(request.GET.get("state") or None, page=pg)
    return JsonResponse(_with_cursor({"events": rows}, pg))


@csrf_exempt
@require_POST
def sendgrid_events(request: HttpRequest) -> HttpResponse:
    """SendGrid's delivery receipts (DEV-354). No sign-in: SendGrid's ECDSA signature IS the
    credential and is checked before the body is read. Only our own email id and the outcome
    are used; addresses and anything else in the post are ignored and never stored."""
    import datetime as _dt
    import time as _time

    from foundation import sendgrid_backend
    from foundation.mail import record_delivery

    body = request.read(1_000_001)
    if len(body) > 1_000_000:
        return HttpResponse(status=413)
    ok = sendgrid_backend.verify_event_signature(
        body, request.headers.get(sendgrid_backend.SIGNATURE_HEADER, ""),
        request.headers.get(sendgrid_backend.TIMESTAMP_HEADER, ""), _time.time())
    if not ok:
        return HttpResponse(status=401)
    try:
        events = json.loads(body)
    except ValueError:
        return HttpResponse(status=400)
    changed = 0
    for ref, status, when in sendgrid_backend.receipts_from(events):
        changed += record_delivery(
            ref, status, _dt.datetime.fromtimestamp(when, tz=_dt.timezone.utc))
    return JsonResponse({"recorded": changed})


@csrf_exempt
@require_POST
def ses_events(request: HttpRequest) -> HttpResponse:
    """AWS SES delivery events through SNS (DEV-403). No sign-in: SNS's signature over the message,
    from our one topic, IS the credential, checked before anything is used. Only our email id and
    the outcome are kept."""
    import datetime as _dt

    from foundation import sns_events
    from foundation.mail import record_delivery

    body = request.read(300_001)
    if len(body) > 300_000:
        return HttpResponse(status=413)
    try:
        message = json.loads(body)
    except ValueError:
        return HttpResponse(status=400)
    if not isinstance(message, dict) or not sns_events.verify(message):
        return HttpResponse(status=401)
    if message.get("Type") == "SubscriptionConfirmation":
        return HttpResponse(status=200 if sns_events.confirm_subscription(message) else 502)
    found = sns_events.receipt(message) if message.get("Type") == "Notification" else None
    changed = record_delivery(found[0], found[1], _dt.datetime.now(_dt.timezone.utc)) \
        if found else False
    return JsonResponse({"recorded": int(changed)})


@csrf_exempt
@require_POST
def stripe_events(request: HttpRequest) -> HttpResponse:
    """Stripe's payment events (DEV-403). No sign-in: Stripe's signature is the credential, checked
    first. The event only says WHICH payment changed; its outcome is asked of Stripe again."""
    import time as _time

    from modules.billing import stripe_provider

    body = request.read(500_001)
    if len(body) > 500_000:
        return HttpResponse(status=413)
    if not stripe_provider.verify_webhook(body, request.headers.get("Stripe-Signature", ""),
                                          _time.time()):
        return HttpResponse(status=401)
    try:
        session = stripe_provider.session_of(json.loads(body))
    except ValueError:
        return HttpResponse(status=400)
    if session is None:
        return JsonResponse({"used": False})
    for tenant in trust.list_tenants():
        if tenant["type"] == "platform" or tenant["status"] != "active":
            continue
        with bind_context(trust.context_for(tenant["public_id"])):
            if billing.refresh_by_provider_ref(session):
                return JsonResponse({"used": True})
    return JsonResponse({"used": False})


@csrf_exempt
@require_POST
def twilio_status(request: HttpRequest) -> HttpResponse:
    """Twilio's delivery receipt for a text (DEV-199). No sign-in: Twilio's signature over the
    exact public address and the form fields is the credential, checked before anything is used.
    The address must be the one Twilio was given (TWILIO_STATUS_URL, plus the `?ref=` naming our
    own text, GHE-16 TC22), not one rebuilt here."""
    from foundation.texts import record_receipt

    url = request.build_absolute_uri()
    if settings.TWILIO_STATUS_URL:
        query = request.META.get("QUERY_STRING", "")
        url = settings.TWILIO_STATUS_URL + (
            ("&" if "?" in settings.TWILIO_STATUS_URL else "?") + query if query else "")
    status = record_receipt(
        url=url, params=request.POST.dict(), signature=request.headers.get("X-Twilio-Signature", "")
    )
    return HttpResponse(status=status)


@csrf_exempt
@require_POST
def partner_events(request: HttpRequest) -> HttpResponse:
    """A partner's signed message (GHE-13 WF-08). No sign-in: the signature IS the credential, and
    it is checked before anything in the body is read. Every identity failure is the same 401."""
    status, body, headers = integration.receive(
        raw_body=request.body,
        signature=request.headers.get("Zoiko-Signature", ""),
        delivery_id=request.headers.get("Zoiko-Delivery-Id", ""),
    )
    _note_codes(request.body, status)
    response = JsonResponse(body, status=status)
    response["Cache-Control"] = "no-store"
    for name, value in headers.items():
        response[name] = value
    return response


def _note_codes(raw: bytes, status: int) -> None:
    """After a signed message was taken in (accepted or quarantined), list each local code it
    carried for two-person review (DEV-322). The message itself is not touched. A failure here is
    logged by class only and never changes the partner's answer."""
    if status not in (200, 201, 202):
        return
    try:
        codings = [
            c for c in fhir.codings_in(integration.parse_payload(raw.decode("utf-8")))
            # the standard rating codes (N, A, CRIT ...) are not a lab's own codes
            if c["system"] != "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
        ]
        if codings:
            with tenant_transaction(_platform_context()):
                codemap.note_seen(codings)
    except Exception as exc:  # noqa: BLE001 - listing codes must never break the intake
        logging.getLogger("zoiko.codemap").warning("noting codes failed: %s", type(exc).__name__)


# ------------------------------------------------------------------ code mapping review (DEV-322)
@endpoint("GET")
def platform_codemaps(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Local codes partners sent, and where each stands: needs review, proposed, approved,
    rejected."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = codemap.list_mappings(state=request.GET.get("state") or None)
        names = trust.actor_labels()
    for r in rows:
        r["proposed_by_name"] = names.get(str(r["proposed_by"]), "") if r["proposed_by"] else ""
        r["decided_by_name"] = names.get(str(r["decided_by"]), "") if r["decided_by"] else ""
    return JsonResponse({"mappings": rows, "me": auth.actor_public_id,
                         "can_propose": "R11" in auth.roles, "can_decide": "R12" in auth.roles})


@endpoint("POST")
def platform_codemap_step(
    request: HttpRequest, auth: trust.Authenticated, mapping_id: str, step: str
) -> HttpResponse:
    """propose {target_code} (regional support, R11) | approve | reject {reason} (the clinical
    safety officer, R12). Nobody approves or rejects their own proposal."""
    org = _platform_only(auth)
    body = json_body(request)
    if step == "propose":
        if "R11" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "write:platform", organization_public_id=org)
        with tenant_transaction():
            done = codemap.propose(
                mapping_ref=mapping_id, target_code=body.get("target_code"),
                by=auth.actor_public_id,
            )
    elif step in ("approve", "reject"):
        if "R12" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "attest:platform", organization_public_id=org)
        with tenant_transaction():
            if step == "approve":
                done = codemap.approve(mapping_ref=mapping_id, by=auth.actor_public_id)
            else:
                done = codemap.reject(
                    mapping_ref=mapping_id, reason=body.get("reason"), by=auth.actor_public_id
                )
        if step == "approve":
            # Release held FHIR messages across clinics immediately (DEV-338 / Item #8)
            # instead of waiting up to an hour for the background retry job.
            released = integration.retry_all_tenants()
            return JsonResponse({"mapping": done, "released": released})
    else:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return JsonResponse({"mapping": done})


# ------------------------------------------------------ services suspended for safety (DEV-886)
@endpoint("GET")
def platform_safety_holds(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GHE-18 C-10: every customer's services suspended for safety and not yet cleared, oldest
    first. Service, clinic and reason only, never a patient. Zoiko's staff may look (R11, R12);
    only the clinical safety officer (R12) clears one. Each look is recorded."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    customers = [t for t in trust.list_tenants() if t["type"] != "platform"]
    with tenant_transaction():
        evidence.record(actor_ref=auth.actor_public_id, action="platform.safety_holds_viewed",
                        object_type="platform", object_ref="safety_holds",
                        outcome=evidence.AuditOutcome.ALLOWED,
                        details={"tenants": len(customers)})
    out: list[dict[str, Any]] = []
    for t in customers:
        with tenant_transaction(trust.context_for(t["public_id"])):
            held = catalog.safety_holds()
            names = trust.organization_names() if held else {}
        out += [{**h, "customer": {"id": t["public_id"], "name": t["name"]},
                 "clinic": names.get(h.pop("organization_ref"), "")} for h in held]
    out.sort(key=lambda h: h["held_at"])
    return JsonResponse({"holds": out, "can_clear": "R12" in auth.roles})


@endpoint("POST")
def platform_safety_hold_clear(
    request: HttpRequest, auth: trust.Authenticated, customer_id: str, service_id: str
) -> HttpResponse:
    """The clinical safety officer (R12) clears a service suspended for safety, saying what they
    checked {note}. The clinic may then restart it; it is reviewed and published again before any
    patient can book it. Recorded in the platform's chain and in the customer's own."""
    org = _platform_only(auth)
    if "R12" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "attest:platform", organization_public_id=org)
    body = json_body(request)
    if not any(t["public_id"] == customer_id and t["type"] != "platform"
               for t in trust.list_tenants()):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction(trust.context_for(customer_id)):
        done = catalog.clear_safety_hold(service_id, actor_ref=auth.actor_public_id,
                                         note=body.get("note"))
    with tenant_transaction():
        evidence.record(actor_ref=auth.actor_public_id, action="platform.safety_hold_cleared",
                        object_type="service", object_ref=service_id,
                        outcome=evidence.AuditOutcome.ALLOWED, details={"customer": customer_id})
    return JsonResponse({"service": {"id": done["public_id"], "name": done["name"],
                                     "safety_hold": done["safety_hold"]}})


# ------------------------------------------------------------ units of measured values (DEV-868)
@endpoint("GET")
def platform_units(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Units labs sent for each test, and where each stands: needs review, proposed (with the unit
    the test is filed in and the factor), approved, rejected (GHE-08 AT44)."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        rows = codemap.list_units(state=request.GET.get("state") or None)
        names = trust.actor_labels()
    for r in rows:
        r["proposed_by_name"] = names.get(str(r["proposed_by"]), "") if r["proposed_by"] else ""
        r["decided_by_name"] = names.get(str(r["decided_by"]), "") if r["decided_by"] else ""
    return JsonResponse({"units": rows, "me": auth.actor_public_id,
                         "can_propose": "R11" in auth.roles, "can_decide": "R12" in auth.roles})


@endpoint("POST")
def platform_unit_step(
    request: HttpRequest, auth: trust.Authenticated, rule_id: str, step: str
) -> HttpResponse:
    """propose {target_unit, factor} (regional support, R11) | approve | reject {reason} (the
    clinical safety officer, R12). Nobody approves or rejects their own proposal. Approving tries
    the held lab messages again at once, as approving a code mapping does."""
    org = _platform_only(auth)
    body = json_body(request)
    if step == "propose":
        if "R11" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "write:platform", organization_public_id=org)
        with tenant_transaction():
            done = codemap.propose_unit(rule_ref=rule_id, target_unit=body.get("target_unit"),
                                        factor=body.get("factor"), by=auth.actor_public_id)
    elif step in ("approve", "reject"):
        if "R12" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "attest:platform", organization_public_id=org)
        with tenant_transaction():
            if step == "approve":
                done = codemap.approve_unit(rule_ref=rule_id, by=auth.actor_public_id)
            else:
                done = codemap.reject_unit(rule_ref=rule_id, reason=body.get("reason"),
                                           by=auth.actor_public_id)
        if step == "approve":
            return JsonResponse({"unit": done, "released": integration.retry_all_tenants()})
    else:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return JsonResponse({"unit": done})


def _capped_body(request: HttpRequest) -> bytes:
    """A lab message's body, read with the intake's own cap (7.5 MB, so a 5 MB PDF fits) instead
    of Django's general 2.5 MB; anything longer is cut, and the intake then refuses it as too
    large (DEV-349)."""
    return request.read(7_500_001)


@csrf_exempt
@require_POST
def hl7_inbound(request: HttpRequest) -> HttpResponse:
    """A partner's signed HL7 v2 lab result (ORU^R01), DEV-340: read into the same FHIR shape and
    then treated exactly like a FHIR message (same signature, checks, holding and delivery)."""
    raw = _capped_body(request)
    status, body, headers = integration.receive_fhir(
        raw_body=raw,
        signature=request.headers.get("Zoiko-Signature", ""),
        delivery_id=request.headers.get("Zoiko-Delivery-Id", ""),
        fmt="hl7v2",
    )
    _note_codes(raw, status)  # local codes go to the two-person review list (DEV-322)
    response: HttpResponse = JsonResponse(body, status=status)
    # A partner that asks for HL7 gets an HL7 acknowledgement (T-26, DEV-850): a transport receipt
    # only, CA/CE/CR and never AA. Not to a caller whose signature failed: nothing is read for it.
    accept = request.headers.get("Accept", "")
    if integration.HL7_ACK_MEDIA_TYPE in accept and status not in (401, 403):
        text = raw.decode("utf-8", "replace")
        response = HttpResponse(
            integration.hl7_ack(text, integration.hl7_commit_code(status),
                                "ZK" + secrets.token_hex(9), dt.datetime.now(dt.timezone.utc)),
            status=status, content_type=integration.HL7_ACK_MEDIA_TYPE)
    response["Cache-Control"] = "no-store"
    for name, value in headers.items():
        response[name] = value
    return response


# ------------------------------------------------------------------ code mapping review (DEV-322)


@csrf_exempt
@require_POST
def fhir_inbound(request: HttpRequest) -> HttpResponse:
    """A partner's signed FHIR message (GHE-13 T-25, T-60; DEV-315, docs/FHIR-DESIGN.md).

    Signature proves transport origin. Valid resources are taken in (DiagnosticReport mapped to
    exchange delivery); invalid or unmappable resources are stored in quarantine with no clinical
    state.
    """
    raw = _capped_body(request)
    status, body, headers = integration.receive_fhir(
        raw_body=raw,
        signature=request.headers.get("Zoiko-Signature", ""),
        delivery_id=request.headers.get("Zoiko-Delivery-Id", ""),
    )
    _note_codes(raw, status)  # local codes go to the two-person review list (DEV-322)
    response = JsonResponse(body, status=status)
    response["Cache-Control"] = "no-store"
    for name, value in headers.items():
        response[name] = value
    return response


@endpoint("GET")
def staff_fhir_quarantine(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """List quarantined FHIR messages for clinic staff review (GHE-13 T-25, T-60)."""
    org = _manager(auth)
    _authorize(auth, "read:integration", organization_public_id=org)
    state = request.GET.get("state")
    pg = _page_req(request, auth, f"fhir_held:{state or ''}")
    with tenant_transaction():
        evidence.record(
            actor_ref=auth.actor_public_id,
            action="integration.fhir_quarantine_listed",
            object_type="fhir_quarantine",
            object_ref="quarantine",
            outcome=evidence.AuditOutcome.ALLOWED,
        )
        items = integration.list_quarantined(state=state, page=pg)
    return JsonResponse(_with_cursor({"items": items}, pg))


@endpoint("GET")
def staff_partner_notices(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """What partners asked us to tell this clinic's patients, and what they said happened (GHE-16
    TC57, TC58). `?request=<order>` for one order. The same people as the held FHIR list."""
    org = _manager(auth)
    _authorize(auth, "read:integration", organization_public_id=org)
    with tenant_transaction():
        items = integration.list_partner_notices(request.GET.get("request") or None)
    return JsonResponse({"items": items})


@endpoint("POST")
def staff_fhir_quarantine_step(
    request: HttpRequest, auth: trust.Authenticated, quarantine_id: str, step: str
) -> HttpResponse:
    """Clinic staff discards, requests a resend for, or retries (DEV-338) a held FHIR message."""
    org = _manager(auth)
    decision = _authorize(auth, "write:integration", organization_public_id=org)
    body = json_body(request)
    if step == "retry":
        with tenant_transaction():
            done = integration.retry_quarantined(
                quarantine_ref=quarantine_id, actor_public_id=auth.actor_public_id,
                decision=decision, organization_ref=org)
        return JsonResponse({"item": done})
    with tenant_transaction():
        done = integration.quarantine_step(
            quarantine_ref=quarantine_id,
            step=step,
            actor_public_id=auth.actor_public_id,
            decision=decision,
            organization_ref=org,
            note=body.get("note"),
        )
    return JsonResponse({"item": done})


@endpoint("POST")
def staff_webhook_redrive(
    request: HttpRequest, auth: trust.Authenticated, delivery_id: str
) -> HttpResponse:
    org = _manager(auth)
    decision = _authorize(auth, "write:integration", organization_public_id=org)
    with tenant_transaction():
        done = integration.redrive(
            delivery_ref=delivery_id,
            actor_public_id=auth.actor_public_id,
            decision=decision,
            organization_ref=org,
        )
    return JsonResponse({"delivery": done})


@endpoint("GET", "POST")
def staff_referral_inbox(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Who answers referrals sent to this clinic site. GET: the current owner and fallback and
    the doctors who could be named. POST (clinic administrator only): name them."""
    _staff_only(auth)
    org = _catalog_org(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if request.method == "POST":
        body = json_body(request)
        decision = _authorize(auth, "write:referral", organization_public_id=org)
        with tenant_transaction():
            referral.set_inbox(
                organization_ref=org,
                owner_ref=text(body, "owner"),
                fallback_ref=text(body, "fallback", required=False),
                actor_public_id=auth.actor_public_id,
                decision=decision,
            )
    else:
        _authorize(auth, "read:referral", organization_public_id=org)
    with tenant_transaction():
        box = referral.inbox_dict(org)
        labels = trust.actor_labels()
        doctors = trust.clinicians_at(org)

    def who(ref: str) -> dict[str, str] | None:
        return {"id": ref, "name": labels.get(ref, "")} if ref else None

    return JsonResponse(
        {
            "owner": who(box["owner_ref"]) if box else None,
            "fallback": who(box["fallback_ref"]) if box else None,
            "doctors": [{"id": d, "name": labels.get(d, "")} for d in doctors],
            "can_manage": "R13" in auth.roles,
        }
    )


@endpoint("GET")
def my_referrals(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The patient's (or guardian's) referrals: only for people they may read."""
    with tenant_transaction():
        reachable = trust.reachable_persons(auth.actor_public_id)
    persons = [p for p in reachable if is_allowed(auth, "read:referral", subject_ref=p)]
    pg = _page_req(request, auth, "referrals_mine")
    rows: list[dict[str, Any]] = []
    if persons:
        with tenant_transaction():
            rows = referral.list_referrals(person_refs=persons, page=pg)
    return JsonResponse(_with_cursor({"referrals": _referrals_out(rows, auth)}, pg))


# ---------------------------------------------------------------- AI permits (off by default)
def _ai_admin(auth: trust.Authenticated) -> None:
    """TEMPORARY RULE (DEV-094): only an organization administrator (R13) manages AI permits,
    in their own organization. The lead decides who really may (backlog B14)."""
    _staff_only(auth)
    if "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)


_AI_DAYS = (1, 365)


@endpoint("GET", "POST")
def staff_ai_permits(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: this organization's AI permits. POST: propose one (nothing is switched on by this)."""
    _ai_admin(auth)
    if request.method == "POST":
        body = json_body(request)
        feature = text(body, "feature_id")
        # DEV-399: a feature whose provider is registered (the reply draft, Claude when switched
        # on) is pinned to exactly what that provider runs; otherwise the stated model and prompt.
        pinned_model, pinned_prompt = ai.feature_digests(feature)
        model_digest = pinned_model or ai.digest(text(body, "model"))
        prompt_digest = pinned_prompt or ai.digest(text(body, "prompt"))
        tools = [t for t in text(body, "tools", False).replace(",", " ").split() if t]
        with tenant_transaction():
            made = ai.create_permit(
                feature_id=feature,
                purpose=text(body, "purpose"),
                lane=text(body, "lane"),
                level=text(body, "level"),
                model_digest=model_digest,
                prompt_digest=prompt_digest,
                allowed_tools=tools,
                # Each tool named is one step a run may take (the Messages helper reads three,
                # DEV-892); a permit with no tools keeps one step.
                max_steps=min(max(1, len(tools)), 10),
                created_by_ref=auth.actor_public_id,
                clinical_owner_ref=text(body, "clinical_owner", False),
            )
        return JsonResponse({"permit": made}, status=201)
    with tenant_transaction():
        rows = ai.list_permits()
    return JsonResponse({"me": auth.actor_public_id, "permits": rows})


@endpoint("POST")
def staff_ai_permit_sign(
    request: HttpRequest, auth: trust.Authenticated, permit_id: str
) -> HttpResponse:
    _ai_admin(auth)
    with tenant_transaction():
        done = ai.sign_off(permit_id, actor_ref=auth.actor_public_id)
    return JsonResponse({"permit": done})


@endpoint("POST")
def staff_ai_permit_advance(
    request: HttpRequest, auth: trust.Authenticated, permit_id: str
) -> HttpResponse:
    """Move a permit to its next state. Authorizing takes `days` (how long it stays valid)."""
    _ai_admin(auth)
    body = json_body(request)
    expiry = None
    if text(body, "to") == "AUTHORIZED":
        try:
            days = int(body.get("days", 0))
        except (TypeError, ValueError):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["days"]) from None
        if not _AI_DAYS[0] <= days <= _AI_DAYS[1]:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["days"])
        expiry = utc_now() + dt.timedelta(days=days)
    with tenant_transaction():
        done = ai.advance(
            permit_id,
            text(body, "to"),
            actor_ref=auth.actor_public_id,
            reason=text(body, "reason", False),
            expiry=expiry,
        )
    return JsonResponse({"permit": done})


@endpoint("GET")
def platform_ai_permits(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET ?customer=<id>: that customer's AI permits, for a Zoiko officer to sign (DEV-399)."""
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    customer = request.GET.get("customer", "")
    try:
        ctx = trust.context_for(customer)
    except ZoikoError:
        raise ZoikoError(ErrorCode.NOT_FOUND) from None
    with tenant_transaction(ctx):
        rows = ai.list_permits()
    return JsonResponse({"permits": [{k: v for k, v in r.items() if k != "steps"} for r in rows],
                         "me": auth.actor_public_id})


@endpoint("POST")
def platform_ai_permit_sign(
    request: HttpRequest, auth: trust.Authenticated, customer_id: str, permit_id: str
) -> HttpResponse:
    """A Zoiko officer signs a customer's AI permit: one of the two signatures (DEV-399)."""
    org = _platform_only(auth)
    _authorize(auth, "attest:platform" if "R12" in auth.roles and "R11" not in auth.roles
               else "write:platform", organization_public_id=org)
    try:
        ctx = trust.context_for(customer_id)
    except ZoikoError:
        raise ZoikoError(ErrorCode.NOT_FOUND) from None
    with tenant_transaction(ctx):
        done = ai.zoiko_sign(permit_id, officer_ref=auth.actor_public_id)
    return JsonResponse({"permit": done})


@endpoint("POST")
def message_draft_reply(
    request: HttpRequest, auth: trust.Authenticated, thread_id: str
) -> HttpResponse:
    """A draft reply to the patient's last message, for staff to read, change and send themselves
    (DEV-399). Personal details are removed before any text leaves; nothing is sent or stored."""
    if not _clinic_side(auth):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    json_body(request)
    thread, _org, _decision = _thread_access(auth, thread_id, "write:comms")
    with tenant_transaction():
        rows = messaging.read_messages(thread_id)
        labels = trust.actor_labels()
    last = next((m for m in reversed(rows) if m["side"] == "patient"), None)
    if last is None or not last["body"]:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["nothing_to_answer"])
    names = [*_names(auth, {thread["person_ref"]}).values(), *labels.values()]
    with tenant_transaction():
        done = ai.run(ai.REPLY_DRAFT, actor_ref=auth.actor_public_id, purpose_code="OPERATIONS",
                      input_text=ai.redact(last["body"], names)[:8000])
    return JsonResponse({"draft": done["output"], "decision": done["decision"],
                         "note": "A draft only: read it, change it and send it yourself."})


@endpoint("POST")
def message_assist(request: HttpRequest, auth: trust.Authenticated, thread_id: str) -> HttpResponse:
    """The Messages helper (DEV-892): what the patient's last message is about, a next step from a
    fixed menu and a draft reply, for staff to check and send themselves. It changes nothing. Its
    permit is checked before anything is read; what leaves holds no date, time, name or amount."""
    if not _clinic_side(auth):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    json_body(request)
    thread, org, _decision = _thread_access(auth, thread_id, "write:comms")
    person = thread["person_ref"]
    with tenant_transaction():
        ai.check_permit(ai.ASSIST)                      # default deny, before any read
        rows = messaging.read_messages(thread_id)
        labels = trust.actor_labels()
        now = utc_now()
        upcoming = [b for b in scheduling.list_bookings(person_refs=[person], limit=50)
                    if b["status"] in ("requested", "confirmed") and b["slot"]
                    and b["slot"]["organization_ref"] == org
                    and dt.datetime.fromisoformat(b["slot"]["starts_at"]) > now]
        times: list[dict[str, Any]] = []
        if upcoming:
            nxt = min(upcoming, key=lambda b: b["slot"]["starts_at"])
            times = [s for s in scheduling.list_open_slots(nxt["slot"]["service_ref"], limit=20)
                     if s["organization_ref"] == org][: len(ai.assist.OPTIONS)]
        bills = [i for i in billing.list_invoices(org or "", person_ref=person, limit=50)
                 if i["status"] == "issued" and i["balance_minor"] > 0]
    last = next((m for m in reversed(rows) if m["side"] == "patient"), None)
    if last is None or not last["body"]:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["nothing_to_answer"])
    names = [*_names(auth, {person}).values(), *labels.values()]
    text = ai.assist.facts_text(ai.redact(last["body"], names)[:6000], bookings=len(upcoming),
                                options=len(times), bills=len(bills))
    with tenant_transaction():
        done = ai.run(ai.ASSIST, actor_ref=auth.actor_public_id, purpose_code="OPERATIONS",
                      input_text=text, tools=[{"tool": name} for name in ai.assist.READ_TOOLS])
    found = (ai.assist.check(done["output"], message=last["body"], options=len(times))
             if done["decision"] == "HUMAN_REVIEW" else None)
    suggestion = None
    if found is not None:
        offered = {ai.assist.OPTIONS[i]: s for i, s in enumerate(times)}
        draft = ai.assist.fill_times(found["draft"], {
            k: dt.datetime.fromisoformat(s["local_start"]).strftime("%a %d %b at %H:%M")
            for k, s in offered.items()})
        pick = offered.get(found["option"] or "")
        suggestion = {**found, "draft": draft, "urgent": found["category"] == "urgent",
                      "time": {"slot": pick["public_id"], "starts_at": pick["starts_at"],
                               "local_start": pick["local_start"]} if pick else None,
                      "facts": {"upcoming": len(upcoming), "free_times": len(times),
                                "open_bills": len(bills)}}
    return JsonResponse({"suggestion": suggestion, "decision": done["decision"],
                         "note": "A suggestion only: check it, change it and send it yourself."})


# --------------------------------------------------------------------------- retention (DEV-213)
def _retention_org(auth: trust.Authenticated, write: bool) -> str:
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:analytics", organization_public_id=org)
    if write:
        # Only the clinic's administrators set retention, and a second one must approve it.
        if "R13" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "write:staff", organization_public_id=org)
    return org


@endpoint("GET", "POST")
def staff_retention(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """How long this clinic keeps each kind of data, and how many records are past it. Counts only:
    the product deletes nothing. POST proposes a rule (period_days null means no limit)."""
    from modules.retention import api as retention

    org = _retention_org(auth, write=request.method == "POST")
    status = 200
    if request.method == "POST":
        body = json_body(request)
        with tenant_transaction():
            retention.propose(
                organization_ref=org,
                data_class=text(body, "data_class"),
                period_days=body.get("period_days"),
                basis=body.get("basis"),
                by=auth.actor_public_id,
            )
        status = 201
    with tenant_transaction():
        found = retention.report(org)
    found["can_set"] = "R13" in auth.roles
    return JsonResponse(found, status=status)


@endpoint("POST")
def staff_retention_step(
    request: HttpRequest, auth: trust.Authenticated, rule_id: str, step: str
) -> HttpResponse:
    """A second administrator approves a proposed rule, or anyone of them withdraws it."""
    from modules.retention import api as retention

    actions = {"approve": retention.approve, "withdraw": retention.withdraw}
    if step not in actions:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    org = _retention_org(auth, write=True)
    with tenant_transaction():
        rule = actions[step](organization_ref=org, rule_ref=rule_id, by=auth.actor_public_id)
    return JsonResponse({"rule": rule})


@endpoint("POST")
def staff_retention_batches(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """POST {data_class}: prepare a batch anonymising what is past the period in force (DEV-398).
    Nothing changes until a different administrator approves it."""
    from modules.retention import api as retention

    org = _retention_org(auth, write=True)
    body = json_body(request)
    with tenant_transaction():
        made = retention.prepare_batch(organization_ref=org, data_class=text(body, "data_class"),
                                       by=auth.actor_public_id)
    return JsonResponse({"batch": made}, status=201)


@endpoint("POST")
def staff_retention_batch_step(
    request: HttpRequest, auth: trust.Authenticated, batch_id: str, step: str
) -> HttpResponse:
    """approve (a different administrator; it runs at once) | withdraw."""
    from modules.retention import api as retention

    actions = {"approve": retention.approve_batch, "withdraw": retention.withdraw_batch}
    if step not in actions:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    org = _retention_org(auth, write=True)
    with tenant_transaction():
        done = actions[step](organization_ref=org, batch_ref=batch_id, by=auth.actor_public_id)
    return JsonResponse({"batch": done})


# ------------------------------------------------------------------ disclosure log (DEV-352)
@endpoint("GET")
def staff_disclosures(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET ?person=: what was sent about one patient to other organizations, as written down at the
    time, and who sent it. The clinic administrator only; each look is itself audited."""
    org = _staff_only(auth)
    if org is None or "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    person = request.GET.get("person", "")
    if not person or len(person) > 22:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["person"])
    _authorize(auth, "read:person", organization_public_id=org, subject_ref=person)
    with tenant_transaction():
        rows = evidence.list_disclosures(person)
        labels = trust.actor_labels()
        evidence.record(
            actor_ref=auth.actor_public_id, action="disclosure.read", object_type="person",
            object_ref=person, outcome=evidence.AuditOutcome.ALLOWED)
    entries = [{**{k: v for k, v in r.items() if k != "actor_ref"},
                "by": labels.get(r["actor_ref"], "")} for r in rows]
    return JsonResponse({"entries": entries})


# ------------------------------------------------------------------ partner booking system
# A clinic may choose a partner connector as its booking system (modules/bookingflow). Then a
# booking stays "requested" until that system itself confirms it. These endpoints choose the
# system, ask it, show where a booking stands, and let staff look after the connector operations.
CONNECTOR_ATTENTION = ("unknown", "dead")   # and any held one (its partner switched off, DEV-854)
CONNECTOR_WAITING = ("pending", "sent", "accepted")
CONNECTOR_RECENT = 20


def _connector_org(auth: trust.Authenticated) -> str:
    """The organization this staff-console (or platform) account acts in."""
    org = _staff_only(auth)
    if not org:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("GET", "POST")
def staff_booking_system(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Which partner connector confirms this clinic's bookings ("" = the clinic confirms by hand).

    Anyone on the clinic's staff may read it; only the administrator (R13) changes it."""
    from modules.bookingflow import api as bookingflow

    org = _connector_org(auth)
    _authorize(auth, "read:booking", organization_public_id=org)
    if request.method == "POST":
        if "R13" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "write:staff", organization_public_id=org)
        system = json_body(request).get("system", "")
        if not isinstance(system, str):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["system"])
        allowed = _enabled_capabilities(auth)  # read in the platform's space, first
        with tenant_transaction():
            bookingflow.choose_system(org, system, by=auth.actor_public_id, capabilities=allowed)
    with tenant_transaction():
        chosen = bookingflow.system_of(org)
        decides = bookingflow.partner_decides(org)
        reason = "" if decides else bookingflow.partner_off_reason(org)
    return JsonResponse(
        {"system": chosen, "options": bookingflow.options(), "can_set": "R13" in auth.roles,
         # False when no system, or it is down or no longer allowed: staff confirm by hand.
         "partner_decides": decides,
         # Why not, in a word staff are told (AT-27): "", down, not_certified or market.
         "partner_off_reason": reason}
    )


@endpoint("POST")
def booking_ask_provider(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """Clinic staff ask the clinic's booking system to confirm a requested booking.

    The booking stays "requested" until the system itself answers; asking again while a question
    is still open asks nothing new."""
    from modules.bookingflow import api as bookingflow

    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    org = booking["slot"]["organization_ref"]
    decision = _authorize(
        auth, "write:booking", organization_public_id=org, subject_ref=booking["person_ref"]
    )
    with tenant_transaction():
        stage = bookingflow.ask_provider(
            booking_ref=booking_id, actor_public_id=auth.actor_public_id, decision=decision
        )
        out = _booking_json(scheduling.get_booking(booking_id), {}, {}, trust.organization_names())
    out["provider_stage"] = stage
    return JsonResponse({"booking": out})


@endpoint("GET")
def booking_provider_stage(
    request: HttpRequest, auth: trust.Authenticated, booking_id: str
) -> HttpResponse:
    """Where a booking stands with its clinic's booking system (null if it was never asked).

    The clinic's staff see the state of the latest question too; the patient sees only the
    stage."""
    from modules.bookingflow import api as bookingflow

    with tenant_transaction():
        booking = scheduling.get_booking(booking_id)
    org = booking["slot"]["organization_ref"]
    _authorize(auth, "read:booking", organization_public_id=org, subject_ref=booking["person_ref"])
    staff = org in held_organizations(auth) and is_allowed(
        auth, "read:booking", organization_public_id=org
    )
    with tenant_transaction():
        stage = bookingflow.stages([booking_id]).get(booking_id)
    if stage and not staff:
        stage = {"stage": stage["stage"], "operation": ""}
    return JsonResponse({"booking": booking_id, "provider_stage": stage})


@endpoint("GET")
def staff_connector(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """This clinic's partner operations: those that need a person, those in flight, recent ones.

    Needing a person means the outcome is unknown or the connector gave up. References, states
    and codes only."""
    from modules.connector import api as connector

    org = _connector_org(auth)
    _authorize(auth, "read:workflow", organization_public_id=org)
    can_act = is_allowed(auth, "write:workflow", organization_public_id=org)
    with tenant_transaction():
        operations = connector.list_operations(organization_ref=org, limit=200)
    return JsonResponse(
        {
            "can_act": can_act,
            "attention": [o for o in operations
                          if o["state"] in CONNECTOR_ATTENTION or o["held"]],
            "waiting": [o for o in operations
                        if o["state"] in CONNECTOR_WAITING and not o["held"]],
            "recent": [o for o in operations
                       if o["state"] in ("confirmed", "rejected", "cancelled")][
                :CONNECTOR_RECENT
            ],
        }
    )


@endpoint("GET")
def staff_connector_history(
    request: HttpRequest, auth: trust.Authenticated, operation_id: str
) -> HttpResponse:
    """The steps of one partner operation of this clinic, oldest first, and the chain check."""
    from modules.connector import api as connector

    org = _connector_org(auth)
    _authorize(auth, "read:workflow", organization_public_id=org)
    with tenant_transaction():
        history = connector.operation_history(operation_id, org)
        labels = trust.actor_labels()
    for event in history["events"]:
        ref = event.pop("actor_ref")
        event["by"] = "System" if ref == "system" else labels.get(ref, "Someone")
    return JsonResponse({"history": history})


@endpoint("POST")
def staff_connector_redrive(
    request: HttpRequest, auth: trust.Authenticated, operation_id: str
) -> HttpResponse:
    """Put a partner operation that gave up back in the queue (its attempts start again)."""
    from modules.connector import api as connector

    org = _connector_org(auth)
    _authorize(auth, "write:workflow", organization_public_id=org)
    with tenant_transaction():
        done = connector.redrive(
            operation_ref=operation_id, actor_ref=auth.actor_public_id, organization_ref=org
        )
    return JsonResponse({"operation": done})


@endpoint("POST")
def staff_connector_resolve(
    request: HttpRequest, auth: trust.Authenticated, operation_id: str
) -> HttpResponse:
    """Record, after checking with the partner, how an unknown, given-up or held operation ended.
    POST {outcome, checked_by, reference} (how it was checked and the partner's reference), or
    {outcome, note}: how it was checked, in words. One of the two is needed.

    The record keeps who settled it, how they checked, and what was uncertain before (T-63,
    DEV-855). It never counts as the partner's own confirmation: a booking it was about stays
    "requested", and nothing clinical is attested by it."""
    from modules.connector import api as connector

    org = _connector_org(auth)
    _authorize(auth, "write:workflow", organization_public_id=org)
    body = json_body(request)
    outcome = text(body, "outcome")
    note = body.get("note")
    if body.get("checked_by") is None and body.get("reference") is None and not (
            isinstance(note, str) and note.strip()):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    with tenant_transaction():
        done = connector.resolve_by_hand(
            operation_ref=operation_id,
            outcome=outcome,
            checked_by=body.get("checked_by"),
            reference=body.get("reference"),
            actor_ref=auth.actor_public_id,
            organization_ref=org,
            note=body.get("note"),
        )
    return JsonResponse({"operation": done})


# ------------------------------------------------------------------ clinical references (DEV-041)
def _clinical_references_on() -> None:
    """Clinical references are switched off unless CLINICAL_REFERENCES_ENABLED is True. While off,
    every endpoint below answers "not found", the same for everyone, before anything else."""
    from modules.clinicalref import api as clinicalref

    if not clinicalref.enabled():
        raise ZoikoError(ErrorCode.NOT_FOUND)


def _reference_json(row: dict[str, Any], orgs: dict[str, str]) -> dict[str, Any]:
    """A reference with the clinic's name added, so the patient knows whom to ask."""
    return {
        **row,
        "organization": {"id": row["organization"], "name": orgs.get(row["organization"], "")},
    }


@endpoint("GET", "POST")
def clinician_patient_references(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """Pointers to a patient's records kept in a clinic's OWN clinical system: never the record.

    GET: every reference for the patient, withdrawn ones included, with the record's id in that
    system (a doctor with a care relationship; reading for continuity of care is enough).
    POST `{"system", "external_id", "kind", "refers_to"}`: a doctor treating the patient, for
    direct care, records that such a record exists at their clinic. No text, no values, no file."""
    from modules.clinicalref import api as clinicalref

    _clinical_references_on()
    _clinician_only(auth)
    if request.method == "POST":
        require_feature("record_exchange")          # DEV-365: reading what exists is never gated
    if request.method == "GET":
        _authorize(auth, "read:diagnostic", subject_ref=person_id)
        with tenant_transaction():
            rows = clinicalref.list_for_person(
                person_id, viewer_ref=auth.actor_public_id, care_team=True
            )
            orgs = trust.organization_names()
        return JsonResponse({"references": [_reference_json(r, orgs) for r in rows]})
    org = _catalog_org(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    body = json_body(request)
    decision = _authorize(
        auth, clinicalref.OPERATION, organization_public_id=org, subject_ref=person_id
    )
    with tenant_transaction():
        made = clinicalref.add(
            person_ref=person_id,
            organization_ref=org,
            system=body.get("system"),
            external_id=body.get("external_id"),
            kind=body.get("kind"),
            refers_to=body.get("refers_to"),
            by=auth.actor_public_id,
            decision=decision,
        )
        orgs = trust.organization_names()
    return JsonResponse({"reference": _reference_json(made, orgs)}, status=201)


@endpoint("POST")
def clinician_reference_withdraw(
    request: HttpRequest, auth: trust.Authenticated, reference_id: str
) -> HttpResponse:
    """Withdraw a reference `{"reason": "entered_in_error" | "wrong_patient" |
    "removed_at_source" | "other"}`. A doctor of the clinic that added it, treating the patient,
    for direct care. The reference stays, marked withdrawn; nothing is deleted."""
    from modules.clinicalref import api as clinicalref

    _clinical_references_on()
    _clinician_only(auth)
    with tenant_transaction():
        found = clinicalref.get(reference_id)
    if found["organization"] not in held_organizations(auth):
        raise ZoikoError(ErrorCode.NOT_FOUND)  # another clinic's pointer: not theirs to see
    reason = json_body(request).get("reason")
    decision = _authorize(
        auth,
        clinicalref.OPERATION,
        organization_public_id=found["organization"],
        subject_ref=found["person"],
    )
    with tenant_transaction():
        done = clinicalref.withdraw(
            reference_ref=reference_id, reason=reason, by=auth.actor_public_id, decision=decision
        )
        orgs = trust.organization_names()
    return JsonResponse({"reference": _reference_json(done, orgs)})


# ------------------------------------------------------------------ consultation notes (DEV-304)
def _notes_on() -> Any:
    from modules.clinicalnote import api as clinicalnote

    if not clinicalnote.enabled():
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return clinicalnote


def _bookable_service(ref: str, org: str | None = None) -> dict[str, Any] | None:
    """The service if patients can book it now (switched on and published), and when `org` is
    given only if it is that clinic's own."""
    try:
        svc = catalog.get_service(ref)
    except ZoikoError:
        return None
    if svc["status"] != "active" or svc["listing_state"] != "published":
        return None
    return None if org is not None and svc["organization_ref"] != org else svc


def _check_follow_up(notes: Any, value: Any, org: str) -> None:
    """DEV-808: a follow-up may name only one of this clinic's own bookable services."""
    ref = notes.follow_up_service(value)
    if ref and _bookable_service(ref, org) is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["follow_up"])


def _name_follow_up(note: dict[str, Any]) -> None:
    """Add the follow-up service's name. A service no longer bookable is left out, so the patient
    is never offered a button that cannot work; the date and reason stay."""
    fu = note.get("follow_up") or {}
    booked = scheduling.follow_up_booking(str(note["id"])) if fu and note.get("id") else None
    if booked:
        fu["booked"] = booked                                   # DEV-818: booked once, shown
    ref = fu.get("service")
    if not ref:
        return
    svc = _bookable_service(ref)
    if svc is None:
        fu.pop("service", None)
    else:
        fu["service_name"] = svc["name"]


def _note_json(note: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    out = dict(note)
    out["author_name"] = names.get(str(note.get("author", "")), "")
    out["mine"] = False
    return out


@endpoint("GET", "POST")
def clinician_notes(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET ?patient=: this patient's notes (no text). POST {patient, note_date, body}: start a
    draft. A doctor treating the patient only, for direct care."""
    notes = _notes_on()
    _clinician_only(auth)
    org = _catalog_org(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if request.method == "POST":
        body = json_body(request)
        person = text(body, "patient")
        decision = _authorize(
            auth, notes.WRITE, organization_public_id=org, subject_ref=person
        )
        with tenant_transaction():
            _check_follow_up(notes, body.get("follow_up"), org)
            made = notes.create_draft(
                person_ref=person,
                organization_ref=org,
                body=body.get("body"),
                note_date=body.get("note_date"),
                by=auth.actor_public_id,
                decision=decision,
                diagnoses=body.get("diagnoses"),
                medications=body.get("medications"),
                vitals=body.get("vitals"),
                follow_up=body.get("follow_up"),
                follows_up=body.get("follows_up"),
            )
            names = trust.actor_labels()
        out = _note_json(made, names)
        out["mine"] = True
        return JsonResponse({"note": out}, status=201)
    person = request.GET.get("patient") or ""
    if not person:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["patient"])
    decision = _authorize(auth, notes.READ, organization_public_id=org, subject_ref=person)
    paged = "limit" in request.GET or "cursor" in request.GET
    next_cursor: str | None = None
    with tenant_transaction():
        if paged:
            rows, next_cursor = notes.page_for_person(
                person_ref=person,
                by=auth.actor_public_id,
                decision=decision,
                limit=pagination.limit_from(request.GET.get("limit")),
                cursor=request.GET.get("cursor") or None,
                organization_ref=org,
            )
        else:
            rows = notes.list_for_person(
                person_ref=person,
                by=auth.actor_public_id,
                decision=decision,
                organization_ref=org,
            )
        names = trust.actor_labels()
    checking = identity_held([person])  # DEV-385
    shown = []
    for row in rows:
        item = _note_json(row, names)
        item["mine"] = row["author"] == auth.actor_public_id
        item["identity_check_open"] = person in checking
        shown.append(item)
    return JsonResponse({"notes": shown, **({"next_cursor": next_cursor} if paged else {})})


def _note_found(notes: Any, auth: trust.Authenticated, note_id: str) -> dict[str, Any]:
    with tenant_transaction():
        found = notes.get(note_id)
    if found["organization"] not in held_organizations(auth):
        raise ZoikoError(ErrorCode.NOT_FOUND)  # another clinic's note: not theirs to see
    return found


@endpoint("GET")
def clinician_note(request: HttpRequest, auth: trust.Authenticated, note_id: str) -> HttpResponse:
    """One note with its text. Every read is recorded."""
    notes = _notes_on()
    _clinician_only(auth)
    found = _note_found(notes, auth, note_id)
    if found["state"] == "draft" and found["author"] != auth.actor_public_id:
        raise ZoikoError(ErrorCode.NOT_FOUND)  # a draft is its author's alone
    decision = _authorize(
        auth, notes.READ, organization_public_id=found["organization"],
        subject_ref=found["person"],
    )
    with tenant_transaction():
        got = notes.read(note_ref=note_id, by=auth.actor_public_id, decision=decision)
        _name_follow_up(got)
        names = trust.actor_labels()
    out = _note_json(got, names)
    out["mine"] = got["author"] == auth.actor_public_id
    out["identity_check_open"] = bool(identity_held([got["person"]]))
    return JsonResponse({"note": out})


@endpoint("POST")
def clinician_note_step(
    request: HttpRequest, auth: trust.Authenticated, note_id: str, step: str
) -> HttpResponse:
    """edit {body} (a draft you wrote) | sign | amend {reason} | addendum {body} |
    guardian {hidden}. A signed note is never edited: amend starts a new version that replaces it
    once signed."""
    notes = _notes_on()
    _clinician_only(auth)
    if step not in ("edit", "sign", "amend", "addendum", "guardian"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    found = _note_found(notes, auth, note_id)
    body = json_body(request)
    op = notes.ATTEST if step == "sign" else notes.WRITE
    decision = _authorize(
        auth, op, organization_public_id=found["organization"], subject_ref=found["person"]
    )
    if step == "sign":
        refuse_if_identity_held(found["person"])  # DEV-385: held during duplicate check
    with tenant_transaction():
        if step == "edit":
            _check_follow_up(notes, body.get("follow_up"), found["organization"])
            done = notes.edit_draft(
                note_ref=note_id, body=body.get("body"), by=auth.actor_public_id,
                decision=decision, diagnoses=body.get("diagnoses"),
                medications=body.get("medications"),
                vitals=body.get("vitals"),
                follow_up=body.get("follow_up"),
            )
        elif step == "addendum":
            done = notes.add_addendum(
                note_ref=note_id, body=body.get("body"), by=auth.actor_public_id,
                decision=decision,
            )
        elif step == "guardian":  # {hidden: bool}: keep this note from a guardian (DEV-324)
            done = notes.set_guardian_hidden(
                note_ref=note_id, hidden=body.get("hidden"), by=auth.actor_public_id,
                decision=decision,
            )
        elif step == "sign":
            done = notes.sign(note_ref=note_id, by=auth.actor_public_id, decision=decision)
        else:
            done = notes.amend(
                note_ref=note_id, reason=body.get("reason"), by=auth.actor_public_id,
                decision=decision,
            )
        names = trust.actor_labels()
    out = _note_json(done, names)
    out["mine"] = True
    return JsonResponse({"note": out}, status=201 if step == "amend" else 200)


@endpoint("POST")
def clinician_note_attachments(
    request: HttpRequest, auth: trust.Authenticated, note_id: str
) -> HttpResponse:
    """Attach a document or image (PDF, PNG, JPEG) to a draft note (DEV-376). At most 10 MB."""
    notes = _notes_on()
    _clinician_only(auth)
    found = _note_found(notes, auth, note_id)
    decision = _authorize(
        auth, notes.WRITE, organization_public_id=found["organization"], subject_ref=found["person"]
    )
    data = request.read(10 * 1024 * 1024 + 1)
    with tenant_transaction():
        done = notes.add_attachment(
            note_ref=note_id,
            filename=request.GET.get("filename") or "",
            data=data,
            by=auth.actor_public_id,
            decision=decision,
        )
    return JsonResponse({"attachment": done}, status=201)


@endpoint("GET", "DELETE")
def clinician_note_attachment_item(
    request: HttpRequest, auth: trust.Authenticated, note_id: str, attachment_id: str
) -> HttpResponse:
    """Download an attachment (clean scan only) or delete it from a draft note."""
    notes = _notes_on()
    _clinician_only(auth)
    found = _note_found(notes, auth, note_id)
    if request.method == "DELETE":
        decision = _authorize(
            auth, notes.WRITE, organization_public_id=found["organization"],
            subject_ref=found["person"],
        )
        with tenant_transaction():
            notes.remove_attachment(
                note_ref=note_id, attachment_ref=attachment_id, by=auth.actor_public_id,
                decision=decision,
            )
        return JsonResponse({"deleted": True})
    decision = _authorize(
        auth, notes.READ, organization_public_id=found["organization"], subject_ref=found["person"]
    )
    with tenant_transaction():
        name, ctype, data = notes.open_attachment(
            note_ref=note_id, attachment_ref=attachment_id, by=auth.actor_public_id,
            decision=decision,
        )
    response = HttpResponse(data, content_type=ctype)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


def _note_people(auth: trust.Authenticated, notes: Any) -> dict[str, bool]:
    """Whose notes this login may read in the patient app: {person: as_guardian}. Their own; a
    child's only while the child is under 16 (DEV-324); an adult's they act for as attorney or
    court deputy (DEV-353, LEAD DECISION). The policy engine has already required the "notes"
    part of the grant, so without it there is nothing. A note its author kept from guardians is
    kept from attorneys and deputies too. Access by guardians and adult proxies ends when the
    patient dies (AHRA 1990, DEV-377)."""
    people = _my_people(auth, notes.READ)
    with tenant_transaction():
        own = trust.own_person_of(auth.actor_public_id)
        others = [p for p in people if p != own]
        births = trust.get_person_profiles(others) if others else {}
        adults = trust.adult_proxy_persons(auth.actor_public_id) if others else set()
        deceased = set(trust.death_dates(people).keys()) if people else set()
    out = {p: False for p in people if p == own and p not in deceased}
    for person in others:
        if person in deceased:
            continue
        if person in adults or notes.guardian_may_read(births.get(person, {}).get("birth_date")):
            out[person] = True
    return out


@endpoint("GET")
def my_notes(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The patient's own signed consultation notes, once the delay has passed (no text here).
    Drafts are never shown. A guardian sees a child's notes only with the "notes" part of their
    grant and only while the child is under 16, never a note kept from guardians (DEV-324).
    With the notes switch off the answer is an empty list marked `enabled: false`, so the app can
    say so without an error."""
    from modules.clinicalnote import api as clinicalnote

    if not clinicalnote.enabled():
        return JsonResponse({"notes": [], "enabled": False})
    notes = _notes_on()
    people = _note_people(auth, notes)
    checking = identity_held(list(people.keys()))  # DEV-385
    unchecked = unverified_held(auth, list(people.keys()))  # AT-01 (DEV-671)
    rows: list[dict[str, Any]] = []
    for person, as_guardian in people.items():
        decision = _authorize(auth, notes.READ, subject_ref=person)
        with tenant_transaction():
            found = notes.patient_list(
                person_ref=person, by=auth.actor_public_id, decision=decision,
                as_guardian=as_guardian,
            )
            who = trust.profile_summary_for([person]).get(person, "") if as_guardian else ""
        for row in found:
            row["for_name"] = who or None
            if person in checking:
                row["held"] = IDENTITY_CHECK
            elif person in unchecked:
                row["held"] = UNVERIFIED
        rows += found
    with tenant_transaction():
        names = trust.actor_labels()
    for row in rows:
        row["author_name"] = names.get(str(row["author"]), "")
        row.pop("author", None)
    rows.sort(key=lambda r: (r["note_date"], r["version"]), reverse=True)
    return JsonResponse({"notes": rows})


@endpoint("GET")
def my_note(request: HttpRequest, auth: trust.Authenticated, note_id: str) -> HttpResponse:
    """One of the patient's own notes, with its text. Recorded."""
    notes = _notes_on()
    with tenant_transaction():
        found = notes.get(note_id)
    people = _note_people(auth, notes)
    if found["person"] not in people:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    decision = _authorize(auth, notes.READ, subject_ref=found["person"])
    if identity_held([found["person"]]):  # held during a duplicate-record check (DEV-385)
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if unverified_held(auth, [found["person"]]):  # identity not checked yet (AT-01, DEV-671)
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction():
        got = notes.patient_read(
            note_ref=note_id, person_ref=found["person"], by=auth.actor_public_id,
            decision=decision, as_guardian=people[found["person"]],
        )
        _name_follow_up(got)
        names = trust.actor_labels()
    got["author_name"] = names.get(str(got["author"]), "")
    got.pop("author", None)
    return JsonResponse({"note": got})


@endpoint("GET")
def staff_follow_ups(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """DEV-809: follow-ups the clinic's doctors asked for that are due within a week or overdue,
    and not yet booked at this clinic (for the service named, else any) after the visit, nor closed
    by the desk. For reception to phone the patient. Never the doctor's reason. Staff only."""
    notes = _notes_on()
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:booking", organization_public_id=org)
    with tenant_transaction():
        zone = catalog.organization_zone(org)["zone"]
        today = utc_now().astimezone(get_zone(zone)).date()
        due = notes.follow_ups_open(organization_ref=org, today=today)
        first = min((dt.date.fromisoformat(r["note_date"]) for r in due), default=today)
        visits = scheduling.visits_since(org, sorted({r["person"] for r in due}),
                                         first + dt.timedelta(days=1))
        labels = trust.actor_labels()
        services: dict[str, str] = {}
        for r in due:
            if r["service"] and r["service"] not in services:
                svc = _bookable_service(r["service"])
                services[r["service"]] = svc["name"] if svc else ""
    rows: list[dict[str, Any]] = []
    for r in due:
        after = (dt.date.fromisoformat(r["note_date"]) + dt.timedelta(days=1)).isoformat()
        mine = [v for v in visits if v["person"] == r["person"] and v["starts_at"][:10] >= after
                and (not r["service"] or v["service"] == r["service"])]
        if any(not v["missed"] for v in mine):
            continue
        missed = any(v["missed"] for v in mine)       # booked, then not attended (DEV-817)
        rows.append({"note": r["note"], "person": r["person"], "due_date": r["due_date"],
                     "note_date": r["note_date"], "in_days": r["in_days"],
                     "service": r["service"] or None,
                     "service_name": services.get(r["service"]) or None,
                     "doctor_name": labels.get(r["author"], ""),
                     "overdue": r["due_date"] < today.isoformat(), "missed_visit": missed})
    names = _names(auth, {r["person"] for r in rows})
    for row in rows:
        row["patient_name"] = names.get(row["person"])
    return JsonResponse({"follow_ups": rows, "today": today.isoformat(),
                         "reasons": list(notes.CLOSE_REASONS)})


@endpoint("POST")
def staff_follow_up_close(
    request: HttpRequest, auth: trust.Authenticated, note_id: str
) -> HttpResponse:
    """DEV-809: {reason}: the desk closes a follow-up that will not be booked here. Staff only."""
    notes = _notes_on()
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with tenant_transaction():
        found = notes.get(note_id)
    if found["organization"] != org:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    _authorize(auth, "write:booking", organization_public_id=org, subject_ref=found["person"])
    with tenant_transaction():
        notes.close_follow_up(note_ref=note_id, organization_ref=org,
                              reason=json_body(request).get("reason"), by=auth.actor_public_id)
    return JsonResponse({"closed": True})


@endpoint("GET")
def my_note_attachment(
    request: HttpRequest, auth: trust.Authenticated, note_id: str, attachment_id: str
) -> HttpResponse:
    """Download an attachment on a note for the patient (or guardian) after the 24h delay
    (DEV-376)."""
    notes = _notes_on()
    people = _note_people(auth, notes)
    with tenant_transaction():
        found = notes.get(note_id)
    if found["person"] not in people:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    decision = _authorize(auth, notes.READ, subject_ref=found["person"])
    if identity_held([found["person"]]):  # held during a duplicate-record check (DEV-385)
        raise ZoikoError(ErrorCode.NOT_FOUND)
    if unverified_held(auth, [found["person"]]):  # identity not checked yet (AT-01, DEV-671)
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction():
        name, ctype, data = notes.patient_open_attachment(
            note_ref=note_id,
            attachment_ref=attachment_id,
            person_ref=found["person"],
            by=auth.actor_public_id,
            decision=decision,
            as_guardian=people[found["person"]],
        )
    response = HttpResponse(data, content_type=ctype)
    response["Content-Disposition"] = f'attachment; filename="{name}"'
    return response


@endpoint("GET")
def my_references(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """The patient's own references: what kind of record, its date, which clinic and system holds
    it, and whether it was withdrawn, so they know whom to ask. Never the record's id in that
    system. A guardian needs the "records" part of their grant, which is not granted yet."""
    from modules.clinicalref import api as clinicalref

    _clinical_references_on()
    people = _my_people(auth, "read:diagnostic")
    with tenant_transaction():
        rows = [
            row
            for person in people
            for row in clinicalref.list_for_person(
                person, viewer_ref=auth.actor_public_id, care_team=False
            )
        ]
        orgs = trust.organization_names()
    return JsonResponse({"references": [_reference_json(r, orgs) for r in rows]})


# ------------------------------------------------------------------ paying a bill online (skeleton)
def _payer(auth: trust.Authenticated) -> str:
    """The patient this login IS, after the policy engine allows them their own billing. Paying is
    for the person who owes the bill: a guardian or staff login gets 403."""
    org = _catalog_org(auth)
    with tenant_transaction():
        person = trust.own_person_of(auth.actor_public_id)
    if not person or org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:billing", organization_public_id=org, subject_ref=person)
    return person


@endpoint("GET", "POST")
def my_invoice_payments(
    request: HttpRequest, auth: trust.Authenticated, invoice_id: str
) -> HttpResponse:
    """GET: the attempts to pay one of my invoices. POST {idempotency_key} (or an Idempotency-Key
    header): pay its balance through the deployment's payment provider. Refused with 422
    (field payment_provider) while payments are switched off, which is the default."""
    person = _payer(auth)
    if request.method == "POST":
        body = json_body(request)
        key = text(body, "idempotency_key", required=False) or request.headers.get(
            "Idempotency-Key", ""
        )
        made = billing.start_payment(
            invoice_ref=invoice_id,
            person_ref=person,
            idempotency_key=key,
            actor_public_id=auth.actor_public_id,
        )  # runs its own transactions
        return JsonResponse({"payment": made}, status=200 if made["replayed"] else 201)
    with tenant_transaction():
        rows = billing.payer_payments(invoice_id, person)
    return JsonResponse({"payments": rows})


@endpoint("POST")
def my_payment_refresh(
    request: HttpRequest, auth: trust.Authenticated, payment_id: str
) -> HttpResponse:
    """Ask the payment provider again about one of my payments that is pending or unknown."""
    person = _payer(auth)
    done = billing.refresh_payment(
        payment_ref=payment_id, person_ref=person, actor_public_id=auth.actor_public_id
    )
    return JsonResponse({"payment": done})


@endpoint("GET")
def staff_billing_payments(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Attempts to pay this clinic's invoices through a provider (?invoice= for one invoice)."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:billing", organization_public_id=org)
    pg = _page_req(request, auth, f"payments:{request.GET.get('invoice') or ''}")
    with tenant_transaction():
        rows = billing.list_payments(org, request.GET.get("invoice") or None, page=pg)
    return JsonResponse(_with_cursor({"payments": rows}, pg))


@endpoint("GET")
def staff_payments_to_check(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Online payments with no final answer for a while, for Finance to check (DEV-737, G-03)."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:billing", organization_public_id=org)
    with tenant_transaction():
        rows = billing.payments_to_check(org)
    return JsonResponse({"payments": rows, "after_minutes": int(
        billing.CHECK_AFTER.total_seconds() // 60)})


@endpoint("POST")
def staff_payment_check(
    request: HttpRequest, auth: trust.Authenticated, payment_id: str
) -> HttpResponse:
    """Finance asks the payment provider again about one open payment of this clinic. The same key
    is used, so nothing is charged twice."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "write:billing", organization_public_id=org)
    done = billing.check_payment(
        payment_ref=payment_id, organization_ref=org, actor_public_id=auth.actor_public_id)
    return JsonResponse({"payment": done})


@endpoint("GET")
def staff_billing_payments_to_reconcile(
    request: HttpRequest, auth: trust.Authenticated
) -> HttpResponse:
    """For finance: online payments still pending or unknown a day after they started, to settle
    with the provider by hand (G-03, DEV-800). The bill stays open meanwhile."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:billing", organization_public_id=org)
    with tenant_transaction():
        rows = billing.payments_to_reconcile(org)
    return JsonResponse({"payments": rows, "after_hours": billing.RECONCILE_AFTER_HOURS})


# --------------------------------------------------------------------------- circuits (DEV-221)
@endpoint("GET")
def staff_connector_circuits(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Which of this customer's partner connectors are paused or halted, and since when; and what
    is waiting for each partner, so one that has stalled shows its backlog (C-02, DEV-882)."""
    from modules.connector import api as connector

    org = _connector_org(auth)
    _authorize(auth, "read:workflow", organization_public_id=org)
    with tenant_transaction():
        found = connector.circuits()
        waiting = connector.backlog()
    return JsonResponse(
        {
            "circuits": found,
            "backlog": waiting,
            "can_act": is_allowed(auth, "write:workflow", organization_public_id=org),
        }
    )


@endpoint("POST")
def staff_connector_circuit_reset(
    request: HttpRequest, auth: trust.Authenticated, connector_key: str
) -> HttpResponse:
    """A person starts a paused or halted connector again (after the partner fixed it)."""
    from modules.connector import api as connector

    org = _connector_org(auth)
    _authorize(auth, "write:workflow", organization_public_id=org)
    with tenant_transaction():
        done = connector.reset_circuit(connector_key, actor_ref=auth.actor_public_id)
    return JsonResponse({"circuit": done})


# ------------------------------------------------------------------ certification (DEV-230)
@endpoint("GET")
def platform_connectors(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Every partner system this deployment has, and how far its current version is approved."""
    from modules.connector import api as connector

    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        found = connector.certification.overview()
        labels = trust.actor_labels()
    for item in found:
        cert = item["certification"]
        if cert:
            for field in ("enrolled_by", "certified_by", "live_by"):
                cert[field] = labels.get(cert[field], "Zoiko staff") if cert[field] else ""
    with tenant_transaction():
        applications = connector.certification.all_applications()
    return JsonResponse({"connectors": found, "can_write": "R11" in auth.roles,
                         "can_attest": "R12" in auth.roles,
                         "not_loaded": connector.plugins.problems(),
                         "applications": applications})


@endpoint("POST")
def platform_certification_application(
    request: HttpRequest, auth: trust.Authenticated, application_id: str, step: str
) -> HttpResponse:
    """accept | decline {note}: Zoiko support answers a developer's application (DEV-373)."""
    from modules.connector import api as connector

    if step not in ("accept", "decline"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    org = _platform_only(auth)
    decision = _authorize(auth, "write:platform", organization_public_id=org)
    with tenant_transaction():
        done = connector.certification.decide_application(
            application_ref=application_id, accept=step == "accept",
            note=json_body(request).get("note", ""), actor_public_id=auth.actor_public_id,
            decision=decision, organization_ref=org)
    return JsonResponse({"application": done})


@endpoint("GET")
def platform_connector_compatibility(
    request: HttpRequest, auth: trust.Authenticated, connector_key: str
) -> HttpResponse:
    """The automated compatibility check of the adapter this deployment has, against the
    partner's last live certification, and the risk of the change (T-48, DEV-859). Changes
    nothing."""
    from modules.connector import api as connector

    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        found = connector.certification.compatibility(connector_key)
    return JsonResponse({"compatibility": found})


@endpoint("POST")
def platform_connector_step(
    request: HttpRequest, auth: trust.Authenticated, connector_key: str, step: str
) -> HttpResponse:
    """enrol {regions?, use_cases?, contract_ref?} | scope {regions, use_cases, contract_ref} |
    certify | carry_over | live | suspend {note}, each by the person the rules allow. Nothing is
    certified or put live without its scope: countries, use cases and the approved contract
    (T-44, DEV-858), nor certified without a passing compatibility check; a low-risk change may be
    carried over from the live version before it, anything else starts again in the sandbox
    (T-48, DEV-859)."""
    from modules.connector import api as connector

    org = _platform_only(auth)
    steps = {"certify": connector.certification.certify, "live": connector.certification.go_live,
             "carry_over": connector.certification.carry_over}
    if step not in (*steps, "enrol", "scope", "suspend"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    safety = "R12" in auth.roles and "R11" not in auth.roles
    attesting = step in ("certify", "carry_over") or (step == "suspend" and safety)
    decision = _authorize(
        auth, "attest:platform" if attesting else "write:platform", organization_public_id=org)
    with tenant_transaction():
        body = json_body(request)
        if step == "suspend":
            done = connector.certification.suspend(
                key=connector_key, note=text(body, "note"),
                actor_public_id=auth.actor_public_id, decision=decision, organization_ref=org)
        elif step == "enrol":
            given: dict[str, Any] = {
                k: body[k] for k in ("regions", "use_cases", "contract_ref") if k in body}
            done = connector.certification.enrol(
                key=connector_key, actor_public_id=auth.actor_public_id, decision=decision,
                organization_ref=org, scope=given or None)
        elif step == "scope":
            done = connector.certification.set_scope(
                key=connector_key, regions=body.get("regions"), use_cases=body.get("use_cases"),
                contract_ref=body.get("contract_ref"), actor_public_id=auth.actor_public_id,
                decision=decision, organization_ref=org,
                # DEV-887: the contract's speed terms, used by the partner's circuit
                max_response_ms=body.get("max_response_ms"),
                failures_to_open=body.get("failures_to_open"))
        else:
            done = steps[step](key=connector_key, actor_public_id=auth.actor_public_id,
                               decision=decision, organization_ref=org)
    return JsonResponse({"certification": done}, status=201 if step == "enrol" else 200)
