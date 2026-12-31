"""Country packs and their review (GHE-04 W02, W05).

Only Zoiko's own platform staff can use this. The steps and who may take them:

    draft --validate--> validated --submit--> expert_review --both approvals--> signed
       ^                    |                       |
       +------ reject ------+-----------------------+            signed --suspend--> suspended
                                                                signed|suspended --retire--> retired

* A pack is checked (`validate`) only when nothing required is missing: evidence for legal, privacy
  and security, a clinical status, and an expiry date.
* Two different people attest to the exact content: a support officer (R11, standing in for legal
  counsel until such a role exists) and a safety officer (R12, standing in for the clinical lead).
  Neither may be the author, and they may not be the same person. Changing a pack clears them.
* Nothing here can make a pack live (DEV-128). "Signed" means "approved on record".
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from django.db import transaction

from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record
from modules.policy import api as policy
from modules.safety import api as safety

from . import signing
from .manifest import check_identity, fingerprint, normalize, ready_to_sign
from .models import CountryPack, PackApproval, PackOwner, PackStatus, SignedPackCopy

WRITE = "write:platform"
ATTEST = "attest:platform"
MAX_NOTE = 300
APPROVAL_ROLES = {"legal": "R11", "clinical": "R12"}      # which role may give which approval


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _own(ref: str) -> CountryPack:
    found = CountryPack.objects.select_for_update().filter(public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


def end_of(pack: CountryPack) -> tuple[dt.date, str] | None:
    """The day a pack stops counting, and what ends it: its review date, or the earliest day one
    kind of its evidence stops being good (GHE-04 AT-28, DEV-643). None when it has no end."""
    validity = pack.manifest.get("validity") or {}
    ends = [(dt.date.fromisoformat(str(day)), f"evidence.{kind}")
            for kind, day in (validity.get("evidence_until") or {}).items()]
    if validity.get("expires_on"):
        ends.append((dt.date.fromisoformat(str(validity["expires_on"])), "review"))
    return min(ends) if ends else None


def _expired(pack: CountryPack, today: dt.date) -> bool:
    end = end_of(pack)
    return end is not None and end[0] < today


def days_left(pack: CountryPack, today: dt.date) -> int | None:
    """Whole days until a signed pack's review date (negative once passed); None if not signed."""
    end = end_of(pack)
    if pack.status != PackStatus.SIGNED or end is None:
        return None
    return (end[0] - today).days


def for_this_cell(manifest: dict[str, Any]) -> bool:
    """GHE-04 AT-09 (DEV-743): a pack that names cells is for those cells only. One that names none
    is for any cell, as packs signed before this were."""
    from django.conf import settings

    cells = (manifest.get("settings") or {}).get("cells") or []
    return not cells or str(settings.ZOIKO_CELL_ID).upper() in cells


def _in_force(pack: CountryPack, today: dt.date) -> bool:
    """A SIGNED pack counts only while unexpired AND its signature checks out against the exact row
    (DEV-210) AND it is for this cell. A row edited or marked signed in the database by hand counts
    for nothing."""
    return (not _expired(pack, today) and for_this_cell(pack.manifest)
            and signing.is_valid(pack))


def _asked(pack: CountryPack) -> list[str]:
    return sorted(n for n, v in pack.manifest.get("capabilities", {}).items() if v)


def owner_of(pack_ref: str) -> str:
    """Public id of the person who owns this pack, or "" while nobody does."""
    found = PackOwner.objects.filter(pack_ref=pack_ref, **_scope()).first()
    return found.owner_ref if found else ""


