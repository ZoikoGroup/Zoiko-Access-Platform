"""Patients, who treats them, and who may act for them.

These facts feed the access decision. Every function that changes something writes an audit
event in the same transaction. Questions return False on anything unknown, ended, expired,
contested or suspended: a link must be provably real right now.
"""
from __future__ import annotations

import datetime as dt

from django.db import IntegrityError, transaction
from django.db.models import Q

from foundation import mail, push
from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.outbox import emit
from foundation.request_context import get_acting_for
from foundation.timeutil import Clock, utc_now

from .models import (
    PENDING_STATES,
    Actor,
    ActorType,
    CareBasis,
    CareRelationship,
    Credential,
    Person,
    PersonSite,
    ProxyGrant,
    ProxyStatus,
    Status,
)
from .services import _audit, _aware, _own, active_roles

# Roles that may be given a care relationship with a patient (R03 clinician, R09 home care).
CARE_ROLES = frozenset({"R03", "R09"})


def create_person(*, preferred_language: str = "", by: str = "system") -> Person:
    with transaction.atomic():
        person = Person.objects.create(preferred_language=preferred_language[:16])
        _audit(by, "person.create", "person", person.public_id)
        return person


def link_person_to_actor(person_public_id: str, actor_public_id: str, *, by: str) -> Person:
    """Connect a patient to the login they use. One login per patient, one patient per login."""
    with transaction.atomic():
        person = _own(Person, person_public_id)
        actor = _own(Actor, actor_public_id)
        if actor.actor_type != ActorType.PATIENT or actor.status != Status.ACTIVE:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["actor"])
        if person.linked_actor_id is not None:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        person.linked_actor = actor
        person.entity_version += 1
        try:
            with transaction.atomic():
                person.save(update_fields=["linked_actor", "entity_version", "updated_at"])
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None  # actor already has a person
        _audit(by, "person.link_actor", "person", person.public_id, actor=actor.public_id)
        return person


def _in_window(queryset, at: dt.datetime, start: str, end: str):
    return queryset.filter(**{f"{start}__lte": at}).filter(
        Q(**{f"{end}__isnull": True}) | Q(**{f"{end}__gt": at})
    )


# ------------------------------------------------------------------ care relationships
def _care_sites(actor_public_id: str, at: dt.datetime) -> set[str]:
    """The sites where this login holds a care role right now."""
    return {org for role, org in active_roles(actor_public_id, at=at) if role in CARE_ROLES}


def _site_holds(link: CareRelationship, held: dict[str, set[str]], at: dt.datetime) -> bool:
    """A link tied to a site counts only while the clinician still holds a care role there
    (a doctor who moves away or loses the role keeps no access). An untied link always counts."""
    if not link.organization_ref:
        return True
    who = link.actor.public_id
    if who not in held:
        held[who] = _care_sites(who, at)
    return link.organization_ref in held[who]


def start_care_relationship(
    *,
    actor_public_id: str,
    person_public_id: str,
    basis: CareBasis,
    valid_until: dt.datetime | None = None,
    organization_ref: str = "",
    by: str,
    clock: Clock | None = None,
) -> CareRelationship:
    """A clinician gets a care reason for one patient. They must already hold a care role."""
    now = utc_now(clock)
    if valid_until is not None and _aware(valid_until, "valid_until") <= now:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["valid_until"])
    with transaction.atomic():
        actor = _own(Actor, actor_public_id)
        person = _own(Person, person_public_id)
        if actor.status != Status.ACTIVE or person.status != Status.ACTIVE:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if not CARE_ROLES & {role for role, _ in active_roles(actor_public_id, at=now)}:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        link = CareRelationship.objects.create(
            actor=actor, person=person, basis=basis, valid_from=now, valid_until=valid_until,
            organization_ref=organization_ref,
        )
        if organization_ref:
            link_person_to_site(person_public_id, organization_ref, "care")
        _audit(by, "care.start", "care_relationship", link.public_id,
               actor=actor.public_id, person=person.public_id, basis=basis,
               site=organization_ref)
        return link


