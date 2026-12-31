"""Read-only views of a tenant for the staff screens.

Privacy rule applied here: staff screens never show a patient's or guardian's login (email).
Staff appear by login; patients and guardians appear as "Patient ab12cd" / "Guardian ab12cd".
"""
from __future__ import annotations

from typing import Any

from django.db.models import Q

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.pagination import PageRequest
from foundation.pagination import apply as apply_page

from .display_names import display_names
from .identity_match import NAME_SEARCH_MIN, linked_people, open_case_people, people_named
from .models import (
    Actor,
    CareRelationship,
    Credential,
    Organization,
    Person,
    ProxyGrant,
    RoleAssignment,
    Status,
)

_PRIVATE_TYPES = ("patient", "proxy")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def label_for(actor_type: str, subject: str, public_id: str) -> str:
    """How an actor may be shown to staff."""
    if actor_type == "patient":
        return f"Patient {public_id[:6]}"
    if actor_type == "proxy":
        return f"Guardian {public_id[:6]}"
    return subject


def actor_labels() -> dict[str, str]:
    """public_id -> label for every actor of the bound tenant."""
    rows = Actor.objects.filter(**_scope()).values_list("public_id", "actor_type", "subject")
    names = display_names()                       # only staff, doctors and platform users have one
    return {pid: names.get(pid) or label_for(kind, subject, pid) for pid, kind, subject in rows}


def inactive_actors() -> set[str]:
    """public ids of this tenant's logins that are no longer active (suspended or closed)."""
    return set(Actor.objects.filter(**_scope()).exclude(status=Status.ACTIVE)
               .values_list("public_id", flat=True))


def permission_counts() -> dict[str, int]:
    """How many role grants and logins are in force and how many were withdrawn, for the bound
    tenant. Counts only. A restore compares these with the live system (GHE-04 AT-32, DEV-756):
    a withdrawn grant or a suspended login that is in force again came back from an old copy."""
    scope = _scope()
    grants = RoleAssignment.objects.filter(**scope)
    logins = Actor.objects.filter(**scope)
    return {
        "grants_in_force": grants.filter(status=Status.ACTIVE).count(),
        "grants_withdrawn": grants.exclude(status=Status.ACTIVE).count(),
        "logins_active": logins.filter(status=Status.ACTIVE).count(),
        "logins_stopped": logins.exclude(status=Status.ACTIVE).count(),
    }


def staff_directory() -> dict[str, Any]:
    """Organizations and STAFF logins with the roles they hold."""
    scope = _scope()
    orgs = list(Organization.objects.filter(**scope).order_by("created_at"))
    names = {o.public_id: o.name for o in orgs}
    held: dict[Any, list[dict[str, str]]] = {}
    assignments = RoleAssignment.objects.filter(**scope).select_related("role", "organization")
    for a in assignments.order_by("created_at"):
        held.setdefault(a.actor_id, []).append({
            "role": a.role.role_code, "organization_id": a.organization.public_id,
            "organization_name": names.get(a.organization.public_id, ""), "status": a.status,
        })
    staff = Actor.objects.filter(**scope).exclude(actor_type__in=_PRIVATE_TYPES)
    names_set = display_names()
    pending = set(
        Credential.objects.filter(email__gt="", email_verified_at__isnull=True, **scope)
        .values_list("actor_id", flat=True)
    )
    two_step_on = set(
        Credential.objects.filter(totp_enabled_at__isnull=False, **scope)
        .values_list("actor_id", flat=True)
    )
    return {
        "organizations": [{"id": o.public_id, "name": o.name, "status": o.status} for o in orgs],
        "staff": [
            {"id": a.public_id, "login": a.subject, "name": names_set.get(a.public_id, ""),
             "type": a.actor_type, "status": a.status,
             "roles": held.get(a.pk, []), "pending_invite": a.pk in pending,
             "two_step_on": a.pk in two_step_on}
            for a in staff.order_by("created_at")
        ],
    }


def patient_registry(pg: PageRequest | None = None, search: str = "") -> dict[str, Any]:
    """Patients with who treats them and who may act for them. No emails. With a page request
    (DEV-794) only that page, newest first, and the next cursor is stored on the request;
    without one, everyone, oldest first, as always. `search` (DEV-796) keeps only patients whose
    name has a word starting with each word typed, or whose reference starts with it; it needs
    three letters or more."""
    scope = _scope()
    search = " ".join(search.split())
    if search and (len(search) < NAME_SEARCH_MIN or len(search) > 80):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["q"])
    labels = actor_labels()
    care: dict[Any, list[dict[str, Any]]] = {}
    links = CareRelationship.objects.filter(**scope).select_related("actor")
    for c in links.order_by("created_at"):
        care.setdefault(c.person_id, []).append({
            "id": c.public_id, "clinician": labels.get(c.actor.public_id, ""), "basis": c.basis,
            "status": c.status, "contested": c.contested,
        })
    proxies: dict[Any, list[dict[str, str]]] = {}
    for g in ProxyGrant.objects.filter(**scope).select_related("delegate").order_by("created_at"):
        proxies.setdefault(g.person_id, []).append({
            "id": g.public_id, "guardian": labels.get(g.delegate.public_id, ""),
            "type": g.relationship_type, "status": g.status,
        })
    found = Person.objects.filter(**scope).select_related("merged_into")
    if search:
        found = found.filter(Q(pk__in=people_named(search)) | Q(public_id__istartswith=search))
    if pg is None:
        people = list(found.order_by("created_at"))
    else:
        people = apply_page(found, pg)
    refs = [p.public_id for p in people]
    under_review = open_case_people(refs)
    same_as_another = linked_people(refs)
    return {"patients": [
        {"id": p.public_id, "status": p.status, "identity_status": p.identity_status,
         "has_login": p.linked_actor_id is not None, "care": care.get(p.pk, []),
         "proxies": proxies.get(p.pk, []), "under_review": p.public_id in under_review,
         "same_as_another": p.public_id in same_as_another,
         "merged_into": p.merged_into.public_id if p.merged_into else ""}
        for p in people
    ]}


def counts() -> dict[str, int]:
    scope = _scope()
    return {
        "patients": Person.objects.filter(**scope).count(),
        "organizations": Organization.objects.filter(**scope).count(),
        "staff": Actor.objects.filter(**scope).exclude(actor_type__in=_PRIVATE_TYPES).count(),
        "roles_in_force": RoleAssignment.objects.filter(status=Status.ACTIVE, **scope).count(),
        "care_links": CareRelationship.objects.filter(
            status=Status.ACTIVE, contested=False, **scope).count(),
    }