def set_owner(
    *, pack_ref: str, owner_public_id: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """Name the person answerable for a pack (GHE-18 F-02, DEV-733). `pack_ref` is the id of any
    revision. The owner must be an active login of the platform. Support or a safety officer."""
    from modules.trust import api as trust

    _check(decision, actor_public_id, ATTEST if decision.role_code == "R12" else WRITE,
           organization_ref)
    if decision.role_code not in ("R11", "R12"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if owner_public_id not in trust.actor_labels() or owner_public_id in trust.inactive_actors():
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["owner"])
    with transaction.atomic():
        row = _own(pack_ref)
        PackOwner.objects.update_or_create(
            pack_ref=row.pack_ref, **_scope(), defaults={"owner_ref": owner_public_id})
        _audit(actor_public_id, "set_owner", row, extra={"owner_ref": owner_public_id})
        return pack_dict(row)


def pack_dict(pack: CountryPack, clock: Clock | None = None) -> dict[str, Any]:
    approvals = {a.role: a for a in PackApproval.objects.filter(pack=pack, **_scope())}
    today = utc_now(clock).date()
    return {
        "public_id": pack.public_id, "pack_ref": pack.pack_ref, "country": pack.country,
        "service": pack.service, "revision": pack.revision, "status": pack.status,
        "manifest": pack.manifest, "content_hash": pack.content_hash,
        "author": pack.author_ref, "owner": owner_of(pack.pack_ref), "note": pack.note,
        "created_at": pack.created_at.isoformat(),
        "approvals": {r: {"by": a.approver_ref, "at": a.created_at.isoformat()}
                      for r, a in approvals.items()},
        # Capabilities it asks for whose purpose has no approved statement (DEV-612).
        "no_purpose": safety.missing_for(_asked(pack)),
        "missing": ready_to_sign(pack.manifest, today) if pack.status in (
            PackStatus.DRAFT, PackStatus.VALIDATED) else [],
        "expired": pack.status == PackStatus.SIGNED and _expired(pack, today),
        "days_left": days_left(pack, today),                 # AT-28 (DEV-604)
        "signature": {"key_id": pack.signing_key_id, "valid": signing.is_valid(pack)}
        if pack.status == PackStatus.SIGNED else None,
    }


def _clean_note(value: str, low: int = 0) -> str:
    text = " ".join((value or "").split())
    if len(text) > MAX_NOTE or len(text) < low or any(ord(ch) < 32 for ch in text):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["note"])
    return text


def _check(decision: policy.Decision, actor: str, operation: str, org: str | None) -> None:
    policy.check_receipt(decision, actor_public_id=actor, operation=operation,
                         organization_public_id=org)


def _features(pack: CountryPack) -> dict[str, Any]:
    """GHE-08 AT53 (DEV-492): which features the pack asks to switch on, for which country, so the
    audit trail shows what was requested and approved, not only that a pack moved."""
    asked = _asked(pack)
    # Audit details are flat (foundation.payloads): one key per feature, never a list.
    return {"country": pack.country, "revision": pack.revision, "asks_count": len(asked),
            **{f"asks_{name}": True for name in asked}}


def _audit(actor: str, action: str, pack: CountryPack, outcome: AuditOutcome = AuditOutcome.ALLOWED,
           extra: dict[str, Any] | None = None) -> None:
    record(actor_ref=actor, action=f"jurisdiction.{action}", object_type="country_pack",
           object_ref=pack.public_id, outcome=outcome, reason_code=pack.status,
           details={**_features(pack), **(extra or {})})


def _rehash(pack: CountryPack) -> None:
    pack.content_hash = fingerprint(pack.pack_ref, pack.country, pack.service, pack.revision,
                                    pack.manifest)


def create_pack(
    *, pack_ref: str, country: str, service: str, manifest: Any, actor_public_id: str,
    decision: policy.Decision, organization_ref: str | None,
) -> dict[str, Any]:
    _check(decision, actor_public_id, WRITE, organization_ref)
    if decision.role_code != "R11":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    check_identity(pack_ref, country, service)
    _check_region(country, manifest)
    from foundation.residency import allowed

    if not allowed(country):                     # DEV-418: no pack for a market we do not serve
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["country_not_allowed"])
    clean = normalize(manifest or {})
    _check_cells(clean)
    with transaction.atomic():
        if CountryPack.objects.filter(pack_ref=pack_ref, **_scope()).exists():
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row = CountryPack(pack_ref=pack_ref, country=country, service=service, manifest=clean,
                          author_ref=actor_public_id, **_scope())
        _rehash(row)
        row.save()
        _audit(actor_public_id, "created", row)
        return pack_dict(row)


def _check_region(country: str, manifest: Any) -> None:
    """AT-03 (DEV-740): a pack for one UK nation can only be a Great Britain pack."""
    region = ((manifest or {}).get("settings") or {}).get("region") if isinstance(
        manifest, dict) else None
    if region and country != "GB":
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["settings.region"])


