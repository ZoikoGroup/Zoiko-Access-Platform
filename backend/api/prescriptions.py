"""Prescriptions to a pharmacy the patient chose (DEV-405). See modules/exchange/prescriptions.py.

  GET  exchange/pharmacies                           the pharmacies a patient may choose
  GET  exchange/nomination?patient=                  the patient's chosen pharmacy at this clinic
  POST exchange/nomination {patient, pharmacy}       the patient (not a guardian, for now) chooses
  POST clinician/prescriptions {patient, items, legal_kind, legal_ref, urgency, token?}
                                                     a treating doctor sends a prescription copy
  GET  exchange/requests/<id>/prescription           the clinic's doctor reads it and the outcome
  GET  exchange/mine/<id>/prescription               the patient reads their own
  GET  exchange/incoming/<id>/prescription           the pharmacy reads it, once the patient agreed
  POST exchange/incoming/<id>/dispense {dispense_ref, items: [{item, status, quantity, reason,
       supplied_code, supplied_name}]}               the pharmacy reports what it supplied

The patient's own "agree" (exchange/mine/<id>/agree) takes an optional {pharmacy}: it sends that
one prescription to another pharmacy first, or to their nominated one if none was chosen yet.
"""
from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse

from foundation.cell_context import tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.evidence import api as evidence
from modules.exchange import api as exchange
from modules.trust import api as trust

from .result_holds import refuse_if_identity_held
from .support import endpoint, is_allowed, json_body, text

PHARMACY_ROLE = "R06"


def _pharmacies() -> list[dict[str, str]]:
    """Active partners with a pharmacy operator. Call with NO transaction open."""
    return [{"id": t["public_id"], "name": t["name"]}
            for t in trust.partners_holding_role(PHARMACY_ROLE)]


def _pharmacy(ref: Any) -> dict[str, str]:
    found = None
    if isinstance(ref, str):
        found = next((p for p in _pharmacies() if p["id"] == ref), None)
    if found is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["pharmacy"])
    return found


def _record(auth: trust.Authenticated, action: str, object_type: str, ref: str) -> None:
    with tenant_transaction():
        evidence.record(actor_ref=auth.actor_public_id, action=action, object_type=object_type,
                        object_ref=ref, outcome=evidence.AuditOutcome.ALLOWED)


