"""The catalogue of events this product publishes, and the AsyncAPI 3.0 document built from it
(GHE-13 T-02, DEV-151).

Every event is a flat set of references (see foundation/outbox.py: no names, no free text). This
module says which events exist, which thing each is about, and which reference fields it carries.
A test reads the source and fails if code publishes an event that is not listed here, or this list
names one nobody publishes, so the catalogue cannot silently go stale. Each entry gets a schema
hash, so a change to what an event carries shows up as a changed hash in review.

Each field has a type (DEV-600): a `*_ref` field is a plain identifier; a state, status or the like
lists the values its model field allows (read from the model, so the two cannot differ); anything
else is short text. The outbox checks every published value against this (outbox.py), and the
document says what a receiver gets around the data (the envelope)."""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from typing import Any

# The outbox's own rule for references (outbox._NAME): public ids, and words such as "system".
REF_PATTERN = r"^[A-Za-z0-9_.:-]{1,64}$"
TEXT_MAX = 128          # foundation.payloads.MAX_STRING
# (subject, field) -> "app.Model.field": the values allowed are that model field's own choices,
# looked up by name so this foundation module imports no product module.
CHOICES: dict[tuple[str, str], str] = {
    ("booking", "status"): "scheduling.Booking.status",
    ("booking", "attendance"): "scheduling.Booking.attendance",
    ("waitlist", "state"): "waitlist.WaitEntry.state",
    ("waitlist", "reason"): "waitlist.WaitEntry.closed_reason",
    ("referral", "state"): "referral.Referral.state",
    ("consent", "state"): "consent.ConsentGrant.state",
    ("workflow", "state"): "orchestration.WorkflowInstance.state",
    ("workflow", "overlay"): "orchestration.WorkflowInstance.overlay",
    ("match_case", "state"): "trust.MatchCase.state",
    ("person", "status"): "trust.Person.identity_status",
    ("external_operation", "state"): "connector.ExternalOperation.state",
}

# type -> (what it is about, fields always present, fields sometimes present)
_BOOKING = ("booking", ("booking_ref", "slot_ref", "service_ref", "status"), ("side", "actor_ref"))
_REFERRAL = ("referral", ("referral_ref", "state"), ("actor_ref",))
# A partner operation moved on: which one, what kind, what it is about, and where it now stands.
_OPERATION = (
    "external_operation", ("operation_ref", "operation_type", "subject_ref", "state"), ())
_ENTRY = ("waitlist", ("entry_ref", "state"), ("actor_ref",))          # who joined or left
_ENTRY_SYSTEM = ("waitlist", ("entry_ref", "state"), ())                # done by the product

