// The only file that talks to the backend. Pages call these functions, never fetch().
import { ssoRequiredMessage } from "@shared/ssoRequired";
import { noteReadOnly, readOnlyMessage } from "@shared/readOnly";
import { isNotSwitchedOn, NOT_SWITCHED_ON } from "@shared/packMessage";
import { finishSignIn, makeTwoStepApi, needsSetUp, recheckIfAsked, SET_UP_FIRST } from "@shared/twoStepApi";
import { friendlyEmailError } from "@shared/EmailCard";
import { friendlyNameError } from "@shared/NameCard";
import { friendlyPasswordError } from "@shared/ChangePassword";
import type { Health, Overview } from "./types";

export class ApiError extends Error {
  constructor(message: string, readonly code?: string, readonly fields?: string[]) {
    super(message);
  }
}

export interface Session {
  token: string;
  tenantName: string;
  login: string;
  roles: { role: string; organization: { id: string; name: string } }[];
}

const SESSION_KEY = "zoiko.platform.session.v1";
let current: Session | null = null;

export function loadSession(): Session | null {
  // DEV ONLY shortcut: /?tenant=<id>&as=<login id> uses the unsigned dev token (backend dev flags).
  const q = new URLSearchParams(window.location.search);
  const tenant = q.get("tenant");
  const subject = q.get("as");
  if (import.meta.env.DEV && tenant && subject) {
    setSession({
      token: `dev:${tenant}:dev-idp:${subject}`, tenantName: "Zoiko Platform", login: subject,
      roles: [{ role: "R11", organization: { id: "", name: "" } }],
    });
    return current;
  }
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    current = raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    current = null;
  }
  return current;
}

export function setSession(session: Session | null): void {
  current = session;
  try {
    if (session) sessionStorage.setItem(SESSION_KEY, JSON.stringify(session));
    else sessionStorage.removeItem(SESSION_KEY);
  } catch {
    /* storage blocked: the session lives in memory only */
  }
}

export interface LoginReply {
  second_step?: boolean;          // two-step sign-in: the code is still to come (DEV-380)
  ticket?: string;
  must_set_up_two_step?: boolean;
  token: string;
  home: string;
  tenant: { id: string; name: string };
  actor: { login: string };
  roles: Session["roles"];
}

/** Every failure is the same message on purpose: the server does not say which part was wrong. */
export async function signIn(organization: string, login: string, password: string): Promise<LoginReply> {
  const res = await fetch("/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ organization, login, password }),
  });
  if (!(res.headers.get("Content-Type") ?? "").includes("json")) throw new ApiError("Cannot reach the server");
  const body = (await res.json()) as LoginReply & { title?: string; code?: string; fields?: string[] };
  if (res.status === 401) throw new ApiError("Wrong organization, login or password.", "UNAUTHENTICATED");
  const mustUseProvider = ssoRequiredMessage(body);
  if (mustUseProvider) throw new ApiError(mustUseProvider, "POLICY_DENIED");
  if (!res.ok) throw new ApiError(body.title ?? `Sign-in failed (${res.status})`, body.code);
  return body;
}

/** Sign out everywhere: the server revokes every token this person was issued. */
export async function signOutEverywhere(): Promise<void> {
  try {
    if (current) {
      await fetch("/api/v1/auth/logout", { method: "POST", headers: { Authorization: `Bearer ${current.token}` } });
    }
  } catch {
    /* we still forget the token below */
  }
  setSession(null);
}

