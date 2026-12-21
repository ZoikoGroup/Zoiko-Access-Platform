"""Go-live readiness for a release in a country (GHE-20 sections 03 to 06, WF-05 to WF-25).

A release is a tuple (build, cell, country, capabilities) with a fingerprint. Each requirement of
gate G3 (production readiness) and G4 (country go-live) needs one signed attestation FOR THAT
FINGERPRINT, so an approval can never be carried to another version or market. The rules:

* One person signs at most one requirement of a release, and never the person who created it:
  the specification asks for independent attestations, not one person ticking every box.
* Clinical requirements (the clinical partner and the clinical safety case) are signed by a safety
  officer (R12); the others by a support officer (R11), who stand in for the roles the specification
  names (security lead, privacy lead, SRE, legal, operating entity) until those roles exist.
* Any support or safety officer may VETO a requirement. A veto cannot be undone; the answer is a
  new release. There are no waivers (the specification allows only narrow ones, with compensating
  controls, which are not modelled).
* An attestation has an expiry date and stops counting after it.
* The country-pack requirement is not signed by anyone: it is checked against the signed country
  packs (a signed, unexpired pack for the country that switches on every capability of the release).
* The decision is only ever NOT READY, READY (G3) or AUTHORISED (G4). Nothing here deploys anything
  or goes live, and there is no pilot or live state (DEV-137).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from typing import Any

from django.db import transaction

from foundation import error_budget, journeys
from foundation.cell_context import require_context
from foundation.errors import ErrorCode, ZoikoError
from foundation.timeutil import Clock, utc_now
from modules.evidence.api import AuditOutcome, privileged_gaps, record
from modules.jurisdiction import api as jurisdiction
from modules.policy import api as policy
from modules.safety import api as safety
from modules.traceability import api as traceability
from modules.trust import api as trust

from . import accessibility, appointments, safety_tests
from .models import Decision, Evidence, GateDecision, Release

WRITE = "write:platform"
ATTEST = "attest:platform"
G3 = ("signed_build", "security_signoff", "privacy_signoff", "requirements_coverage",
      "recovery_exercised", "operations_staffed",
      # The two people who sign every production release (decided 27 Nov 2026, DEV-397): only
      # the confirmed CTO and the confirmed Clinical safety lead can sign these.
      "cto_signoff", "clinical_lead_signoff")
NAMED_SIGNERS = {"cto_signoff": ("cto", "R11"),
                 "clinical_lead_signoff": ("clinical_safety_lead", "R12")}
G4 = ("legal_authority", "clinical_partner", "clinical_safety_signoff", "operating_entity",
      # GHE-08 AT49 (DEV-488): the documented training of the clinic staff and clinicians who
      # will use it in that country, signed by a safety officer against the training record.
      "staff_trained")
COUNTRY_PACK = "country_pack"            # checked by the system, signed by nobody
HAZARD_REGISTER = "hazard_register"      # likewise: every hazard accepted or retired (GHE-08 AT42)
CLINICAL_MATRIX = "clinical_safety_matrix"  # likewise: every clinical-safety requirement met
INTENDED_PURPOSE = "intended_purpose"    # likewise: every capability has an approved purpose
OPEN_INCIDENTS = "open_incidents"        # likewise: no open SEV-0, SEV-1 or unassessed incident
ERROR_BUDGET = "error_budget"            # likewise: the 30-day error budget is left (DEV-388)
BUDGET_OVERRIDE = "budget_override"      # a safety officer's time-limited override of that hold
ZOIKO_TWO_STEP = "zoiko_two_step"        # Zoiko's own staff must use two-step (DEV-390)
KEY_RECOVERY = "key_recovery"            # two people hold a sealed copy of the key (DEV-396)
AUDIT_COMPLETE = "audit_complete"        # every privileged disclosure names who and which request
SLI_DEFINITION = "sli_definition"        # the service levels are measured as agreed (DEV-468)
RETIRED_FEATURE = "retired_feature"      # no capability that was taken away (AT35, DEV-491)
RECOVERY_OBJECTIVE = "recovery_objective"  # every clinical capability has an approved RTO (DEV-471)
OVERRIDE_MAX_DAYS = 7
CLINICAL = frozenset({"clinical_partner", "clinical_safety_signoff", "staff_trained"})
ALL_REQUIREMENTS = (*G3, *G4)
MAX_VALID_DAYS = 366
_REF = re.compile(r"^[a-z][a-z0-9-]{2,62}$")
_BUILD = re.compile(r"^[A-Za-z0-9._:-]{3,80}$")
_CELL = re.compile(r"^[A-Z0-9-]{2,32}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_ARTEFACT = re.compile(r"^[A-Za-z0-9._:-]{4,64}$")


def _scope() -> dict[str, Any]:
    ctx = require_context()
    return {"cell_id": ctx.cell_id, "tenant_id": ctx.tenant_id}


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def _digest(ref: str, build: str, cell: str, country: str, caps: list[str]) -> str:
    body = {"release": ref, "build": build, "cell": cell, "country": country,
            "capabilities": sorted(caps)}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
                          ).hexdigest()


def _own(ref: str) -> Release:
    found = Release.objects.select_for_update().filter(public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    return found


# ------------------------------------------------------------------ what each requirement stands at
def requirement_states(rel: Release, clock: Clock | None = None) -> list[dict[str, Any]]:
    """Each requirement's standing, worked out now (an expiry needs nobody to act)."""
    today = utc_now(clock).date()
    rows = list(Evidence.objects.filter(release=rel, **_scope()).order_by("created_at"))
    out: list[dict[str, Any]] = []
    for gate, names in (("G3", G3), ("G4", G4)):
        for name in names:
            mine = [e for e in rows if e.requirement == name and e.tuple_digest == rel.tuple_digest]
            vetoes = [e for e in mine if e.outcome == "vetoed"]
            signs = [e for e in mine if e.outcome == "signed"]
            if vetoes:
                status, who = "vetoed", vetoes[-1]
            elif signs and (signs[-1].expires_on is None or signs[-1].expires_on >= today):
                status, who = "signed", signs[-1]
            elif signs:
                status, who = "expired", signs[-1]
            else:
                status, who = "missing", None
            out.append({
                "gate": gate, "requirement": name, "status": status,
                "signer": who.signer_ref if who else "", "role": who.signer_role if who else "",
                "reference": who.reference if who else "",
                "expires_on": who.expires_on.isoformat() if who and who.expires_on else None,
                "note": who.note if who and status == "vetoed" else ""})
    return out