def ensure_care_relationship(
    *,
    actor_public_id: str,
    person_public_id: str,
    basis: CareBasis,
    valid_until: dt.datetime | None = None,
    organization_ref: str = "",
    by: str,
    clock: Clock | None = None,
) -> CareRelationship:
    """Give a clinician a care reason for a patient, unless an active one already exists (then
    it is kept, and its end date is extended if the new one is later)."""
    now = utc_now(clock)
    with transaction.atomic():
        actor = _own(Actor, actor_public_id)
        person = _own(Person, person_public_id)
        existing = _in_window(
            CareRelationship.objects.filter(
                actor=actor, person=person, status=Status.ACTIVE, contested=False,
                organization_ref=organization_ref),
            now, "valid_from", "valid_until",
        ).first()
        if existing is None:
            return start_care_relationship(
                actor_public_id=actor_public_id, person_public_id=person_public_id,
                basis=basis, valid_until=valid_until, organization_ref=organization_ref,
                by=by, clock=clock)
        if (valid_until is not None and existing.valid_until is not None
                and valid_until > existing.valid_until):
            existing.valid_until = valid_until
            existing.entity_version += 1
            existing.save(update_fields=["valid_until", "entity_version", "updated_at"])
        return existing


def care_patients(actor_public_id: str, *, at: dt.datetime | None = None) -> list[dict[str, str]]:
    """The patients this clinician has an active, uncontested care relationship with."""
    when = utc_now() if at is None else _aware(at, "at")
    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    rows = _in_window(
        CareRelationship.objects.filter(
            actor__public_id=actor_public_id, actor__status=Status.ACTIVE,
            person__status=Status.ACTIVE, status=Status.ACTIVE, contested=False, **scope),
        when, "valid_from", "valid_until",
    ).select_related("person", "actor").order_by("created_at")
    held: dict[str, set[str]] = {}
    return [
        {"person_ref": r.person.public_id, "basis": r.basis, "since": r.valid_from.isoformat()}
        for r in rows if _site_holds(r, held, when)
    ]


def verified_login_email_of_person(person_public_id: str) -> tuple[str, str] | None:
    """(login public id, confirmed email address) of the login that IS this patient, or None if
    the person has no login of their own, no address, or has not confirmed it. A guardian's login
    is deliberately not used: only the patient is emailed about their own care."""
    ctx = require_context()
    cred = Credential.objects.select_related("actor").filter(
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id, actor__status=Status.ACTIVE,
        actor__person__public_id=person_public_id, email__gt="",
        email_verified_at__isnull=False).first()
    return (cred.actor.public_id, cred.email) if cred else None


