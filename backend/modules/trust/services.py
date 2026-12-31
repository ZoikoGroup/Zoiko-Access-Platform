"""Creating and changing tenants, organizations, actors and role assignments.

Every function that changes something writes an audit event in the same transaction.
`by` is the public_id of the actor doing it, or "system" for bootstrap and jobs.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, TypeVar

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet

from foundation import control_plane
from foundation.cell_context import (
    CellContext,
    build_context,
    require_context,
    tenant_transaction,
)
from foundation.errors import ErrorCode, ZoikoError
from foundation.models import CellScopedModel
from foundation.outbox import emit
from foundation.timeutil import Clock, TimeError, require_aware, utc_now
from modules.evidence.api import AuditOutcome, record

from .models import (
    Actor,
    ActorType,
    CareRelationship,
    Organization,
    Person,
    ProxyGrant,
    Role,
    RoleAssignment,
    Status,
    Tenant,
    TenantType,
)
from .roles_seed import DEFAULT_ROLES

M = TypeVar("M", bound=CellScopedModel)


def _audit(by: str, action: str, object_type: str, object_ref: str, **details: str | int) -> None:
    record(actor_ref=by, action=action, object_type=object_type, object_ref=object_ref,
           outcome=AuditOutcome.ALLOWED, details=dict(details))


def _own(model: type[M], public_id: str) -> M:
    """Fetch by public id inside the bound tenant. Filtered here AND by row-level security."""
    ctx = require_context()
    found = model._default_manager.filter(
        public_id=public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def create_tenant(*, name: str, type: TenantType, authority_ref: str = "") -> Tenant:
    """Bootstrap a tenant, give it the default roles, and open its audit chain."""
    if not name.strip():
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["name"])
    try:
        with transaction.atomic():
            tenant = Tenant.objects.create(
                cell_id=settings.ZOIKO_CELL_ID, name=name.strip(), type=type,
                authority_ref=authority_ref,
            )
    except IntegrityError:
        raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None
    with tenant_transaction(build_context(tenant.id)):
        for code, role_name, workspace, prohibitions in DEFAULT_ROLES:
            Role.objects.create(
                role_code=code, name=role_name, workspace=workspace,
                default_prohibitions=prohibitions,
            )
        _audit("system", "tenant.create", "tenant", tenant.public_id, roles=len(DEFAULT_ROLES))
    return tenant


def create_organization(*, name: str, by: str = "system") -> Organization:
    if not name.strip():
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["name"])
    with transaction.atomic():
        try:
            with transaction.atomic():
                org = Organization.objects.create(name=name.strip())
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None
        _audit(by, "organization.create", "organization", org.public_id)
        return org


def register_actor(
    *, actor_type: ActorType, issuer: str, subject: str, by: str = "system"
) -> Actor:
    """Create the actor for an identity-provider subject. Repeating it returns the same actor."""
    if not issuer.strip() or not subject.strip():
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["issuer", "subject"])
    ctx = require_context()
    existing = Actor.objects.filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, issuer=issuer, subject=subject
    ).first()
    if existing is not None:
        return existing
    with transaction.atomic():
        actor = Actor.objects.create(actor_type=actor_type, issuer=issuer, subject=subject)
        _audit(by, "actor.register", "actor", actor.public_id, actor_type=actor_type)
        return actor


def set_actor_status(actor_public_id: str, status: Status, *, by: str) -> Actor:
    with transaction.atomic():
        actor = _own(Actor, actor_public_id)
        actor.status = status
        actor.entity_version += 1
        actor.save(update_fields=["status", "entity_version", "updated_at"])
        _audit(by, "actor.set_status", "actor", actor.public_id, status=status)
        return actor


def _aware(value: dt.datetime, field: str) -> dt.datetime:
    try:
        return require_aware(value)
    except TimeError:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field]) from None


def _in_force(queryset: QuerySet[Any], at: dt.datetime) -> QuerySet[Any]:
    return queryset.filter(status=Status.ACTIVE, effective_from__lte=at).filter(
        Q(effective_until__isnull=True) | Q(effective_until__gt=at)
    )


# Prohibition 1 (the employer protection): an employer's or payer's login holds only that role, and
# that role goes only to such a login. The full table of which roles fit which customer type is
# still the lead's decision (docs/CONFORMANCE-AUDIT.md item 7); this smaller check needs no table.
_ONLY_FOR_ACTOR_TYPE = {"R07": "payer_user", "R08": "employer_user"}
# GHE-06 AT-05 (DEV-673): a partner or service workload is an integration principal, never a
# person: it may hold only the partner and integration roles, never a patient's, a guardian's, a
# clinician's, a clinic's, a payer's, an employer's or Zoiko staff's.
WORKLOAD_ROLES = frozenset({"R05", "R06", "R09", "R10"})
_ONLY_ROLE_OF_ACTOR_TYPE = {"payer_user": "R07", "employer_user": "R08"}


def assign_role(
    *,
    actor_public_id: str,
    organization_public_id: str,
    role_code: str,
    effective_until: dt.datetime | None = None,
    sponsor_public_id: str | None = None,
    by: str,
    clock: Clock | None = None,
) -> RoleAssignment:
    """Let an actor hold a role at an organization. This grants no access by itself."""
    control_plane.refuse_if_lost("role_grant")
    now = utc_now(clock)
    if effective_until is not None:
        if _aware(effective_until, "effective_until") <= now:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["effective_until"])
    with transaction.atomic():
        actor = _own(Actor, actor_public_id)
        org = _own(Organization, organization_public_id)
        ctx = require_context()
        role = Role.objects.filter(
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, role_code=role_code
        ).first()
        if role is None:
            # A tenant created before a catalog role existed gets it on first use.
            known = next((r for r in DEFAULT_ROLES if r[0] == role_code), None)
            if known is None:
                raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["role_code"])
            role = Role.objects.create(
                role_code=known[0], name=known[1], workspace=known[2],
                default_prohibitions=known[3])
        if actor.status != Status.ACTIVE or org.status != Status.ACTIVE:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if actor.actor_type == ActorType.WORKLOAD and role_code not in WORKLOAD_ROLES:
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["workload"])    # AT-05 (DEV-673)
        if (_ONLY_FOR_ACTOR_TYPE.get(role_code, actor.actor_type) != actor.actor_type
                or _ONLY_ROLE_OF_ACTOR_TYPE.get(actor.actor_type, role_code) != role_code):
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        sponsor = _own(Actor, sponsor_public_id) if sponsor_public_id else None
        if _in_force(RoleAssignment.objects.filter(actor=actor, organization=org, role=role), now):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        assignment = RoleAssignment.objects.create(
            actor=actor, organization=org, role=role, sponsor=sponsor,
            effective_from=now, effective_until=effective_until,
        )
        _audit(by, "role.assign", "role_assignment", assignment.public_id,
               actor=actor.public_id, role=role_code)
        return assignment


CARE_ROLE_CODES = frozenset({"R03", "R09"})      # clinician, community or home-care partner


def end_assignment(
    assignment_public_id: str, *, reason: str, by: str, clock: Clock | None = None
) -> RoleAssignment:
    """Remove a role from now on. The history stays; nothing is deleted."""
    with transaction.atomic():
        assignment = _own(RoleAssignment, assignment_public_id)
        if assignment.status == Status.ENDED:
            return assignment
        assignment.status = Status.ENDED
        assignment.effective_until = utc_now(clock)
        assignment.removal_reason = reason
        assignment.entity_version += 1
        assignment.save(update_fields=[
            "status", "effective_until", "removal_reason", "entity_version", "updated_at"])
        _audit(by, "role.end", "role_assignment", assignment.public_id, reason=reason)
        if assignment.role.role_code in CARE_ROLE_CODES:
            # A doctor's or care partner's role at this site ended: their access to patients through
            # it ends too, and anything waiting on them needs a fallback (GHE-06).
            emit(event_type="professional.privilege.revoked.v1", aggregate_type="role_assignment",
                 aggregate_ref=assignment.public_id,
                 payload={"assignment_ref": assignment.public_id,
                          "actor_ref": assignment.actor.public_id,
                          "role_code": assignment.role.role_code,
                          "organization_ref": assignment.organization.public_id})
        return assignment


def active_roles(
    actor_public_id: str, *, at: dt.datetime | None = None
) -> list[tuple[str, str]]:
    """(role_code, organization public_id) pairs in force at a moment.

    Empty if the actor or the organization is not active. Holding a role is only one input
    to an access decision; the policy module weighs the rest.
    """
    when = utc_now() if at is None else _aware(at, "at")
    actor = _own(Actor, actor_public_id)
    if actor.status != Status.ACTIVE:
        return []
    rows = _in_force(
        RoleAssignment.objects.filter(actor=actor, organization__status=Status.ACTIVE), when
    ).select_related("role", "organization")
    return sorted((r.role.role_code, r.organization.public_id) for r in rows)


def clinicians_at(organization_public_id: str, clock: Clock | None = None) -> list[str]:
    """Public ids of active people holding the clinician role (R03) at this organization now."""
    ctx = require_context()
    rows = _in_force(
        RoleAssignment.objects.filter(
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
            organization__public_id=organization_public_id, organization__status=Status.ACTIVE,
            role__role_code="R03", actor__status=Status.ACTIVE),
        utc_now(clock),
    ).values_list("actor__public_id", flat=True)
    return sorted(set(rows))


def actors_with_role(
    organization_public_id: str, role_code: str, clock: Clock | None = None
) -> list[str]:
    """Active people holding this role at this organization now (their login ids), sorted."""
    now = utc_now(clock)
    ctx = require_context()
    rows = _in_force(
        RoleAssignment.objects.filter(
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
            organization__public_id=organization_public_id, organization__status=Status.ACTIVE,
            role__role_code=role_code, actor__status=Status.ACTIVE,
        ),
        now,
    ).values_list("actor__public_id", flat=True)
    return sorted(set(rows))


def verified_emails_for_role(
    organization_public_id: str, role_code: str, clock: Clock | None = None
) -> list[str]:
    """Verified email addresses of active people holding this role at this organization now.

    Only an address the person confirmed by clicking our link is returned, so nothing goes to an
    address nobody has proven. Sorted and without repeats."""
    now = utc_now(clock)
    ctx = require_context()
    rows = _in_force(
        RoleAssignment.objects.filter(
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
            organization__public_id=organization_public_id, organization__status=Status.ACTIVE,
            role__role_code=role_code, actor__status=Status.ACTIVE,
            actor__credential__email__gt="", actor__credential__email_verified_at__isnull=False,
            ),
        now,
    ).values_list("actor__credential__email", flat=True)
    return sorted({e.lower() for e in rows})


def list_tenants() -> list[dict[str, str]]:
    """Every tenant in this cell (name and ids only). Not tenant-scoped, by design."""
    rows = Tenant.objects.filter(cell_id=settings.ZOIKO_CELL_ID).order_by("created_at")
    return [
        {"public_id": t.public_id, "name": t.name, "type": t.type, "status": t.status,
         "self_registration": str(t.self_registration).lower(), "country": t.country,
         "staff_sso_required": str(t.staff_sso_required).lower(),
         "sso_outage_until": t.sso_outage_until.isoformat() if t.sso_outage_until else "",
         "created_at": t.created_at.isoformat()}
        for t in rows
    ]


def overview() -> dict[str, Any]:
    """Everything in the bound tenant that a screen needs: orgs, actors with roles, catalog."""
    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    assignments = RoleAssignment.objects.filter(**scope).select_related("role", "organization")
    by_actor: dict[Any, list[dict[str, str]]] = {}
    for a in assignments.order_by("created_at"):
        by_actor.setdefault(a.actor_id, []).append({
            "assignment": a.public_id, "role": a.role.role_code,
            "organization": a.organization.public_id, "status": a.status,
            "until": a.effective_until.isoformat() if a.effective_until else "",
        })
    return {
        "organizations": [
            {"public_id": o.public_id, "name": o.name, "status": o.status}
            for o in Organization.objects.filter(**scope).order_by("created_at")
        ],
        "actors": [
            {"public_id": a.public_id, "type": a.actor_type, "issuer": a.issuer,
             "subject": a.subject, "status": a.status, "roles": by_actor.get(a.pk, [])}
            for a in Actor.objects.filter(**scope).order_by("created_at")
        ],
        "roles": [
            {"code": r.role_code, "name": r.name}
            for r in Role.objects.filter(**scope).order_by("role_code")
        ],
        "persons": [
            {"public_id": p.public_id, "status": p.status,
             "linked_actor": p.linked_actor.public_id if p.linked_actor else ""}
            for p in Person.objects.filter(**scope).select_related("linked_actor")
            .order_by("created_at")
        ],
        "care": [
            {"public_id": c.public_id, "actor": c.actor.public_id, "person": c.person.public_id,
             "basis": c.basis, "status": c.status, "contested": c.contested}
            for c in CareRelationship.objects.filter(**scope).select_related("actor", "person")
            .order_by("created_at")
        ],
        "proxies": [
            {"public_id": g.public_id, "delegate": g.delegate.public_id,
             "person": g.person.public_id, "type": g.relationship_type, "status": g.status}
            for g in ProxyGrant.objects.filter(**scope).select_related("delegate", "person")
            .order_by("created_at")
        ],
    }


def role_info(role_code: str) -> dict[str, Any] | None:
    """The name, workspace and prohibitions the specification gives a role, or None."""
    row = next((r for r in DEFAULT_ROLES if r[0] == role_code), None)
    if row is None:
        return None
    return {"code": row[0], "name": row[1], "workspace": row[2], "prohibitions": list(row[3])}


def context_for(tenant_public_id: str) -> CellContext:
    """The cell and tenant context for a tenant's public id. For trusted code only (dev
    console, jobs): a real request gets its context from the login token."""
    tenant = Tenant.objects.filter(
        public_id=tenant_public_id, cell_id=settings.ZOIKO_CELL_ID
    ).first()
    if tenant is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return build_context(tenant.id)


def tenant_public_id(tenant_id: Any) -> str:
    """The public id of a tenant (it is not secret: it appears in partner key ids)."""
    tenant = Tenant.objects.filter(id=tenant_id, cell_id=settings.ZOIKO_CELL_ID).first()
    if tenant is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return tenant.public_id


MAX_RESPONSE_TARGET_HOURS = 168       # a week


def business_hours_of(organization_public_id: str) -> dict[str, Any] | None:
    """This clinic's working days and opening times, or None when it has not set any (then
    deadlines count every hour). Plain data: see foundation/business_time.py."""
    ctx = require_context()
    own = Organization.objects.filter(
        public_id=organization_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).values_list("business_hours", flat=True).first()
    return dict(own) if own else None


def set_business_hours(
    organization_public_id: str, spec: Any, *, by: str
) -> dict[str, Any] | None:
    """Set this clinic's working days and opening times, or None to go back to counting every
    hour. The days, times and holidays are checked and stored in their plain form. A journey
    that is already running keeps the hours it started with. Returns what is now in force."""
    from foundation.business_time import BusinessHours, BusinessHoursError

    clean: dict[str, Any] | None = None
    if spec is not None:
        try:
            clean = BusinessHours.from_spec(spec).spec
        except BusinessHoursError as problem:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[str(problem)]) from None
    with transaction.atomic():
        org = _own(Organization, organization_public_id)
        org.business_hours = clean
        org.entity_version += 1
        org.save(update_fields=["business_hours", "entity_version", "updated_at"])
        _audit(by, "organization.set_business_hours", "organization", org.public_id,
               set=int(clean is not None))
    return business_hours_of(organization_public_id)


_QUIET_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def clinic_quiet_hours_of(organization_public_id: str) -> dict[str, str] | None:
    """The hours this clinic keeps routine reminders quiet, {"start", "end"} on the clinic's own
    clock, or None when it sets none (GHE-16 TC30)."""
    ctx = require_context()
    own = Organization.objects.filter(
        public_id=organization_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).values_list("quiet_hours", flat=True).first()
    return dict(own) if own else None


def set_clinic_quiet_hours(
    organization_public_id: str, spec: Any, *, by: str
) -> dict[str, str] | None:
    """Set this clinic's quiet hours ({"start": "21:00", "end": "08:00"}, which may cross
    midnight) or None to clear them. Audited. Returns what is now in force."""
    clean: dict[str, str] | None = None
    if spec is not None:
        if (not isinstance(spec, dict) or set(spec) != {"start", "end"}
                or not all(isinstance(v, str) and _QUIET_TIME.match(v) for v in spec.values())):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["quiet_hours"])
        if spec["start"] == spec["end"]:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["quiet_hours"])
        clean = {"start": spec["start"], "end": spec["end"]}
    with transaction.atomic():
        org = _own(Organization, organization_public_id)
        org.quiet_hours = clean
        org.entity_version += 1
        org.save(update_fields=["quiet_hours", "entity_version", "updated_at"])
        _audit(by, "organization.set_quiet_hours", "organization", org.public_id,
               set=int(clean is not None))
    return clinic_quiet_hours_of(organization_public_id)


URGENT_CHANNELS = ("email", "text", "push")


def urgent_channels_of(organization_public_id: str) -> list[str]:
    """The channels this clinic approves for an urgent alert to its doctors, in a fixed order. All
    of them until the clinic chooses (GHE-13 T-59, DEV-730)."""
    ctx = require_context()
    own = Organization.objects.filter(
        public_id=organization_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).values_list("urgent_channels", flat=True).first()
    chosen = set(own) if own else set(URGENT_CHANNELS)
    return [c for c in URGENT_CHANNELS if c in chosen]


def set_urgent_channels(organization_public_id: str, channels: Any, *, by: str) -> list[str]:
    """Choose the channels an urgent alert may use for this clinic's doctors (the clinic
    administrator). Each must be one of email, text or push, and email or text must stay on, since a
    push is never confirmed as seen. Audited. Returns what is now in force."""
    if (not isinstance(channels, list) or not channels
            or not all(isinstance(c, str) and c in URGENT_CHANNELS for c in channels)):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["channels"])
    chosen = set(channels)
    if not chosen & {"email", "text"}:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["channels"])
    clean = [c for c in URGENT_CHANNELS if c in chosen]
    with transaction.atomic():
        org = _own(Organization, organization_public_id)
        org.urgent_channels = None if len(clean) == len(URGENT_CHANNELS) else clean
        org.entity_version += 1
        org.save(update_fields=["urgent_channels", "entity_version", "updated_at"])
        _audit(by, "organization.set_urgent_channels", "organization", org.public_id,
               channels=",".join(clean))
    return urgent_channels_of(organization_public_id)


def urgent_channels_for_actor(actor_public_id: str) -> frozenset[str]:
    """The urgent channels allowed for a doctor: what any clinic they hold a role at approves (a
    channel one of their clinics approves is used), or all of them when they hold none here."""
    try:
        orgs = {org for _role, org in active_roles(actor_public_id)}
    except ZoikoError:
        orgs = set()
    if not orgs:
        return frozenset(URGENT_CHANNELS)
    allowed: set[str] = set()
    for org in sorted(orgs):
        allowed |= set(urgent_channels_of(org))
    return frozenset(allowed)


def response_target_hours(organization_public_id: str) -> int:
    """How many hours this clinic aims to answer within: its own choice, or the service default."""
    ctx = require_context()
    own = Organization.objects.filter(
        public_id=organization_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).values_list("response_target_hours", flat=True).first()
    return int(own or settings.RESPONSE_TARGET_HOURS)


def set_response_target(organization_public_id: str, hours: int | None, *, by: str) -> int:
    """Set this clinic's response target (1 to 168 hours), or None to use the service default.
    Returns the target now in force."""
    if hours is not None and (
            isinstance(hours, bool) or not isinstance(hours, int)
            or not 1 <= hours <= MAX_RESPONSE_TARGET_HOURS):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["hours"])
    with transaction.atomic():
        org = _own(Organization, organization_public_id)
        org.response_target_hours = hours
        org.entity_version += 1
        org.save(update_fields=["response_target_hours", "entity_version", "updated_at"])
        _audit(by, "organization.set_response_target", "organization", org.public_id,
               hours=hours if hours is not None else 0)
    return response_target_hours(organization_public_id)


def region_of(organization_public_id: str) -> str:
    ctx = require_context()
    return str(Organization.objects.filter(
        public_id=organization_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).values_list("region", flat=True).first() or "")


def nation_of(organization_public_id: str) -> str:
    """The site's UK nation code (DEV-641), or "" when not set."""
    ctx = require_context()
    return str(Organization.objects.filter(
        public_id=organization_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).values_list("nation", flat=True).first() or "")


