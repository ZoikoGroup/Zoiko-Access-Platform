"""Notifications: short messages the system sends to a patient about their care.

Addressed to a PERSON (the patient record), not a login, so a guardian with an approved proxy can
see a child's notifications and a patient's own login sees theirs. The text is written in the
patient's tenant, by the worker, from the booking itself: events never carry it.
"""
from __future__ import annotations

from django.db import models

from foundation.models import CellScopedModel


class ReportSchedule(CellScopedModel):
    """Whether a clinic's administrators get the weekly summary email (counts only). Off until the
    clinic administrator turns it on; one row per clinic (DEV-392, from the maruthi branch)."""

    organization_ref = models.CharField(max_length=22)
    weekly = models.BooleanField(default=False)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="reportsched_scope_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant_id", "organization_ref"], name="reportsched_one_per_clinic"),
        ]


class EmailPreference(CellScopedModel):
    """Whether this LOGIN wants a short email when something changes about its own care. Off until
    the person turns it on (and an email is only ever sent to an address they confirmed)."""

    actor_ref = models.CharField(max_length=22)           # trust Actor.public_id
    enabled = models.BooleanField(default=False)
    # Quiet hours (TC30): routine reminder emails wait until the window ends. Minutes after local
    # midnight, 0 to 1439, in `quiet_zone`; both empty means no quiet hours.
    quiet_start = models.PositiveSmallIntegerField(null=True, blank=True)
    quiet_end = models.PositiveSmallIntegerField(null=True, blank=True)
    quiet_zone = models.CharField(max_length=40, blank=True, default="")
    # DEV-194: also send a short text (never with care details) to the patient's own number.
    texts_enabled = models.BooleanField(default=False)
    # DEV-198: a keyed fingerprint of the number this login proved it holds, and when.
    phone_digest = models.CharField(max_length=64, blank=True, default="")
    phone_verified_at = models.DateTimeField(null=True, blank=True)
    # DEV-334: a clinician's own mobile number for urgent alerts, ENCRYPTED, and whether they want
    # a text when a result they ordered comes back critical.
    alert_phone_enc = models.TextField(blank=True, default="")
    critical_texts = models.BooleanField(default=False)
    # DEV-336: an administrator's text when partner requests have been on hold over 3 days, at
    # most once a day (the last day one was queued).
    hold_texts = models.BooleanField(default=False)
    hold_texted_on = models.DateField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="emailpref_scope_idx")]
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "actor_ref"], name="comms_one_pref_each"),
        ]


class Notification(CellScopedModel):
    person_ref = models.CharField(max_length=22)          # trust Person.public_id
    kind = models.CharField(max_length=32)                # booking_requested, ...
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=300)
    booking_ref = models.CharField(max_length=22, blank=True, default="")
    batch_ref = models.CharField(max_length=22, blank=True, default="")   # TC24: NoticeBatch
    source_event_id = models.UUIDField()                  # the event that caused it
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [
            models.Index(fields=["cell_id", "tenant_id"], name="notif_scope_idx"),
            models.Index(fields=["person_ref", "created_at"], name="notif_person_idx"),
        ]
        constraints = [
            # One notification per event, even if a bug ever ran the handler twice.
            models.UniqueConstraint(
                fields=["tenant_id", "source_event_id"], name="comms_one_per_event"
            ),
        ]


class PhoneCheck(CellScopedModel):
    """One code texted to prove a phone number (DEV-198). Only fingerprints are kept: never the
    code, never the number."""

    actor_ref = models.CharField(max_length=22)
    number_digest = models.CharField(max_length=64)
    code_digest = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id", "actor_ref"],
                                name="phonecheck_actor_idx")]


class UrgentFailure(CellScopedModel):
    """A critical result whose orderer no channel could reach (DEV-381): no confirmed email and no
    text. Clinic staff see it on the Dashboard with the clinic's urgent contact, and record when
    a person reached the doctor. It is never shown as delivered."""

    orderer_ref = models.CharField(max_length=22)
    request_ref = models.CharField(max_length=22, blank=True, default="")
    resolved_by_ref = models.CharField(max_length=22, blank=True, default="")
    resolved_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True, default="")
    # GHE-16 TC62 (DEV-458): when the only route was an email, the alert waits here, unseen, on
    # that email. If it fails or bounces (every urgent route down), it opens on the Dashboard;
    # once the mail server takes it, it is closed by the system.
    email_ref = models.CharField(max_length=22, blank=True, default="")
    waiting_on_email = models.BooleanField(default=False)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id"], name="urgentfail_scope_idx")]



class PushSubscription(CellScopedModel):
    """One device (a browser, or the app added to a phone's home screen) where this LOGIN asked to
    get push notifications (A11). The push address and keys are ENCRYPTED; only a keyed fingerprint
    of the address is compared, so the same device signing up twice stays one row. Ended, never
    deleted: when the person turns it off, signs out, or the push service says it is gone."""

    actor_ref = models.CharField(max_length=22)
    endpoint_digest = models.CharField(max_length=64)
    target_enc = models.TextField()
    label = models.CharField(max_length=60, blank=True, default="")
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=16, blank=True, default="")   # turned_off, gone

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id", "actor_ref"],
                                name="pushsub_actor_idx")]
        constraints = [
            models.UniqueConstraint(fields=["tenant_id", "endpoint_digest"],
                                    condition=models.Q(ended_at__isnull=True),
                                    name="comms_one_live_push_per_device"),
        ]