async function v1<T>(path: string, init: RequestInit = {}, retried = false): Promise<T> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${current.token}` },
  });
  noteReadOnly(res);
  if (!(res.headers.get("Content-Type") ?? "").includes("json")) {
    throw new ApiError("The server sent something that is not JSON (is the backend reachable?)");
  }
  const body = (await res.json()) as T & { title?: string; code?: string };
  if (!res.ok) {
    // Two-step sign-in (DEV-380): a risky action may ask for the code again; then retry once.
    const sent = body as { code?: string; fields?: string[] };
    const fresh = retried || !current ? null : await recheckIfAsked(res.status, sent, current.token);
    if (fresh && current) {
      setSession({ ...current, token: fresh });
      return v1<T>(path, init, true);
    }
    if (needsSetUp(res.status, sent)) throw new ApiError(SET_UP_FIRST, "STEP_UP_REQUIRED");
    throw new ApiError(readOnlyMessage(res.status, body) ?? (isNotSwitchedOn(body.code) ? NOT_SWITCHED_ON : body.title ?? `Request failed (${res.status})`), body.code, sent.fields);
  }
  return body;
}

/** Each call is recorded in the platform tenant's own audit chain, so the page does not poll. */
/** Support adds a customer; its first administrator is emailed an invitation. */
export const addCustomer = (body: { customer: string; site: string; admin_email: string; kind?: string }) =>
  v1<{ customer: { id: string; name: string; site: string; kind: string } }>("platform/customers", {
    method: "POST", body: JSON.stringify(body),
  });

export const getOverview = () => v1<Overview>("platform/overview");

/** Website demo and partnership requests (DEV-451; screen DEV-476). Opening the list is recorded. */
export type InquiryStatus = "new" | "contacted" | "closed";
export type InquiryStep = "contacted" | "close" | "reopen";
export interface Inquiry {
  id: string; kind: string; topic: "demo" | "partner"; organization: string; city: string | null;
  name: string; email: string; phone: string; message: string; status: InquiryStatus;
  note: string; handled_by: string | null; handled_at: string | null; received_at: string;
}
export const listInquiries = async (status?: InquiryStatus) =>
  (await v1<{ items: Inquiry[] }>(`platform/inquiries?status=${status ?? ""}`)).items;   // empty = all
export const stepInquiry = async (id: string, step: InquiryStep, note: string) =>
  (await v1<{ item: Inquiry }>(`platform/inquiries/${encodeURIComponent(id)}/${step}`, {
    method: "POST", body: JSON.stringify({ note }),
  })).item;
/** What each customer still has to set up (DEV-376). */
export interface CompletenessRow {
  id: string; name: string; type: string; country: string; sites: number; sites_without_region: number;
  sites_without_hours: number; roles_outside_table: number; missing: string[];
}
export interface CompletenessData { customers: CompletenessRow[]; complete: number }
export const getCompleteness = () => v1<CompletenessData>("platform/completeness");
/** Appointments across every clinic customer (DEV-375). Counts only. */
export interface PlatformForecast {
  method: string; waiting_now: number;
  ahead: { week: string; booked: number; expected: number }[];
  missed: { week: string; recorded: number; missed: number; rate: number | null }[];
}
export const getPlatformForecast = () => v1<PlatformForecast>("platform/forecast");

/** Support opens or closes a customer's patient self-sign-up. */
export const setCustomerSignUp = (customerId: string, enabled: boolean) =>
  v1<{ customer: { id: string; name: string; self_registration: boolean } }>(
    `platform/customers/${encodeURIComponent(customerId)}/sign-up`,
    { method: "POST", body: JSON.stringify({ enabled }) });

/** Support opens the staff password form while a customer's identity provider is down, or ends it (AT-38, DEV-761). */
export const setSsoOutage = (customerId: string, change: { minutes: number; reason: string } | { end: true }) =>
  v1<{ customer: { id: string; name: string; until: string } }>(
    `platform/customers/${encodeURIComponent(customerId)}/sso-outage`,
    { method: "POST", body: JSON.stringify(change) });

/** Support records the country a customer operates in (an ISO code, or "" to clear it). */
export const setCustomerCountry = (customerId: string, country: string) =>
  v1<{ customer: { id: string; name: string; country: string } }>(
    `platform/customers/${encodeURIComponent(customerId)}/country`,
    { method: "POST", body: JSON.stringify({ country }) });

export interface ReleaseRow {
  id: string;
  version: string;
  summary: string;
  details: string;
  released_on: string;
  recorded_by: string;
}

/** The hand-written release log. Reading is allowed to support and safety staff; adding to support only. */
export const getReleases = async () => (await v1<{ releases: ReleaseRow[] }>("platform/releases")).releases;
export interface SuspensionRow {
  id: string;
  customer: string;
  customer_name: string;
  kind: "suspend" | "reinstate" | "end";   // end: the contract ends for good (H-05)
  reason: string;
  status: "pending" | "applied" | "rejected" | "cancelled";
  requested_by: string;
  decided_by: string;
  decision_note: string;
  decided_at: string | null;
  created_at: string;
  mine: boolean;                       // asked by the person who is signed in
  continuity_plan: string;             // who looks after patients still in the middle of something
  open_items: number;
  open_items_now: number | null;       // still open now: waiting requests and suspensions in force
}

/** Suspending or reinstating a customer takes two different support people. */
export const getSuspensions = async () => (await v1<{ suspensions: SuspensionRow[] }>("platform/suspensions")).suspensions;
export const requestSuspension = (customerId: string, action: SuspensionRow["kind"], reason: string, continuity_plan = "") =>
  v1<{ id: string }>(`platform/customers/${encodeURIComponent(customerId)}/suspension`, {
    method: "POST", body: JSON.stringify({ action, reason, continuity_plan }),
  });
export const approveSuspension = (id: string) =>
  v1<{ id: string }>(`platform/suspensions/${encodeURIComponent(id)}/approve`, { method: "POST", body: "{}" });
export const rejectSuspension = (id: string, note: string) =>
  v1<{ id: string }>(`platform/suspensions/${encodeURIComponent(id)}/reject`, { method: "POST", body: JSON.stringify({ note }) });
export const cancelSuspension = (id: string) =>
  v1<{ id: string }>(`platform/suspensions/${encodeURIComponent(id)}/cancel`, { method: "POST", body: "{}" });

export interface IncidentRow {
  id: string;
  title: string;
  severity: "sev0" | "sev1" | "sev2" | "sev3" | "unknown";
  happened_on: string;
  details: string;
  status: "open" | "resolved";
  resolution: string;
  resolved_on: string | null;
  recorded_by: string;
  resolved_by: string;
  assessed_by: string;
  assessment_note: string;
  safety_impact: boolean;
  handoff_note: string;
  handoff_by: string;
  // DEV-590: what shows the hand-off is in place, who checked it, and the last escalation
  handoff_by_ref: string; handoff_evidence: string; handoff_checked_by: string; handoff_checked_at: string | null;
  /** G-08 (DEV-645): the verified risk control of the hazard register the hand-off rests on. */
  handoff_control?: string | null;
  all_paged_at: string | null;
  // DEV-202: on call for it, and whether anyone has said "I have it"
  owner: string; deputy: string; owner_ref: string; deputy_ref: string;
  acknowledged_at: string | null; escalated_at: string | null;
  restoration_notice: string;
  /** G-10 (DEV-646): who it affected (tenant ids, or "*"), and who was emailed when it closed. */
  affected?: string[]; restoration_sent_at?: string | null;
  restoration_organizations?: number; restoration_addresses?: number;
  // AT37 (DEV-452): the regulator's country, the deadline and whether it was met
  country: string; report_due_at: string | null; reported_at: string | null;
  report_number: string; report_overdue: boolean;
  // G-09 (DEV-463): set when the incident is about one partner, not the platform itself
  partner_ref: string;
  // G-06 (DEV-470): a security incident; joint when it also touches patient safety
  security: boolean; joint: boolean;
  /** G-04 (DEV-479): 1 patient safety, 2 data isolation, 3 severity; null once resolved. */
  priority: 1 | 2 | 3 | null; priority_reason: "patient_safety" | "data_isolation" | "severity" | "";
  co_acknowledged_at: string | null; co_acknowledged_by: string;
  /** AT54 (DEV-484): the post-market follow-up a closed safety incident needs. */
  followup_due_on: string | null; followup_note: string; followup_by: string;
  followup_at: string | null; followup_overdue: boolean;
  /** AT38 (DEV-495): severity still unknown after the 4 hours a clinician has to evaluate it. */
  assessment_overdue: boolean;
}

/** AT37 (DEV-452): time limits for reporting to each country's regulator, by severity. */
export interface ReportingLimit { country: string; severity: string; hours: number }
export const getReportingLimits = async () =>
  (await v1<{ limits: ReportingLimit[] }>("platform/reporting-limits")).limits;
export const setReportingLimit = (country: string, severity: string, hours: number) =>
  v1<unknown>("platform/reporting-limits", { method: "POST", body: JSON.stringify({ country, severity, hours }) });
export const setIncidentCountry = (id: string, country: string) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/country`, {
    method: "POST", body: JSON.stringify({ country }) });
export const markIncidentReported = (id: string, report_number: string) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/reported`, {
    method: "POST", body: JSON.stringify({ report_number }) });
/** AT40 (DEV-452): notices to affected clinics, which each must acknowledge. */
export interface IncidentNotice {
  public_id: string; clinic: string; message: string; sent_at: string;
  acknowledged_at: string | null; acknowledgment_note: string;
}
export const getIncidentNotices = async (id: string) =>
  (await v1<{ notices: IncidentNotice[] }>(`platform/incidents/${encodeURIComponent(id)}/notices`)).notices;
export const sendIncidentNotice = (id: string, clinic: string, message: string) =>
  v1<{ notice: IncidentNotice }>(`platform/incidents/${encodeURIComponent(id)}/notices`, {
    method: "POST", body: JSON.stringify({ clinic, message }) });

/** The hand-written incident log. Reading: support and safety staff; adding and closing: support only. */
/** How many incidents are open together, and which to work first (G-04, DEV-479). */
export interface IncidentsAtOnce { open: number; simultaneous: boolean; first: string | null; first_reason: IncidentRow["priority_reason"] }
/** A verified risk control a safety incident's hand-off can rest on (DEV-645). */
export interface HandoffControl { id: string; control_no: string; description: string; hazard: string; hazard_title: string }
export const getIncidentLog = () =>
  v1<{ incidents: IncidentRow[]; at_once: IncidentsAtOnce; controls?: HandoffControl[] }>("platform/incidents");
export const getIncidents = async () => (await getIncidentLog()).incidents;
export const addIncident = (body: { title: string; severity: string; happened_on: string; details: string; safety_impact: boolean; security?: boolean }) =>
  v1<{ incident: IncidentRow }>("platform/incidents", { method: "POST", body: JSON.stringify(body) });
export const assessIncident = (id: string, severity: string, note: string) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/assess`, {
    method: "POST", body: JSON.stringify({ severity, note }),
  });