def set_nation(organization_public_id: str, nation: Any, *, by: str) -> str:
    """The UK nation this site is in, from the fixed list (DEV-641). "" clears it."""
    from .models import Nation

    if nation not in ("", *Nation.values):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["nation"])
    with transaction.atomic():
        org = _own(Organization, organization_public_id)
        org.nation = nation
        org.entity_version += 1
        org.save(update_fields=["nation", "entity_version", "updated_at"])
        _audit(by, "organization.set_nation", "organization", org.public_id)
    return str(nation)


def set_region(organization_public_id: str, region: Any, *, by: str) -> str:
    """The region this site serves, in the clinic's own words (DEV-368). "" clears it."""
    if not isinstance(region, str) or len(region.strip()) > 60 or any(
            ord(c) < 32 for c in region):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["region"])
    words = " ".join(region.split())
    with transaction.atomic():
        org = _own(Organization, organization_public_id)
        org.region = words
        org.entity_version += 1
        org.save(update_fields=["region", "entity_version", "updated_at"])
        _audit(by, "organization.set_region", "organization", org.public_id)
    return words


def site_setup() -> dict[str, int]:
    """How many active sites this customer has, and how many lack a region or opening hours
    (DEV-376). Counts only."""
    ctx = require_context()
    sites = Organization.objects.filter(status=Status.ACTIVE, cell_id=ctx.cell_id,
                                        tenant_id=ctx.tenant_id)
    return {"sites": sites.count(), "without_region": sites.filter(region="").count(),
            "without_hours": sites.filter(business_hours__isnull=True).count()}


