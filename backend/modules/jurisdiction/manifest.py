"""The typed content of a country pack (GHE-04 section 03) and its fingerprint.

Only what the system can really enforce or show is here. Everything a regulator might want is NOT
here (licences, contracts, private legal memos, patient data): the specification says those stay in
the jurisdiction's own evidence vault, and a pack only carries a status per evidence kind.
Anything unknown is refused rather than ignored, so a typo cannot silently become a setting.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import zoneinfo
from typing import Any

from foundation.errors import ErrorCode, ZoikoError

# What a pack may switch on. The last three are not built anywhere, so they can only be off.
CAPABILITIES = ("provider_directory", "booking", "messaging", "referrals", "waiting_list",
                "diagnostics", "clinical_ai", "record_exchange",
                "partner_booking",      # DEV-224: a partner's booking system may confirm bookings
                "emergency_access")     # DEV-379: doctors' break-glass access
# Every capability can now be switched on (DEV-365): diagnostics gates lab orders, clinical_ai
# gates AI outside the admin lane, record_exchange gates sending to partners and clinic record
# references. Kept so a capability that is listed before it is built can be held off again.
NOT_BUILT: frozenset[str] = frozenset()
EVIDENCE_KINDS = ("legal", "dpia", "cyber", "clinical")
EVIDENCE_STATES = ("PENDING", "PROVIDED", "NOT_APPLICABLE_REVIEW_NEEDED")
REQUIRED_TO_SIGN = ("legal", "dpia", "cyber")      # clinical may be "needs review", never PENDING
SCHEMA_VERSION = 1
# GHE-04 AT-03 (DEV-740): a pack may be for one part of a country instead of all of it. Only the
# four UK nations are modelled, the same list a site's nation is chosen from.
REGIONS = ("GB-ENG", "GB-SCT", "GB-WLS", "GB-NIR")
_CELL = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,30}$")
MAX_CELLS = 10
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_SLUG = re.compile(r"^[a-z][a-z0-9-]{2,60}$")
_SERVICE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
_NUMBER = re.compile(r"^\+?[0-9]{2,15}$")
_LANGUAGE = re.compile(r"^[a-z]{2,3}(-[A-Z]{2})?$")
_BASE_LANGUAGE = re.compile(r"^[a-z]{2,3}$")
MAX_WORDINGS, WORDING_LENGTH = 20, (10, 600)
_PHONE = re.compile(r"^\+?[0-9][0-9 -]{0,22}$")
MAX_ALTERNATIVES, NAME_LENGTH = 5, (3, 80)


def _bad(field: str) -> ZoikoError:
    return ZoikoError(ErrorCode.VALIDATION_FAILED, fields=[field])


def check_identity(pack_ref: str, country: str, service: str) -> None:
    if not _SLUG.match(pack_ref or ""):
        raise _bad("pack_ref")
    if not _COUNTRY.match(country or ""):
        raise _bad("country")
    if not _SERVICE.match(service or ""):
        raise _bad("service")


def _wordings(given: Any) -> dict[str, str]:
    """Emergency wording per language (GHE-12 WF-T57, DEV-591): plain sentences a qualified person
    wrote or approved. The system never translates them."""
    if not isinstance(given, dict) or len(given) > MAX_WORDINGS:
        raise _bad("settings.emergency_text")
    out = {}
    for language, wording in given.items():
        if not _BASE_LANGUAGE.match(str(language)) or not isinstance(wording, str):
            raise _bad("settings.emergency_text")
        clean = " ".join(wording.split())
        if (not WORDING_LENGTH[0] <= len(clean) <= WORDING_LENGTH[1]
                or any(ch in "<>{}" or not ch.isprintable() and ch not in "\u200c\u200d\u200e\u200f"
                       for ch in clean)):
            raise _bad("settings.emergency_text")
        out[str(language)] = clean
    return out


def _alternatives(given: Any) -> list[dict[str, str]]:
    """Who else to call when the emergency number cannot be reached (GHE-08 AT47, DEV-606): a name
    and a phone number each, written or approved by a qualified person."""
    bad = _bad("settings.emergency_alternatives")
    if not isinstance(given, list) or len(given) > MAX_ALTERNATIVES:
        raise bad
    out: list[dict[str, str]] = []
    for item in given:
        if (not isinstance(item, dict) or set(item) != {"name", "phone"}
                or not all(isinstance(v, str) for v in item.values())):
            raise bad
        name, phone = " ".join(item["name"].split()), " ".join(item["phone"].split())
        digits = sum(ch.isdigit() for ch in phone)
        if (not NAME_LENGTH[0] <= len(name) <= NAME_LENGTH[1]
                or any(ch in "<>{}" or not ch.isprintable() and ch not in "\u200c\u200d\u200e\u200f"
                       for ch in name)
                or not _PHONE.match(phone) or not 2 <= digits <= 15
                or any(one["phone"] == phone for one in out)):
            raise bad
        out.append({"name": name, "phone": phone})
    return out


_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _quiet(given: Any, zone: str) -> dict[str, str]:
    """The hours this country asks routine reminders to stay quiet (GHE-16 TC30, DEV-642): a start
    and an end on the pack's own clock, so the pack must also say its time zone."""
    bad = _bad("settings.quiet_hours")
    if (not isinstance(given, dict) or set(given) != {"start", "end"} or not zone
            or not all(isinstance(v, str) and _HHMM.match(v) for v in given.values())
            or given["start"] == given["end"]):
        raise bad
    return {"start": given["start"], "end": given["end"]}


