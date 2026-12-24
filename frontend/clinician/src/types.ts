import type { Vitals } from "@shared/Vitals";
import type { FollowUp } from "@shared/FollowUp";
import type { HandoffSummary } from "@shared/ResultHandoff";
import type { AttachmentRef } from "@shared/Attachments";
// Shapes returned by the backend's /api/v1/clinician endpoints.

export type Health = "ok" | "down" | "checking";

export interface Appointment {
  id: string;
  status: "requested" | "confirmed" | "cancelled";
  person: string;                       // the patient, as an id: names are not stored yet
  service: { id: string; name: string; mode: string };
  organization: { id: string; name: string };
  location: { id: string; name: string; address: string };
  starts_at: string;
  ends_at: string;
  local_start: string;                  // the clinic's wall clock, e.g. 2027-09-01T09:00:00
  local_zone: string;
  attendance: "attended" | "no_show" | null;   // set by the clinic after the visit time
  patient_name?: string | null;
  follow_up_note?: string | null; follow_up_of?: string | null;   // DEV-812: follow-up of that visit
  clinic_delay?: { minutes: number; said_at: string } | null;      // DEV-902: running behind
}

export interface Note {
  id: string; person: string; author: string; author_name: string; mine: boolean;
  note_date: string; state: "draft" | "signed" | "superseded"; version: number;
  supersedes: string | null; superseded_by: string | null; amend_reason: string | null;
  guardian_hidden?: boolean; erased?: boolean;
  identity_check_open?: boolean;
  diagnoses?: Diagnosis[]; has_diagnoses?: boolean;
  medications?: Medication[]; has_medications?: boolean;
  vitals?: Vitals; has_vitals?: boolean;
  follow_up?: FollowUp; has_follow_up?: boolean;
  follows_up?: string | null; follows_up_date?: string | null;     // DEV-813
  followed_up_by?: { id: string; note_date: string }[];
  organization?: string;
  attachments?: NoteAttachment[]; has_attachments?: boolean;
  signed_at: string | null; created_at: string; body?: string;
  addenda?: { id: string; author: string; added_at: string; body: string }[];
}

export interface PatientRow {
  id: string;
  patient_name?: string | null;
  basis: string;                        // why you may see them: appointment, referral, care team
  since: string;
  appointments: number;
}

export interface ServiceOption {
  id: string;
  name: string;
  organization: { id: string; name: string };
}

export interface Referral {
  id: string;
  patient: string;                       // the patient's id
  patient_name?: string | null;
  state: "issued" | "accepted" | "needs_info" | "declined";
  urgency: "routine" | "urgent";
  reason: string;
  decision_reason: string;               // why the clinic asked for more or declined
  decided_at: string | null;
  created_at: string;
  service: { id: string; name: string };
  organization: { id: string; name: string };
  escalated?: boolean;                   // nobody answered for too long
  responsible?: { id: string; name: string };
}

export interface Thread {
  id: string;
  subject: string;
  status: "open" | "closed";
  patient: string;                       // the patient's id
  patient_name?: string | null;
  last_message_at: string;
  erased?: boolean;                     // its content was erased after the retention period
  unread: number;
  unread_for_me?: number;                // what THIS login has not opened
}

export interface ThreadView extends Thread {
  messages: { id: string; side: "patient" | "staff"; body: string; at: string; mine: boolean; seen_at?: string | null; from?: string; attachments?: AttachmentRef[] }[];
}

export interface PartnerRequest {
  id: string; ref_no: string; kind: "lab_order" | "pharmacy_request" | "homecare_referral";
  partner: string; token: string; patient: string; patient_name?: string | null; label: string;
  urgency: "routine" | "urgent";
  state: "requested" | "accepted" | "declined" | "in_progress" | "result_available" | "reviewed" | "cancelled";
  received_at?: string | null;     // DEV-900: when the partner's list first showed it
  decision_note: string; result_ref: string; result_flag?: "" | "normal" | "abnormal" | "critical" | "unrated" | "unreadable"; critical_overdue?: boolean; has_summary?: boolean;
  result_version?: number; result_correction?: string | null; has_values?: boolean;
  /** The lab says this result is not final yet: it cannot be marked reviewed (DEV-370). */
  result_preliminary?: boolean;
  /** T-59: the one reminder went out for a critical result still not reviewed. */
  critical_reminded_at?: string | null;
  /** T-57: who took on the next step after the review. */
  followup_accepted?: boolean; followup_by_name?: string;
  created_at: string; result_at: string | null; reviewed_at: string | null;
  /** DEV-385: the patient is in an open duplicate-record case, so this is held. */
  identity_check_open?: boolean;
  /** DEV-385: the patient's dispute of this result, and why. */
  dispute?: "open" | "confirmed" | "not_theirs" | null;
  dispute_reason?: "not_me" | "wrong_values" | "wrong_test" | null;
  dispute_decision_note?: string;
  /** maruthi DEV-377: a withdrawn report; a correction after review needs it again. */
  withdrawn?: boolean; withdrawn_reason?: string;
  needs_rereview?: boolean; held?: boolean; held_mismatch?: boolean; fulfilment?: string | null;
  /** Where the follow-up of a reviewed result is (DEV-862), or null if nobody handed it on. */
  handoff?: HandoffSummary | null;
}

export interface ResultValue { name: string; code?: string; value: number | string; unit?: string; low?: number | null; high?: number | null; flag?: string; sent_value?: number; sent_unit?: string }
export interface ResultVersion { version: number; flag: string; summary: string; values?: ResultValue[]; result_ref: string; correction: string | null; delivered_at: string | null; reviewed: boolean; replaced_at: string; preliminary?: boolean }
export interface ResultSummary {
  id: string; flag: string; summary: string; result_ref: string; delivered_at: string | null;
  version?: number; correction?: string | null; earlier?: ResultVersion[]; values?: ResultValue[];
  preliminary?: boolean;
  patient_message?: string | null; patient_message_version?: number | null;   // DEV-811
}

/** A coded diagnosis on a visit note (DEV-344): a SNOMED CT concept, its words and a status. */
export interface Diagnosis { code: string; text: string; status: "confirmed" | "provisional" | "ruled_out" }

/** A structured active medication on a visit note (DEV-375): a dm+d / SNOMED CT concept, name, dose and status. */
export interface Medication { code: string; name: string; dose?: string; status: "active" | "suspended" | "stopped" }

/** A document or media file attached to a visit note (DEV-376). */
export interface NoteAttachment { id: string; filename: string; content_type: string; size: number; scan: "pending" | "clean" | "infected"; uploaded_at: string }