def role_counts_outside(allowed: frozenset[str]) -> int:
    """Roles in force here that the customer's kind should not give (DEV-374, DEV-376)."""
    ctx = require_context()
    return RoleAssignment.objects.filter(
        status=Status.ACTIVE, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).exclude(role__role_code__in=allowed).count()


URGENT_CONTACT_STALE_DAYS = 30


def urgent_contact_of(organization_public_id: str, clock: Clock | None = None
                      ) -> dict[str, Any]:
    """The clinic's urgent contact and whether it was confirmed in the last 30 days (DEV-381)."""
    ctx = require_context()
    org = Organization.objects.filter(public_id=organization_public_id, cell_id=ctx.cell_id,
                                      tenant_id=ctx.tenant_id).first()
    if org is None:
        return {"contact": "", "confirmed_at": None, "stale": True}
    at = org.urgent_contact_confirmed_at
    stale = (not org.urgent_contact or at is None
             or at < utc_now(clock) - dt.timedelta(days=URGENT_CONTACT_STALE_DAYS))
    return {"contact": org.urgent_contact, "confirmed_at": at.isoformat() if at else None,
            "stale": stale}


def confirm_urgent_contact(organization_public_id: str, contact: Any, *, by: str) -> dict[str, Any]:
    """An administrator sets the urgent contact, or confirms it is still right (DEV-381)."""
    if not isinstance(contact, str) or not 3 <= len(contact.strip()) <= 80:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["urgent_contact"])
    with transaction.atomic():
        org = _own(Organization, organization_public_id)
        org.urgent_contact = " ".join(contact.split())
        org.urgent_contact_confirmed_at = utc_now()
        org.entity_version += 1
        org.save(update_fields=["urgent_contact", "urgent_contact_confirmed_at",
                                "entity_version", "updated_at"])
        _audit(by, "organization.confirm_urgent_contact", "organization", org.public_id)
    return urgent_contact_of(organization_public_id)