def _cells(given: Any) -> list[str]:
    """GHE-04 AT-09 (DEV-743): the cells a pack is written for, upper case, each once. Empty means
    it is not tied to a cell. A pack names the cells so a pack made for one cell is never signed or
    counted in another."""
    bad = _bad("settings.cells")
    if not isinstance(given, list) or len(given) > MAX_CELLS:
        raise bad
    out: list[str] = []
    for one in given:
        cell = one.strip().upper() if isinstance(one, str) else ""
        if not _CELL.match(cell) or cell in out:
            raise bad
        out.append(cell)
    return sorted(out)


def _evidence_until(given: Any) -> dict[str, str]:
    """The day each kind of evidence stops being good (GHE-04 AT-28, DEV-643), for the kinds that
    have one: a legal opinion, a DPIA or a penetration test is dated. The pack stops counting on
    the earliest of these and its review date."""
    bad = _bad("validity.evidence_until")
    if not isinstance(given, dict) or set(given) - set(EVIDENCE_KINDS):
        raise bad
    out = {}
    for kind, day in given.items():
        try:
            out[kind] = dt.date.fromisoformat(str(day)).isoformat()
        except ValueError:
            raise bad from None
    return out


def normalize(raw: Any) -> dict[str, Any]:
    """Return the manifest in one canonical shape, or refuse it. Unknown keys are refused."""
    if not isinstance(raw, dict) or set(raw) - {"schema_version", "settings", "capabilities",
                                                "evidence", "validity"}:
        raise _bad("manifest")
    # AT-11: a pack written for a later shape is refused, not half understood. Version 1 is what
    # an unmarked pack is, and is not kept, so packs signed before keep their fingerprint.
    version = raw.get("schema_version", SCHEMA_VERSION)
    if type(version) is not int or version != SCHEMA_VERSION:
        raise _bad("schema_version")
    settings = raw.get("settings") or {}
    if not isinstance(settings, dict) or set(settings) - {
        "data_request_days", "emergency_number", "default_language", "time_zone", "emergency_text",
        "min_group",                    # GHE-16 TC55 (DEV-652): smallest group a count may show
        "emergency_alternatives", "quiet_hours",
        "region",                       # GHE-04 AT-03 (DEV-740): one UK nation, not all of GB
        "cells",                        # GHE-04 AT-09 (DEV-743): the cells this pack is for
    }:
        raise _bad("settings")
    alternatives = _alternatives(settings.get("emergency_alternatives") or [])
    group = settings.get("min_group")
    if group is not None and (isinstance(group, bool) or not isinstance(group, int)
                              or not 2 <= group <= 1000):
        raise _bad("settings.min_group")
    days = settings.get("data_request_days")
    if days is not None and (isinstance(days, bool) or not isinstance(days, int)
                             or not 1 <= days <= 365):
        raise _bad("settings.data_request_days")
    number = settings.get("emergency_number") or ""
    if number and not _NUMBER.match(str(number)):
        raise _bad("settings.emergency_number")
    language = settings.get("default_language") or ""
    if language and not _LANGUAGE.match(str(language)):
        raise _bad("settings.default_language")
    wordings = _wordings(settings.get("emergency_text") or {})
    alternatives = _alternatives(settings.get("emergency_alternatives") or [])
    cells = _cells(settings.get("cells") or [])
    region = settings.get("region") or ""
    if region and region not in REGIONS:
        raise _bad("settings.region")
    zone = settings.get("time_zone") or ""
    if zone:
        try:
            zoneinfo.ZoneInfo(str(zone))
        except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
            raise _bad("settings.time_zone") from None

    quiet = _quiet(settings["quiet_hours"], str(zone)) if settings.get("quiet_hours") else {}

    given = raw.get("capabilities") or {}
    if not isinstance(given, dict) or set(given) - set(CAPABILITIES):
        raise _bad("capabilities")
    capabilities = {}
    for name in CAPABILITIES:
        value = given.get(name, False)
        if not isinstance(value, bool) or (value and name in NOT_BUILT):
            raise _bad(f"capabilities.{name}")
        capabilities[name] = value

    given_ev = raw.get("evidence") or {}
    if not isinstance(given_ev, dict) or set(given_ev) - set(EVIDENCE_KINDS):
        raise _bad("evidence")
    evidence = {}
    for kind in EVIDENCE_KINDS:
        value = given_ev.get(kind, "PENDING")
        if value not in EVIDENCE_STATES:
            raise _bad(f"evidence.{kind}")
        evidence[kind] = value

    validity = raw.get("validity") or {}
    if not isinstance(validity, dict) or set(validity) - {"expires_on", "evidence_until"}:
        raise _bad("validity")
    until = _evidence_until(validity.get("evidence_until") or {})
    expires = validity.get("expires_on")
    if expires is not None:
        try:
            dt.date.fromisoformat(str(expires))
        except ValueError:
            raise _bad("validity.expires_on") from None
        expires = str(expires)
    kept: dict[str, Any] = {"data_request_days": days, "emergency_number": str(number),
                            "default_language": str(language), "time_zone": str(zone)}
    if wordings:        # left out when empty, so packs signed before keep their fingerprint
        kept["emergency_text"] = wordings
    if group is not None:                                   # the same: only when it is stated
        kept["min_group"] = group
    if alternatives:
        kept["emergency_alternatives"] = alternatives
    if quiet:           # likewise
        kept["quiet_hours"] = quiet
    if cells:           # likewise: a pack for any cell has no such key
        kept["cells"] = cells
    if region:          # likewise: a pack for the whole country has no such key
        kept["region"] = region
        # A regional pack can only tighten the data-request deadline. It states nothing else and
        # switches nothing on, so it can never stand in for, or widen, the country's own pack.
        if (days is None or any(capabilities.values()) or number or language or wordings
                or alternatives or quiet or group is not None):
            raise _bad("settings.region")
    return {
        "settings": kept,
        "capabilities": capabilities, "evidence": evidence,
        "validity": {"expires_on": expires, **({"evidence_until": until} if until else {})},
    }