export const recordHandoff = (id: string, note: string, evidence: string, control: string) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/handoff`, {
    method: "POST", body: JSON.stringify({ note, evidence, control }),
  });
export const checkHandoff = (id: string, in_place: boolean, note: string) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/handoff-check`, {
    method: "POST", body: JSON.stringify({ in_place, note }),
  });
export const setAffected = (id: string, affected: string[]) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/affected`, {
    method: "POST", body: JSON.stringify({ affected }),
  });
export const flagSafety = (id: string) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/safety`, { method: "POST", body: "{}" });
export interface OnCallShift { id: string; owner: string; deputy: string; starts_at: string; ends_at: string }
export interface OnCallRota { covered_now: boolean; me: string; shifts: OnCallShift[] }
export const getRota = () => v1<OnCallRota>("platform/on-call");
export const addShift = (body: { owner: string; deputy: string; starts_at: string; ends_at: string }) =>
  v1<{ shift: OnCallShift }>("platform/on-call", { method: "POST", body: JSON.stringify(body) });
export const endShift = (id: string) =>
  v1<{ shift: OnCallShift }>(`platform/on-call/${encodeURIComponent(id)}/end`, { method: "POST", body: "{}" });
/** AT54 (DEV-619): a partner or country pack qualified again; a passed one starts a follow-up. */
export interface RequalificationRow {
  id: string; subject_kind: "connector" | "country_pack"; subject: string; subject_version: string;
  outcome: "passed" | "failed"; trigger: "change" | "incident"; incident: string | null; note: string;
  recorded_by: string; recorded_at: string; standing_failure: boolean;
  followup_due_on: string | null; followup_note: string; followup_by: string;
  followup_at: string | null; followup_overdue: boolean;
}
export interface NewRequalification {
  subject_kind: string; subject: string; outcome: string; trigger: string; note: string; incident?: string;
}
export const getRequalifications = () =>
  v1<{ requalifications: RequalificationRow[] }>("platform/requalifications");
export const recordRequalification = (body: NewRequalification) =>
  v1<{ requalification: RequalificationRow }>("platform/requalifications", { method: "POST", body: JSON.stringify(body) });
export const recordRequalificationFollowup = (id: string, note: string) =>
  v1<{ requalification: RequalificationRow }>(`platform/requalifications/${encodeURIComponent(id)}/followup`, {
    method: "POST", body: JSON.stringify({ note }),
  });
export const recordFollowup = (id: string, note: string) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/followup`, {
    method: "POST", body: JSON.stringify({ note }),
  });
export const resolveIncident = (id: string, resolution: string, restoration_notice = "") =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/resolve`, {
    method: "POST", body: JSON.stringify({ resolution, restoration_notice }),
  });
/** People Zoiko named: key recovery holders, the CTO and the Clinical safety lead (DEV-396/397). */
export interface NamedPerson {
  public_id: string; title: "key_recovery" | "cto" | "clinical_safety_lead"; holder: string; holder_name: string;
  key_id: string; envelope_code: string; appointed_by_name: string;
  status: "waiting_for_the_person" | "confirmed" | "withdrawn"; created_at: string;
}
export interface NamedPeople {
  named: NamedPerson[]; key_holders_confirmed: number; key_holders_needed: number; can_name: boolean; me: string;
}
export const getNamedPeople = () => v1<NamedPeople>("platform/named-roles");
export const namePerson = (title: string, holder: string, envelope_code = "") =>
  v1<{ named: NamedPerson }>("platform/named-roles", { method: "POST", body: JSON.stringify({ title, holder, envelope_code }) });
export const namedStep = (id: string, step: "confirm" | "withdraw") =>
  v1<{ named: NamedPerson }>(`platform/named-roles/${encodeURIComponent(id)}/${step}`, { method: "POST", body: "{}" });
/** A customer's AI permit, as a Zoiko officer sees it (DEV-399). */
export interface CustomerAiPermit {
  id: string; feature_id: string; purpose: string; lane: string; level: string; state: string;
  approvers: number; zoiko_signed: boolean; expiry: string | null;
}
export const getCustomerAiPermits = async (customer: string) =>
  (await v1<{ permits: CustomerAiPermit[] }>(`platform/ai-permits?customer=${encodeURIComponent(customer)}`)).permits;
export const signCustomerAiPermit = (customer: string, permit: string) =>
  v1<{ permit: CustomerAiPermit }>(`platform/ai-permits/${encodeURIComponent(customer)}/${encodeURIComponent(permit)}/sign`, { method: "POST", body: "{}" });
/** Who is responsible for what (DEV-419): Zoiko once, and each hospital. Counts only. */
export interface HospitalResponsibilities {
  id: string; name: string; type: string; status: string;
  administrators: number; receptionists: number; doctors: number; sites: number;
  sites_without_referral_answerer: number; journeys: string[]; two_step_required: boolean;
  staff_with_two_step: number; staff: number; gaps: string[];
}
export interface Responsibilities {
  zoiko: {
    support_officers: number; safety_officers: number; key_holders: string[]; key_holders_needed: number;
    cto: string[]; clinical_safety_lead: string[]; waiting_to_confirm: number; gaps: string[];
  };
  hospitals: HospitalResponsibilities[];
}
export const getResponsibilities = () => v1<Responsibilities>("platform/responsibilities");
export interface OnCallPerson { id: string; name: string }
export const getOnCallStaff = async () =>
  (await v1<{ staff: OnCallPerson[] }>("platform/incidents/on-call-staff")).staff;