def patients_by_region() -> list[dict[str, Any]]:
    """How many patients each site of this customer is connected to, grouped by the region each
    site gave (DEV-368). Counts only. A patient connected to two sites counts at both; the region
    total counts them once."""
    from django.db.models import Count

    from .models import PersonSite

    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    sites = list(Organization.objects.filter(status=Status.ACTIVE, **scope)
                 .values_list("public_id", "name", "region").order_by("name"))
    counts = dict(PersonSite.objects.filter(**scope).values("organization_ref")
                  .annotate(n=Count("person", distinct=True))
                  .values_list("organization_ref", "n"))
    grouped: dict[str, list[tuple[str, str]]] = {}
    for ref, name, region in sites:
        grouped.setdefault(region or "", []).append((ref, name))
    out = []
    for region in sorted(grouped, key=lambda r: (r == "", r.lower())):
        refs = [ref for ref, _ in grouped[region]]
        total = (PersonSite.objects.filter(organization_ref__in=refs, **scope)
                 .values("person").distinct().count())
        out.append({"region": region, "patients": total,
                    "sites": [{"name": name, "patients": counts.get(ref, 0)}
                              for ref, name in grouped[region]]})
    return out


def booking_system_of(organization_public_id: str) -> str:
    """The partner connector that confirms this clinic's bookings, or "" (the clinic confirms)."""
    ctx = require_context()
    return str(Organization.objects.filter(
        public_id=organization_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).values_list("booking_system", flat=True).first() or "")