def preferred_language(*, actor: Actor | None = None, person_public_id: str = "") -> str:
    """The language the patient chose for messages ("" when none, or when the login is not a
    patient's own: staff are written to in English for now). DEV-408."""
    ctx = require_context()
    rows = Person.objects.filter(cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
    if actor is not None:
        rows = rows.filter(linked_actor=actor)
    elif person_public_id:
        rows = rows.filter(public_id=person_public_id)
    else:
        return ""
    return rows.values_list("preferred_language", flat=True).first() or ""
GUARDIAN_EMAIL_RELATIONSHIPS = ("parent", "guardian")
GUARDIAN_EMAIL_SCOPE = "appointments"


def _guardian_grants(person_public_id: str, at: dt.datetime | None) -> list[ProxyGrant]:
    """Each parent's or guardian's grant that may be told about this patient's appointments: active,
    approved, in date, and still including the "appointments" scope (the patient can narrow it). A
    grant that is suspended, ended, waiting for an age review, or for any other kind of carer is
    never used."""
    when = utc_now() if at is None else _aware(at, "at")
    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    grants = _in_window(
        ProxyGrant.objects.select_related("delegate").filter(
            person__public_id=person_public_id, person__status=Status.ACTIVE,
            status=ProxyStatus.ACTIVE, delegate__status=Status.ACTIVE,
            relationship_type__in=GUARDIAN_EMAIL_RELATIONSHIPS, review_reason="", **scope),
        when, "valid_from", "valid_until")
    return [g for g in grants if GUARDIAN_EMAIL_SCOPE in (g.rights or [])]


def guardian_logins(
    person_public_id: str, *, at: dt.datetime | None = None
) -> list[tuple[str, str]]:
    """(login public id, grant public id) of each parent or guardian who may be told about this
    patient's appointments (the grants above), whether or not they have an email address: for a
    push (A11), where the guardian turning push on for a device is their own choice. The grant is
    what the push rests on (AT-17). The caller has checked the patient's own consent."""
    return [(g.delegate.public_id, g.public_id) for g in _guardian_grants(person_public_id, at)]


def guardian_email_targets(
    person_public_id: str, *, at: dt.datetime | None = None
) -> list[tuple[str, str, str]]:
    """(login public id, confirmed email address, grant public id) of each parent or guardian who
    may be told about this patient's appointments (the grants above) and has a confirmed address.
    The grant is what the email rests on (AT-17). The caller has checked the patient's own
    consent."""
    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    out: list[tuple[str, str, str]] = []
    for grant in _guardian_grants(person_public_id, at):
        cred = Credential.objects.filter(
            actor=grant.delegate, email__gt="", email_verified_at__isnull=False, **scope).first()
        if cred is not None:
            out.append((grant.delegate.public_id, cred.email, grant.public_id))
    return out


def care_team_of(person_public_id: str, *, at: dt.datetime | None = None) -> list[dict[str, str]]:
    """The people treating this patient right now: active, uncontested care relationships. The
    caller has already been allowed to read this patient."""
    when = utc_now() if at is None else _aware(at, "at")
    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    rows = _in_window(
        CareRelationship.objects.filter(
            person__public_id=person_public_id, person__status=Status.ACTIVE,
            actor__status=Status.ACTIVE, status=Status.ACTIVE, contested=False, **scope),
        when, "valid_from", "valid_until",
    ).select_related("actor").order_by("created_at")
    held: dict[str, set[str]] = {}
    return [
        {"actor_ref": r.actor.public_id, "basis": r.basis, "since": r.valid_from.isoformat(),
         "until": r.valid_until.isoformat() if r.valid_until else ""}
        for r in rows if _site_holds(r, held, when)
    ]


def end_care_relationship(
    link_public_id: str, *, by: str, clock: Clock | None = None
) -> CareRelationship:
    with transaction.atomic():
        link = _own(CareRelationship, link_public_id)
        if link.status == Status.ENDED:
            return link
        link.status = Status.ENDED
        link.valid_until = utc_now(clock)
        link.entity_version += 1
        link.save(update_fields=["status", "valid_until", "entity_version", "updated_at"])
        _audit(by, "care.end", "care_relationship", link.public_id)
        return link


def end_care_links(
    *, actor_public_id: str, person_public_id: str, basis: CareBasis, organization_ref: str,
    by: str, clock: Clock | None = None,
) -> int:
    """End the active links of this basis between this clinician and patient at this site
    (for example the ones a referral made, once it is decided). Returns how many were ended."""
    now = utc_now(clock)
    ctx = require_context()
    ended = 0
    with transaction.atomic():
        links = CareRelationship.objects.filter(
            actor__public_id=actor_public_id, person__public_id=person_public_id, basis=basis,
            organization_ref=organization_ref, status=Status.ACTIVE,
            cell_id=ctx.cell_id, tenant_id=ctx.tenant_id)
        for link in links:
            link.status = Status.ENDED
            link.valid_until = now
            link.entity_version += 1
            link.save(update_fields=["status", "valid_until", "entity_version", "updated_at"])
            _audit(by, "care.end", "care_relationship", link.public_id)
            ended += 1
    return ended


def set_care_contested(link_public_id: str, contested: bool, *, by: str) -> CareRelationship:
    """Flag a link as disputed (for example by the patient). A contested link grants nothing."""
    with transaction.atomic():
        link = _own(CareRelationship, link_public_id)
        link.contested = contested
        link.entity_version += 1
        link.save(update_fields=["contested", "entity_version", "updated_at"])
        _audit(by, "care.contest" if contested else "care.uncontest",
               "care_relationship", link.public_id)
        return link


# ------------------------------------------------------------------ proxy grants
# What a guardian can be allowed to do. "records" (diagnostics, medication, billing) is NOT here:
# the specification blocks it until market rules and evidence exist (DEV-110). "notes" lets a
# guardian read a child's consultation notes, only while the child is under 16 (DEV-324).
PROXY_SCOPES = ("appointments", "messages", "referrals", "insurance", "notes")


def propose_proxy_grant(
    *, delegate_public_id: str, person_public_id: str, relationship_type: str, by: str
) -> ProxyGrant:
    if not relationship_type.strip():
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["relationship_type"])
    with transaction.atomic():
        delegate = _own(Actor, delegate_public_id)
        person = _own(Person, person_public_id)
        if delegate.status != Status.ACTIVE or person.status != Status.ACTIVE:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if delegate.actor_type == ActorType.WORKLOAD:   # a machine is nobody's guardian (DEV-673)
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["workload"])
        if person.linked_actor_id == delegate.pk:  # you do not need a proxy for yourself
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["delegate"])
        grant = ProxyGrant.objects.create(
            delegate=delegate, person=person, relationship_type=relationship_type.strip()[:32]
        )
        _audit(by, "proxy.propose", "proxy_grant", grant.public_id,
               delegate=delegate.public_id, person=person.public_id)
        return grant