# ------------------------------------------------------------------ choosing a pharmacy
@endpoint("GET")
def exchange_pharmacies(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    return JsonResponse({"pharmacies": _pharmacies()})


@endpoint("GET", "POST")
def exchange_nomination(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    from .views import _authorize, _catalog_org, _my_customer, _platform_context

    mine = _my_customer(auth)
    body = json_body(request) if request.method == "POST" else {}
    person = text(body, "patient") if request.method == "POST" else request.GET.get("patient", "")
    with tenant_transaction():
        reachable = set(trust.reachable_persons(auth.actor_public_id))
    if request.method == "POST":
        # The patient's own choice. A guardian's rights over prescriptions wait on the consent
        # decision for guardians (backlog B6), so for now only the patient chooses.
        if person not in reachable:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        _authorize(auth, "write:person", subject_ref=person)
        chosen = _pharmacy(body.get("pharmacy"))
        with tenant_transaction(_platform_context()):
            got = exchange.nominate(clinic_ref=mine, person_ref=person, pharmacy_ref=chosen["id"],
                                    pharmacy_name=chosen["name"], actor_ref=auth.actor_public_id)
        _record(auth, "exchange.pharmacy_nominated", "person", person)
        return JsonResponse({"nomination": got})
    if person in reachable:
        allowed = is_allowed(auth, "read:medication", subject_ref=person)
    else:
        allowed = is_allowed(auth, "read:medication", organization_public_id=_catalog_org(auth),
                             subject_ref=person)
    if not person or not allowed:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction(_platform_context()):
        current = exchange.nomination_of(clinic_ref=mine, person_ref=person)
    return JsonResponse({"nomination": current})


def settle_pharmacy(auth: trust.Authenticated, request_id: str, clinic_ref: str,
                    wanted: Any) -> None:
    """Before the patient agrees to a prescription: send it to the pharmacy they picked now, or to
    their nominated one when it has none yet. Called by exchange/mine/<id>/agree."""
    from .views import _platform_context

    with tenant_transaction(_platform_context()):
        if not exchange.is_prescription(request_ref=request_id, clinic_ref=clinic_ref):
            return
        current = exchange.pharmacy_of(request_ref=request_id, clinic_ref=clinic_ref)
        person = exchange.person_of(request_id, clinic_ref)
        nominated = exchange.nomination_of(clinic_ref=clinic_ref, person_ref=person)
    if wanted in (None, ""):
        if current:
            return
        if nominated is None:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["pharmacy"])
        wanted = nominated["pharmacy"]
    chosen = _pharmacy(wanted)
    if chosen["id"] == current:
        return
    with tenant_transaction(_platform_context()):
        exchange.choose_pharmacy(request_ref=request_id, clinic_ref=clinic_ref,
                                 pharmacy_ref=chosen["id"], pharmacy_name=chosen["name"],
                                 actor_ref=auth.actor_public_id)


# ------------------------------------------------------------------ the doctor
@endpoint("POST")
def clinician_prescriptions(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    from .views import _add_names, _authorize, _clinic_org, _my_customer, _platform_context

    org = _clinic_org(auth)
    if "R03" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)          # prescribing is a doctor's own act
    body = json_body(request)
    person = text(body, "patient")
    _authorize(auth, "write:medication", organization_public_id=org, subject_ref=person)
    refuse_if_identity_held(person)                         # never to a doubtful record (DEV-385)
    with tenant_transaction():                              # DEV-414: a current registration
        trust.require_current_registration(auth.actor_public_id, "prescription")
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        made = exchange.send_prescription(
            from_tenant_ref=mine, from_name=auth.tenant_name, person_ref=person,
            items=body.get("items"), legal_kind=body.get("legal_kind"),
            legal_ref=body.get("legal_ref"), urgency=body.get("urgency") or "routine",
            token=body.get("token"), actor_ref=auth.actor_public_id,
        )
    with tenant_transaction():
        evidence.record(actor_ref=auth.actor_public_id, action="exchange.prescription_sent",
                        object_type="exchange_request", object_ref=made["id"],
                        outcome=evidence.AuditOutcome.ALLOWED)
        exchange.announce_consent_needed(request_ref=made["id"], person_ref=person,
                                         kind=made["kind"])
    out = [made]
    _add_names(auth, out, "patient")
    return JsonResponse({"request": out[0]}, status=201)


@endpoint("GET")
def exchange_request_prescription(
    request: HttpRequest, auth: trust.Authenticated, request_id: str,
) -> HttpResponse:
    from .views import _authorize, _clinic_org, _my_customer, _platform_context

    org = _clinic_org(auth)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        person = exchange.person_of(request_id, mine)
    _authorize(auth, "read:medication", organization_public_id=org, subject_ref=person)
    with tenant_transaction(_platform_context()):
        got = exchange.prescription_for_clinic(request_ref=request_id, clinic_ref=mine,
                                               actor_ref=auth.actor_public_id)
    _record(auth, "exchange.prescription_read", "exchange_request", request_id)
    return JsonResponse({"prescription": got})


# ------------------------------------------------------------------ the patient
@endpoint("GET")
def exchange_mine_prescription(
    request: HttpRequest, auth: trust.Authenticated, request_id: str,
) -> HttpResponse:
    from .views import _my_customer, _platform_context

    mine = _my_customer(auth)
    with tenant_transaction():
        reachable = sorted(trust.reachable_persons(auth.actor_public_id))
    with tenant_transaction(_platform_context()):
        person = exchange.person_of(request_id, mine)
    if person not in reachable or not is_allowed(auth, "read:medication", subject_ref=person):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    with tenant_transaction(_platform_context()):
        got = exchange.prescription_for_patient(request_ref=request_id, clinic_ref=mine,
                                                person_refs=[person],
                                                actor_ref=auth.actor_public_id)
    return JsonResponse({"prescription": got})


# ------------------------------------------------------------------ the pharmacy
def _pharmacy_login(auth: trust.Authenticated, request_id: str, operation: str) -> str:
    from .views import _authorize, _my_customer, _platform_context, _portal_org

    org = _portal_org(auth, "partner")
    if PHARMACY_ROLE not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    mine = _my_customer(auth)
    with tenant_transaction(_platform_context()):
        if exchange.kind_of(request_id, mine) != "pharmacy_request":
            raise ZoikoError(ErrorCode.NOT_FOUND)
    _authorize(auth, operation, organization_public_id=org)
    return mine


@endpoint("GET")
def exchange_incoming_prescription(
    request: HttpRequest, auth: trust.Authenticated, request_id: str,
) -> HttpResponse:
    from .views import _platform_context

    mine = _pharmacy_login(auth, request_id, "read:medication")
    with tenant_transaction(_platform_context()):
        got = exchange.prescription_for_pharmacy(request_ref=request_id, pharmacy_ref=mine,
                                                 actor_ref=auth.actor_public_id)
    _record(auth, "exchange.prescription_read_by_pharmacy", "exchange_request", request_id)
    return JsonResponse({"prescription": got})


@endpoint("POST")
def exchange_incoming_dispense(
    request: HttpRequest, auth: trust.Authenticated, request_id: str,
) -> HttpResponse:
    from .views import _platform_context

    mine = _pharmacy_login(auth, request_id, "write:medication")
    body = json_body(request)
    with tenant_transaction(_platform_context()):
        done = exchange.dispense(request_ref=request_id, pharmacy_ref=mine,
                                 actor_ref=auth.actor_public_id, entries=body.get("items"),
                                 dispense_ref=body.get("dispense_ref"))
    done.pop("changed", None)
    _record(auth, "exchange.dispensed", "exchange_request", request_id)
    return JsonResponse({"request": done})