export const assignIncident = (id: string, owner: string, deputy: string) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/assign`, {
    method: "POST", body: JSON.stringify({ owner, deputy }),
  });
export const acknowledgeIncident = (id: string) =>
  v1<{ incident: IncidentRow }>(`platform/incidents/${encodeURIComponent(id)}/acknowledge`, { method: "POST", body: "{}" });
export interface TimelineEntry { kind: string; by: string; note: string; at: string }
export const getIncidentTimeline = async (id: string) =>
  (await v1<{ timeline: TimelineEntry[] }>(`platform/incidents/${encodeURIComponent(id)}/timeline`)).timeline;

export interface Indicator { value: number | null; target: number; burn_rate: number | null; meeting: boolean | null }
export interface SloReport {
  windows: { window_minutes: number; requests: number; availability: Indicator; latency: Indicator }[];
  routes: { route: string; requests: number; server_errors: number; mean_seconds: number }[];
  targets: { availability: number; latency_seconds: number; latency_share: number };
  limits: string[];
  email?: { breaker: "open" | "closed"; failures_in_a_row: number; open_until: string | null; times_opened: number; waiting: number };
  breaker_history?: { service: string; kind: "opened" | "closed"; at: string; failures: number; seconds_open: number | null }[];
  push?: { breaker: "open" | "closed"; failures_in_a_row: number; open_until: string | null; times_opened: number; waiting: number };
  texts: {
    provider: string; breaker: "open" | "closed"; failures_in_a_row: number; open_until: string | null;
    times_opened: number; queue: Record<string, number>; receipts: Record<string, number>; rejected?: number; unconfirmed?: number;
  };
}
export const getSlo = () => v1<SloReport>("platform/slo");

export interface MatrixData {
  requirements: { public_id: string; source: string; req_id: string; group: string; title: string;
    status: "met" | "partly" | "not_built"; evidence: string }[];
  summary: Record<string, { total: number; met: number; partly: number; not_built: number }>;
  can_write: boolean;
}
export const getMatrix = (source: string, status: string) =>
  v1<MatrixData>(`platform/traceability?source=${encodeURIComponent(source)}&status=${encodeURIComponent(status)}`);
export const updateRequirement = (id: string, status: string, evidence: string) =>
  v1<unknown>(`platform/traceability/${encodeURIComponent(id)}/update`,
    { method: "POST", body: JSON.stringify({ status, evidence }) });
export const importMatrixSeed = () =>
  v1<{ added: number; changed: number; unchanged: number }>("platform/traceability/import",
    { method: "POST", body: JSON.stringify({ seed: true }) });

export interface ReleaseReadiness {
  public_id: string;
  release_ref: string;
  build: string;
  cell: string;
  country: string;
  capabilities: string[];
  tuple_digest: string;
  author: string;
  decision: "no_go" | "g3_ready" | "g4_authorized";
  recorded_decision: "no_go" | "g3_ready" | "g4_authorized";
  blockers: string[];
  requirements: {
    gate: string; requirement: string; status: "signed" | "missing" | "expired" | "vetoed";
    signer: string; role: string; reference: string; expires_on: string | null; note: string;
  }[];
}
export const getReleasesReadiness = async () => (await v1<{ releases: ReleaseReadiness[] }>("platform/readiness")).releases;
export const createRelease = (body: { release_ref: string; build: string; cell: string; country: string; capabilities: string[] }) =>
  v1<{ release: ReleaseReadiness }>("platform/readiness", { method: "POST", body: JSON.stringify(body) });
export const releaseStep = (id: string, step: "sign" | "veto" | "evaluate", body: Record<string, unknown>) =>
  v1<{ release: ReleaseReadiness }>(`platform/readiness/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify(body) });

export interface PackManifest {
  settings: { data_request_days: number | null; emergency_number: string; default_language: string; time_zone: string; emergency_text?: Record<string, string>; min_group?: number; region?: string; cells?: string[]; quiet_hours?: { start: string; end: string }; emergency_alternatives?: { name: string; phone: string }[] };
  capabilities: Record<string, boolean>;
  evidence: Record<string, string>;
  validity: { expires_on: string | null; evidence_until?: Record<string, string> };
}
export interface PackRow {
  id: string;
  pack_ref: string;
  country: string;
  service: string;
  revision: number;
  status: "draft" | "validated" | "expert_review" | "signed" | "suspended" | "retired";
  manifest: PackManifest;
  content_hash: string;
  note: string;
  author: string;
  created_at: string;
  approvals: Record<string, { by: string; at: string }>;
  missing: string[];
  expired: boolean;
  days_left: number | null;                             // until the review date (DEV-604)
  no_purpose: string[];                                 // asked for, with no approved statement (DEV-612)
  signature: { key_id: string; valid: boolean } | null;   // DEV-210: null unless signed
  owner: string;                                        // who answers for this pack, "" if nobody yet (DEV-733)
  owner_id: string;
}
/** Per country with a pack: what a signed, current pack switches on now, and for how many customers. */
export interface PackCountry { country: string; on: string[]; customers: number }
export interface PacksData { packs: PackRow[]; enforced: boolean; countries: PackCountry[] }
export const getPacksData = () => v1<PacksData>("platform/packs");
/** What signing a pack would change, without changing anything (DEV-178). */
export interface PackPreflight {
  pack_ref: string; revision: number; country: string; status: string; missing: string[];
  would_enable: string[]; already_enabled: string[]; newly_enabled: string[]; changes_nothing: boolean;
  /** AT-16 (DEV-660): settings that contradict a pack in force; signing is refused while any. */
  conflicts?: string[];
  /** AT-14 (DEV-658): the activation really run in a rolled-back savepoint. */
  rehearsal?: { customers: number; changed: string[]; rolled_back: boolean;
    after: { emergency_number: string | null; data_request_days: number | null; min_group: number | null } };
}
export const getPackPreflight = async (id: string) =>
  (await v1<{ preflight: PackPreflight }>(`platform/packs/${encodeURIComponent(id)}/preflight`)).preflight;
export const getPacks = async () => (await getPacksData()).packs;
export const createPack = (body: { pack_ref: string; country: string; service: string; manifest: PackManifest }) =>
  v1<{ pack: PackRow }>("platform/packs", { method: "POST", body: JSON.stringify(body) });
