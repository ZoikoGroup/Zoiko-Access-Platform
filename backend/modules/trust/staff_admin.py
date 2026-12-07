"""An organization's administrator manages their own team: invite, suspend, re-invite.

Rules
- Every change needs a policy receipt for `write:staff` at the administrator's organization
  (obtained from policy.authorize, which records refusals).
- Only these roles can be handed out here: doctor, receptionist, administrator. Zoiko's own roles
  (support, safety, integration) and the patient and partner roles can never be granted this way.
- A new person gets NO password from us: they receive an invitation email with a one-time link to
  choose their own. Until then the account has a random password nobody knows.
- An administrator cannot suspend themselves, and can only touch people who hold a role at their
  own organization. Patients and guardians are not "team members" and cannot be reached here.
"""
from __future__ import annotations

import secrets
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.mail import clean_address
from foundation.timeutil import Clock
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy

from .auth import set_password
from .email_flows import send_invitation
from .models import Actor, ActorType, Credential, Organization, RoleAssignment, Status, Tenant
from .services import assign_role, end_assignment, register_actor, set_actor_status

WRITE_STAFF = "write:staff"

# role code -> (what kind of login it is, what we call it in the invitation)
INVITABLE_ROLES: dict[str, tuple[ActorType, str]] = {
    "R03": (ActorType.CLINICIAN, "a doctor"),
    "R04": (ActorType.FACILITY_USER, "a receptionist"),
    "R13": (ActorType.FACILITY_USER, "an administrator"),
}


# The kinds of login a partner, payer or employer organisation can add for itself (TEMPORARY,
# DEV-159): a person can add only colleagues of their own kind. role code -> (login kind, label)
PARTNER_TEAM_ROLES: dict[str, tuple[ActorType, str]] = {
    "R05": (ActorType.FACILITY_USER, "a lab or imaging operator"),
    "R06": (ActorType.FACILITY_USER, "a pharmacy operator"),
    "R07": (ActorType.PAYER_USER, "a payer user"),
    "R08": (ActorType.EMPLOYER_USER, "an employer sponsor"),
    "R09": (ActorType.FACILITY_USER, "a home-care coordinator"),
    "R10": (ActorType.FACILITY_USER, "a partner developer"),
}


def _receipt(decision: policy.Decision, actor_public_id: str, organization_public_id: str) -> None:
    policy.check_receipt(
        decision, actor_public_id=actor_public_id, operation=WRITE_STAFF,
        organization_public_id=organization_public_id, subject_ref=None,
    )


def _org(organization_public_id: str) -> Organization:
    ctx = require_context()
    org = Organization.objects.filter(
        public_id=organization_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
        status=Status.ACTIVE).first()
    if org is None:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["organization"])
    return org


def _member_at(member_public_id: str, org: Organization) -> Actor:
    """A team member = a non-patient actor holding a role at THIS organization. Else NOT_FOUND."""
    ctx = require_context()
    actor = Actor.objects.filter(
        public_id=member_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id
    ).exclude(actor_type__in=(ActorType.PATIENT, ActorType.PROXY)).first()
    if actor is None or not RoleAssignment.objects.filter(
            actor=actor, organization=org, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).exists():
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return actor


# Which roles each kind of customer may give its people (conformance audit item 7, DEV-374).
# TEMPORARY, a proposal for the lead: a clinic has patients, guardians, doctors, receptionists,
# home-care coordinators, integration developers and administrators; a payer, employer or partner
# only its own kind and an administrator; Zoiko's platform only support and safety staff and
# administrators.
ROLES_BY_CUSTOMER_TYPE: dict[str, frozenset[str]] = {
    "provider_org": frozenset({"R01", "R02", "R03", "R04", "R09", "R10", "R13"}),
    "payer": frozenset({"R07", "R10", "R13"}),
    "employer": frozenset({"R08", "R13"}),
    "partner": frozenset({"R05", "R06", "R09", "R10", "R13"}),
    "platform": frozenset({"R11", "R12", "R13"}),
}


