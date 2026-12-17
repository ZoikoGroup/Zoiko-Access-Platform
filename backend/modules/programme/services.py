"""Employer programme links. Every function runs with the PLATFORM tenant bound; the caller (an API
view) has checked the caller's rights in their own space. An employer never learns who a member is,
which clinic they use or what they used: only totals, computed elsewhere, and only for groups of the
minimum size or more."""

from __future__ import annotations

import datetime as dt
import json
import re
import secrets
from typing import Any

from django.db import IntegrityError, transaction

from foundation import pagination
from foundation.cell_context import require_context
from foundation.crypto import CryptoError, blind_index, decrypt, encrypt
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from .models import (
    CODE_DAYS,
    OPEN_HANDOFF,
    HandoffState,
    LinkState,
    OccupationalHandoff,
    ProgrammeBenefits,
    ProgrammeLink,
)

_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0, O, 1, I or L
_MEMBER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,39}$")
_PERSON = re.compile(r"^[A-Za-z0-9_-]{8,22}$")
_CONTEXT = "programme:code"
_CATEGORY = re.compile(r"^[a-z][a-z0-9_]{1,39}$")       # a catalogue category, e.g. physiotherapy
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _audit(actor: str, action: str, link: ProgrammeLink) -> None:
    record(
        actor_ref=actor,
        action=action,
        object_type="programme_link",
        object_ref=link.public_id,
        outcome=AuditOutcome.ALLOWED,
    )


def _normal(code: Any) -> str:
    if not isinstance(code, str):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    text = re.sub(r"[\s-]", "", code).upper()
    if len(text) != 10 or any(ch not in _ALPHABET for ch in text):
        raise ZoikoError(ErrorCode.NOT_FOUND)  # the same answer as a wrong code
    return text


def _key(code: str) -> str:
    return blind_index(code, tenant_id=require_context().tenant_id, context=_CONTEXT)


def employer_dict(link: ProgrammeLink) -> dict[str, Any]:
    """What the employer sees: its own member reference and where the code stands. Never the
    clinic, the patient or the code."""
    return {
        "id": link.public_id,
        "member_ref": link.member_ref,
        "state": link.state,
        "expires_at": link.expires_at.isoformat(),
        "redeemed_at": link.redeemed_at.isoformat() if link.redeemed_at else None,
    }


def patient_dict(link: ProgrammeLink) -> dict[str, Any]:
    """What the patient sees: which employer they are linked to and since when. Never the
    member reference the employer holds."""
    return {
        "id": link.public_id,
        "employer": link.employer_name,
        "person": link.person_ref,
        "linked_at": link.redeemed_at.isoformat() if link.redeemed_at else None,
    }


