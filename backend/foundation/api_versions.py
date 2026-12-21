"""Which API major versions exist, and what a client is told about each one (GHE-13 T-05).

One table: every version we have ever served, with its state.
  current     served, no warning.
  deprecated  still served; every answer carries Deprecation (RFC 9745), Sunset (RFC 8594) and a
              link to the successor and the migration guide, so a client learns before it breaks.
  retired     no longer served; a call gets 410 with the same guidance, never a guess at another
              version and never a redirect that could repeat a request.
A version not in the table gets 404 with the versions we serve. Nothing from the request is echoed.

Partners get at least NOTICE_MONTHS between deprecation and sunset (DEV-756): a table that switches
a version off sooner fails the check.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from email.utils import format_datetime

GUIDE = "/api/versions"


@dataclass(frozen=True)
class ApiVersion:
    family: str                       # "api" (/api/<v>/) or "public" (/api/public/<v>/)
    name: str                         # "v1"
    state: str                        # current | deprecated | retired
    released: dt.date
    deprecated_on: dt.date | None = None
    sunset: dt.date | None = None     # the day it stops being served
    successor: str | None = None      # the version to move to

    def prefix(self) -> str:
        return f"/api/{self.name}/" if self.family == "api" else f"/api/public/{self.name}/"


VERSIONS: tuple[ApiVersion, ...] = (
    ApiVersion("api", "v1", "current", dt.date(2026, 10, 30)),
    ApiVersion("public", "v1", "current", dt.date(2026, 11, 27)),
)

STATES = ("current", "deprecated", "retired")
NOTICE_MONTHS = 6    # least notice between deprecation and sunset (T-05, DEV-756)


def earliest_sunset(deprecated_on: dt.date, months: int = NOTICE_MONTHS) -> dt.date:
    """The first day a version deprecated on this day may be switched off."""
    month = deprecated_on.month - 1 + months
    year, month = deprecated_on.year + month // 12, month % 12 + 1
    last = (dt.date(year + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(year, month, min(deprecated_on.day, last))


def find(family: str, name: str) -> ApiVersion | None:
    return next((v for v in VERSIONS if v.family == family and v.name == name), None)


def served(family: str) -> list[str]:
    return [v.name for v in VERSIONS if v.family == family and v.state != "retired"]


def latest(family: str) -> str | None:
    current = [v for v in VERSIONS if v.family == family and v.state == "current"]
    return max(current, key=lambda v: v.released).name if current else None


def _midnight(day: dt.date) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)


def guidance_headers(version: ApiVersion) -> dict[str, str]:
    """Headers for a deprecated or retired version: when, until when, and where to go."""
    headers: dict[str, str] = {}
    if version.deprecated_on:
        headers["Deprecation"] = f"@{int(_midnight(version.deprecated_on).timestamp())}"
    if version.sunset:
        headers["Sunset"] = format_datetime(_midnight(version.sunset), usegmt=True)
    links = [f'<{GUIDE}>; rel="deprecation"']
    successor = find(version.family, version.successor) if version.successor else None
    if successor:
        links.append(f'<{successor.prefix()}>; rel="successor-version"')
    headers["Link"] = ", ".join(links)
    return headers


def guidance(family: str, version: ApiVersion | None = None) -> dict[str, object]:
    """The extra problem fields for a version we will not answer. Only values from the table."""
    out: dict[str, object] = {"supported_versions": served(family),
                              "latest_version": latest(family), "versions_url": GUIDE}
    if version is not None:
        out["sunset"] = version.sunset.isoformat() if version.sunset else None
        out["successor_version"] = version.successor
    return out


def describe() -> list[dict[str, object]]:
    """The table as a client reads it at GET /api/versions."""
    return [{"family": v.family, "version": v.name, "state": v.state, "base_path": v.prefix(),
             "released": v.released.isoformat(),
             "deprecated_on": v.deprecated_on.isoformat() if v.deprecated_on else None,
             "sunset": v.sunset.isoformat() if v.sunset else None,
             "successor_version": v.successor} for v in VERSIONS]


def problems() -> list[str]:
    """Rules the table must keep; a test fails on any of them."""
    out = []
    for v in VERSIONS:
        if v.state not in STATES:
            out.append(f"{v.family}/{v.name}: unknown state {v.state}")
        if v.state == "current" and (v.deprecated_on or v.sunset or v.successor):
            out.append(f"{v.family}/{v.name}: a current version has no deprecation or sunset")
        if v.state in ("deprecated", "retired"):
            if not (v.deprecated_on and v.sunset and v.successor):
                out.append(f"{v.family}/{v.name}: needs deprecated_on, sunset and successor")
            elif v.sunset <= v.deprecated_on:
                out.append(f"{v.family}/{v.name}: sunset must come after deprecation")
            elif v.sunset < earliest_sunset(v.deprecated_on):
                out.append(f"{v.family}/{v.name}: sunset gives less than {NOTICE_MONTHS} months' "
                           f"notice (earliest {earliest_sunset(v.deprecated_on).isoformat()})")
            succ = find(v.family, v.successor) if v.successor else None
            if v.successor and (succ is None or succ.state == "retired"):
                out.append(f"{v.family}/{v.name}: successor must exist and still be served")
    for family in {v.family for v in VERSIONS}:
        if latest(family) is None:
            out.append(f"{family}: no current version")
    return out