def _pack_state(rel: Release, clock: Clock | None) -> dict[str, Any]:
    found = jurisdiction.pack_covers(rel.country, list(rel.capabilities), clock)
    return {"gate": "G4", "requirement": COUNTRY_PACK, "status": "signed" if found else "missing",
            "signer": "", "role": "", "reference": found or "", "expires_on": None, "note": ""}


def _hazard_state() -> dict[str, Any]:
    """The hazard register must exist and hold no unresolved hazard: a hazard that is open, verified
    but not accepted, or rejected holds the release back. An empty register is not a clean one."""
    sums = safety.resolution_summary()
    ok = sums["total"] > 0 and sums["unresolved"] == 0
    if sums["total"] == 0:
        why = "no hazards recorded"
    else:
        why = f"{sums['total'] - sums['unresolved']} of {sums['total']} resolved"
    return {"gate": "G3", "requirement": HAZARD_REGISTER, "status": "signed" if ok else "missing",
            "signer": "", "role": "", "reference": why, "expires_on": None, "note": ""}


CLINICAL_SOURCE = "GHE-08"                  # the clinical safety specification in the matrix


def _matrix_state() -> dict[str, Any]:
    """The requirements matrix must hold the clinical-safety requirements and every one of them
    must be met: one that is not built, or only partly built, blocks a country's authorisation
    (GHE-12 WF-T60, DEV-190; partly too since DEV-640, a lead decision of 15 December 2026). An
    empty matrix is not a clean one. A person still signs the clinical safety case (DEV-137)."""
    found = traceability.list_requirements(CLINICAL_SOURCE)["summary"].get(CLINICAL_SOURCE)
    if not found or found["total"] == 0:
        ok, why = False, "no clinical-safety requirements recorded"
    else:
        short = found["not_built"] + found["partly"]
        ok = short == 0
        why = (f"all {found['total']} are met" if ok else
               f"{short} of {found['total']} are not met ({found['partly']} partly built, "
               f"{found['not_built']} not built)")
    return {"gate": "G4", "requirement": CLINICAL_MATRIX, "status": "signed" if ok else "missing",
            "signer": "", "role": "", "reference": why, "expires_on": None, "note": ""}