def approve_proxy_grant(
    grant_public_id: str,
    approver_public_id: str,
    *,
    valid_until: dt.datetime | None = None,
    rights: list[str] | None = None,
    proof_kind: str = "",
    proof_ref: str = "",
    clock: Clock | None = None,
) -> ProxyGrant:
    """Someone other than the delegate approves. Only then does the grant count. `rights` lists
    what the delegate may do (None = every scope in PROXY_SCOPES, for trusted internal callers;
    the staff screen always chooses explicitly)."""
    now = utc_now(clock)
    chosen = list(PROXY_SCOPES) if rights is None else sorted(set(rights))
    if not chosen or not set(chosen) <= set(PROXY_SCOPES):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["scopes"])
    if valid_until is not None and _aware(valid_until, "valid_until") <= now:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["valid_until"])
    with transaction.atomic():
        grant = _own(ProxyGrant, grant_public_id)
        approver = _own(Actor, approver_public_id)
        if grant.status not in PENDING_STATES:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if approver.pk == grant.delegate_id or approver.status != Status.ACTIVE:
            raise ZoikoError(ErrorCode.POLICY_DENIED)
        if ActorType.WORKLOAD in (approver.actor_type, grant.delegate.actor_type):  # DEV-673
            raise ZoikoError(ErrorCode.POLICY_DENIED, fields=["workload"])
        grant.status = ProxyStatus.ACTIVE
        grant.approved_by = approver
        grant.valid_from = now
        grant.valid_until = valid_until
        grant.rights = chosen
        grant.proof_kind, grant.proof_ref = proof_kind, proof_ref
        grant.entity_version += 1
        grant.save(update_fields=[
            "status", "approved_by", "valid_from", "valid_until", "rights", "proof_kind",
            "proof_ref", "entity_version", "updated_at"])
        _audit(approver.public_id, "proxy.approve", "proxy_grant", grant.public_id)
        return grant


def revoke_proxy_grant(
    grant_public_id: str, *, by: str, clock: Clock | None = None
) -> ProxyGrant:
    """From now on only; the history stays. Repeating it changes nothing."""
    with transaction.atomic():
        grant = _own(ProxyGrant, grant_public_id)
        if grant.status in (ProxyStatus.REVOKED, ProxyStatus.REJECTED):
            return grant
        was_in_use = grant.status in (ProxyStatus.ACTIVE, ProxyStatus.SUSPENDED)
        grant.status = ProxyStatus.REVOKED
        grant.valid_until = utc_now(clock)
        grant.entity_version += 1
        grant.save(update_fields=["status", "valid_until", "entity_version", "updated_at"])
        _audit(by, "proxy.revoke", "proxy_grant", grant.public_id)
        if was_in_use:     # a request that was never active ceased to authorize nothing
            _announce_ceased(grant)
            withdraw_messages(grant, by=by)
        return grant


def withdraw_messages(grant: ProxyGrant, *, by: str) -> int:
    """GHE-06 AT-17 (DEV-666): what was queued for a guardian on the strength of this access and
    has not gone yet (an update email or push waiting out their quiet hours) is withdrawn in the
    same transaction that ends, suspends or narrows the access. Audited with the count only.
    Returns how many."""
    withdrawn = mail.withdraw_for_grant(grant.public_id) + push.withdraw_for_grant(grant.public_id)
    if withdrawn:
        _audit(by, "proxy.messages_withdrawn", "proxy_grant", grant.public_id, count=withdrawn)
    return withdrawn


def _announce_ceased(grant: ProxyGrant) -> None:
    """Downstream consumers re-check on delivery (GHE-06). Only references: no patient identity."""
    emit(event_type="delegation.revoked.v1", aggregate_type="delegation",
         aggregate_ref=grant.public_id,
         payload={"grant_ref": grant.public_id, "delegate_ref": grant.delegate.public_id})


def suspend_proxy_grant(grant_public_id: str, *, by: str, reason: str) -> ProxyGrant:
    """Stop a guardian's access for now (for example on a safeguarding concern); the clinic can
    resume it. A suspended grant authorizes nothing."""
    with transaction.atomic():
        grant = _own(ProxyGrant, grant_public_id)
        if grant.status != ProxyStatus.ACTIVE:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        grant.status = ProxyStatus.SUSPENDED
        grant.entity_version += 1
        grant.save(update_fields=["status", "entity_version", "updated_at"])
        _audit(by, "proxy.suspend", "proxy_grant", grant.public_id, reason=reason)
        _announce_ceased(grant)
        withdraw_messages(grant, by=by)
        return grant


