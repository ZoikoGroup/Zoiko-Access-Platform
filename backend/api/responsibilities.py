"""Who is responsible for what (DEV-416): one screen in the platform console.

  GET platform/responsibilities

Two levels, never mixed:

* ZOIKO, once for the whole platform: the people Zoiko named (master-key recovery holders, the CTO
  and the Clinical safety lead who sign releases, DEV-396/397) and how many support and safety
  officers it has.
* EACH HOSPITAL (customer), set up by that hospital itself: how many administrators, receptionists
  and doctors it has, whether each site names a doctor to answer referrals, which standard
  journeys it uses, and whether its staff must use two-step sign-in. Gaps are listed in words (for
  example "no administrator", or "only one administrator", since several approvals need two).

Counts and names of roles only: never a patient, and never a hospital's staff by name.
"""
from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse

from foundation.cell_context import tenant_transaction
from modules.orchestration import api as orchestration
from modules.readiness import api as readiness
from modules.referral import api as referral
from modules.trust import api as trust

from .support import endpoint
from .views import _authorize, _platform_only

ADMIN, RECEPTION, DOCTOR = "R13", "R04", "R03"
SUPPORT, SAFETY = "R11", "R12"
JOURNEYS = {"referral-journey": "referral", "waitlist-journey": "waiting list"}


def _holders(directory: dict[str, Any], role: str) -> set[str]:
    """Active logins holding `role` (an active assignment) in this tenant."""
    return {s["id"] for s in directory["staff"] if s["status"] == "active" and any(
        r["role"] == role and r["status"] == "active" for r in s["roles"])}


def _gaps(admins: int, sites_without_answerer: int, doctors: int,
          two_step_required: bool) -> list[str]:
    gaps = []
    if admins == 0:
        gaps.append("no administrator: nobody can change settings or approve anything")
    elif admins == 1:
        gaps.append("only one administrator: retention batches and some approvals need two")
    if doctors == 0:
        gaps.append("no doctor")
    if sites_without_answerer:
        gaps.append(f"{sites_without_answerer} site(s) name nobody to answer referrals")
    if not two_step_required:
        gaps.append("staff are not required to use two-step sign-in")
    return gaps


def _hospital(tenant: dict[str, Any]) -> dict[str, Any]:
    with tenant_transaction(trust.context_for(tenant["public_id"])):
        directory = trust.staff_directory()
        sites = [o for o in directory["organizations"] if o["status"] == "active"]
        without = sum(1 for o in sites if not (referral.inbox_dict(o["id"]) or {}).get("owner_ref"))
        published = {d["key"] for d in orchestration.list_definitions()
                     if d["status"] == "published"}
        required = trust.staff_two_step_required()
        staff = [s for s in directory["staff"] if s["status"] == "active"]
    admins, reception, doctors = (len(_holders(directory, r)) for r in (ADMIN, RECEPTION, DOCTOR))
    return {
        "id": tenant["public_id"], "name": tenant["name"], "type": tenant["type"],
        "status": tenant["status"],
        "administrators": admins, "receptionists": reception, "doctors": doctors,
        "sites": len(sites), "sites_without_referral_answerer": without,
        "journeys": sorted(JOURNEYS[k] for k in published if k in JOURNEYS),
        "two_step_required": required,
        "staff_with_two_step": sum(1 for s in staff if s["two_step_on"]),
        "staff": len(staff),
        "gaps": _gaps(admins, without, doctors, required),
    }


@endpoint("GET")
def platform_responsibilities(request: HttpRequest, auth: trust.Authenticated) -> HttpResponse:
    org = _platform_only(auth)
    _authorize(auth, "read:platform", organization_public_id=org)
    with tenant_transaction():
        named = readiness.list_named()
        holders = readiness.key_holders()
        directory = trust.staff_directory()
        labels = trust.actor_labels()
    confirmed = [n for n in named if n["status"] == "confirmed"]

    def who(title: str) -> list[str]:
        return [labels.get(n["holder"], "Zoiko staff") for n in confirmed if n["title"] == title]

    zoiko = {
        "support_officers": len(_holders(directory, SUPPORT)),
        "safety_officers": len(_holders(directory, SAFETY)),
        "key_holders": [labels.get(h, "Zoiko staff") for h in holders], "key_holders_needed": 2,
        "cto": who("cto"), "clinical_safety_lead": who("clinical_safety_lead"),
        "waiting_to_confirm": sum(1 for n in named if n["status"] == "waiting_for_the_person"),
    }
    zoiko_gaps = []
    if len(holders) < 2:
        zoiko_gaps.append(f"{len(holders)} of 2 master-key recovery holders confirmed")
    if not zoiko["cto"]:
        zoiko_gaps.append("no confirmed CTO to sign releases")
    if not zoiko["clinical_safety_lead"]:
        zoiko_gaps.append("no confirmed Clinical safety lead to sign releases")
    hospitals = [_hospital(t) for t in trust.list_tenants() if t["type"] != "platform"]
    return JsonResponse({"zoiko": {**zoiko, "gaps": zoiko_gaps}, "hospitals": hospitals})