def _purpose_state(rel: Release) -> dict[str, Any]:
    """Every capability of the release needs an approved intended-purpose statement. A capability
    with none stays off: there is no default classification (GHE-08 AT01, DEV-184)."""
    missing = safety.missing_for(list(rel.capabilities))
    why = ("every capability has an approved purpose" if not missing
           else "no approved purpose for " + ", ".join(missing))
    return {"gate": "G4", "requirement": INTENDED_PURPOSE,
            "status": "signed" if not missing else "missing",
            "signer": "", "role": "", "reference": why, "expires_on": None, "note": ""}


def _retired_state(rel: Release) -> dict[str, Any]:
    """GHE-08 AT35 (DEV-491): a capability whose approved purpose was retired (taken away as
    unsafe) vetoes every release that carries it, production or country, new or old. So rolling
    back to an earlier approved release cannot bring it back quietly: it needs a new statement,
    reviewed and approved by another safety officer."""
    gone = safety.retired_for(list(rel.capabilities))
    why = "no retired capability" if not gone else "retired: " + ", ".join(gone)
    return {"gate": "G3", "requirement": RETIRED_FEATURE,
            "status": "vetoed" if gone else "signed",
            "signer": "", "role": "", "reference": why, "expires_on": None, "note": ""}


def _recovery_state(rel: Release) -> dict[str, Any]:
    """GHE-15 H-09 (DEV-471): a clinical-support or regulated capability in the release needs an
    approved recovery-time objective in its approved statement. Without one: a veto."""
    missing = safety.missing_recovery_for(list(rel.capabilities))
    why = ("every clinical capability has an approved recovery-time objective" if not missing
           else "no approved recovery-time objective for " + ", ".join(missing))
    return {"gate": "G4", "requirement": RECOVERY_OBJECTIVE,
            "status": "signed" if not missing else "missing",
            "signer": "", "role": "", "reference": why, "expires_on": None, "note": ""}


def _incident_state() -> dict[str, Any]:
    """No open SEV-0 or SEV-1 incident, and none of unknown severity, may stand while a release
    goes forward (DEV-183, GHE-20 E-03/B-04 in spirit: a serious unresolved problem is a veto, not
    a waiver). Zero incidents is clean."""
    sums = trust.serious_incident_summary()
    late = trust.followup_summary()["overdue"]      # AT54 (DEV-484): a late post-market follow-up
    failed = trust.failed_requalifications()        # AT54 (DEV-619): a failed one not yet passed
    ok = sums["serious"] == 0 and late == 0 and failed == 0
    if ok:
        why = "no serious incident open"
    elif sums["serious"]:
        why = f"{sums['serious']} serious incident(s) open ({sums['unassessed']} not yet assessed)"
    elif late:
        why = f"{late} post-market follow-up(s) overdue"
    else:
        why = f"{failed} failed requalification(s) not yet passed"
    return {"gate": "G3", "requirement": OPEN_INCIDENTS, "status": "signed" if ok else "missing",
            "signer": "", "role": "", "reference": why, "expires_on": None, "note": ""}