export const packStep = (id: string, step: string, body: Record<string, unknown> = {}) =>
  v1<{ pack: PackRow }>(`platform/packs/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify(body) });

export const addRelease = (body: { version: string; summary: string; released_on: string; details: string }) =>
  v1<{ release: { id: string } }>("platform/releases", { method: "POST", body: JSON.stringify(body) });

async function ping(path: string): Promise<Health> {
  try {
    const res = await fetch(path, { cache: "no-store" });
    return res.ok ? "ok" : "down";
  } catch {
    return "down";
  }
}

export async function checkHealth(): Promise<{ api: Health; database: Health }> {
  const [api, database] = await Promise.all([ping("/healthz"), ping("/readyz")]);
  return { api, database };
}

/** Change the signed-in person's password. The server ends every other session and returns a fresh
 *  token for this one, which replaces the stored token so this tab stays signed in. */
export async function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  if (current?.token.startsWith("dev:")) {
    throw new Error("A development link has no password. Sign in with your login and password to change it.");
  }
  try {
    const body = await v1<{ token: string }>("auth/change-password", {
      method: "POST", body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    if (current) setSession({ ...current, token: body.token });
  } catch (e) {
    throw friendlyPasswordError(e);
  }
}

export async function verifyEmail(token: string): Promise<boolean> {
  try {
    const res = await fetch("/api/v1/auth/verify-email", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function resetPassword(token: string, password: string): Promise<void> {
  const res = await fetch("/api/v1/auth/reset-password", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token, password }),
  });
  if (res.ok) return;
  const body = (await res.json().catch(() => ({}))) as { fields?: string[] };
  if (res.status === 422 && body.fields?.[0] === "password") {
    throw new ApiError("That password is too short or too easy to guess. Use a longer one that is not your email.", "VALIDATION_FAILED");
  }
  throw new ApiError("This link has expired or was already used. Ask for a new one.", "BAD_LINK");
}

export const getEmailStatus = async () => (await v1<{ email: { email: string; verified: boolean } }>("me")).email;

/** Set or change this person's email address (the current password is required). */
export async function setEmail(email: string, currentPassword: string) {
  try {
    return await v1<{ email: string; verified: boolean; sent: boolean }>("auth/email", {
      method: "POST", body: JSON.stringify({ email, current_password: currentPassword }),
    });
  } catch (e) {
    throw friendlyEmailError(e);
  }
}

export async function resendVerification(): Promise<"sent" | "wait"> {
  try {
    await v1("auth/resend-verification", { method: "POST", body: "{}" });
    return "sent";
  } catch (e) {
    if ((e as { code?: string }).code === "RATE_LIMITED") return "wait";
    throw e;
  }
}

export const getDisplayName = async () => (await v1<{ display_name: string }>("me")).display_name;

/** Choose the name this person is shown by (typed by them, not verified). */
export async function saveDisplayName(name: string): Promise<string> {
  try {
    return (await v1<{ name: string }>("auth/display-name", {
      method: "POST", body: JSON.stringify({ name }),
    })).name;
  } catch (e) {
    throw friendlyNameError(e);
  }
}

export async function clearDisplayName(): Promise<void> {
  await v1("auth/display-name", { method: "DELETE" });
}

/** The hazard register. Reading: support and safety staff; deciding: safety officers only. */
export interface HazardRow {
  id: string; ref_no: string; library: "product" | "ai"; title: string; hazardous_situation: string;
  exposure_path: string; affected_groups: string; severity: number; probability: number;
  basis_method: string; residual_risk: string; owner: string; linked_build: string;
  assessed_by: string; reviewer: string; status: "OPEN" | "VERIFIED" | "REJECTED" | "ACCEPTED" | "RETIRED";
  assessed: boolean;
}
export const getHazards = async () =>
  v1<{ me: string; can_decide: boolean; hazards: HazardRow[] }>("platform/hazards");
const hazardPost = (id: string, action: string, body: unknown) =>
  v1<{ hazard: HazardRow }>(`platform/hazards/${encodeURIComponent(id)}/${action}`, { method: "POST", body: JSON.stringify(body) });
export const assessHazard = (id: string, body: {
  severity: number; probability: number; residual_risk: string; basis_method: string; hazardous_situation: string;
}) => hazardPost(id, "assess", body);
export const reviewHazard = (id: string, verdict: "verified" | "rejected", note: string) =>
  hazardPost(id, "review", { verdict, note });
export const acceptHazard = (id: string, note: string) => hazardPost(id, "accept", { note });
export const retireHazard = (id: string, reason: string) => hazardPost(id, "retire", { reason });

/** A customer's partner waits for three checks by Zoiko support before it can have a secret. */
export type PartnerCheckName = "identity" | "legal" | "security" | "sandbox_test" | "licence" | "independent_test" | "dpia";   // DEV-401
export interface PartnerCheckRow {
  public_id: string; customer_ref: string; customer_name: string; label: string; key_id: string;
  allowed_types: string[]; checks: Partial<Record<PartnerCheckName, boolean>>; created_at: string;
}
export const getPartnerChecks = async () => (await v1<{ partners: PartnerCheckRow[] }>("platform/partner-checks")).partners;
export const recordPartnerCheck = (customer: string, client: string, check: PartnerCheckName, note: string) =>
  v1<{ client: unknown }>(`platform/partner-checks/${encodeURIComponent(customer)}/${encodeURIComponent(client)}/${check}`, {
    method: "POST", body: JSON.stringify({ note }),
  });

/** What each capability is for (GHE-08 AT01): proposed by staff, approved by a different safety officer. */
export interface PurposeRow {
  public_id: string; capability: string; version: number; statement: string;
  classification: "administrative" | "clinical_support" | "regulated";
  intended_users: string; legal_manufacturer: string; allowed_roles?: string[]; allowed_specialties?: string[];
  min_age?: number | null; max_age?: number | null; marketing_claim?: string;
  excluded_conditions?: string[];          // DEV-786: condition codes it is NOT approved for
  care_operator_required?: boolean; care_operator?: string;
  status: "draft" | "approved" | "superseded" | "retired"; note: string; created_at: string;
  reclassifies: boolean; reviews: number; reviews_needed: number;
  rto_minutes: number | null;          // H-09 (DEV-471): recovery-time objective
}
export const getPurposes = async () => v1<{ purposes: PurposeRow[]; capabilities: string[]; conditions?: Record<string, string> }>("platform/purposes");
export const proposePurpose = (body: {
  capability: string; statement: string; classification: string; intended_users: string; legal_manufacturer: string;
  rto_minutes?: number | null; allowed_roles?: string[]; allowed_specialties?: string[];
  min_age?: number | null; max_age?: number | null; marketing_claim?: string; excluded_conditions?: string[];
  care_operator_required?: boolean; care_operator?: string;
}) => v1<{ purpose: PurposeRow }>("platform/purposes", { method: "POST", body: JSON.stringify(body) });
/** The legal manufacturers a safety officer has checked; a regulated statement may name only these (GHE-08 AT05, DEV-703). */
export interface ManufacturerRow { public_id: string; name: string; status: "active" | "retired"; created_at: string }
export const getManufacturers = () => v1<{ manufacturers: ManufacturerRow[]; can_decide: boolean }>("platform/manufacturers");
export const addManufacturer = (name: string) =>
  v1<{ manufacturer: ManufacturerRow }>("platform/manufacturers", { method: "POST", body: JSON.stringify({ name }) });
export const retireManufacturer = (id: string) =>
  v1<{ manufacturer: ManufacturerRow }>(`platform/manufacturers/${encodeURIComponent(id)}/retire`, { method: "POST", body: "{}" });

/** The care operators a safety officer has checked; a statement that needs one may name only these (GHE-08 AT06, DEV-707). */
export interface CareOperatorRow { public_id: string; name: string; status: "active" | "retired"; created_at: string }
export const getCareOperators = () => v1<{ care_operators: CareOperatorRow[]; can_decide: boolean }>("platform/care-operators");
export const addCareOperator = (name: string) =>
  v1<{ care_operator: CareOperatorRow }>("platform/care-operators", { method: "POST", body: JSON.stringify({ name }) });
export const retireCareOperator = (id: string) =>
  v1<{ care_operator: CareOperatorRow }>(`platform/care-operators/${encodeURIComponent(id)}/retire`, { method: "POST", body: "{}" });
export interface ClaimVersion {
  public_id: string; version: number; status: string; marketing_claim: string; changed: boolean; reclassifies: boolean;
  trail: { what: string; at: string; by: string }[];
}
export const getClaimHistory = (capability: string) =>
  v1<{ capability: string; versions: ClaimVersion[] }>(`platform/purposes/${encodeURIComponent(capability)}/claims`);
export const purposeStep = (id: string, step: "approve" | "retire", reason = "") =>
  v1<{ purpose: PurposeRow }>(`platform/purposes/${encodeURIComponent(id)}/${step}`, {
    method: "POST", body: JSON.stringify({ reason }),
  });

// ------------------------------------------------------------------ partner certification (DEV-230)
export interface ConnectorCert {
  public_id: string; connector_key: string; profile_version: string;
  stage: "sandbox" | "certified" | "live" | "suspended";
  enrolled_by: string; certified_by: string; live_by: string; note: string; created_at: string;
  /** T-44 (DEV-611): what it is certified for; nothing is certified or live without all three. */
  regions?: string[]; use_cases?: string[]; contract_ref?: string; scoped?: boolean;
  /** GHE-18 C-08 (DEV-644): the contract's speed terms; a slower answer counts against the circuit. */
  max_response_ms?: number | null; failures_to_open?: number | null;
  /** T-48 (DEV-612): how it authenticates, its compatibility check, and a carried-over version. */
  auth_scheme?: string; compatibility?: Compatibility; carried_from_version?: string | null;
  /** T-47 (DEV-744): each approval step, signed; `signed` is false when a signature no longer holds. */
  approvals?: { step: "enrolled" | "certified" | "live"; actor: string; at: string; valid: boolean }[]; signed?: boolean;
}
export interface Compatibility {
  ok: boolean; problems: string[]; risk: "new" | "low" | "high"; reasons: string[];
  against: { profile_version: string; auth_scheme: string } | null;
  profile_version: string; auth_scheme: string; checked_at: string;
}
export interface ConnectorRow {
  connector_key: string; profile_version: string; simulated: boolean; certification: ConnectorCert | null;
  changed?: boolean;                                 // certified before, not as it is now (DEV-614)
  cancels?: boolean;                                 // cancellations are sent to it (DEV-615)
  auth_scheme?: string; change?: Compatibility | null;
  source?: "built_in" | "plugin" | "http";
}
export interface NotLoaded { name: string; reason: string }
/** A partner developer's application for certification (DEV-373). */
export interface CertApplicationRow {
  id: string; connector_key: string; profile_version: string; note: string;
  status: "submitted" | "accepted" | "declined"; applicant: string; decision_note: string;
  created_at: string; stage: string | null; known_here: boolean;
}
export const getConnectors = () =>
  v1<{ connectors: ConnectorRow[]; can_write: boolean; can_attest: boolean; not_loaded?: NotLoaded[]; applications?: CertApplicationRow[] }>("platform/connectors");
export const decideCertApplication = (id: string, step: "accept" | "decline", note = "") =>
  v1<{ application: CertApplicationRow }>(`platform/certification-applications/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify({ note }) });