EVENTS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "booking.requested.v1": _BOOKING,
    "booking.confirmed.v1": _BOOKING,
    "booking.cancelled.v1": _BOOKING,
    "booking.rescheduled.v1": _BOOKING,
    "booking.reminder.v1": _BOOKING,
    "booking.attendance.v1": ("booking", ("booking_ref", "status", "attendance"), ()),
    "slot.opened.v1": ("service", ("service_ref",), ()),
    "waitlist.offered.v1": ("waitlist", ("entry_ref", "state"), ()),
    "waitlist.joined.v1": _ENTRY,
    "waitlist.left.v1": _ENTRY,
    "waitlist.booked.v1": _ENTRY_SYSTEM,
    "waitlist.returned.v1": _ENTRY_SYSTEM,
    # Closed, and why: booked (with the booking), left or died. The journey follows it (DEV-407).
    "waitlist.closed.v1": ("waitlist", ("entry_ref", "state", "reason"), ("booking_ref",)),
    "message.sent.v1": ("thread", ("thread_ref", "side"), ("actor_ref",)),
    "referral.issued.v1": _REFERRAL,
    "referral.decided.v1": _REFERRAL,
    "referral.acknowledged.v1": _REFERRAL,
    # A doctor broke the glass, and the clinic's administrator reviewed it (DEV-797).
    "emergency.access_opened.v1": ("emergency_access", ("access_ref", "organization_ref"), ()),
    "emergency.access_reviewed.v1": ("emergency_access", ("access_ref",), ()),
    "rights.requested.v1": ("rights_case", ("case_ref",), ()),
    "rights.withdrawn.v1": ("rights_case", ("case_ref", "side"), ()),
    "rights.closed.v1": ("rights_case", ("case_ref", "actor_ref"), ()),
    # A clinic erased this patient's record pointers past the keeping period (DEV-369).
    "reference.erased.v1": ("person", ("person_ref", "organization_ref"), ()),
    "family.decided.v1": ("family", ("grant_ref", "outcome"), ()),
    "delegation.revoked.v1": ("delegation", ("grant_ref", "delegate_ref"), ()),
    "delegation.age_review.v1": ("delegation", ("grant_ref", "person_ref"), ()),
    "consent.changed.v1": ("consent", ("consent_ref", "purpose", "state"), ()),
    "identity.subject.proofed.v1": ("person", ("person_ref", "outcome", "status"), ()),
    "connector.operation.confirmed.v1": _OPERATION,
    "connector.operation.rejected.v1": _OPERATION,
    "professional.privilege.revoked.v1": (
        "role_assignment", ("assignment_ref", "actor_ref", "role_code", "organization_ref"), ()),
    "claim.consent_needed.v1": ("claim", ("claim_ref", "person_ref"), ()),
    "exchange.consent_needed.v1": ("exchange_request", ("request_ref", "person_ref", "kind"), ()),
    "exchange.reviewed.v1": ("exchange_request", ("request_ref", "person_ref", "kind"), ()),
    # DEV-810: a follow-up the doctor asked for is near and not booked: remind the patient.
    # Only the patient and the clinic: a note's id never leaves the cell.
    "note.follow_up_due.v1": ("person", ("person_ref", "organization_ref"), ()),
    # GHE-16 TC39 (DEV-449): a patient must be contacted another way, and someone did.
    "comms.contact_needed.v1": ("contact_fallback", ("fallback_ref", "organization_ref"), ()),
    "comms.contact_done.v1": ("contact_fallback", ("fallback_ref", "actor_ref"), ()),
    "integration.partner_notice.v1": ("partner_notice",
                                      ("notice_ref", "person_ref", "notice", "kind"), ()),
    "integration.partner_workflow.v1": ("inbound_event", ("message_ref", "kind"), ()),
    "workflow.changed.v1": ("workflow", ("instance_ref", "kind", "state", "overlay"), ()),
    # DEV-827 (WF-T27): a workflow a partner's key acted on was cancelled; sent only to that
    # partner's own webhook addresses (receiver kind "partner").
    "partner_workflow.cancelled.v1": ("workflow", ("instance_ref", "partner_client_ref", "state"),
                                      ()),
    # GHE-16 TC57 (DEV-769): staff ask a partner that worked on a workflow for an update. By
    # reference only; the partner's address is sent it as a FHIR CommunicationRequest.
    "partner_workflow.update_requested.v1": (
        "workflow", ("instance_ref", "partner_client_ref", "request_ref"), ()),
    "access.denied.v1": ("access_decision", ("operation", "purpose", "reason"), ()),
    # Possible duplicate patients (DEV-180) and merging them (DEV-365). Published since DEV-180 but
    # missed by the catalogue (the type is built with an f-string); listed now.
    "patient.link.review_required.v1": ("match_case", ("case_ref", "state"), ()),
    "patient.link.corrected.v1": ("match_case", ("case_ref", "state"), ()),
    "patient.link.merged.v1": ("match_case", ("case_ref", "state"), ()),
    "patient.link.unmerged.v1": ("match_case", ("case_ref", "state"), ()),
    "connector.operation.accepted.v1": _OPERATION,
    "connector.operation.unknown.v1": _OPERATION,
    "connector.operation.dead.v1": _OPERATION,
    "connector.operation.held.v1": _OPERATION,    # T-55 (DEV-607): its partner was switched off
    "connector.operation.cancelled.v1": _OPERATION,  # T-35 (DEV-609): withdrawn before sending
}