def _budget_state(rel: Release, clock: Clock | None) -> dict[str, Any]:
    """A release waits while the 30-day error budget is used up (GHE-18: "Error-budget policy must
    suspend risky releases when approved thresholds are exhausted, with a safety-critical override
    controlled by Clinical Safety"). A safety officer's override for THIS release, unexpired, lets
    it go on (DEV-388). Not enough traffic to judge is not exhausted."""
    found = error_budget.summary(clock)
    slow = journeys.below_target(clock)                  # DEV-753: a journey under 99%
    if not found["exhausted"] and not slow:
        states = ", ".join(f"{k} {v['state']}" for k, v in found["budgets"].items())
        return {"gate": "G3", "requirement": ERROR_BUDGET, "status": "signed", "signer": "",
                "role": "", "reference": states, "expires_on": None, "note": ""}
    today = utc_now(clock).date()
    override = Evidence.objects.filter(
        release=rel, requirement=BUDGET_OVERRIDE, outcome="signed",
        tuple_digest=rel.tuple_digest, expires_on__gte=today, **_scope()).order_by(
        "-created_at").first()
    if override is not None:
        return {"gate": "G3", "requirement": ERROR_BUDGET, "status": "signed",
                "signer": override.signer_ref, "role": override.signer_role,
                "reference": "overridden by clinical safety",
                "expires_on": override.expires_on.isoformat() if override.expires_on else None,
                "note": override.note}
    used = [k for k, v in found["budgets"].items() if v["state"] == "exhausted"]
    why = []
    if used:
        why.append("error budget used up: " + ", ".join(used))
    if slow:
        why.append(f"journeys below {journeys.TARGET:.0%}: " + ", ".join(slow))
    return {"gate": "G3", "requirement": ERROR_BUDGET, "status": "missing", "signer": "",
            "role": "", "reference": "; ".join(why),
            "expires_on": None, "note": ""}


def _zoiko_two_step_state() -> dict[str, Any]:
    """Zoiko's own staff (support and safety, who reach every customer's settings) must use
    two-step sign-in before go-live: the platform tenant must require it for all its staff
    (decided 26 Nov 2026, DEV-390). Read in the platform tenant, where releases live."""
    ok = trust.staff_two_step_required()
    return {"gate": "G3", "requirement": ZOIKO_TWO_STEP, "status": "signed" if ok else "missing",
            "signer": "", "role": "",
            "reference": "required for every Zoiko staff login" if ok
            else "Zoiko staff two-step sign-in is not required yet",
            "expires_on": None, "note": ""}


def _key_recovery_state() -> dict[str, Any]:
    """At least two different confirmed people each hold a sealed recovery copy of the CURRENT
    master key (decided 27 Nov 2026, DEV-396). Losing the key without one makes every encrypted
    detail unreadable for ever."""
    holders = appointments.key_holders()
    ok = len(holders) >= appointments.MIN_KEY_HOLDERS
    return {"gate": "G3", "requirement": KEY_RECOVERY, "status": "signed" if ok else "missing",
            "signer": "", "role": "",
            "reference": f"{len(holders)} confirmed holder(s) of the current key"
            + ("" if ok else f", {appointments.MIN_KEY_HOLDERS} needed"),
            "expires_on": None, "note": ""}


def _audit_state() -> dict[str, Any]:
    """GHE-18 E-06 (DEV-460): across every customer and the platform, no privileged disclosure in
    the last 30 days may be on record without who did it and which request it was. Counts only."""
    from foundation.cell_context import tenant_transaction

    events = lines = 0
    for tenant in trust.list_tenants():
        with tenant_transaction(trust.context_for(tenant["public_id"])):
            gaps = privileged_gaps()
        events += gaps["events"]
        lines += gaps["disclosures"]
    ok = events == 0 and lines == 0
    why = ("every privileged disclosure names who and which request" if ok else
           f"{events} privileged audit entr{'y' if events == 1 else 'ies'} and {lines} disclosure "
           f"line(s) lack who did it or which request it was")
    return {"gate": "G3", "requirement": AUDIT_COMPLETE, "status": "signed" if ok else "missing",
            "signer": "", "role": "", "reference": why, "expires_on": None, "note": ""}


def _sli_definition_state() -> dict[str, Any]:
    """GHE-20 E-07 (DEV-468): the service levels are measured exactly as agreed
    (`sli_definition.json`). A change nobody agreed holds every release and is named here."""
    from . import sli_definition

    changed = sli_definition.differences()
    agreed = sli_definition.pinned()
    problems = sli_definition.shape_problems(sli_definition.current())
    if problems:                                          # GHE-20 E-04 (DEV-748)
        why = "not acceptable: " + "; ".join(problems)
    elif changed:
        why = (f"measured differently from what was agreed in {agreed['agreed_in']}: "
               f"{', '.join(changed)} (agreed {agreed['fingerprint']}, now "
               f"{sli_definition.fingerprint(sli_definition.current())})")
    else:
        why = f"as agreed in {agreed['agreed_in']} ({agreed['fingerprint']})"
    return {"gate": "G3", "requirement": SLI_DEFINITION,
            "status": "missing" if changed or problems else "signed", "signer": "", "role": "",
            "reference": why, "expires_on": None, "note": ""}


