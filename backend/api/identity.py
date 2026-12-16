"""Endpoints for identity matching and identity checks (GHE-06).

Clinic staff decide possible duplicates and record identity checks for patients of their own clinic;
a patient may see only whether they are verified. The patient never sees that a possible duplicate
is under review (the specification: never show a match result to the patient while it is
unresolved). Every action is policy-checked in the person's own organization.
"""
from __future__ import annotations

import logging
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse

from foundation.cell_context import tenant_transaction
from foundation.errors import ErrorCode, ZoikoError
from modules.trust import api as trust

from .support import endpoint, is_allowed, json_body, require_recent_second_step, text
from .views import _authorize, _catalog_org, _is_staff, _staff_only


def _org(auth: trust.Authenticated) -> str:
    org = _staff_only(auth)
    if not org:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return org


def _who(ref: str, labels: dict[str, str]) -> str:
    return "The system" if ref == "system" else labels.get(ref, "Someone")


# --------------------------------------------------------------------------- possible duplicates


@endpoint("GET")
def staff_matches(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """Possible duplicate patients of this clinic, held for a person to decide. Masked: how the
    records compared, initials, birth year and the last two phone digits, never full details."""
    org = _org(auth)
    _authorize(auth, "read:person", organization_public_id=org)
    can_decide = is_allowed(auth, "write:person", organization_public_id=org)
    with tenant_transaction():
        cases = trust.list_cases(org)
        labels = trust.actor_labels()
        merged = trust.merge_of([c["public_id"] for c in cases])
        repairs = trust.repairs_of([c["public_id"] for c in cases])
    for case in cases:
        repair = repairs.get(case["public_id"])
        if repair:
            checked = repair.pop("checked_by_ref")
            repair["checked_by"] = _who(checked, labels) if checked else ""
        case["repair"] = repair
        case["merge"] = merged.get(case["public_id"])
        for step in case["history"]:
            step["by"] = _who(step.pop("actor_ref"), labels)
        first = case.pop("first_reviewer_ref")
        case["first_reviewer"] = labels.get(first, "") if first else ""
        case["you_agreed_first"] = bool(first) and first == auth.actor_public_id
        case["merge"] = merged.get(case["public_id"])
    # AT-14 (DEV-655): only a clinician or the administrator gives a critical match's second word
    return JsonResponse({"cases": cases, "can_decide": can_decide,
                         "can_authorize": bool(set(auth.roles) & {"R03", "R13"})})


@endpoint("POST")
def staff_match_decide(
    request: HttpRequest, auth: trust.Authenticated, case_id: str
) -> HttpResponse:
    org = _org(auth)
    _authorize(auth, "write:person", organization_public_id=org)
    body = json_body(request)
    action = text(body, "action")
    with tenant_transaction():
        if action == "records_checked":            # AT-12: after an unmerge
            done = trust.records_checked(
                case_ref=case_id, actor_public_id=auth.actor_public_id, organization_ref=org)
        else:
            done = trust.decide_match(
                case_ref=case_id, action=action, actor_public_id=auth.actor_public_id,
                organization_ref=org, note=text(body, "note", required=False),
                roles=set(auth.roles))
    return JsonResponse({"case": {"id": done["public_id"], "state": done["state"]}})


@endpoint("GET")
def staff_match_export(
    request: HttpRequest, auth: trust.Authenticated, case_id: str
) -> HttpResponse:
    """GHE-06 AT-39 (DEV-665): download one case's evidence (masked) as a JSON file. Only a
    clinician or the clinic administrator, with a recent second step; audited either way."""
    org = _org(auth)
    _authorize(auth, "read:person", organization_public_id=org)
    require_recent_second_step(auth)
    with tenant_transaction():
        done = trust.export_match_case(
            case_ref=case_id, organization_ref=org, actor_public_id=auth.actor_public_id,
            roles=set(auth.roles))
    if done.get("refused"):                       # audited and committed first, then refused
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["exporter"])
    response = JsonResponse(done)
    response["Content-Disposition"] = f'attachment; filename="match-{case_id}.json"'
    response["Cache-Control"] = "no-store"
    return response


@endpoint("POST")
def staff_match_merge(
    request: HttpRequest, auth: trust.Authenticated, case_id: str
) -> HttpResponse:
    """Merge the two records of a confirmed link into one (DEV-365). A separate step from
    confirming. The reviewer may name which record survives (`primary`); otherwise the older one."""
    org = _org(auth)
    _authorize(auth, "write:person", organization_public_id=org)
    require_recent_second_step(auth)          # a risky act: the code again if stale (DEV-380)
    body = json_body(request)
    with tenant_transaction():
        done = trust.merge_people(
            case_ref=case_id, actor_public_id=auth.actor_public_id, organization_ref=org,
            primary_ref=text(body, "primary", required=False))
    return JsonResponse({"case": {"id": done["case"]["public_id"], "state": done["case"]["state"]},
                         "merge": done["merge"]})