def roles_allowed_here() -> frozenset[str]:
    """The roles the bound customer's kind may give (all of them for an unknown kind)."""
    ctx = require_context()
    kind = Tenant.objects.filter(id=ctx.tenant_id).values_list("type", flat=True).first()
    return ROLES_BY_CUSTOMER_TYPE.get(str(kind or ""), frozenset(
        code for codes in ROLES_BY_CUSTOMER_TYPE.values() for code in codes))


def invite_staff(
    *,
    email: str,
    role_code: str,
    organization_public_id: str,
    actor_public_id: str,
    decision: policy.Decision,
    roles: dict[str, tuple[ActorType, str]] | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Add a person to the organization and email them an invitation."""
    _receipt(decision, actor_public_id, organization_public_id)
    table = INVITABLE_ROLES if roles is None else roles
    if role_code not in table:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["role"])
    # An administrator gives only the roles this kind of customer has (DEV-374). A colleague of
    # the inviter's own kind (`invite_colleague`) repeats a role they already hold here.
    if roles is None and role_code not in roles_allowed_here():
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["role"])   # not for this kind of customer
    address = clean_address(email)
    ctx = require_context()
    with transaction.atomic():
        org = _org(organization_public_id)
        if (
            Actor.objects.filter(issuer="local", subject=address, cell_id=ctx.cell_id,
                                 tenant_id=ctx.tenant_id).exists()
            or Credential.objects.filter(login=address, cell_id=ctx.cell_id,
                                         tenant_id=ctx.tenant_id).exists()
        ):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)       # that login is already taken
        kind, label = table[role_code]
        actor = register_actor(actor_type=kind, issuer="local", subject=address,
                               by=actor_public_id)
        assign_role(actor_public_id=actor.public_id, organization_public_id=org.public_id,
                    role_code=role_code, by=actor_public_id, clock=clock)
        # A password nobody knows: the person sets their own from the invitation link.
        set_password(actor.public_id, login=address, password=secrets.token_urlsafe(24),
                     by=actor_public_id, email=address, clock=clock)
        send_invitation(actor.public_id, organization_name=org.name, role_label=label,
                        clock=clock)
        record(actor_ref=actor_public_id, action="staff.invite", object_type="actor",
               object_ref=actor.public_id, outcome=AuditOutcome.ALLOWED,
               details={"role": role_code})
        return {"id": actor.public_id, "login": address, "role": role_code}


def invite_colleague(
    *,
    email: str,
    organization_public_id: str,
    actor_public_id: str,
    decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """A partner, payer or employer user adds a colleague of their own kind (same role)."""
    ctx = require_context()
    mine = [
        code for code in RoleAssignment.objects.filter(
            actor__public_id=actor_public_id, organization__public_id=organization_public_id,
            status=Status.ACTIVE, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
        ).values_list("role__role_code", flat=True) if code in PARTNER_TEAM_ROLES]
    if not mine:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    return invite_staff(
        email=email, role_code=mine[0], organization_public_id=organization_public_id,
        actor_public_id=actor_public_id, decision=decision, roles=PARTNER_TEAM_ROLES, clock=clock)


def set_member_status(
    member_public_id: str,
    status: str,
    *,
    organization_public_id: str,
    actor_public_id: str,
    decision: policy.Decision,
) -> dict[str, Any]:
    """Suspend or restore a team member. Not yourself."""
    _receipt(decision, actor_public_id, organization_public_id)
    if status not in (Status.ACTIVE, Status.SUSPENDED):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["status"])
    if member_public_id == actor_public_id:
        raise ZoikoError(ErrorCode.POLICY_DENIED)               # nobody locks themselves out
    with transaction.atomic():
        member = _member_at(member_public_id, _org(organization_public_id))
        done = set_actor_status(member.public_id, Status(status), by=actor_public_id)
        return {"id": done.public_id, "status": done.status}


def resend_invitation(
    member_public_id: str,
    *,
    organization_public_id: str,
    actor_public_id: str,
    decision: policy.Decision,
    clock: Clock | None = None,
) -> None:
    """Send the invitation again to someone who has not accepted it yet."""
    _receipt(decision, actor_public_id, organization_public_id)
    with transaction.atomic():
        org = _org(organization_public_id)
        member = _member_at(member_public_id, org)
        cred = Credential.objects.filter(actor=member).first()
        if cred is None or not cred.email or cred.email_verified_at is not None:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)    # already accepted: nothing to resend
        role = (
            RoleAssignment.objects.filter(actor=member, organization=org)
            .select_related("role").order_by("-created_at").first()
        )
        label = INVITABLE_ROLES.get(role.role.role_code if role else "", (None, "a team member"))[1]
        send_invitation(member.public_id, organization_name=org.name, role_label=label, clock=clock)


# --- Changing what a team member may do (URL document: /portal/{role}/permissions, DEV-444) ---
# An administrator adds one of the roles this kind of customer has, or ends one. Nobody changes
# their own roles, a doctor's role goes only to a doctor's login, and the organization always keeps
# at least one administrator. Every change is audited; an ended role stays in the history.

ADMIN_ROLE = "R13"


def _active_here(actor: Actor, org: Organization) -> Any:
    return RoleAssignment.objects.filter(actor=actor, organization=org, status=Status.ACTIVE)


def add_member_role(
    member_public_id: str,
    role_code: str,
    *,
    organization_public_id: str,
    actor_public_id: str,
    decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Give a team member one more role at this organization."""
    _receipt(decision, actor_public_id, organization_public_id)
    if role_code not in INVITABLE_ROLES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["role"])
    if role_code not in roles_allowed_here():
        raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["role"])
    if member_public_id == actor_public_id:
        raise ZoikoError(ErrorCode.POLICY_DENIED)               # nobody raises their own access
    with transaction.atomic():
        org = _org(organization_public_id)
        member = _member_at(member_public_id, org)
        kind = INVITABLE_ROLES[role_code][0]
        if role_code != ADMIN_ROLE and member.actor_type != kind:
            # A receptionist's login cannot become a doctor's: a doctor is checked and named as one.
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["role"])
        if _active_here(member, org).filter(role__role_code=role_code).exists():
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)        # they hold it already
        done = assign_role(actor_public_id=member.public_id, organization_public_id=org.public_id,
                           role_code=role_code, by=actor_public_id, clock=clock)
        record(actor_ref=actor_public_id, action="staff.role_added", object_type="actor",
               object_ref=member.public_id, outcome=AuditOutcome.ALLOWED,
               details={"role": role_code, "assignment": done.public_id})
        return {"id": member.public_id, "role": role_code, "assignment": done.public_id}


