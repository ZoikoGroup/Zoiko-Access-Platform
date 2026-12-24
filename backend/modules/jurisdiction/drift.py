"""A signed country pack that no longer matches its signature (GHE-20 F-02, DEV-481).

F-02: "Country pack version drift between gateways -> Feature denial; synchronize/rollback to
approved version." Every server reads the packs from the one shared database, and a signed pack
counts only while its signature checks out against the exact stored row (DEV-210). So a pack whose
content was changed after signing, or a server holding a different signing key from the one that
signed it, already switches the pack's features off: that is the denial.

What was missing is that nobody was told. `drifted()` names each such pack and why, and the worker
job opens one platform incident while any exists.

Rollback (DEV-802): a pack keeps a copy of exactly what was signed (`signed_copy`). When its content
was changed after signing, the worker puts that copy back, but only when the copy still checks out
against the signature, so nothing unsigned can ever be restored. It is recorded in the audit and
needs no incident. Nothing is ever re-signed here. A pack signed with another key cannot be fixed
by restoring content: that one still opens the incident.
"""
from __future__ import annotations

from typing import Any

from foundation.cell_context import tenant_transaction
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, record

from . import signing
from .models import CountryPack, PackStatus, SignedPackCopy
from .services import _expired, _scope, keep_copy, owner_of

CHECK_EVERY_SECONDS = 15 * 60
INCIDENT_TITLE = "Country pack no longer matches its signature"
CHANGED = "changed_after_signing"
OTHER_KEY = "signed_with_another_key"


def drifted(clock: Clock | None = None) -> list[dict[str, Any]]:
    """Signed, unexpired packs whose signature no longer checks out, with the reason. Call with
    the platform tenant bound."""
    today = utc_now(clock).date()
    here = signing.key_id()
    found = []
    for pack in CountryPack.objects.filter(status=PackStatus.SIGNED, **_scope()).order_by(
            "country", "pack_ref"):
        if signing.is_valid(pack):
            if not SignedPackCopy.objects.filter(           # signed before copies were kept
                    pack_ref=pack.pack_ref, revision=pack.revision, **_scope()).exists():
                keep_copy(pack)
            continue
        if _expired(pack, today):
            continue
        found.append({"pack": f"{pack.pack_ref}@{pack.revision}", "country": pack.country,
                      "owner": owner_of(pack.pack_ref),
                      "reason": OTHER_KEY if pack.signing_key_id != here else CHANGED})
    return found


def roll_back(clock: Clock | None = None) -> list[str]:
    """Put back the signed content of each signed, unexpired pack changed after signing, where the
    kept copy still checks out against its signature. Also keeps a copy for a pack that is valid
    now and has none (one signed before DEV-802). Call with the platform tenant bound. Returns the
    packs restored."""
    today = utc_now(clock).date()
    here = signing.key_id()
    restored = []
    for pack in CountryPack.objects.select_for_update().filter(
            status=PackStatus.SIGNED, **_scope()).order_by("country", "pack_ref"):
        if _expired(pack, today):
            continue
        if signing.is_valid(pack):
            if pack.signed_copy is None:
                pack.signed_copy = signing.copy_of(pack)
                pack.save(update_fields=["signed_copy"])
            continue
        if pack.signing_key_id != here or not pack.signed_copy:
            continue                          # another key, or no copy: left for a person
        changed = signing.copy_of(pack)
        signing.restore(pack, pack.signed_copy)
        if not signing.is_valid(pack):        # the copy does not match the signature either
            continue
        pack.entity_version += 1
        pack.save(update_fields=[*signing.SIGNED_FIELDS, "content_hash", "entity_version",
                                 "updated_at"])
        fields = sorted(k for k in changed if changed[k] != pack.signed_copy[k])
        record(actor_ref="system", action="jurisdiction.rolled_back", object_type="country_pack",
               object_ref=pack.public_id, outcome=AuditOutcome.ALLOWED,
               reason_code=CHANGED, details={"fields": ",".join(fields)})
        restored.append(f"{pack.pack_ref}@{pack.revision}")
    return restored


def check(clock: Clock | None = None) -> int:
    """The worker job: one platform incident while any signed pack has drifted. Returns how many."""
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return 0
    with tenant_transaction(trust.context_for(platform["public_id"])):
        roll_back(clock)                      # what can be put back is put back first
        found = drifted(clock)
    if found:
        with tenant_transaction(trust.context_for(platform["public_id"])):
            names = trust.actor_labels()
        listed = "; ".join(
            f"{d['pack']} ({d['country']}): {d['reason'].replace('_', ' ')}, owner "
            f"{names.get(d['owner'], 'Zoiko staff') if d['owner'] else 'none named'}"
            for d in found[:10])
        trust.open_platform_incident(
            title=INCIDENT_TITLE,
            details=(f"{len(found)} signed country pack(s) no longer match their signature, so "
                     f"their features are switched off: {listed}. Use \"Restore approved "
                     "version\" on the Country packs page, or have the pack reviewed and "
                     "signed again. If the reason is another key, "
                     "this server's ZOIKO_PACK_SIGNING_KEY differs from the one that signed it."),
            safety_impact=False, clock=clock)
    return len(found)
