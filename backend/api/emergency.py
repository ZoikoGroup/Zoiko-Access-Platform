"""Break-glass emergency access (DEV-415). See modules/trust/emergency.py for the safeguards.

  POST clinician/emergency-access {name, birth_date, reason}   a doctor opens a 60-minute session
  GET  clinician/emergency-access                              the doctor's own sessions
  POST clinician/emergency-access/<id>/end                     end it early
  GET  staff/emergency-access                                  every use at this clinic, to review
  POST staff/emergency-access/<id>/review {outcome, note}      an administrator judges one use

While a session is open the doctor reads the record by sending the purpose EMERGENCY_ACCESS: the
policy accepts that purpose only for an open session, and only to read.
"""
from __future__ import annotations

from django.http import HttpRequest, HttpResponse, JsonResponse

from foundation.cell_context import tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.trust import api as trust

from .support import endpoint, json_body, require_recent_second_step


def _doctor(auth: trust.Authenticated) -> str:
    from .views import _clinic_org

    org = _clinic_org(auth)
    if "R03" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


def _administrator(auth: trust.Authenticated) -> str:
    from .views import _staff_only

    org = _staff_only(auth)
    if org is None or "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


@endpoint("GET", "POST")
def clinician_emergency_access(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _doctor(auth)
    if request.method == "GET":
        with tenant_transaction():
            return JsonResponse({"sessions": trust.emergency.mine(auth.actor_public_id),
                                 "reasons": trust.emergency.REASONS})
    if not auth.two_step_on:            # step-up needs two-step sign-in switched on at all
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["two_step_required"])
    require_recent_second_step(auth)    # and proved again within the last 15 minutes
    body = json_body(request)
    with tenant_transaction():
        trust.require_current_registration(auth.actor_public_id, "emergency_access")
        person = trust.emergency.find_exactly(body.get("name"), body.get("birth_date"))
        made = trust.emergency.start(actor_ref=auth.actor_public_id, organization_ref=org,
                                     person_ref=person, reason=body.get("reason"))
    return JsonResponse({"session": made}, status=201)


@endpoint("POST")
def clinician_emergency_access_end(
    request: HttpRequest, auth: trust.Authenticated, access_id: str,
) -> HttpResponse:
    _doctor(auth)
    with tenant_transaction():
        done = trust.emergency.end(access_ref=access_id, actor_ref=auth.actor_public_id)
    return JsonResponse({"session": done})


@endpoint("GET")
def staff_emergency_access(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _administrator(auth)
    with tenant_transaction():
        rows = trust.emergency.for_review(org)
        labels = trust.actor_labels()
        overdue = trust.emergency.overdue_count(org)
    for r in rows:
        r["doctor_name"] = labels.get(r["doctor"], "")
    return JsonResponse({"sessions": rows, "overdue": overdue,
                         "reasons": trust.emergency.REASONS})


@endpoint("POST")
def staff_emergency_access_review(
    request: HttpRequest, auth: trust.Authenticated, access_id: str,
) -> HttpResponse:
    from .views import _platform_context

    org = _administrator(auth)
    body = json_body(request)
    with tenant_transaction():
        done = trust.emergency.review(access_ref=access_id, organization_ref=org,
                                      reviewer_ref=auth.actor_public_id,
                                      outcome=body.get("outcome"), note=body.get("note"))
    if done["review"] == "not_justified":
        # A use judged unjustified is a privacy incident Zoiko's safety officer must assess.
        with tenant_transaction(_platform_context()):
            trust.record_system_incident(
                title="Emergency access judged not justified by the clinic",
                details=f"Emergency access session {done['id']} at a customer was reviewed as not "
                        "justified. No patient details here.")
    return JsonResponse({"session": done})