def _check_cells(manifest: dict[str, Any]) -> None:
    """AT-09 (DEV-743): a manifest whose cell mapping leaves out this cell is refused."""
    if not for_this_cell(manifest):
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["settings.cells"])


def edit_pack(
    *, pack_ref: str, manifest: Any, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """Only a draft can change (a changed pack would no longer match anyone's approval)."""
    _check(decision, actor_public_id, WRITE, organization_ref)
    if decision.role_code != "R11":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    clean = normalize(manifest or {})
    _check_cells(clean)
    with transaction.atomic():
        row = _own(pack_ref)
        _check_region(row.country, clean)
        if row.status != PackStatus.DRAFT:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        row.manifest = clean
        _rehash(row)
        row.entity_version += 1
        row.save(update_fields=["manifest", "content_hash", "entity_version", "updated_at"])
        _audit(actor_public_id, "edited", row)
        return pack_dict(row)


def keep_copy(row: CountryPack) -> None:
    """Keep the content as signed, so a later change to the live pack can be undone (F-02)."""
    SignedPackCopy.objects.update_or_create(
        pack_ref=row.pack_ref, revision=row.revision, **_scope(),
        defaults={"country": row.country, "service": row.service, "manifest": row.manifest,
                  "signature": row.signature, "signing_key_id": row.signing_key_id})


def restore_approved(
    *, pack_ref: str, actor_public_id: str, decision: policy.Decision, organization_ref: str | None,
) -> dict[str, Any]:
    """Put back the approved content of a signed pack that no longer matches its signature (GHE-18
    F-02, DEV-726). Support or a safety officer may do it. It works only from the copy kept when
    the pack was signed, and only while that copy's own signature checks out under the key in use:
    nothing is ever signed again, so nobody can use it to approve new content."""
    _check(decision, actor_public_id, ATTEST if decision.role_code == "R12" else WRITE,
           organization_ref)
    if decision.role_code not in ("R11", "R12"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with transaction.atomic():
        row = _own(pack_ref)
        if row.status != PackStatus.SIGNED or signing.is_valid(row):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)      # nothing has drifted
        kept = SignedPackCopy.objects.filter(
            pack_ref=row.pack_ref, revision=row.revision, **_scope()).first()
        if kept is None:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["no_approved_copy"])
        proof = CountryPack(
            pack_ref=kept.pack_ref, country=kept.country, service=kept.service,
            revision=kept.revision, manifest=kept.manifest, signature=kept.signature,
            signing_key_id=kept.signing_key_id, **_scope())
        if not signing.is_valid(proof):
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["approved_copy_not_valid"])
        row.manifest, row.country, row.service = kept.manifest, kept.country, kept.service
        row.signature, row.signing_key_id = kept.signature, kept.signing_key_id
        _rehash(row)
        row.entity_version += 1
        row.save(update_fields=["manifest", "country", "service", "content_hash", "signature",
                                "signing_key_id", "entity_version", "updated_at"])
        _audit(actor_public_id, "restored_approved_version", row)
        return pack_dict(row)


def _move(row: CountryPack, status: str, actor: str, action: str, note: str = "") -> None:
    before = enabled_capabilities(row.country)
    row.status = status
    if note or action in ("reject", "suspend"):
        row.note = note
    if status == PackStatus.SIGNED:
        signing.sign(row)
        row.signed_copy = signing.copy_of(row)    # what was signed, for a rollback (DEV-802)
        keep_copy(row)                            # ... and support's restore (DEV-726)
    else:          # a pack that is no longer signed carries no signature to be flipped back to
        row.signature = row.signing_key_id = ""
        row.signed_copy = None
    row.entity_version += 1
    row.save(update_fields=["status", "note", "signature", "signing_key_id", "signed_copy",
                            "entity_version", "updated_at"])
    after = enabled_capabilities(row.country)
    # AT53: what this step actually switched on or off for the country's customers.
    _audit(actor, action, row, extra={
        "switched_on_count": len(after - before), "switched_off_count": len(before - after),
        **{f"on_{name}": True for name in sorted(after - before)},
        **{f"off_{name}": True for name in sorted(before - after)}})