export const connectorStep = (key: string, step: "enrol" | "scope" | "certify" | "carry_over" | "live" | "suspend", body: Record<string, unknown> = {}) =>
  v1<{ certification: ConnectorCert }>(`platform/connectors/${encodeURIComponent(key)}/${step}`, { method: "POST", body: JSON.stringify(body) });

// Partners' local codes and their SNOMED CT match (DEV-322).
export interface CodeMapping {
  id: string; source_system: string; source_code: string; source_display: string; target_code: string | null;
  state: "unmapped" | "proposed" | "approved" | "rejected"; seen_count: number; last_seen_at: string | null;
  proposed_by: string | null; proposed_by_name: string; decided_by: string | null; decided_by_name: string;
  decided_at: string | null; reject_reason: string | null;
}
export const getCodeMaps = () =>
  v1<{ mappings: CodeMapping[]; me: string; can_propose: boolean; can_decide: boolean }>("platform/codemaps");
export const codeMapStep = (id: string, step: "propose" | "approve" | "reject", body: { target_code?: string; reason?: string } = {}) =>
  v1<{ mapping: CodeMapping; released?: number }>(`platform/codemaps/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify(body) });

// Services a clinic withdrew for safety, waiting for the clinical safety officer (DEV-643, GHE-18 C-10).
export interface SafetyHold {
  id: string; name: string; reason: string; held_at: string; clinic: string; customer: { id: string; name: string };
}
export const getSafetyHolds = () => v1<{ holds: SafetyHold[]; can_clear: boolean }>("platform/safety-holds");
export const clearSafetyHold = (customer: string, service: string, note: string) =>
  v1<{ service: { id: string; name: string } }>(
    `platform/safety-holds/${encodeURIComponent(customer)}/${encodeURIComponent(service)}/clear`,
    { method: "POST", body: JSON.stringify({ note }) });

// The unit each test's values are filed in, and approved conversions (DEV-622, GHE-08 AT44).
export interface UnitRule {
  id: string; concept_code: string; unit: string; target_unit: string | null; factor: string | null;
  state: CodeMapping["state"]; seen_count: number; last_seen_at: string | null;
  proposed_by: string | null; proposed_by_name: string; decided_by: string | null; decided_by_name: string;
  decided_at: string | null; reject_reason: string | null;
}
export const getUnits = () =>
  v1<{ units: UnitRule[]; me: string; can_propose: boolean; can_decide: boolean }>("platform/units");
export const unitStep = (id: string, step: "propose" | "approve" | "reject", body: { target_unit?: string; factor?: string; reason?: string } = {}) =>
  v1<{ unit: UnitRule; released?: number }>(`platform/units/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify(body) });

// Regional support's view of delivery attempts (GHE-13 T-54, DEV-328): status only.
export interface SupportAttempt {
  public_id: string; event_type: string; state: string; attempts: number; next_attempt_at: string;
  last_status: number | null; last_error: string | null; created_at: string; delivered_at: string | null;
}
export interface AttemptCustomer {
  id: string; name: string; status: string; counts: Record<string, number>; attempts: SupportAttempt[]; fhir_held: number;
}
export const getDeliveryAttempts = async () => (await v1<{ customers: AttemptCustomer[] }>("platform/delivery-attempts")).customers;