_SYSTEM_NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,31}$")


def set_booking_system(organization_public_id: str, system: str, *, by: str) -> str:
    """Choose which partner connector confirms this clinic's bookings ("" goes back to the clinic
    confirming by hand). The caller checks the name is a connector that exists."""
    if not isinstance(system, str) or (system and not _SYSTEM_NAME.match(system)):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["system"])
    with transaction.atomic():
        org = _own(Organization, organization_public_id)
        org.booking_system = system
        org.entity_version += 1
        org.save(update_fields=["booking_system", "entity_version", "updated_at"])
        _audit(by, "organization.set_booking_system", "organization", org.public_id)
    return system


def get_organization(public_id: str) -> dict[str, str] | None:
    """An organization of the bound tenant as a plain dict, or None. For other modules."""
    ctx = require_context()
    org = Organization.objects.filter(
        public_id=public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).first()
    if org is None:
        return None
    return {"public_id": org.public_id, "name": org.name, "status": org.status}


def organization_names() -> dict[str, str]:
    """public_id -> name for every organization of the bound tenant."""
    ctx = require_context()
    rows = Organization.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
    return {o.public_id: o.name for o in rows}


def set_self_registration(enabled: bool, *, by: str) -> None:
    """Let patients create their own account in this tenant (or stop them)."""
    ctx = require_context()
    with transaction.atomic():
        Tenant.objects.filter(id=ctx.tenant_id, cell_id=ctx.cell_id).update(
            self_registration=enabled)
        _audit(by, "tenant.self_registration", "tenant", str(ctx.tenant_id)[:36],
               enabled=int(enabled))


def set_country(country: str, *, by: str) -> None:
    """Record which country this customer operates in (empty clears it)."""
    ctx = require_context()
    with transaction.atomic():
        Tenant.objects.filter(id=ctx.tenant_id, cell_id=ctx.cell_id).update(country=country)
        _audit(by, "tenant.country", "tenant", str(ctx.tenant_id)[:36], set=int(bool(country)))


def tenant_country(tenant_id: Any) -> str:
    """The country recorded for a tenant, or empty."""
    tenant = Tenant.objects.filter(id=tenant_id, cell_id=settings.ZOIKO_CELL_ID).first()
    return tenant.country if tenant else ""


def is_clinician_at(actor_public_id: str, organization_public_id: str) -> bool:
    """Is this an ACTIVE login holding an active doctor role (R03) at this organization?"""
    return any(
        role == "R03" and org == organization_public_id
        for role, org in _roles_if_active(actor_public_id)
    )


def _roles_if_active(actor_public_id: str) -> list[tuple[str, str]]:
    try:
        return active_roles(actor_public_id)
    except ZoikoError:
        return []