def end_member_role(
    member_public_id: str,
    role_code: str,
    *,
    reason: str,
    organization_public_id: str,
    actor_public_id: str,
    decision: policy.Decision,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """End one of a team member's roles at this organization. Their other roles stay."""
    _receipt(decision, actor_public_id, organization_public_id)
    why = " ".join(str(reason or "").split())
    if not 3 <= len(why) <= 64:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["reason"])
    if member_public_id == actor_public_id:
        raise ZoikoError(ErrorCode.POLICY_DENIED)               # nobody removes their own access
    with transaction.atomic():
        org = _org(organization_public_id)
        member = _member_at(member_public_id, org)
        held = list(_active_here(member, org).select_related("role"))
        target = next((a for a in held if a.role.role_code == role_code), None)
        if target is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if len(held) == 1:
            # Their only role: suspend the person instead, so nobody is left with a login and
            # no role (which the screens could not explain).
            raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["role"])
        if role_code == ADMIN_ROLE and not RoleAssignment.objects.filter(
                organization=org, status=Status.ACTIVE, role__role_code=ADMIN_ROLE,
                actor__status=Status.ACTIVE).exclude(actor=member).exists():
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["role"])  # the last administrator
        end_assignment(target.public_id, reason=why, by=actor_public_id, clock=clock)
        record(actor_ref=actor_public_id, action="staff.role_ended", object_type="actor",
               object_ref=member.public_id, outcome=AuditOutcome.ALLOWED,
               details={"role": role_code, "assignment": target.public_id})
        return {"id": member.public_id, "role": role_code, "ended": True}