def resume_proxy_grant(
    grant_public_id: str, *, by: str, clock: Clock | None = None
) -> ProxyGrant:
    """Give a suspended guardian their access back, unless it has run out in the meantime."""
    with transaction.atomic():
        grant = _own(ProxyGrant, grant_public_id)
        if grant.status != ProxyStatus.SUSPENDED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if grant.valid_until is not None and grant.valid_until <= utc_now(clock):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        grant.status = ProxyStatus.ACTIVE
        grant.entity_version += 1
        grant.save(update_fields=["status", "entity_version", "updated_at"])
        _audit(by, "proxy.resume", "proxy_grant", grant.public_id)
        return grant


# ------------------------------------------------------------------ patient and clinic site
SITE_REASONS = frozenset({"booking", "referral", "waitlist", "message", "care", "family", "rights"})


def link_person_to_site(person_public_id: str, organization_ref: str, reason: str) -> None:
    """Record that this patient is connected to this clinic site. Safe to repeat. A patient who
    cannot be found is ignored: the caller's own work must not fail because of this note."""
    if reason not in SITE_REASONS or not organization_ref:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["site"])
    ctx = require_context()
    person = Person.objects.filter(
        public_id=person_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).first()
    if person is None:
        return
    try:
        with transaction.atomic():
            PersonSite.objects.get_or_create(
                person=person, organization_ref=organization_ref, defaults={"reason": reason})
    except IntegrityError:
        return      # someone else just recorded the same link


def person_at_site(person_public_id: str, organization_ref: str) -> bool:
    """Is this patient connected to this clinic site?"""
    ctx = require_context()
    return PersonSite.objects.filter(
        person__public_id=person_public_id, organization_ref=organization_ref,
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id).exists()


def people_at_site(person_refs: list[str], organization_ref: str) -> set[str]:
    """Which of these patients are connected to this clinic site: `person_at_site` for many at
    once, the same rule (DEV-107; DEV-368)."""
    if not person_refs or not organization_ref:
        return set()
    ctx = require_context()
    return set(PersonSite.objects.filter(
        person__public_id__in=person_refs, organization_ref=organization_ref,
        cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
    ).values_list("person__public_id", flat=True))


# ------------------------------------------------------------------ the question policy asks
def relationship_verified(
    *, actor_public_id: str, condition: str, subject_ref: str, at: dt.datetime | None = None,
    site: str = "", scope: str = "",
) -> bool:
    """Is the OWN / REL / PROXY link between this actor and this patient real right now?"""
    return subject_ref in relationships_verified(
        actor_public_id=actor_public_id, condition=condition, subject_refs=[subject_ref], at=at,
        site=site, scope=scope)


def relationships_verified(
    *, actor_public_id: str, condition: str, subject_refs: list[str],
    at: dt.datetime | None = None, site: str = "", scope: str = "",
) -> set[str]:
    """Which of these patients the link is real for, right now: `relationship_verified` for many
    at once, in a fixed number of database queries."""
    when = utc_now() if at is None else _aware(at, "at")
    ctx = require_context()
    tenant = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    actor = Actor.objects.filter(public_id=actor_public_id, status=Status.ACTIVE, **tenant).first()
    if actor is None or not subject_refs:
        return set()
    people = list(Person.objects.filter(
        public_id__in=subject_refs, status=Status.ACTIVE, **tenant))
    if not people:
        return set()
    refs = {p.pk: p.public_id for p in people}
    if condition == "SITE":
        return people_at_site(list(refs.values()), site)
    # A patient or family member acting in ONE person's account (DEV-443) reaches only that
    # person, for reading and for changes alike: the choice narrows, it never widens.
    acting_for = get_acting_for()
    if condition in ("OWN", "PROXY") and acting_for:
        people = [p for p in people if p.public_id == acting_for]
        if not people:
            return set()
    if condition == "OWN":
        return {p.public_id for p in people if p.linked_actor_id == actor.pk}
    if condition == "REL":
        links = _in_window(
            CareRelationship.objects.filter(
                actor=actor, person__in=people, status=Status.ACTIVE, contested=False, **tenant),
            when, "valid_from", "valid_until",
        ).select_related("actor")
        held: dict[str, set[str]] = {}
        return {refs[link.person_id] for link in links if _site_holds(link, held, when)}
    if condition == "PROXY":
        grants = ProxyGrant.objects.filter(
            delegate=actor, person__in=people, status=ProxyStatus.ACTIVE, **tenant)
        if scope:                       # the part of the grant this kind of data needs
            grants = grants.filter(rights__contains=[scope])
        return {refs[pk] for pk in _in_window(grants, when, "valid_from", "valid_until")
                .values_list("person_id", flat=True)}
    return set()


