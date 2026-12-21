"""A signed country pack that no longer matches its signature (GHE-20 F-02, DEV-481).

F-02: "Country pack version drift between gateways -> Feature denial; synchronize/rollback to
approved version." Every server reads the packs from the one shared database, and a signed pack
counts only while its signature checks out against the exact stored row (DEV-210). So a pack whose
content was changed after signing, or a server holding a different signing key from the one that
signed it, already switches the pack's features off: that is the denial.

What was missing is that nobody was told. `drifted()` names each such pack and why, and the worker
job opens one platform incident while any exists. The way back is the normal one: put the approved
content back, or have the pack reviewed and signed again by two people; nothing here re-signs or
restores anything by itself.
"""
from __future__ import annotations

from typing import Any

from foundation.cell_context import tenant_transaction
from foundation.timeutil import Clock, utc_now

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


def check(clock: Clock | None = None) -> int:
    """The worker job: one platform incident while any signed pack has drifted. Returns how many."""
    from modules.trust import api as trust

    platform = next((t for t in trust.list_tenants()
                     if t["type"] == "platform" and t["status"] == "active"), None)
    if platform is None:
        return 0
    with tenant_transaction(trust.context_for(platform["public_id"])):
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