@endpoint("POST")
def staff_match_unmerge(
    request: HttpRequest, auth: trust.Authenticated, case_id: str
) -> HttpResponse:
    """Undo a merge: what it moved goes back, and the case returns to review."""
    org = _org(auth)
    _authorize(auth, "write:person", organization_public_id=org)
    require_recent_second_step(auth)
    with tenant_transaction():
        done = trust.unmerge_people(
            case_ref=case_id, actor_public_id=auth.actor_public_id, organization_ref=org)
    return JsonResponse({"case": {"id": done["case"]["public_id"], "state": done["case"]["state"]},
                         "merge": done["merge"]})


# --------------------------------------------------------------------------- identity checks


def _identity_json(info: dict[str, Any], orgs: dict[str, str], staff: bool) -> dict[str, Any]:
    out = {
        "status": info["status"], "checked_on": info["checked_on"],
        "valid_until": info["valid_until"], "clinic": orgs.get(info["clinic_ref"], ""),
        "why_not": info["why_not"],
    }
    if staff:
        out["under_review"] = info["under_review"]   # a patient is never told (GHE-06 W03)
    return out


@endpoint("GET")
def person_identity(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """Whether a patient is verified. Staff of a clinic the patient is connected to also see the
    history of checks and whether a possible duplicate is under review."""
    org = _catalog_org(auth)
    _authorize(auth, "read:person", organization_public_id=org, subject_ref=person_id)
    staff = _is_staff(auth)
    with tenant_transaction():
        if staff and not (org and trust.person_at_site(person_id, org)):
            raise ZoikoError(ErrorCode.NOT_FOUND)
        info = trust.identity_status_of(person_id)
        orgs = trust.organization_names()
        labels = trust.actor_labels()
        past = trust.identity_history(person_id) if staff else []
    body: dict[str, Any] = {"identity": _identity_json(info, orgs, staff)}
    if staff:
        body["history"] = [
            {"id": r["id"], "evidence_type": r["evidence_type"], "outcome": r["outcome"],
             "clinic": orgs.get(r["organization_ref"], ""),
             "by": _who(r["checked_by_ref"], labels), "checked_at": r["checked_at"],
             "valid_until": r["valid_until"], "withdrawn": r["withdrawn"],
             "withdraw_reason": r["withdraw_reason"]} for r in past]
    return JsonResponse(body)


@endpoint("POST")
def person_identity_check(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """Record that clinic staff checked this patient's identity against an official document."""
    org = _org(auth)
    _authorize(auth, "write:person", organization_public_id=org, subject_ref=person_id)
    body = json_body(request)
    days = body.get("valid_days")
    with tenant_transaction():
        if not trust.person_at_site(person_id, org):
            raise ZoikoError(ErrorCode.NOT_FOUND)
        info = trust.record_identity_check(
            person_public_id=person_id, evidence_type=text(body, "evidence_type"),
            outcome=text(body, "outcome"), organization_ref=org,
            actor_public_id=auth.actor_public_id, valid_days=days)
        orgs = trust.organization_names()
    return JsonResponse({"identity": _identity_json(info, orgs, True)}, status=201)


@endpoint("POST")
def person_identity_withdraw(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    org = _org(auth)
    _authorize(auth, "write:person", organization_public_id=org, subject_ref=person_id)
    reason = text(json_body(request), "reason")
    with tenant_transaction():
        if not trust.person_at_site(person_id, org):
            raise ZoikoError(ErrorCode.NOT_FOUND)
        info = trust.withdraw_identity_check(
            person_public_id=person_id, reason=reason, actor_public_id=auth.actor_public_id)
        orgs = trust.organization_names()
    return JsonResponse({"identity": _identity_json(info, orgs, True)})



# --------------------------------------------------------------------------- a death (DEV-333)
def _death_json(info: dict[str, Any], labels: dict[str, str]) -> dict[str, Any]:
    by = info.pop("recorded_by")
    return {**info, "recorded_by_name": labels.get(by, "") if by else "",
            "recorded_by_me": False, "recorded_by": by}


@endpoint("GET", "POST")
def person_death(request: HttpRequest, auth: trust.Authenticated, person_id: str) -> HttpResponse:
    """GET: whether this patient is recorded as having died. POST {died_on, source}: a clinic
    ADMINISTRATOR records it; the patient's future bookings are cancelled with the reason "the
    patient has died", which also stops their reminders. Withdrawing needs a second person."""
    from modules.scheduling import api as scheduling

    org = _org(auth)
    if request.method == "POST":
        if "R13" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        decision = _authorize(auth, "write:person", organization_public_id=org,
                              subject_ref=person_id)
        body = json_body(request)
        with tenant_transaction():
            if not trust.person_at_site(person_id, org):
                raise ZoikoError(ErrorCode.NOT_FOUND)
            info = trust.record_death(
                person_ref=person_id, died_on=body.get("died_on"), source=body.get("source"),
                by=auth.actor_public_id, decision=decision, organization_ref=org)
            open_ones = scheduling.future_bookings_of(person_id)
        cancelled = 0
        if open_ones:
            booking = _authorize(auth, "write:booking", organization_public_id=org,
                                 subject_ref=person_id)
            for ref in open_ones:
                try:
                    with tenant_transaction():
                        scheduling.cancel(booking_ref=ref, actor_public_id=auth.actor_public_id,
                                          decision=booking, reason="patient_died")
                    cancelled += 1
                except ZoikoError:
                    continue  # e.g. attendance already recorded: that history stays
        # DEV-343: no time is offered to them, and requests not yet done are stopped.
        from modules.exchange import api as exchange
        from modules.waitlist import api as waitlist

        from .views import _my_customer, _platform_context

        with tenant_transaction():
            waitlist_closed = waitlist.close_for_death(person_id)
        requests_cancelled = 0
        try:  # the death record stands even if this part cannot run now
            with tenant_transaction(_platform_context()):
                requests_cancelled = exchange.cancel_open_for_patient(
                    person_ref=person_id, tenant_ref=_my_customer(auth),
                    actor_ref=auth.actor_public_id)
        except ZoikoError as exc:
            logging.getLogger("zoiko.death").warning(
                "open requests not cancelled: %s", exc.code)
    else:
        _authorize(auth, "read:person", organization_public_id=org, subject_ref=person_id)
        cancelled = waitlist_closed = requests_cancelled = 0
        with tenant_transaction():
            if not trust.person_at_site(person_id, org):
                raise ZoikoError(ErrorCode.NOT_FOUND)
            info = trust.death_of(person_id)
    with tenant_transaction():
        labels = trust.actor_labels()
    out = _death_json(info, labels)
    out["recorded_by_me"] = out["recorded_by"] == auth.actor_public_id
    out["can_record"] = "R13" in auth.roles
    return JsonResponse({"death": out, "bookings_cancelled": cancelled,
                         "waitlist_closed": waitlist_closed,
                         "requests_cancelled": requests_cancelled},
                        status=201 if request.method == "POST" else 200)


@endpoint("POST")
def person_death_withdraw(
    request: HttpRequest, auth: trust.Authenticated, person_id: str
) -> HttpResponse:
    """A second administrator withdraws a death recorded in error {reason}. Cancelled bookings
    are not restored: the clinic books again with the patient."""
    org = _org(auth)
    if "R13" not in auth.roles:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    decision = _authorize(auth, "write:person", organization_public_id=org, subject_ref=person_id)
    with tenant_transaction():
        if not trust.person_at_site(person_id, org):
            raise ZoikoError(ErrorCode.NOT_FOUND)
        info = trust.withdraw_death(person_ref=person_id, reason=json_body(request).get("reason"),
                                    by=auth.actor_public_id, decision=decision,
                                    organization_ref=org)
        labels = trust.actor_labels()
    return JsonResponse({"death": _death_json(info, labels)})


@endpoint("GET", "POST")
def staff_identity_rule(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    """GET: whether this customer requires a checked identity before patients see their clinical
    records, and how many patients with a login are not checked yet. POST {"required": bool}: the
    clinic administrator (R13) only; a risky act that re-asks for a two-step code (GHE-06 AT-01,
    DEV-671)."""
    org = _staff_only(auth)
    if org is None:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    _authorize(auth, "read:directory", organization_public_id=org)
    if request.method == "POST":
        if "R13" not in auth.roles:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        _authorize(auth, "write:staff", organization_public_id=org)
        require_recent_second_step(auth)
        with tenant_transaction():
            trust.set_records_identity_requirement(
                json_body(request).get("required"), by=auth.actor_public_id)
    with tenant_transaction():
        st = trust.records_identity_status()
    return JsonResponse({"required": st["required"], "patients_unchecked": st["patients_unchecked"],
                         "can_set": "R13" in auth.roles})