def validate(
    *, pack_ref: str, actor_public_id: str, decision: policy.Decision, organization_ref: str | None,
) -> dict[str, Any]:
    _check(decision, actor_public_id, WRITE, organization_ref)
    if decision.role_code != "R11":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with transaction.atomic():
        row = _own(pack_ref)
        if row.status != PackStatus.DRAFT:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        missing = ready_to_sign(row.manifest)
        if not for_this_cell(row.manifest):
            missing.append("settings.cells")
        if missing:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=missing)
        _move(row, PackStatus.VALIDATED, actor_public_id, "validated")
        return pack_dict(row)


def submit(
    *, pack_ref: str, actor_public_id: str, decision: policy.Decision, organization_ref: str | None,
) -> dict[str, Any]:
    _check(decision, actor_public_id, WRITE, organization_ref)
    if decision.role_code != "R11":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with transaction.atomic():
        row = _own(pack_ref)
        if row.status != PackStatus.VALIDATED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        _move(row, PackStatus.EXPERT_REVIEW, actor_public_id, "submitted")
        return pack_dict(row)


def reject(
    *, pack_ref: str, note: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """A reviewer (support or safety officer) sends it back for fixing. Approvals are cleared."""
    _check(decision, actor_public_id, ATTEST if decision.role_code == "R12" else WRITE,
           organization_ref)
    if decision.role_code not in ("R11", "R12"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    reason = _clean_note(note, low=3)
    with transaction.atomic():
        row = _own(pack_ref)
        if row.status not in (PackStatus.VALIDATED, PackStatus.EXPERT_REVIEW):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        PackApproval.objects.filter(pack=row, **_scope()).delete()
        _move(row, PackStatus.DRAFT, actor_public_id, "reject", reason)
        return pack_dict(row)


def approve(
    *, pack_ref: str, role: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """One of the two attestations, bound to the exact content. When both are in, it is signed."""
    if role not in APPROVAL_ROLES:
        raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=["role"])
    _check(decision, actor_public_id, ATTEST, organization_ref)
    if decision.role_code != APPROVAL_ROLES[role]:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with transaction.atomic():
        row = _own(pack_ref)
        if row.status != PackStatus.EXPERT_REVIEW:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        if actor_public_id == row.author_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)          # nobody approves their own work
        existing = list(PackApproval.objects.filter(pack=row, **_scope()))
        if any(a.role == role for a in existing):
            return pack_dict(row)                               # repeating it is harmless
        if any(a.approver_ref == actor_public_id for a in existing):
            raise ZoikoError(ErrorCode.POLICY_DENIED)          # two different people
        # GHE-08 AT01 (DEV-612): nothing is switched on whose purpose nobody has stated.
        unknown = safety.missing_for(_asked(row))
        if unknown:
            raise ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[f"purpose.{c}" for c in unknown])
        PackApproval(pack=row, role=role, approver_ref=actor_public_id,
                     content_hash=row.content_hash, **_scope()).save()
        record(actor_ref=actor_public_id, action=f"jurisdiction.approved_{role}",
               object_type="country_pack", object_ref=row.public_id, outcome=AuditOutcome.ALLOWED,
               details=_features(row))
        if len(existing) + 1 == len(APPROVAL_ROLES):
            clashes = conflicts(row)
            if clashes:                       # AT-16: it would contradict a pack in force
                raise ZoikoError(ErrorCode.VALIDATION_FAILED,
                                 fields=[f"conflict.{name}" for name in clashes])
            _move(row, PackStatus.SIGNED, actor_public_id, "signed")
        return pack_dict(row)


# GHE-13 AT-16 (DEV-660): what two packs for one country must not disagree on. For these a
# patient would be shown nothing (a wrong number in an emergency is worse than none), so the second
# pack cannot be signed while it contradicts one in force. Deadlines and the smallest group are not
# here: for them the strictest pack already wins. Differing lists of other numbers to call may both
# be signed: then neither is shown (DEV-606).
MUST_AGREE = ("emergency_number",)