class ContactProblem(CellScopedModel):
    """A report that a confirmed phone number or email address reaches the wrong person (GHE-16
    TC15 and TC46): the number was recycled to someone else, or a message went to the wrong
    recipient. The address stops counting as confirmed, nothing still queued for it goes, and
    nothing is resent automatically; a wrong recipient also opens a safety incident. Append-only:
    the database refuses UPDATE and DELETE, so the report stays as evidence. Only a keyed
    fingerprint of the address is kept, never the address."""

    actor_ref = models.CharField(max_length=22)            # the login whose contact it was
    person_ref = models.CharField(max_length=22, blank=True, default="")
    channel = models.CharField(max_length=8)               # phone, email
    kind = models.CharField(max_length=16)                 # recycled, wrong_recipient
    destination_digest = models.CharField(max_length=64, blank=True, default="")
    source = models.CharField(max_length=8)                # self, staff
    reported_by_ref = models.CharField(max_length=22)
    note = models.CharField(max_length=200, blank=True, default="")
    cancelled = models.PositiveIntegerField(default=0)     # messages stopped before sending
    incident_ref = models.CharField(max_length=22, blank=True, default="")

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id", "actor_ref"],
                                name="contactprob_actor_idx")]


class NoticeBatch(CellScopedModel):
    """One notice sent by a clinic to many patients at once (GHE-16 TC16), and its recall if it
    was sent by mistake (TC24, DEV-434). Counts only: who was held back is in the audit. A recall
    removes the in-app notices and stops what has not left yet; what already left is counted, not
    hidden, because a sent email, text or push cannot be taken back."""

    organization_ref = models.CharField(max_length=22)
    notice = models.CharField(max_length=32)
    created_by_ref = models.CharField(max_length=22)
    sent = models.PositiveIntegerField(default=0)
    withheld = models.PositiveIntegerField(default=0)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    withdrawn_by_ref = models.CharField(max_length=22, blank=True, default="")
    removed_in_app = models.PositiveIntegerField(default=0)   # in-app notices taken away
    seen_before = models.PositiveIntegerField(default=0)      # of those, already opened
    stopped = models.PositiveIntegerField(default=0)          # emails, texts, pushes not sent
    already_out = models.PositiveIntegerField(default=0)      # sent before the recall

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id", "organization_ref", "created_at"],
                                name="noticebatch_org_idx")]


class ContactNeeds(CellScopedModel):
    """How a patient needs to be contacted (GHE-16 TC39, DEV-449): the way that works for them (the
    app and email, a phone call, a letter, in person, or through a carer) and any access needs, from
    a fixed list (large print, sign language...). Set by the patient, someone who acts for them, or
    their clinic. One row a patient; a change replaces it and is audited."""

    person_ref = models.CharField(max_length=22)
    preferred_way = models.CharField(max_length=16, default="digital")
    needs = models.JSONField(default=list)                 # fixed codes, see contact_needs.NEEDS
    note = models.CharField(max_length=200, blank=True, default="")
    # The language an interpreter must speak (or the sign language), as the patient or clinic wrote
    # it, e.g. "Polish" or "BSL" (DEV-620). Kept only while an interpreter need is recorded.
    language = models.CharField(max_length=40, blank=True, default="")
    recorded_by_ref = models.CharField(max_length=22)

    class Meta(CellScopedModel.Meta):
        constraints = [models.UniqueConstraint(fields=["tenant_id", "person_ref"],
                                               name="comms_one_needs_each")]


class ContactFallback(CellScopedModel):
    """An important update that the app, email, text or push could not carry to a patient, or that
    they asked to hear another way (GHE-16 TC39, DEV-449). The clinic's work queue gets a "contact
    this patient another way" item until someone records what they did. Only references and fixed
    codes: what the update was about is read from the patient's own notice."""

    person_ref = models.CharField(max_length=22)
    organization_ref = models.CharField(max_length=22)     # the clinic that contacts them
    notice_kind = models.CharField(max_length=32)          # booking_cancelled...
    reason = models.CharField(max_length=16)               # no_channel, asked
    source_event_id = models.UUIDField()
    status = models.CharField(max_length=8, default="open")    # open, done
    outcome = models.CharField(max_length=16, blank=True, default="")
    note = models.CharField(max_length=200, blank=True, default="")
    recorded_by_ref = models.CharField(max_length=22, blank=True, default="")
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta(CellScopedModel.Meta):
        indexes = [models.Index(fields=["cell_id", "tenant_id", "person_ref"],
                                name="contactfb_person_idx")]
        constraints = [models.UniqueConstraint(fields=["tenant_id", "source_event_id"],
                                               name="comms_one_fallback_per_event")]