# Sent straight to a partner when it is being verified, not through the outbox: listed so a partner
# can see it, but not part of the published-event scan.
DIRECT: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "webhook.ping.v1": ("webhook", ("challenge",), ()),
}


def _all() -> dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]]:
    return {**EVENTS, **DIRECT}


@lru_cache(maxsize=64)
def _choices(source: str) -> tuple[str, ...]:
    from django.apps import apps

    app, model, field = source.split(".")
    found = apps.get_model(app, model)._meta.get_field(field).choices or []
    return tuple(sorted(str(value) for value, _ in found))


def field_schema(about: str, name: str) -> dict[str, Any]:
    if name.endswith("_ref"):
        return {"type": "string", "pattern": REF_PATTERN}
    source = CHOICES.get((about, name))
    if source:
        return {"type": "string", "enum": list(_choices(source))}
    return {"type": "string", "maxLength": TEXT_MAX}


def schema_of(event_type: str) -> dict[str, Any]:
    about, always, sometimes = _all()[event_type]
    props = {name: field_schema(about, name) for name in (*always, *sometimes)}
    return {"type": "object", "additionalProperties": False, "required": list(always),
            "properties": props, "x-aggregate": about}


def off_catalogue(event_type: str, body: dict[str, Any]) -> list[str]:
    """The fields of `body` whose value the catalogue does not allow (names only, never values)."""
    if event_type not in _all():
        return []
    props = schema_of(event_type)["properties"]
    wrong = []
    for name, value in body.items():
        rule = props.get(name)
        if rule is None:
            continue                       # a field nobody listed is refused elsewhere
        if not isinstance(value, str) or (
                "enum" in rule and value not in rule["enum"]) or (
                "pattern" in rule and not re.match(rule["pattern"], value)) or (
                len(value) > rule.get("maxLength", TEXT_MAX)):
            wrong.append(name)
    return sorted(wrong)


# What a receiver gets: the event's data inside this envelope (integration.services._body_of).
ENVELOPE = {
    "type": "object", "additionalProperties": False,
    "required": ["id", "type", "occurred_at", "aggregate", "data"],
    "properties": {
        "id": {"type": "string", "format": "uuid"},
        "type": {"type": "string", "description": "The event's name, e.g. booking.confirmed.v1"},
        "occurred_at": {"type": "string", "format": "date-time"},
        "aggregate": {"type": "object", "additionalProperties": False,
                      "required": ["type", "ref"],
                      "properties": {"type": {"type": "string"},
                                     "ref": {"type": "string", "pattern": REF_PATTERN}}},
        "data": {"type": "object", "description": "The message payload described per event."},
    },
}


def schema_hash(event_type: str) -> str:
    canonical = json.dumps(schema_of(event_type), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def build_asyncapi() -> dict[str, Any]:
    channels: dict[str, Any] = {}
    messages: dict[str, Any] = {}
    operations: dict[str, Any] = {}
    for event_type in sorted(_all()):
        key = event_type.replace(".", "_")
        messages[key] = {
            "name": event_type, "contentType": "application/json",
            "payload": schema_of(event_type), "x-schema-hash": schema_hash(event_type)}
        channels[key] = {
            "address": event_type,
            "messages": {key: {"$ref": f"#/components/messages/{key}"}}}
        operations[f"publish_{key}"] = {
            "action": "send", "channel": {"$ref": f"#/channels/{key}"},
            "summary": f"Zoiko publishes {event_type}"}
    return {
        "asyncapi": "3.0.0",
        "info": {"title": "Zoiko Access events", "version": "1.0.0",
                 "description": "Events carry references only: never a name, a message or a "
                                "reason. No examples are included. Each payload arrives as the "
                                "`data` of the Envelope schema (webhook.ping.v1 is sent as is)."},
        "channels": channels, "operations": operations,
        "components": {"messages": messages, "schemas": {"Envelope": ENVELOPE}},
    }