// ------------------------------------------------------------------ two-step sign-in (DEV-380)
/** The session as it is now (the two-step set-up swaps in a fresh token). */
export const getSession = (): Session | null => current;
/** The code after the password: the same reply a one-step sign-in gives. */
export const finishSecondStep = (ticket: string, code: string) => finishSignIn<LoginReply>(ticket, code);
export const twoStepApi = makeTwoStepApi(
  <T,>(path: string, body?: unknown) =>
    body === undefined ? v1<T>(path) : v1<T>(path, { method: "POST", body: JSON.stringify(body) }),
  (token) => { if (current) setSession({ ...current, token }); },
);

// ------------------------------------------------------------------ short-term support access (DEV-381)
export interface SupportAccessRow {
  id: string; requester: string; ticket: string; reason: string; scopes: string[]; minutes: number;
  state: "requested" | "lapsed" | "active" | "expired" | "refused" | "ended";
  asked_at: string; decided_by: string; decided_at: string | null; ends_at: string | null;
  ended_by: string; ended_at: string | null; uses: number; last_used_at: string | null; working_from?: string;
  customer: { id: string; name: string };
}
export interface SupportAccessData {
  access: SupportAccessRow[];
  customers: { id: string; name: string }[];
  scopes: { code: string; label: string }[];
  minutes: number[];
}
/** The plain-words message for a refused support-access call. */
function supportError(e: unknown): Error {
  const err = e as { code?: string } | null;
  if (err?.code === "POLICY_DENIED") return new Error("Not allowed: support access needs the support role and two-step sign-in on (My account). A look also needs the grant to be active and to include that view. If you work from another country, that country also needs an open transfer corridor.");
  if (err?.code === "CONFLICT_VERSION") return new Error("You already have an open request or grant at this customer, or it has already ended.");
  if (err?.code === "VALIDATION_FAILED") return new Error("Check the request: a ticket number, a reason of at least 10 characters, at least one view and a length.");
  return e instanceof Error ? e : new Error("That did not work");
}
async function supportCall<T>(run: () => Promise<T>): Promise<T> {
  try { return await run(); } catch (e) { throw supportError(e); }
}
export const getSupportAccess = () => supportCall(() => v1<SupportAccessData>("platform/support-access"));
export const askSupportAccess = (body: { customer: string; ticket: string; reason: string; scopes: string[]; minutes: number; working_from?: string }) =>
  supportCall(() => v1<{ access: SupportAccessRow }>("platform/support-access", { method: "POST", body: JSON.stringify(body) }));
export const endSupportAccess = (customer: string, id: string) =>
  supportCall(() => v1<{ access: SupportAccessRow }>(`platform/support-access/${encodeURIComponent(customer)}/${encodeURIComponent(id)}/end`, { method: "POST", body: "{}" }));
export const lookSupportAccess = (customer: string, id: string, scope: string) =>
  supportCall(() => v1<{ scope: string; view: Record<string, unknown> }>(`platform/support-access/${encodeURIComponent(customer)}/${encodeURIComponent(id)}/${encodeURIComponent(scope)}`));

// ------------------------------------------------------------------ hazard controls and the trace (DEV-382)
export interface HazardControlRow {
  id: string; hazard: string; control_no: string; kind: "preventive" | "detection" | "fallback" | "monitoring";
  description: string; implementation: string; test_ref: string; test: "found" | "missing" | "not_shipped";
  /** T-45 (DEV-656): its result in the latest recorded CI run; null when none was ever recorded. */
  ci?: string | null;
  state: "proposed" | "verified" | "withdrawn"; proposed_by: string; verified_by: string;
  verified_at: string | null; verified_build: string; evidence_note: string;
  withdrawn_by: string; withdrawn_reason: string; created_at: string;
}
export interface HazardTrace {
  hazards: { id: string; ref_no: string; title: string; status: string; residual_risk: string; controls: HazardControlRow[]; verified_controls: number }[];
  gaps: { without_verified_control: number; accepted_without_verified_control: number; controls_waiting: number; tests_missing: number };
  can_decide: boolean;
}
export const getHazardControls = async (hazard: string) =>
  (await v1<{ controls: HazardControlRow[] }>(`platform/hazards/${encodeURIComponent(hazard)}/controls`)).controls;
export const proposeHazardControl = (hazard: string, body: { kind: string; description: string; implementation: string; test_ref: string }) =>
  v1<{ control: HazardControlRow }>(`platform/hazards/${encodeURIComponent(hazard)}/controls`, { method: "POST", body: JSON.stringify(body) });
export const hazardControlStep = (control: string, step: "verify" | "withdraw", text: string) =>
  v1<{ control: HazardControlRow }>(`platform/hazard-controls/${encodeURIComponent(control)}/${step}`, {
    method: "POST", body: JSON.stringify(step === "verify" ? { note: text } : { reason: text }),
  });
export const getHazardTrace = () => v1<HazardTrace>("platform/hazard-trace");

// ------------------------------------------------------------------ outgoing addresses (DEV-384)
export interface EgressPermit {
  id: string; customer: string; customer_name: string; host: string; purpose: "webhook" | "connector";
  state: "proposed" | "approved" | "refused" | "revoked"; proposed_by: string; decided_by: string;
  decided_at: string | null; reason: string; asked_at: string;
}
export interface EgressData {
  permits: EgressPermit[]; mode: string; customers: { id: string; name: string }[]; can_decide: boolean;
}
export const getEgress = () => v1<EgressData>("platform/egress");
export const proposeEgress = (customer: string, host: string, purpose: string) =>
  v1<{ state: string }>("platform/egress", { method: "POST", body: JSON.stringify({ customer, host, purpose }) });