def override_budget(
    *, release_ref: str, reason: str, days: Any, actor_public_id: str,
    decision: policy.Decision, organization_ref: str | None, clock: Clock | None = None,
) -> dict[str, Any]:
    """A safety officer (R12) lets ONE release go on while the error budget is used up, for at
    most 7 days, with a reason: for a fix the service needs, never to rush a feature. Only while
    the budget is actually used up. Not the release's author. Audited, and shown on the release."""
    _check(decision, actor_public_id, ATTEST, organization_ref)
    if decision.role_code != "R12":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    text = " ".join((reason or "").split())
    if not 10 <= len(text) <= 300:
        raise _bad("reason")
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= OVERRIDE_MAX_DAYS:
        raise _bad("days")
    if not error_budget.summary(clock)["exhausted"] and not journeys.below_target(clock):
        raise ZoikoError(ErrorCode.CONFLICT_VERSION, fields=["budget_not_exhausted"])
    today = utc_now(clock).date()
    with transaction.atomic():
        rel = _own(release_ref)
        if actor_public_id == rel.created_by_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)             # not your own release
        Evidence.objects.create(
            release=rel, requirement=BUDGET_OVERRIDE, outcome="signed",
            signer_ref=actor_public_id, signer_role="R12", reference="budget-override",
            tuple_digest=rel.tuple_digest, expires_on=today + dt.timedelta(days=days),
            note=text, **_scope())
        record(actor_ref=actor_public_id, action="readiness.budget_override",
               object_type="release", object_ref=rel.public_id, outcome=AuditOutcome.ALLOWED)
        _record_if_changed(rel, "budget_override", actor_public_id, clock)
        return release_dict(rel, clock)


def evaluate_now(rel: Release, clock: Clock | None = None) -> dict[str, Any]:
    """The decision and what blocks it, worked out now without recording anything."""
    states = requirement_states(rel, clock)
    states.append(_hazard_state())
    states.append(safety_tests.state(rel))          # GHE-08 AT50 (DEV-490)
    states.append(accessibility.state(rel))         # GHE-18 H-06 (DEV-626)
    states.append(_incident_state())
    states.append(_budget_state(rel, clock))
    states.append(_zoiko_two_step_state())
    states.append(_key_recovery_state())
    states.append(_audit_state())
    states.append(_sli_definition_state())
    states.append(_purpose_state(rel))
    states.append(_retired_state(rel))
    states.append(_recovery_state(rel))
    states.append(_matrix_state())
    states.append(_pack_state(rel, clock))
    blockers = [f"{s['gate'].lower()}.{s['requirement']}:{s['status']}"
                for s in states if s["status"] != "signed"]
    vetoed = any(s["status"] == "vetoed" for s in states)
    g3_ok = all(s["status"] == "signed" for s in states if s["gate"] == "G3")
    g4_ok = all(s["status"] == "signed" for s in states if s["gate"] == "G4")
    if vetoed or not g3_ok:
        decision = Decision.NO_GO
    elif g4_ok:
        decision = Decision.G4_AUTHORIZED
    else:
        decision = Decision.G3_READY
    return {"decision": decision, "blockers": blockers, "requirements": states}


def release_dict(rel: Release, clock: Clock | None = None) -> dict[str, Any]:
    now = evaluate_now(rel, clock)
    return {
        "public_id": rel.public_id, "release_ref": rel.release_ref, "build": rel.build,
        "cell": rel.cell, "country": rel.country, "capabilities": list(rel.capabilities),
        "tuple_digest": rel.tuple_digest, "created_at": rel.created_at.isoformat(),
        "author": rel.created_by_ref, "decision": now["decision"], "blockers": now["blockers"],
        "recorded_decision": rel.decision, "requirements": now["requirements"],
    }


