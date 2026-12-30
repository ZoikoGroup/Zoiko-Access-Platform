"""DICOM identifiers for imaging evidence (GHE-13 T-28, DEV-774). Pure rules, no database.

A study is named by its Study Instance UID, each series in it by a Series Instance UID. A UID is
what DICOM calls a UI: digits and dots, at most 64 characters, at least two parts, each part a
number with no leading zero (so `1.2.0.3` is fine and `1.02.3` is not). Zoiko never opens an image:
it only checks that the names are well formed, that one study is not filed under two orders, that a
series never moves to another study, and that a new version of a study is newer than the last."""
from __future__ import annotations

import re
from typing import Any

STUDY_SYSTEM = "urn:dicom:uid"                                  # identifier.system: study UID
VERSION_SYSTEM = "https://zoiko.invalid/fhir/imaging-version"   # identifier.system: its version
MAX_SERIES = 50
MAX_VERSION = 10_000
_UID = re.compile(r"^(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*))+$")


def valid_uid(value: Any) -> bool:
    """Is this a well-formed DICOM UID (a UI value)?"""
    return isinstance(value, str) and len(value) <= 64 and bool(_UID.match(value))


def _identifier(resource: dict[str, Any], system: str) -> str:
    for ident in resource.get("identifier") or []:
        if isinstance(ident, dict) and ident.get("system") == system:
            return str(ident.get("value", ""))
    return ""


def study_uid(resource: dict[str, Any]) -> str:
    return _identifier(resource, STUDY_SYSTEM)


def version_of(resource: dict[str, Any]) -> int:
    """The study's version, 1 when it states none. 0 when it states something unusable."""
    given = _identifier(resource, VERSION_SYSTEM)
    if not given:
        return 1
    return int(given) if given.isdigit() and 1 <= int(given) <= MAX_VERSION else 0


def series_uids(resource: dict[str, Any]) -> list[str]:
    return [str(s.get("uid", "")) for s in resource.get("series") or [] if isinstance(s, dict)]


def problems(resource: dict[str, Any]) -> list[tuple[str, str]]:
    """(path, reason) for everything wrong with the identity of this study."""
    found: list[tuple[str, str]] = []
    study = study_uid(resource)
    if not study:
        found.append(("identifier",
                      f"the study UID is missing (identifier with system {STUDY_SYSTEM})"))
    elif not valid_uid(study):
        found.append(("identifier", "the study UID is not a well-formed DICOM UID"))
    if version_of(resource) == 0:
        found.append(("identifier", "the version must be a whole number from 1 to "
                      f"{MAX_VERSION}"))
    series = series_uids(resource)
    if len(series) > MAX_SERIES:
        found.append(("series", f"at most {MAX_SERIES} series"))
    for i, uid in enumerate(series):
        if not valid_uid(uid):
            found.append((f"series[{i}].uid", "not a well-formed DICOM UID"))
    if len(set(series)) != len(series):
        found.append(("series", "a series UID is given twice"))
    if study and study in series:
        found.append(("series", "a series cannot have the same UID as its study"))
    given = resource.get("numberOfSeries")
    if given is not None and (isinstance(given, bool) or not isinstance(given, int)
                              or given != len(series)):
        found.append(("numberOfSeries", "does not match the series listed"))
    return found