LANGUAGE_NAMES = {"en": "English", "cy": "Cymraeg (Welsh)", "pl": "Polski (Polish)",
                  "pa": "Punjabi", "ur": "Urdu", "bn": "Bangla", "gu": "Gujarati"}


def message_languages() -> list[dict[str, str]]:
    """The languages messages can be sent in now (DEV-408's AVAILABLE), with their names."""
    from foundation.message_locales import AVAILABLE

    return [{"code": c, "name": LANGUAGE_NAMES.get(c, c)} for c in AVAILABLE]


def set_preferred_language(actor_public_id: str, language: object) -> str:
    """A patient chooses the language of their own emails and texts (DEV-410). Only a language
    messages can be sent in now; anything else is refused rather than quietly turned into
    English. Their own record only: a guardian does not choose for the person they act for."""
    from foundation.message_locales import AVAILABLE

    code = (language or "").strip().lower() if isinstance(language, str) else ""
    if code not in AVAILABLE:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["language"])
    ctx = require_context()
    with transaction.atomic():
        person = Person.objects.select_for_update().filter(
            linked_actor__public_id=actor_public_id, status=Status.ACTIVE, cell_id=ctx.cell_id,
            tenant_id=ctx.tenant_id).first()
        if person is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if person.preferred_language != code:
            person.preferred_language = code
            person.entity_version += 1
            person.save(update_fields=["preferred_language", "entity_version", "updated_at"])
            _audit(actor_public_id, "person.language_set", "person", person.public_id)
    return code


def own_login_of_person(person_public_id: str) -> str:
    """The active login that IS this patient (never a guardian's), or "" if they have none. For
    push notifications (A11), which go only to the patient's own devices."""
    ctx = require_context()
    found = Person.objects.filter(
        public_id=person_public_id, cell_id=ctx.cell_id, tenant_id=ctx.tenant_id,
        linked_actor__status=Status.ACTIVE,
    ).values_list("linked_actor__public_id", flat=True).first()
    return found or ""


def own_person_of(actor_public_id: str) -> str:
    """The patient record this login IS (its own, not one it acts for), or "" if none."""
    ctx = require_context()
    found = Person.objects.filter(
        linked_actor__public_id=actor_public_id, status=Status.ACTIVE, cell_id=ctx.cell_id,
        tenant_id=ctx.tenant_id).values_list("public_id", flat=True).first()
    return found or ""


def person_exists(person_public_id: str) -> bool:
    """Is there an active patient record with this id in the bound tenant?"""
    ctx = require_context()
    return Person.objects.filter(
        public_id=person_public_id, status=Status.ACTIVE, cell_id=ctx.cell_id,
        tenant_id=ctx.tenant_id).exists()


def reachable_persons(actor_public_id: str, *, at: dt.datetime | None = None,
                      everyone: bool = False) -> list[str]:
    """Patients this login may act as: their own record plus active proxy grants.

    When the request names whose account the person is acting in (X-Zoiko-Acting-For, DEV-443),
    only that one, and only if it is already reachable: a family member looking at their child's
    account sees and changes only the child's things. `everyone` ignores it (the list to choose
    from)."""
    when = utc_now() if at is None else _aware(at, "at")
    ctx = require_context()
    scope = {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}
    actor = Actor.objects.filter(public_id=actor_public_id, status=Status.ACTIVE, **scope).first()
    if actor is None:
        return []
    found = set(
        Person.objects.filter(linked_actor=actor, status=Status.ACTIVE, **scope)
        .values_list("public_id", flat=True)
    )
    grants = _in_window(
        ProxyGrant.objects.filter(
            delegate=actor, status=ProxyStatus.ACTIVE, person__status=Status.ACTIVE, **scope),
        when, "valid_from", "valid_until",
    ).select_related("person")
    found.update(g.person.public_id for g in grants)
    only = "" if everyone else get_acting_for()
    if only:
        return [only] if only in found else []
    return sorted(found)