export const decideEgress = (id: string, step: "approve" | "refuse" | "revoke", reason: string, dataCountry = "GB") =>
  v1<{ permit: EgressPermit }>(`platform/egress/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify({ reason, data_country: dataCountry }) });

// ------------------------------------------------------------------ message templates (DEV-386)
export interface MessageTemplate {
  key: string; channel: "email" | "text"; class: string; audience: string; subject: string; body: string;
  variables: string[]; exposure: string; version: string; wording: string; approved: boolean;
  clinical_by: string; privacy_by: string; approved_at: string | null; previous_wording: string | null; held: number;
  /** Texts only (TC35, DEV-628): parts at its longest; a translation that does not fit goes in English. */
  length?: { encoding: "gsm7" | "ucs2"; units: number; parts: number; max_parts: number; fits: boolean };
}
export interface TemplatesData { templates: MessageTemplate[]; mode: string; may_sign_as: string[] }
export const getTemplates = () => v1<TemplatesData>("platform/templates");
export const signTemplate = async (channel: string, key: string, as: "clinical" | "privacy") =>
  (await v1<{ template: { approved: boolean; released: number } }>(
    `platform/templates/${encodeURIComponent(channel)}/${encodeURIComponent(key)}/approve`,
    { method: "POST", body: JSON.stringify({ as }) })).template;

// ------------------------------------------------------------------ error budget (DEV-388)
export interface Budget {
  target: number; requests: number; failures: number; allowed_failures: number; used: number;
  remaining: number; state: "healthy" | "warning" | "exhausted" | "not_enough_traffic";
}
export interface RateLimitSummary {
  mode: string; window_minutes: number; limits: Record<string, number>;
  throttled_by_kind: Record<string, number>; active_throttles: number;
}
export interface ErrorBudget {
  window_days: number; budgets: { availability: Budget; latency: Budget };
  burn: { last_hour: { availability: number; latency: number; requests: number }; last_6_hours: { availability: number; latency: number; requests: number } };
  /** The whole-journey indicator from the synthetic check (E-04); it does not hold a release. */
  journey?: Budget & { runs: number; failed_by_step: Record<string, number>; last_run: { at: string; ok: boolean; failed_step: string } | null };
  alerts: { alert: string; runbook: string }[]; exhausted: boolean; recording: boolean; runbooks: string[];
  rate_limits?: RateLimitSummary;
  /** GHE-20 E-04 (DEV-823): each journey the pretend user walks, over the same window. */
  journeys?: Record<string, {
    runs: number; good: number; share: number | null; last_failed_step: string;
    target: number; state: "healthy" | "below_target" | "not_enough_runs";      // DEV-825
  }>;
}
export const getErrorBudget = () => v1<ErrorBudget>("platform/error-budget");
/** A safety officer lets one release go on while the budget is used up (at most 7 days). */
export const overrideBudget = (id: string, reason: string, days: number) =>
  v1<{ release: ReleaseReadiness }>(`platform/readiness/${encodeURIComponent(id)}/budget-override`, {
    method: "POST", body: JSON.stringify({ reason, days }),
  });
/** How the account page's card of outside sign-ins calls the API as this person. */
export const securityCall = <T,>(path: string, body?: unknown): Promise<T> =>
  v1<T>(path, body === undefined ? {} : { method: "POST", body: JSON.stringify(body) });
/** GHE-18 E-10 (DEV-741): how long an unaccepted clinical handoff may wait before the clinic
 *  administrator is told. A safety officer proposes it and a different one approves it. */
export interface EscalationProtocolRow {
  id: string; revision: number; wait_hours: number; basis: string;
  status: "proposed" | "approved" | "superseded" | "rejected";
  proposed_by: string; decided_by: string; note: string; decided_at: string | null; created_at: string;
}
export const getEscalationProtocols = () =>
  v1<{ protocols: EscalationProtocolRow[]; can_decide: boolean; wait_hours: number | null; me: string }>("platform/escalation-protocols");
export const proposeEscalation = (wait_hours: number, basis: string) =>
  v1<{ protocol: EscalationProtocolRow }>("platform/escalation-protocols", { method: "POST", body: JSON.stringify({ wait_hours, basis }) });
export const decideEscalation = (id: string, decision: "approve" | "reject", reason = "") =>
  v1<{ protocol: EscalationProtocolRow }>(`platform/escalation-protocols/${encodeURIComponent(id)}/${decision}`, { method: "POST", body: JSON.stringify({ reason }) });

// Moving patient data between two countries: each country approves on its own (AT-23, DEV-751).
export interface TransferCorridor {
  public_id: string; source_country: string; receiving_country: string; purpose: string;
  state: "requested" | "approved" | "refused" | "revoked"; requested_by: string | null; reason: string;
  source_approved_by: string | null; receiving_approved_by: string | null; created_at: string;
}
export interface TransferData { corridors: TransferCorridor[]; purposes: string[]; can_write: boolean; can_attest: boolean }
export const getTransfers = () => v1<TransferData>("platform/transfers");
export const askTransfer = (body: { source: string; receiving: string; purpose: string; reason: string }) =>
  v1<{ corridor: TransferCorridor }>("platform/transfers", { method: "POST", body: JSON.stringify(body) });
export const stepTransfer = (id: string, step: "approve-source" | "approve-receiving" | "end", reason = "") =>
  v1<{ corridor: TransferCorridor }>(`platform/transfers/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify({ reason }) });

// What the telemetry export filter allows and has refused (A-03, DEV-754): kinds and counts only.
export interface TelemetryFilterData {
  allowed_labels: string[]; max_characters: number; max_words: number;
  refused: { kind: string; count: number }[]; refused_total: number;
}
export const getTelemetryFilter = () => v1<TelemetryFilterData>("platform/telemetry-filter");

// Totals across every customer with small groups hidden (E-09, DEV-763): counts only.
export interface AggregatesData {
  minimum_group: number;
  measures: { measure: string; total: number | null; groups: { country: string; count: number | null }[] }[];
}
export const getAggregates = () => v1<AggregatesData>("platform/aggregates");

// Whether the cell is running without the global control plane (AT-18, DEV-757).
export interface ControlPlaneState { lost: boolean; mode: string; refused: { kind: string; label: string }[]; still_works: string[] }
export const getControlPlane = () => v1<ControlPlaneState>("platform/control-plane");

// A dry-run check of a proposed failover or restore (A-08, D-03, D-04, D-05; DEV-755).
export interface FailoverPlan {
  source_country: string; target_country: string; target_policy: string[]; vendor: string;
  witnesses_total: number; witnesses_down: number; old_primary_fenced: boolean;
  fence_epoch: number; last_fence_epoch: number;
}
export interface FailoverVerdict { allowed: boolean; vetoes: string[]; continuity: boolean }
export interface RestoreGap { restored_to: string; gap_seconds: number; objective_seconds: number; within_objective: boolean }
export const checkFailover = (plan: FailoverPlan) =>
  v1<{ verdict: FailoverVerdict }>("platform/recovery-check", { method: "POST", body: JSON.stringify(plan) });
export interface BackupCoverage { last_backup_at: string; age_hours: number; allowed_hours: number; covered: boolean; objective_at_risk: boolean }
export const checkBackup = (last_backup_at: string) =>
  v1<{ backup: BackupCoverage }>("platform/recovery-check", { method: "POST", body: JSON.stringify({ last_backup_at }) });
export interface LogReach { reach: string | null; source: "replica_replay" | "wal_archive" | "unknown" }
// Where the database's own logs reach, read from the database (D-03, DEV-799).
export const readLogReach = () =>
  v1<{ logs: LogReach }>("platform/recovery-check", { method: "POST", body: JSON.stringify({ read_logs: true }) });
export const checkRestore = (asked_for: string, logs_reach: string) =>
  v1<{ restore: RestoreGap }>("platform/recovery-check", { method: "POST", body: JSON.stringify({ asked_for, logs_reach }) });