def conflicts(pack: CountryPack, clock: Clock | None = None) -> list[str]:
    """The settings on which this pack contradicts another signed, current pack for its country:
    both state one and they differ (for emergency wording, both state the same language)."""
    today = utc_now(clock).date()
    mine = pack.manifest.get("settings", {})
    out: set[str] = set()
    for other in CountryPack.objects.filter(
            country=pack.country, status=PackStatus.SIGNED, **_scope()).exclude(pk=pack.pk):
        if not _in_force(other, today):
            continue
        theirs = other.manifest.get("settings", {})
        for name in MUST_AGREE:
            if mine.get(name) and theirs.get(name) and mine[name] != theirs[name]:
                out.add(name)
        mine_text, their_text = mine.get("emergency_text") or {}, theirs.get("emergency_text") or {}
        if any(mine_text[lang] != their_text[lang] for lang in set(mine_text) & set(their_text)):
            out.add("emergency_text")
    return sorted(out)


def suspend(
    *, pack_ref: str, note: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None,
) -> dict[str, Any]:
    """Stopping is easier than starting: either a support or a safety officer may suspend."""
    _check(decision, actor_public_id, ATTEST if decision.role_code == "R12" else WRITE,
           organization_ref)
    if decision.role_code not in ("R11", "R12"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    reason = _clean_note(note, low=3)
    with transaction.atomic():
        row = _own(pack_ref)
        if row.status == PackStatus.SUSPENDED:
            return pack_dict(row)
        if row.status != PackStatus.SIGNED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        _move(row, PackStatus.SUSPENDED, actor_public_id, "suspend", reason)
        return pack_dict(row)


def retire(
    *, pack_ref: str, actor_public_id: str, decision: policy.Decision, organization_ref: str | None,
) -> dict[str, Any]:
    _check(decision, actor_public_id, WRITE, organization_ref)
    if decision.role_code != "R11":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with transaction.atomic():
        row = _own(pack_ref)
        if row.status == PackStatus.RETIRED:
            return pack_dict(row)
        if row.status not in (PackStatus.SIGNED, PackStatus.SUSPENDED):
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        _move(row, PackStatus.RETIRED, actor_public_id, "retired")
        return pack_dict(row)


def revalidate(
    *, pack_ref: str, actor_public_id: str, decision: policy.Decision, organization_ref: str | None,
) -> dict[str, Any]:
    """A suspended pack comes back only as a NEW revision, as a draft (the old one is retired)."""
    _check(decision, actor_public_id, WRITE, organization_ref)
    if decision.role_code != "R11":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with transaction.atomic():
        old = _own(pack_ref)
        if old.status != PackStatus.SUSPENDED:
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        newer = CountryPack(
            pack_ref=old.pack_ref, country=old.country, service=old.service,
            revision=old.revision + 1, manifest=old.manifest, author_ref=actor_public_id,
            **_scope())
        _rehash(newer)
        newer.save()
        _move(old, PackStatus.RETIRED, actor_public_id, "retired")
        _audit(actor_public_id, "revalidated", newer)
        return pack_dict(newer)


def data_request_days(
    country: str, clock: Clock | None = None, region: str = ""
) -> tuple[int, str] | None:
    """The data-request deadline in days set by a SIGNED, unexpired pack for this country, with the
    pack and revision it came from, or None when no such pack exists. If several disagree, the
    strictest (smallest) wins. Call with the PLATFORM tenant bound: packs live there (DEV-133).

    GHE-04 AT-03 (DEV-740): a pack for one UK nation counts only for a site in that nation
    (`region`, its code), and where it is stricter than the country's own it wins there."""
    if not country:
        return None
    today = utc_now(clock).date()
    found = [
        (p.manifest["settings"]["data_request_days"], f"{p.pack_ref}@{p.revision}")
        for p in CountryPack.objects.filter(country=country, status=PackStatus.SIGNED, **_scope())
        if p.manifest["settings"]["data_request_days"] and _in_force(p, today)
        and p.manifest["settings"].get("region", region) == region
    ]
    return min(found) if found else None


def quiet_hours(country: str, clock: Clock | None = None) -> dict[str, str] | None:
    """The hours a SIGNED, unexpired pack asks routine reminders to stay quiet in this country, as
    {"start", "end", "zone"} (GHE-16 TC30, DEV-642), or None. If several packs state different
    hours nothing is guessed. Call with the PLATFORM tenant bound."""
    if not country:
        return None
    today = utc_now(clock).date()
    stated = {
        (p.manifest["settings"]["quiet_hours"]["start"],
         p.manifest["settings"]["quiet_hours"]["end"], p.manifest["settings"]["time_zone"])
        for p in CountryPack.objects.filter(country=country, status=PackStatus.SIGNED, **_scope())
        if p.manifest["settings"].get("quiet_hours") and _in_force(p, today)}
    if len(stated) != 1:
        return None
    start, end, zone = next(iter(stated))
    return {"start": start, "end": end, "zone": zone}


def customer_quiet_hours(tenant_id: Any, clock: Clock | None = None) -> dict[str, str] | None:
    """`quiet_hours` for this customer's recorded country, read in the platform's space where the
    packs live (as `customer_capabilities` does)."""
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    country = trust.tenant_country(tenant_id)
    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if not country or platform is None:
        return None
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return quiet_hours(country, clock)


def min_group(country: str, clock: Clock | None = None) -> tuple[int, str] | None:
    """GHE-16 TC55 (DEV-652): the smallest group an aggregate count may show in this country, set
    by a SIGNED, current pack, with the pack and revision it came from; None when none states one.
    If several disagree the strictest (largest) wins. Call with the PLATFORM tenant bound."""
    if not country:
        return None
    today = utc_now(clock).date()
    found = [
        (p.manifest["settings"]["min_group"], f"{p.pack_ref}@{p.revision}")
        for p in CountryPack.objects.filter(country=country, status=PackStatus.SIGNED, **_scope())
        if p.manifest["settings"].get("min_group") and _in_force(p, today)
    ]
    return max(found) if found else None


def customer_min_group(tenant_id: Any, clock: Clock | None = None) -> int | None:
    """The country pack's minimum group for this customer's market (TC55), read in the platform's
    space like `customer_capabilities`; None when its country's packs state none."""
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    country = trust.tenant_country(tenant_id)
    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if not country or platform is None:
        return None
    with tenant_transaction(trust.context_for(platform["public_id"])):
        found = min_group(country, clock)
    return found[0] if found else None


def emergency_number(country: str, clock: Clock | None = None) -> tuple[str, str] | None:
    """The local emergency number a SIGNED, unexpired pack states for this country, with the pack
    that said so, or None (DEV-185). If several packs state different numbers there is no answer:
    nothing is guessed, because a wrong number in an emergency is worse than none. Call with the
    PLATFORM tenant bound."""
    if not country:
        return None
    today = utc_now(clock).date()
    stated = {
        (p.manifest["settings"]["emergency_number"], f"{p.pack_ref}@{p.revision}")
        for p in CountryPack.objects.filter(country=country, status=PackStatus.SIGNED, **_scope())
        if p.manifest["settings"].get("emergency_number") and _in_force(p, today)
    }
    numbers = {number for number, _ in stated}
    if len(numbers) != 1:
        return None
    return next(iter(numbers)), sorted(source for _, source in stated)[0]


def emergency_alternatives(country: str, clock: Clock | None = None) -> list[dict[str, str]]:
    """Who else to call, as the signed, unexpired packs for this country that list anyone state it
    (GHE-08 AT47, DEV-606). Packs that list different numbers give no list, as for the emergency
    number itself. Platform tenant bound."""
    if not country:
        return []
    today = utc_now(clock).date()
    listed = [p.manifest["settings"]["emergency_alternatives"]
              for p in CountryPack.objects.filter(
                  country=country, status=PackStatus.SIGNED, **_scope()
              ).order_by("pack_ref", "-revision")
              if p.manifest["settings"].get("emergency_alternatives") and _in_force(p, today)]
    if len({frozenset(one["phone"] for one in entries) for entries in listed}) != 1:
        return []
    return [dict(one) for one in listed[0]]


def emergency_text(country: str, languages: list[str],
                   clock: Clock | None = None) -> tuple[str, str] | None:
    """(language, wording) for the first of these languages that a SIGNED, unexpired pack for the
    country carries emergency wording in (GHE-12 WF-T57, DEV-591). English first with no English
    wording stored means None: the app already speaks English, and a later language is not what the
    person asked for. Packs that disagree give no answer for that language. Platform tenant
    bound."""
    if not country:
        return None
    today = utc_now(clock).date()
    live = [p.manifest["settings"].get("emergency_text") or {}
            for p in CountryPack.objects.filter(
                country=country, status=PackStatus.SIGNED, **_scope())
            if _in_force(p, today)]
    for language in languages:
        stated = {texts[language] for texts in live if language in texts}
        if len(stated) == 1:
            return language, stated.pop()
        if language == "en":
            return None
    return None


def pack_covers(
    country: str, capabilities: list[str], clock: Clock | None = None
) -> str | None:
    """`pack@revision` of a SIGNED, unexpired pack for this country that switches on EVERY one of
    these capabilities, or None. Call with the platform tenant bound (DEV-137)."""
    today = utc_now(clock).date()
    for p in CountryPack.objects.filter(
            country=country, status=PackStatus.SIGNED, **_scope()
    ).order_by("pack_ref", "-revision"):
        if _in_force(p, today) and all(p.manifest["capabilities"].get(c) for c in capabilities):
            return f"{p.pack_ref}@{p.revision}"
    return None


def enabled_capabilities(country: str, clock: Clock | None = None) -> frozenset[str]:
    """Every capability switched on by a SIGNED, unexpired, unsuspended pack for this country (a
    suspended or draft pack counts for nothing). Call with the platform tenant bound (DEV-156).

    GHE-06 AT-26 (DEV-677): for each service only the NEWEST approved pack decides (signed, or
    since suspended or retired). An older pack for the same service that switched on more stays
    signed (its deadlines still count, the strictest wins) but never widens what the newest
    allows, and never stands in for it while the newest is suspended, retired or expired: then
    the service gets nothing."""
    if not country:
        return frozenset()
    today = utc_now(clock).date()
    newest: dict[str, CountryPack] = {}
    approved = (PackStatus.SIGNED, PackStatus.SUSPENDED, PackStatus.RETIRED)
    for p in CountryPack.objects.filter(
            country=country, status__in=approved,
            **_scope()).exclude(manifest__settings__has_key="region").order_by("created_at"):
        newest[p.service] = p
    on: set[str] = set()
    for p in newest.values():
        if p.status == PackStatus.SIGNED and _in_force(p, today):
            on |= {name for name, value in p.manifest["capabilities"].items() if value}
    if on:      # a statement that was withdrawn takes its capability with it (AT01, DEV-612)
        on -= set(safety.retired_for(sorted(on)))
    return frozenset(on)


def approved_markets(clock: Clock | None = None) -> list[dict[str, Any]]:
    """GHE-14 AT-34 (DEV-456): what may be claimed publicly. For each country that has a signed,
    current pack, the capabilities those packs switch on. Countries with none in force are left
    out. Call with the platform tenant bound."""
    countries = sorted(set(CountryPack.objects.filter(
        status=PackStatus.SIGNED, **_scope()).values_list("country", flat=True)))
    markets = []
    for country in countries:
        on = enabled_capabilities(country, clock)
        if on:
            markets.append({"country": country, "capabilities": sorted(on)})
    return markets


def preflight(ref: str, clock: Clock | None = None) -> dict[str, Any]:
    """What signing this pack would change, WITHOUT changing anything (AT-14, DEV-178): what it
    still lacks, which capabilities it would switch on for its country, and which of those are not
    on today. Reads only: no row is written and nothing is audited as a change."""
    found = CountryPack.objects.filter(public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    would = sorted(name for name, value in found.manifest.get("capabilities", {}).items() if value)
    today_on = enabled_capabilities(found.country, clock)
    return {
        "pack_ref": found.pack_ref, "revision": found.revision, "country": found.country,
        "status": found.status, "missing": ready_to_sign(found.manifest),
        "would_enable": would, "already_enabled": sorted(today_on),
        "newly_enabled": sorted(set(would) - today_on),
        "conflicts": conflicts(found, clock),                  # AT-16: signing would be refused
        "rehearsal": _rehearse(found, clock),
        "changes_nothing": True,
    }


class _RollBack(Exception):
    """Raised inside the rehearsal's savepoint so that everything it did is undone."""


def _market(country: str, clock: Clock | None) -> dict[str, Any]:
    days = data_request_days(country, clock)
    number = emergency_number(country, clock)
    group = min_group(country, clock)
    return {"capabilities": sorted(enabled_capabilities(country, clock)),
            "emergency_number": number[0] if number else None,
            "data_request_days": days[0] if days else None,
            "min_group": group[0] if group else None,
            "emergency_alternatives": len(emergency_alternatives(country, clock))}


def _rehearse(pack: CountryPack, clock: Clock | None) -> dict[str, Any]:
    """GHE-13 AT-14 (DEV-658): really activate the pack, then undo it. Inside a savepoint the pack
    is marked signed and really signed, as the second approval would leave it, and the market is
    read back as every customer would then see it: capabilities, emergency number, data-request
    deadline, smallest group. Then the savepoint is rolled back, and the market is read again to
    prove nothing stayed changed. Customers are counted, never named."""
    from modules.trust import api as trust

    before = _market(pack.country, clock)
    after: dict[str, Any] = {}
    try:
        with transaction.atomic():
            row = CountryPack.objects.select_for_update().get(pk=pack.pk)
            row.status = PackStatus.SIGNED
            signing.sign(row)                # signed for real, as the second approval would
            row.save(update_fields=["status", "signature", "signing_key_id"])
            after = _market(pack.country, clock)
            raise _RollBack
    except _RollBack:
        pass
    unchanged = _market(pack.country, clock) == before and CountryPack.objects.filter(
        pk=pack.pk, status=pack.status).exists()
    customers = sum(1 for t in trust.list_tenants()
                    if t["type"] != "platform" and t["country"] == pack.country
                    and t["status"] == "active")
    return {"before": before, "after": after, "customers": customers,
            "changed": sorted(k for k in before if before[k] != after.get(k)),
            "rolled_back": unchanged}


def list_packs(clock: Clock | None = None) -> list[dict[str, Any]]:
    rows = CountryPack.objects.filter(**_scope()).order_by("country", "pack_ref", "-revision")
    return [pack_dict(r, clock) for r in rows]


def signed_fingerprint() -> str:
    """One short value standing for every pack that has been signed (signed, suspended or retired
    later), by name, revision, state and content hash. After a restore it must be the same as
    before: an older copy would bring back an older revision or state (GHE-04 AT-32, DEV-756).
    Call with the platform tenant bound."""
    import hashlib

    rows = CountryPack.objects.filter(**_scope()).exclude(
        status__in=[PackStatus.DRAFT, PackStatus.VALIDATED, PackStatus.EXPERT_REVIEW])
    lines = sorted(f"{p.pack_ref}@{p.revision}:{p.status}:{p.content_hash}" for p in rows)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def get_pack(ref: str) -> dict[str, Any]:
    found = CountryPack.objects.filter(public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return pack_dict(found)



def users_allowed(capability: str) -> frozenset[str]:
    """The roles a capability is limited to by its approved statement (GHE-08 AT07). Empty: no
    limit. Read in the platform's space, safe inside a customer's transaction."""
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return frozenset()
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return safety.users_of(capability)


def specialties_required(capability: str) -> frozenset[str]:
    """The specialties a doctor must hold to use a capability, by its approved statement (GHE-08
    AT07, DEV-701). Empty: no limit. Read in the platform's space, like `users_allowed`."""
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return frozenset()
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return safety.specialties_of(capability)


def age_limits(capability: str) -> tuple[int | None, int | None]:
    """The lowest and highest patient age a capability's approved statement allows (GHE-08 AT07,
    DEV-702); (None, None) for no limit. Read in the platform's space, like `users_allowed`."""
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return (None, None)
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return safety.age_limits_of(capability)


def excluded_conditions(capability: str) -> frozenset[str]:
    """The condition codes a capability's approved statement is NOT approved for (GHE-08 AT07,
    DEV-786). Empty: none. Read in the platform's space, like `users_allowed`."""
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return frozenset()
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return safety.excluded_conditions_of(capability)


def customer_capabilities(tenant_id: Any, clock: Clock | None = None) -> frozenset[str]:
    """What the signed, current country packs switch on for this customer's market (DEV-228):
    its recorded country, read in the platform's space where the packs live. Nothing when the
    customer has no country or there is no platform. Safe inside a customer's transaction: the
    platform is bound for the read and the customer's binding is put back after."""
    from foundation.cell_context import tenant_transaction
    from modules.trust import api as trust

    country = trust.tenant_country(tenant_id)
    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if not country or platform is None:
        return frozenset()
    with tenant_transaction(trust.context_for(platform["public_id"])):
        return enabled_capabilities(country, clock)