def _record_if_changed(rel: Release, trigger: str, actor: str, clock: Clock | None) -> None:
    now = evaluate_now(rel, clock)
    if now["decision"] == rel.decision and now["blockers"] == rel.blockers:
        return
    rel.decision, rel.blockers = now["decision"], now["blockers"]
    rel.entity_version += 1
    rel.save(update_fields=["decision", "blockers", "entity_version", "updated_at"])
    GateDecision.objects.create(release=rel, decision=now["decision"], blockers=now["blockers"],
                                trigger=trigger, actor_ref=actor, **_scope())
    record(actor_ref=actor, action=f"readiness.decision_{now['decision']}",
           object_type="release", object_ref=rel.public_id, outcome=AuditOutcome.ALLOWED)


# ------------------------------------------------------------------ writing
def _check(decision: policy.Decision, actor: str, operation: str, org: str | None) -> None:
    policy.check_receipt(decision, actor_public_id=actor, operation=operation,
                         organization_public_id=org)


def create_release(
    *, release_ref: str, build: str, cell: str, country: str, capabilities: Any,
    actor_public_id: str, decision: policy.Decision, organization_ref: str | None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    _check(decision, actor_public_id, WRITE, organization_ref)
    if decision.role_code != "R11":
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if not _REF.match(release_ref or ""):
        raise _bad("release_ref")
    if not _BUILD.match(build or ""):
        raise _bad("build")
    if not _CELL.match(cell or ""):
        raise _bad("cell")
    if not _COUNTRY.match(country or ""):
        raise _bad("country")
    if (not isinstance(capabilities, list) or not 1 <= len(capabilities) <= 8
            or any(c not in jurisdiction.CAPABILITIES for c in capabilities)
            or len(set(capabilities)) != len(capabilities)):
        raise _bad("capabilities")
    caps = sorted(capabilities)
    with transaction.atomic():
        if Release.objects.filter(release_ref=release_ref, **_scope()).exists():
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)
        rel = Release(release_ref=release_ref, build=build, cell=cell, country=country,
                      capabilities=caps, created_by_ref=actor_public_id,
                      tuple_digest=_digest(release_ref, build, cell, country, caps), **_scope())
        rel.save()
        record(actor_ref=actor_public_id, action="readiness.release_created",
               object_type="release", object_ref=rel.public_id, outcome=AuditOutcome.ALLOWED)
        _record_if_changed(rel, "created", actor_public_id, clock)
        return release_dict(rel, clock)


