// Shapes returned by the staff console's partner connection, journey and integration endpoints
// (backend/api/console.py). References, states and codes only: no patient names or details.

export type OperationState =
  | "pending" | "sent" | "accepted" | "confirmed" | "rejected" | "unknown" | "dead" | "cancelled" | "withdrawn";

export interface ConnectorOp {
  public_id: string;
  connector_key: string;
  operation_type: string;
  subject_ref: string;
  organization_ref: string;
  state: OperationState;
  attempts: number;
  polls: number;
  settled: { checked_by: string; reference: string } | null;   // set when a person settled it
  partner_ref: string;
  last_code: string;
  last_error: string;
  created_at: string;
  sent_at: string | null;
  finished_at: string | null;
  /** True only when the partner itself confirmed. A person settling it by hand is never this. */
  source_confirmed: boolean;
  /** T-55/T-63: held because the partner was switched off; settled by a person, from what doubt, and how. */
  held?: boolean; settled_by_person?: boolean; settled_from?: string | null; resolution_note?: string;
}

export interface ExceptionsData {
  can_act: boolean;
  connector: { attention: ConnectorOp[]; waiting: ConnectorOp[]; recent: ConnectorOp[] };
}

export interface OperationHistory {
  operation_ref: string;
  state: OperationState;
  chain_ok: boolean;
  bad_seq: number | null;
  events: { seq: number; event_type: string; state_after: string; code: string; occurred_at: string; by: string }[];
}

export interface BookingSystem {
  /** The partner connector that confirms this clinic's bookings; "" means the clinic confirms by hand. */
  system: string;
  options: { key: string; label: string }[];
  can_set: boolean;
}

// ---- identity matching and identity checks (backend/api/identity.py) -------------------------------
export type MatchState = "possible_match" | "matched_pending_auth" | "linked" | "split_review" | "closed_not_same";
export type MatchFactor = "same" | "close" | "transposed" | "differ" | "missing";

export interface MaskedPerson {
  id: string;
  at_this_clinic: boolean;
  /** All a reviewer sees of a patient: initials, birth year and the last two phone digits. */
  initials: string;
  birth_year: string;
  phone_end: string;
}

export interface MergeInfo {
  id: string;
  state: "merged" | "unmerged";
  kept: string;
  ended: string;
  login_moved: boolean;
  /** Rows that could not move because the surviving record already had the same thing. */
  left_behind: number;
  /** Guardian and doctor access that stays on the ended record and must be approved again. */
  access_not_carried: number;
  /** Records a merge never moves (clinical notes, bills, claims, lab requests, data requests, sharing choices). */
  not_moved: number;
  moved: number;
}

export interface MatchCase {
  public_id: string;
  ref_no: string;
  state: MatchState;
  factors: { name: MatchFactor; birth_date: MatchFactor; phone: MatchFactor };
  flags: string[];
  confidence: "high" | "medium";
  critical: boolean;
  recheck_requested: boolean;
  first_reviewer: string;
  you_agreed_first: boolean;
  created_at: string;
  updated_at: string;
  people: MaskedPerson[];
  history: { seq: number; action: string; state_after: string; note: string; occurred_at: string; by: string }[];
  chain_ok: boolean;
  /** The merge in force for this case, if the two records have been merged. */
  merge: MergeInfo | null;
  /** Records made while the two were merged, to be checked after the merge was undone. */
  repair: { kept: string; added: Record<string, number>; checked_by: string; checked_at: string | null } | null;
}

export interface MatchesData {
  cases: MatchCase[]; can_decide: boolean;
  /** AT-14 (DEV-655): may give a critical match's second agreement (a clinician or administrator). */
  can_authorize?: boolean;
}

export interface IdentityInfo {
  status: "verified" | "unverified";
  checked_on: string | null;
  valid_until: string | null;
  clinic: string;
  /** Why a patient is not verified right now ("" when they are or were never checked). */
  why_not: "" | "withdrawn" | "check_failed" | "expired" | "details_changed";
  /** Staff only: a possible duplicate of this patient is waiting for a decision. */
  under_review?: boolean;
}

export interface IdentityCheck {
  id: string;
  evidence_type: string;
  outcome: "passed" | "failed";
  clinic: string;
  by: string;
  checked_at: string;
  valid_until: string | null;
  withdrawn: boolean;
  withdraw_reason: string;
}

export interface IdentityData { identity: IdentityInfo; history?: IdentityCheck[] }

// ---- insurance status (backend/api/insurance.py, DEV-368): insurance only, never a full member id ----
export type CoverState = "covered" | "ending_soon" | "none_in_force" | "not_shared";

export interface InsurancePatient {
  id: string;
  patient_name: string | null;
  state: CoverState;
  /** A visit at this clinic that is still to come and has not been cancelled. */
  upcoming_visit: boolean;
  /** Empty unless the patient chose to share their insurance with staff. */
  insurer: string;
  plan: string;
  valid_until: string | null;
  member_last4: string;
}

export interface InsuranceStatusData {
  counts: { patients: number; covered: number; ending_soon: number; none_in_force: number; not_shared: number; needs_attention: number };
  ending_soon_days: number;
  patients: InsurancePatient[];
  attention: InsurancePatient[];
}

// ---- billing & claims overview (backend/api/billing.py): insurance only, no money yet ---------------

export interface BillingPatient {
  id: string;
  patient_name: string | null;
  state: CoverState;
  /** A visit at this clinic that is still to come and has not been cancelled. */
  upcoming_visit: boolean;
  /** Empty unless the patient chose to share their insurance with staff. */
  insurer: string;
  plan: string;
  valid_until: string | null;
  member_last4: string;
}

export interface BillingData {
  counts: { patients: number; covered: number; ending_soon: number; none_in_force: number; not_shared: number; needs_attention: number };
  ending_soon_days: number;
  patients: BillingPatient[];
  attention: BillingPatient[];
}