def ready_to_sign(manifest: dict[str, Any], today: dt.date | None = None) -> list[str]:
    """What is still missing before a pack may be signed (empty = nothing missing). `today` is the
    UTC date, as `_expired` and `days_left` use; by default the current UTC date."""
    missing = [f"evidence.{k}" for k in REQUIRED_TO_SIGN if manifest["evidence"][k] != "PROVIDED"]
    if manifest["evidence"]["clinical"] == "PENDING":
        missing.append("evidence.clinical")
    if not manifest["validity"]["expires_on"]:
        missing.append("validity.expires_on")       # expiry must be machine-enforced
    day_now = (today or dt.datetime.now(dt.timezone.utc).date()).isoformat()
    for kind, day in sorted((manifest["validity"].get("evidence_until") or {}).items()):
        if day < day_now:                            # AT-28: evidence already out of date
            missing.append(f"validity.evidence_until.{kind}")
    settings = manifest["settings"]
    wordings = settings.get("emergency_text") or {}
    own = (settings.get("default_language") or "").split("-")[0]
    if own and own != "en" and own not in wordings:
        missing.append("settings.emergency_text")   # DEV-591: not live without it in its language
    approvable = wordings or settings.get("emergency_alternatives")
    if approvable and manifest["evidence"]["clinical"] != "PROVIDED":
        if "evidence.clinical" not in missing:
            missing.append("evidence.clinical")     # health content needs a qualified approval
    return missing


def fingerprint(pack_ref: str, country: str, service: str, revision: int,
                manifest: dict[str, Any]) -> str:
    body = {"pack_ref": pack_ref, "country": country, "service": service,
            "revision": revision, "manifest": manifest}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()