def issue(
    *,
    employer_tenant_ref: str,
    employer_name: str,
    member_ref: Any,
    actor_ref: str,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Make a one-time code for one enrolled member. Shown ONCE; only a fingerprint is kept."""
    if not isinstance(member_ref, str) or not _MEMBER.match(member_ref):
        raise _bad("member_ref")
    now = utc_now(clock)
    code = "".join(secrets.choice(_ALPHABET) for _ in range(10))
    with transaction.atomic():
        live = (
            ProgrammeLink.objects.select_for_update()
            .filter(
                employer_tenant_ref=employer_tenant_ref,
                member_ref=member_ref,
                state__in=(LinkState.ISSUED, LinkState.REDEEMED),
                **_scope(),
            )
            .first()
        )
        if live is not None:
            if live.state == LinkState.REDEEMED:
                raise ZoikoError(ErrorCode.CONFLICT_VERSION)  # already linked: revoke first
            live.state = LinkState.REVOKED  # a new code replaces an unused one
            live.entity_version += 1
            live.save(update_fields=["state", "entity_version", "updated_at"])
        try:
            link = ProgrammeLink.objects.create(
                employer_tenant_ref=employer_tenant_ref,
                employer_name=employer_name,
                member_ref=member_ref,
                code_key=_key(code),
                expires_at=now + dt.timedelta(days=CODE_DAYS),
                created_by_ref=actor_ref,
                **_scope(),
            )
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None
        _audit(actor_ref, "programme.code_issued", link)
    return {**employer_dict(link), "code": f"{code[:5]}-{code[5:]}"}


def revoke(*, employer_tenant_ref: str, member_ref: Any, actor_ref: str) -> dict[str, Any]:
    """Cancel an unused code, or end a link; that patient's activity stops counting at once."""
    if not isinstance(member_ref, str) or not _MEMBER.match(member_ref):
        raise _bad("member_ref")
    with transaction.atomic():
        link = (
            ProgrammeLink.objects.select_for_update()
            .filter(
                employer_tenant_ref=employer_tenant_ref,
                member_ref=member_ref,
                state__in=(LinkState.ISSUED, LinkState.REDEEMED),
                **_scope(),
            )
            .first()
        )
        if link is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        link.state = LinkState.REVOKED
        link.entity_version += 1
        link.save(update_fields=["state", "entity_version", "updated_at"])
        _audit(actor_ref, "programme.revoked", link)
        return employer_dict(link)


def list_for_employer(*, employer_tenant_ref: str) -> list[dict[str, Any]]:
    rows = ProgrammeLink.objects.filter(
        employer_tenant_ref=employer_tenant_ref, **_scope()
    ).order_by("-created_at")
    return [employer_dict(r) for r in rows[:500]]


def page_for_employer(
    *, employer_tenant_ref: str, limit: int, cursor: str | None, actor_ref: str
) -> tuple[list[dict[str, Any]], str | None]:
    """One page of the employer's codes, newest first (DEV-320)."""
    found, nxt = pagination.page(
        ProgrammeLink.objects.filter(employer_tenant_ref=employer_tenant_ref, **_scope()),
        limit=limit,
        cursor=cursor,
        actor=actor_ref,
        lst="programme.codes",
    )
    return [employer_dict(r) for r in found], nxt


def redeem(
    *,
    code: Any,
    clinic_tenant_ref: str,
    person_ref: str,
    actor_ref: str,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """A patient types a code and agrees to be counted. Any wrong, used, expired or revoked code
    gets the same 'not found', so a code cannot be guessed at."""
    if not isinstance(person_ref, str) or not _PERSON.match(person_ref):
        raise _bad("patient")
    key = _key(_normal(code))
    now = utc_now(clock)
    with transaction.atomic():
        link = (
            ProgrammeLink.objects.select_for_update()
            .filter(code_key=key, state=LinkState.ISSUED, expires_at__gt=now, **_scope())
            .first()
        )
        if link is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if ProgrammeLink.objects.filter(
            employer_tenant_ref=link.employer_tenant_ref,
            person_ref=person_ref,
            state=LinkState.REDEEMED,
            **_scope(),
        ).exists():
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)  # this patient is already counted
        link.state, link.clinic_tenant_ref, link.person_ref = (
            LinkState.REDEEMED,
            clinic_tenant_ref,
            person_ref,
        )
        link.redeemed_at = now
        link.entity_version += 1
        link.save()
        _audit(actor_ref, "programme.linked", link)
        return patient_dict(link)


def list_for_patients(*, clinic_tenant_ref: str, person_refs: list[str]) -> list[dict[str, Any]]:
    rows = list(ProgrammeLink.objects.filter(
        clinic_tenant_ref=clinic_tenant_ref,
        person_ref__in=person_refs,
        state=LinkState.REDEEMED,
        **_scope(),
    ).order_by("-redeemed_at"))
    offers = {b.employer_tenant_ref: b for b in ProgrammeBenefits.objects.filter(
        employer_tenant_ref__in={r.employer_tenant_ref for r in rows}, **_scope())}
    latest: dict[Any, OccupationalHandoff] = {}
    for h in OccupationalHandoff.objects.filter(link__in=rows, **_scope()).order_by("created_at"):
        latest[h.link_id] = h
    return [{**patient_dict(r),
             "benefits": _benefits_dict(offers.get(r.employer_tenant_ref), employer=False),
             "occupational_health": _handoff_patient(latest.get(r.id))} for r in rows]


# ------------------------------------------------------------------ benefits navigation (DEV-663)
def _benefits_dict(row: ProgrammeBenefits | None, employer: bool = True) -> dict[str, Any] | None:
    """What the programme supports. `availability_confirmed` is always false: a supported kind of
    service is not a promise that one is available; the clinic confirms that. The employer also
    sees the provider's reference; the employee sees only its name (DEV-664)."""
    if row is None:
        return None
    shown: dict[str, Any] = {
        "categories": list(row.categories), "note": row.note,
        "updated_at": row.updated_at.isoformat(), "availability_confirmed": False,
        "occupational_health": row.occupational_health_name or None}
    if employer:
        shown["occupational_health_ref"] = row.occupational_health_ref or None
    return shown


def _clean_categories(value: Any) -> list[str]:
    if (not isinstance(value, list) or not 1 <= len(value) <= 20
            or any(not isinstance(v, str) or not _CATEGORY.match(v) for v in value)):
        raise _bad("categories")
    return sorted(dict.fromkeys(value))


def _clean_benefits_note(value: Any) -> str:
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or _CONTROL.search(value) or not 3 <= len(value.strip()) <= 200:
        raise _bad("note")
    return value.strip()


def benefits_for(*, employer_tenant_ref: str) -> dict[str, Any] | None:
    return _benefits_dict(ProgrammeBenefits.objects.filter(
        employer_tenant_ref=employer_tenant_ref, **_scope()).first())


def set_benefits(*, employer_tenant_ref: str, employer_name: str, categories: Any, note: Any,
                 actor_ref: str, occupational_health: tuple[str, str] | None = None
                 ) -> dict[str, Any]:
    """GHE-15 (DEV-663): the employer says which kinds of service its programme supports, for
    every employee linked to it. Replaces what was there; audited."""
    clean, text = _clean_categories(categories), _clean_benefits_note(note)
    with transaction.atomic():
        row = (ProgrammeBenefits.objects.select_for_update()
               .filter(employer_tenant_ref=employer_tenant_ref, **_scope()).first())
        if row is None:
            row = ProgrammeBenefits(employer_tenant_ref=employer_tenant_ref)
        else:
            row.entity_version += 1
        row.employer_name = (employer_name or "")[:120]
        row.categories, row.note, row.updated_by_ref = clean, text, actor_ref
        row.occupational_health_ref, row.occupational_health_name = (
            (occupational_health[0], occupational_health[1][:120]) if occupational_health
            else ("", ""))
        row.save()
        record(actor_ref=actor_ref, action="programme.benefits_set",
               object_type="programme_benefits", object_ref=row.public_id,
               outcome=AuditOutcome.ALLOWED)
    return _benefits_dict(row) or {}


def leave(
    *, link_ref: str, clinic_tenant_ref: str, person_refs: list[str], actor_ref: str
) -> dict[str, Any]:
    """The patient stops being counted for that employer."""
    with transaction.atomic():
        link = (
            ProgrammeLink.objects.select_for_update()
            .filter(
                public_id=link_ref,
                clinic_tenant_ref=clinic_tenant_ref,
                person_ref__in=person_refs,
                state=LinkState.REDEEMED,
                **_scope(),
            )
            .first()
        )
        if link is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        link.state = LinkState.REVOKED
        link.entity_version += 1
        link.save(update_fields=["state", "entity_version", "updated_at"])
        _audit(actor_ref, "programme.left", link)
        return patient_dict(link)


def person_of(link_ref: str, clinic_tenant_ref: str) -> str:
    link = ProgrammeLink.objects.filter(
        public_id=link_ref, clinic_tenant_ref=clinic_tenant_ref, **_scope()
    ).first()
    if link is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return link.person_ref


def linked_by_clinic(*, employer_tenant_ref: str) -> dict[str, list[str]]:
    """For the platform's own counting: which patients, at which clinics, are linked to this
    employer. Never returned to the employer."""
    out: dict[str, list[str]] = {}
    rows = ProgrammeLink.objects.filter(
        employer_tenant_ref=employer_tenant_ref, state=LinkState.REDEEMED, **_scope()
    )
    for r in rows:
        out.setdefault(r.clinic_tenant_ref, []).append(r.person_ref)
    return out


# ------------------------------------------------------------------ occupational health (DEV-664)
_HANDOFF_CONTEXT = "programme:handoff:{}:contact"


def _handoff_patient(h: OccupationalHandoff | None) -> dict[str, Any] | None:
    """What the employee sees: to whom, where it stands, and whether a named person owns it."""
    if h is None:
        return None
    return {"id": h.public_id, "provider": h.provider_name, "state": h.state,
            "requested_at": h.created_at.isoformat(), "has_owner": bool(h.owner_ref),
            "decision_note": h.decision_note or None}


def _contact(h: OccupationalHandoff) -> dict[str, str] | None:
    if h.state not in OPEN_HANDOFF or not h.shared_contact_enc:
        return None
    try:
        data = json.loads(decrypt(h.shared_contact_enc, tenant_id=h.tenant_id,
                                  context=_HANDOFF_CONTEXT.format(h.public_id)))
    except (CryptoError, ValueError):
        return None
    return {k: str(data.get(k, "")) for k in ("name", "birth_date", "email")}


def _handoff_provider(h: OccupationalHandoff) -> dict[str, Any]:
    """What the provider sees: the contact the employee agreed to share (only while open), the
    employer's name, and who owns it. Never the employee's clinic or the employer's member ref."""
    return {"id": h.public_id, "state": h.state, "employer": h.link.employer_name,
            "requested_at": h.created_at.isoformat(), "contact": _contact(h),
            "owner": h.owner_ref or None, "decision_note": h.decision_note or None}


def _own_link(link_ref: str, clinic_tenant_ref: str, person_refs: list[str]) -> ProgrammeLink:
    link = ProgrammeLink.objects.select_for_update().filter(
        public_id=link_ref, clinic_tenant_ref=clinic_tenant_ref, person_ref__in=person_refs,
        state=LinkState.REDEEMED, **_scope()).first()
    if link is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return link


def request_handoff(*, link_ref: str, clinic_tenant_ref: str, person_refs: list[str],
                    actor_ref: str, name: str, birth_date: str, email: str) -> dict[str, Any]:
    """The employee asks to be handed to their programme's occupational-health provider, agreeing
    to share their name, birth date and confirmed email with it, for this handoff only."""
    if not name or not email:
        raise _bad("profile")                       # nothing to give the provider to reach them
    with transaction.atomic():
        link = _own_link(link_ref, clinic_tenant_ref, person_refs)
        offer = ProgrammeBenefits.objects.filter(
            employer_tenant_ref=link.employer_tenant_ref, **_scope()).first()
        if offer is None or not offer.occupational_health_ref:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)       # the programme names no provider
        h = OccupationalHandoff(
            link=link, provider_tenant_ref=offer.occupational_health_ref,
            provider_name=offer.occupational_health_name, clinic_tenant_ref=clinic_tenant_ref,
            person_ref=link.person_ref, requested_by_ref=actor_ref, **_scope())
        h.shared_contact_enc = encrypt(
            json.dumps({"name": name, "birth_date": birth_date, "email": email}),
            tenant_id=require_context().tenant_id, context=_HANDOFF_CONTEXT.format(h.public_id))
        try:
            with transaction.atomic():
                h.save()
        except IntegrityError:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION) from None   # one already open
        record(actor_ref=actor_ref, action="programme.handoff_requested",
               object_type="occupational_handoff", object_ref=h.public_id,
               outcome=AuditOutcome.ALLOWED)
        return _handoff_patient(h) or {}