def sign(
    *, release_ref: str, requirement: str, reference: str, expires_on: Any, note: str,
    actor_public_id: str, decision: policy.Decision, organization_ref: str | None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """Attest one requirement for this exact release. The right kind of officer, not the author,
    not someone who already signed another requirement, with an expiry date."""
    if requirement not in ALL_REQUIREMENTS:
        raise _bad("requirement")
    needed = "R12" if requirement in CLINICAL else "R11"
    if requirement in NAMED_SIGNERS:
        needed = NAMED_SIGNERS[requirement][1]
    _check(decision, actor_public_id, ATTEST, organization_ref)
    if decision.role_code != needed:
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    if requirement in NAMED_SIGNERS and not appointments.is_named(
            NAMED_SIGNERS[requirement][0], actor_public_id):
        raise ZoikoError(ErrorCode.POLICY_DENIED)             # only the confirmed named person
    if not _ARTEFACT.match(reference or ""):
        raise _bad("reference")
    today = utc_now(clock).date()
    try:
        expiry = dt.date.fromisoformat(str(expires_on))
    except ValueError:
        raise _bad("expires_on") from None
    if not today < expiry <= today + dt.timedelta(days=MAX_VALID_DAYS):
        raise _bad("expires_on")
    text = " ".join((note or "").split())
    if len(text) > 300:
        raise _bad("note")
    with transaction.atomic():
        rel = _own(release_ref)
        if actor_public_id == rel.created_by_ref:
            raise ZoikoError(ErrorCode.POLICY_DENIED)             # not your own release
        mine = Evidence.objects.filter(release=rel, signer_ref=actor_public_id, **_scope())
        if mine.exclude(requirement__in=(requirement, BUDGET_OVERRIDE)).exists():
            raise ZoikoError(ErrorCode.POLICY_DENIED)             # one person, one requirement
        states = {s["requirement"]: s["status"] for s in requirement_states(rel, clock)}
        if states[requirement] == "vetoed":
            raise ZoikoError(ErrorCode.CONFLICT_VERSION)          # a veto stands: new release
        if states[requirement] == "signed":
            return release_dict(rel, clock)                       # already attested
        Evidence.objects.create(
            release=rel, requirement=requirement, outcome="signed", signer_ref=actor_public_id,
            signer_role=decision.role_code, reference=reference, tuple_digest=rel.tuple_digest,
            expires_on=expiry, note=text, **_scope())
        record(actor_ref=actor_public_id, action="readiness.signed", object_type="release",
               object_ref=rel.public_id, outcome=AuditOutcome.ALLOWED, reason_code=requirement)
        _record_if_changed(rel, f"signed:{requirement}", actor_public_id, clock)
        return release_dict(rel, clock)


def veto(
    *, release_ref: str, requirement: str, note: str, actor_public_id: str,
    decision: policy.Decision, organization_ref: str | None, clock: Clock | None = None,
) -> dict[str, Any]:
    """Stopping is easier than starting: any support or safety officer may veto a requirement. It
    cannot be undone for this release."""
    if requirement not in ALL_REQUIREMENTS:
        raise _bad("requirement")
    _check(decision, actor_public_id, ATTEST if decision.role_code == "R12" else WRITE,
           organization_ref)
    if decision.role_code not in ("R11", "R12"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    text = " ".join((note or "").split())
    if not 3 <= len(text) <= 300:
        raise _bad("note")
    with transaction.atomic():
        rel = _own(release_ref)
        states = {s["requirement"]: s["status"] for s in requirement_states(rel, clock)}
        if states[requirement] == "vetoed":
            return release_dict(rel, clock)
        Evidence.objects.create(
            release=rel, requirement=requirement, outcome="vetoed", signer_ref=actor_public_id,
            signer_role=decision.role_code, reference="veto", tuple_digest=rel.tuple_digest,
            note=text, **_scope())
        record(actor_ref=actor_public_id, action="readiness.vetoed", object_type="release",
               object_ref=rel.public_id, outcome=AuditOutcome.ALLOWED, reason_code=requirement)
        _record_if_changed(rel, f"veto:{requirement}", actor_public_id, clock)
        return release_dict(rel, clock)


def re_evaluate(
    *, release_ref: str, actor_public_id: str, decision: policy.Decision,
    organization_ref: str | None, clock: Clock | None = None,
) -> dict[str, Any]:
    """Record the decision as it stands NOW (an expiry or a pack change can move it without anyone
    signing anything)."""
    _check(decision, actor_public_id, WRITE if decision.role_code == "R11" else ATTEST,
           organization_ref)
    if decision.role_code not in ("R11", "R12"):
        raise ZoikoError(ErrorCode.POLICY_DENIED)
    with transaction.atomic():
        rel = _own(release_ref)
        _record_if_changed(rel, "re-evaluated", actor_public_id, clock)
        return release_dict(rel, clock)


def list_releases(clock: Clock | None = None) -> list[dict[str, Any]]:
    return [release_dict(r, clock)
            for r in Release.objects.filter(**_scope()).order_by("-created_at")]


def get_release(ref: str, clock: Clock | None = None) -> dict[str, Any]:
    found = Release.objects.filter(public_id=ref, **_scope()).first()
    if found is None:
        raise ZoikoError(ErrorCode.NOT_FOUND)
    out = release_dict(found, clock)
    out["history"] = [
        {"decision": g.decision, "blockers": g.blockers, "trigger": g.trigger,
         "actor": g.actor_ref, "at": g.created_at.isoformat()}
        for g in GateDecision.objects.filter(release=found, **_scope()).order_by("created_at")]
    out["safety_record"] = safety_tests.safety_record(found)        # GHE-08 AT41 (DEV-494)
    return out