def withdraw_handoff(*, link_ref: str, clinic_tenant_ref: str, person_refs: list[str],
                     actor_ref: str) -> dict[str, Any]:
    """The employee withdraws: the shared contact is erased, whatever the provider had decided."""
    with transaction.atomic():
        link = _own_link(link_ref, clinic_tenant_ref, person_refs)
        h = OccupationalHandoff.objects.select_for_update().filter(
            link=link, state__in=list(OPEN_HANDOFF), **_scope()).first()
        if h is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        h.state, h.shared_contact_enc = HandoffState.WITHDRAWN, ""
        h.entity_version += 1
        h.save()
        record(actor_ref=actor_ref, action="programme.handoff_withdrawn",
               object_type="occupational_handoff", object_ref=h.public_id,
               outcome=AuditOutcome.ALLOWED)
        return _handoff_patient(h) or {}


def handoffs_for_provider(*, provider_tenant_ref: str, limit: int = 200) -> list[dict[str, Any]]:
    rows = (OccupationalHandoff.objects.select_related("link")
            .filter(provider_tenant_ref=provider_tenant_ref, **_scope())
            .order_by("-created_at")[:limit])
    return [_handoff_provider(h) for h in rows]


def decide_handoff(*, handoff_ref: str, provider_tenant_ref: str, step: str, actor_ref: str,
                   note: Any = None) -> dict[str, Any]:
    """accept: the person accepting becomes the named owner. decline {note}: says why, and the
    shared contact is erased. Only a handoff still asked for can be decided."""
    if step not in ("accept", "decline"):
        raise ZoikoError(ErrorCode.NOT_FOUND)
    text = note.strip() if isinstance(note, str) else ""
    if step == "decline" and (not 3 <= len(text) <= 200 or _CONTROL.search(text)):
        raise _bad("note")
    with transaction.atomic():
        h = (OccupationalHandoff.objects.select_for_update(of=("self",)).select_related("link")
             .filter(public_id=handoff_ref, provider_tenant_ref=provider_tenant_ref, **_scope())
             .first())
        if h is None:
            raise ZoikoError(ErrorCode.NOT_FOUND)
        if h.state != HandoffState.REQUESTED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        h.decided_by_ref, h.decided_at = actor_ref, utc_now()
        if step == "accept":
            h.state, h.owner_ref = HandoffState.ACCEPTED, actor_ref
        else:
            h.state, h.decision_note, h.shared_contact_enc = HandoffState.DECLINED, text, ""
        h.entity_version += 1
        h.save()
        record(actor_ref=actor_ref,
               action="programme.handoff_accepted" if step == "accept"
               else "programme.handoff_declined",
               object_type="occupational_handoff", object_ref=h.public_id,
               outcome=AuditOutcome.ALLOWED)
        return _handoff_provider(h)
