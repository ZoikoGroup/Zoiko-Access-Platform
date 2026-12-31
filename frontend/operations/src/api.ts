import { noteReadOnly, readOnlyMessage } from "@shared/readOnly";
import type { ResultHandoffData } from "@shared/ResultHandoff";
import { ssoRequiredMessage } from "@shared/ssoRequired";
import type { StoredStage } from "@shared/StageList";
import type { PushApi, PushState } from "@shared/PushCard";
import type { NewQualification, Privilege, Qualification } from "@shared/Qualifications";
// The only file that talks to the backend. Pages call these functions, never fetch().
import { pagePath } from "@shared/paging";
import { isNotSwitchedOn, NOT_SWITCHED_ON } from "@shared/packMessage";
import { finishSignIn, makeTwoStepApi, needsSetUp, recheckIfAsked, SET_UP_FIRST } from "@shared/twoStepApi";
import type { IdentityData, InsuranceStatusData, MatchesData, MergeInfo } from "./consoleTypes";
import type { BookingHistoryData } from "@shared/BookingHistory";
import type { AttachmentPayload, AttachmentRef } from "@shared/Attachments";
import type { Step } from "@shared/StepHistory";
import { friendlyEmailError } from "@shared/EmailCard";
import { friendlyNameError } from "@shared/NameCard";
import { friendlyPasswordError } from "@shared/ChangePassword";
import type { BillingData, ExceptionsData, OperationHistory } from "./consoleTypes";
import type { BookingRow, BusinessHours, BusinessHoursData, Claim, ClaimAttachment, ClinicSettings, Compliance, CoverageRow, Dashboard, Directory, Escalation, ExchangeRequest, FamilyRequest, FeeRow, FhirQuarantineItem, FreeTime, Health, InboundEvent, IncomingReferral, InvoiceRow, LocationRow, Me, MessageThread, PartnerClient, PatientRow, Profile, ProviderRow, ReferralInbox, Reports, RightsCase, ServiceRow, ThreadView, WaitingRow, WebhookDelivery, WebhookEndpoint, WorkItem, WorkflowDefinitions, WorkflowHistory, WorkflowInstance } from "./types";

export class ApiError extends Error {
  constructor(message: string, readonly code?: string, readonly fields: string[] = []) {
    super(message);
  }
}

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

// ---------------------------------------------------------------------------------------
// Session and staff actions use the real /api/v1 endpoints with a signed token from sign-in.
// ---------------------------------------------------------------------------------------
export interface Session {
  token: string;            // signed session token (or an unsigned dev token in development)
  tenantId: string;
  tenantName: string;
  login: string;
  roles: { role: string; organization: { id: string; name: string } }[];
}

/** What the clinic-operations screens need: the organization this person manages. */
export interface Staff {
  organization: string;
  organizationName: string;
}

const SESSION_KEY = "zoiko.ops.session.v2";
let current: Session | null = null;

export function loadSession(): Session | null {
  // DEV ONLY shortcut: /?tenant=<id>&as=<login id> uses the unsigned dev token (backend dev flags).
  const q = new URLSearchParams(window.location.search);
  const tenant = q.get("tenant");
  const subject = q.get("as");
  if (import.meta.env.DEV && tenant && subject) {
    setSession({
      token: `dev:${tenant}:${q.get("issuer") ?? "dev-idp"}:${subject}`, tenantId: tenant, tenantName: "(dev link)",
      login: subject, roles: [{ role: "R04", organization: { id: q.get("org") ?? "", name: "(dev link)" } }],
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

export function staffFromSession(session: Session | null): Staff | null {
  const r = session?.roles.find((x) => x.role === "R04" || x.role === "R13");
  return r ? { organization: r.organization.id, organizationName: r.organization.name } : null;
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
  if (!(res.headers.get("Content-Type") ?? "").includes("json")) {
    throw new ApiError("Cannot reach the server");
  }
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
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${current.token}`,
      ...(init.headers ?? {}),
    },
  });
  noteReadOnly(res);
  const isJson = (res.headers.get("Content-Type") ?? "").includes("json");
  if (!isJson) throw new ApiError("The server sent something that is not JSON (is the backend reachable?)");
  const body = (await res.json()) as T & { title?: string; code?: string; fields?: string[] };
  if (!res.ok) {
    // Two-step sign-in (DEV-380): a risky action may ask for the code again; then retry once.
    const sent = body as { code?: string; fields?: string[] };
    const fresh = retried || !current ? null : await recheckIfAsked(res.status, sent, current.token);
    if (fresh && current) {
      setSession({ ...current, token: fresh });
      return v1<T>(path, init, true);
    }
    if (needsSetUp(res.status, sent)) throw new ApiError(SET_UP_FIRST, "STEP_UP_REQUIRED");
    throw new ApiError(readOnlyMessage(res.status, body) ?? (isNotSwitchedOn(body.code) ? NOT_SWITCHED_ON : body.title ?? `Request failed (${res.status})`), body.code, body.fields ?? []);
  }
  return body;
}

const post = <T,>(path: string, body: unknown = {}) =>
  v1<T>(path, { method: "POST", body: JSON.stringify(body) });

export const listBookings = async () => (await v1<{ bookings: BookingRow[] }>("bookings")).bookings;
export const confirmBooking = (id: string) => post(`bookings/${encodeURIComponent(id)}/confirm`);
/** Reception chooses or changes the doctor of a booking that has not started (DEV-803). */
export const assignDoctor = (id: string, doctor: string) => post(`bookings/${encodeURIComponent(id)}/doctor`, { doctor });
export const cancelBooking = (id: string, reason = "") =>
  post(`bookings/${encodeURIComponent(id)}/cancel`, reason ? { reason } : {});
export const markAttendance = (id: string, outcome: "attended" | "no_show") =>
  post(`bookings/${encodeURIComponent(id)}/attendance`, { outcome });
export const listWaitlist = async () => (await v1<{ entries: WaitingRow[] }>("staff/waitlist")).entries;
export const listWaitlistPage = (cursor?: string | null) =>
  v1<{ entries: WaitingRow[]; next_cursor?: string | null }>(pagePath("staff/waitlist", cursor));
export const removeFromWaitlist = (id: string) => post(`waitlist/${encodeURIComponent(id)}/leave`);
/** Staff set how soon someone is offered a time (DEV-366). Above routine needs a reason code. */
export const setWaitlistPriority = (id: string, priority: 0 | 1 | 2, reason: string) =>
  post(`staff/waitlist/${encodeURIComponent(id)}/priority`, { priority, reason });
export const getProfile = async (person: string) =>
  (await v1<{ profile: Profile }>(`people/${encodeURIComponent(person)}/profile`)).profile;
export interface DisclosureLine {
  id: string; kind: "referral" | "request" | "claim"; stage: "sent" | "released" | "withdrawn";
  record: string; to: string; by: string; at: string;
}
export const getDisclosures = async (person: string) =>
  (await v1<{ entries: DisclosureLine[] }>(`staff/disclosures?person=${encodeURIComponent(person)}`)).entries;
export const saveProfile = (person: string, body: { name: string; birth_date: string; phone: string }) =>
  post(`people/${encodeURIComponent(person)}/profile`, body);
export const listPatientCoverage = async (person: string) =>
  v1<{ coverage: CoverageRow[]; shared: boolean }>(`people/${encodeURIComponent(person)}/coverage`);
export const addPatientCoverage = (person: string, body: {
  insurer: string; plan: string; member_id: string; valid_until: string;
}) => post("coverage", { person, ...body });
export const endPatientCoverage = (id: string) => post(`coverage/${encodeURIComponent(id)}/end`);
/** What an insurer said when a policy was checked. Indicative: not a promise that a claim is paid. */
export interface CoverCheck {
  id: string; coverage_ref: string; category: string;
  result: "eligible" | "not_eligible" | "unknown";
  reason: string; reason_text: string; checked_at: string; fresh: boolean; disclaimer: string;
  answered_by?: "payer_plans" | "insurer" | "nobody"; plan?: string | null;
}
export const checkCover = async (coverageId: string) =>
  (await post<{ check: CoverCheck }>(`coverage/${encodeURIComponent(coverageId)}/check`, {})).check;
export const getCoverChecks = async (coverageId: string) =>
  (await v1<{ checks: CoverCheck[] }>(`coverage/${encodeURIComponent(coverageId)}/checks`)).checks;
export const listFamilyRequests = async () =>
  await v1<{ requests: FamilyRequest[]; approved: FamilyRequest[] }>("staff/family-requests");
export const familyStep = (id: string, step: "proof-needed" | "proof-received" | "suspend" | "resume" | "review", reason = "") =>
  post(`staff/family-requests/${encodeURIComponent(id)}/${step}`, step === "review" ? { still_in_force: true } : reason ? { reason } : {});
export const approveFamily = (id: string, validUntil: string, scopes: string[], proofKind: string, proofRef: string) =>
  post(`staff/family-requests/${encodeURIComponent(id)}/approve`, { verified: true, valid_until: validUntil, scopes, proof_kind: proofKind, proof_ref: proofRef });
export const rejectFamily = (id: string) => post(`staff/family-requests/${encodeURIComponent(id)}/reject`);
export const listMessageThreads = async () => (await v1<{ threads: MessageThread[] }>("messages/threads")).threads;
export const listMessageThreadsPage = (cursor?: string | null, f: ListFilter = {}) =>
  v1<{ threads: MessageThread[]; next_cursor?: string | null }>(`messages/threads?${pageQuery(f, cursor)}`);
export const getMessageThread = async (id: string) =>
  (await v1<{ thread: ThreadView }>(`messages/threads/${encodeURIComponent(id)}`)).thread;
/** DEV-399: a draft for staff to read, change and send (only under an authorized AI permit). */
export const draftMessageReply = (id: string) =>
  post<{ draft: string; decision: string; note: string }>(`messages/threads/${encodeURIComponent(id)}/draft-reply`, {});
export const replyMessageThread = (id: string, body: string, attachments?: AttachmentPayload[]) =>
  post(`messages/threads/${encodeURIComponent(id)}/reply`, { body, attachments });
/** Save one attached file. The browser cannot send the login with a plain link, so it is fetched here. */
export async function downloadMessageAttachment(a: AttachmentRef): Promise<void> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/messages/attachments/${encodeURIComponent(a.id)}`, { headers: { Authorization: `Bearer ${current.token}` } });
  if (!res.ok) throw new ApiError("Could not download the file");
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = a.name;
  link.click();
  URL.revokeObjectURL(url);
}
/** GHE-12 WF-T34 (DEV-453): a closed workflow's record with no notes or clinical evidence, saved as a file. */
export async function downloadClosureExport(id: string): Promise<void> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/staff/workflows/${encodeURIComponent(id)}/closure-export?download=1`, { headers: { Authorization: `Bearer ${current.token}` } });
  if (!res.ok) throw new ApiError("Could not download the closure record");
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = `closure-${id}.json`;
  link.click();
  URL.revokeObjectURL(url);
}
/** GHE-16 TC53 (DEV-822): one conversation as evidence, with a reason from the fixed list. Clinic
 *  administrator only; the server audits every download and every refusal. Saved as a file. */
export const EVIDENCE_REASONS = ["complaint", "legal_claim", "regulator_request", "safety_investigation", "patient_request"] as const;
export type EvidenceReason = (typeof EVIDENCE_REASONS)[number];
export async function downloadMessageEvidence(id: string, reason: EvidenceReason): Promise<void> {
  const body = await v1<Record<string, unknown>>(`messages/threads/${encodeURIComponent(id)}/evidence?reason=${encodeURIComponent(reason)}`);
  const url = URL.createObjectURL(new Blob([JSON.stringify(body, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `messages-${id}.json`;
  link.click();
  URL.revokeObjectURL(url);
}
export const closeMessageThread = (id: string) => post(`messages/threads/${encodeURIComponent(id)}/close`);
export const CLOSED_DAYS = 14;                       // how far back "recently closed" looks
export const listWork = (filter: "" | "mine" | "unassigned" | "closed") =>
  v1<{ me: string; items: WorkItem[] }>(`staff/work${
    filter === "closed" ? `?closed=${CLOSED_DAYS}` : filter ? `?${filter === "mine" ? "mine=1" : "unassigned=1"}` : ""}`);
export interface AiPermit {
  id: string; feature_id: string; purpose: string; lane: string; level: string; state: string;
  allowed_tools: string[]; expiry: string | null; signers: string[]; created_by: string;
  steps: { from: string; to: string; by: string; reason: string; at: string }[];
}
export const getAiPermits = () => v1<{ me: string; permits: AiPermit[] }>("staff/ai/permits");
export const proposeAiPermit = (b: {
  feature_id: string; purpose: string; lane: string; level: string; model: string; prompt: string;
  tools: string; clinical_owner: string;
}) => post("staff/ai/permits", b);
export const signAiPermit = (id: string) => post(`staff/ai/permits/${encodeURIComponent(id)}/sign`);
export const advanceAiPermit = (id: string, to: string, reason = "", days?: number) =>
  post(`staff/ai/permits/${encodeURIComponent(id)}/advance`, { to, reason, ...(days ? { days } : {}) });
export const claimWork = (id: string) => post(`staff/work/${encodeURIComponent(id)}/claim`);
export const releaseWork = (id: string) => post(`staff/work/${encodeURIComponent(id)}/release`);
/** "I have cancelled it in the booking system." */
export const partnerTold = (id: string) => post(`staff/work/${encodeURIComponent(id)}/partner-told`);
/** WF-T27 (DEV-649): send the booking system the cancellation; its own answer closes the work. */
/** Every step of one work item, oldest first (who took it, gave it back, closed it). */
export const getWorkHistory = (id: string) =>
  v1<BookingHistoryData>(`staff/work/${encodeURIComponent(id)}/history`);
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

export const getSettings = () => v1<ClinicSettings>("staff/settings");
export const setResponseTarget = (hours: number | null) => post("staff/settings", { hours });
export const setRegion = (region: string) => post("staff/settings", { region });
/** The UK nation the site is in ("" clears it): a registration limited to a nation counts only there (DEV-641). */
export const setNation = (nation: string) => post("staff/settings", { nation });
export const setPrivilegesEnforced = (on: boolean) => post("staff/settings", { privileges_enforced: on });
/** The clinic's own waiting-list offer window, 1 to 168 hours, or null for the standard (DEV-366). */
export const setWaitlistOfferHours = (hours: number | null) =>
  post("staff/settings", { waitlist_offer_hours: hours });
/** The weekly summary email to the clinic's administrators, on or off (DEV-392). */
export const setWeeklyReport = (on: boolean) => post("staff/settings", { weekly_report: on });
/** The clinic's working days and opening times (DEV-367): null clears them. */
export const getBusinessHours = () => v1<BusinessHoursData>("staff/business-hours");
export const setBusinessHours = (business_hours: BusinessHours | null) =>
  post("staff/business-hours", { business_hours });
/** The clinic's quiet hours for routine reminders (DEV-642): null clears them. */
export const setClinicQuietHours = (quiet_hours: { start: string; end: string } | null) =>
  post("staff/business-hours", { quiet_hours });
/** The channels the clinic approves for an urgent alert to its doctors (DEV-730). */
export const setUrgentChannels = (urgent_channels: string[]) =>
  post("staff/business-hours", { urgent_channels });
export const getProviders = async () =>
  (await v1<{ days: number; can_manage: boolean; bases: Record<string, string>; providers: ProviderRow[] }>("staff/providers"));
export interface ProviderCredentialsData {
  qualifications: Qualification[]; privileges: Privilege[]; services: { id: string; name: string }[];
  can_manage: boolean;
}
export const getProviderCredentials = (id: string) =>
  v1<ProviderCredentialsData>(`staff/providers/${encodeURIComponent(id)}/qualifications`);
export const addProviderQualification = (id: string, q: NewQualification) =>
  post(`staff/providers/${encodeURIComponent(id)}/qualifications`, q);
export const decideQualification = (id: string, qualification: string, step: "verify" | "withdraw", note: string) =>
  post(`staff/providers/${encodeURIComponent(id)}/qualifications/${encodeURIComponent(qualification)}/${step}`, { note });
export const grantPrivilege = (id: string, body: { service: string; valid_until: string; note: string }) =>
  post(`staff/providers/${encodeURIComponent(id)}/privileges`, body);
export const withdrawPrivilege = (id: string, privilege: string, reason: string) =>
  post(`staff/providers/${encodeURIComponent(id)}/privileges/${encodeURIComponent(privilege)}/withdraw`, { reason });
export const verifyProviderName = (id: string, basis: string, note: string) =>
  post(`staff/providers/${encodeURIComponent(id)}/verify`, { basis, note });
export const withdrawProviderCheck = (id: string, reason: string) =>
  post(`staff/providers/${encodeURIComponent(id)}/unverify`, { reason });
export const getReports = (days: number) => v1<Reports>(`staff/reports?days=${days}`);
/** Every step of one appointment, worded for clinic staff (never a patient name). */
export const getBookingHistory = (id: string) =>
  v1<BookingHistoryData>(`bookings/${encodeURIComponent(id)}/history`);

export const listFreeTimes = async (serviceId: string) =>
  (await v1<{ slots: FreeTime[] }>(`services/${encodeURIComponent(serviceId)}/slots`)).slots;
export const rescheduleBooking = (id: string, slot: string) =>
  post(`bookings/${encodeURIComponent(id)}/reschedule`, { slot });
export const listStaffServices = async () => (await v1<{ services: ServiceRow[] }>("services?all=1")).services;
export const listLocations = async () => (await v1<{ locations: LocationRow[] }>("locations")).locations;

export const createService = (body: {
  organization: string; name: string; category: string; duration_minutes: number;
  mode: string; description: string;
}) => post("services", body);

/** forSafety (with "suspend", DEV-643): the listing stays withdrawn until Zoiko's clinical safety officer clears it. */
export const changeListing = (id: string, action: string, note = "", forSafety = false) =>
  post(`services/${encodeURIComponent(id)}/listing`, forSafety ? { action, note, for_safety: true } : { action, note });
export const setServiceStatus = (id: string, status: "active" | "inactive") =>
  post(`services/${encodeURIComponent(id)}/status`, { status });

/** A map coordinate typed by staff: empty is null; anything that is not a number is sent as typed,
 *  so the server refuses it rather than it being dropped without a word. */
export const coordinate = (typed: string): number | string | null => {
  const v = typed.trim();
  if (v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : v;
};

export const createLocation = (body: {
  organization: string; name: string; time_zone: string; address: string; phone: string;
  latitude?: number | string | null; longitude?: number | string | null;
}) => post("locations", body);

export const updateLocationContact = (id: string, phone: string, address: string,
  latitude: number | string | null, longitude: number | string | null) =>
  post(`locations/${encodeURIComponent(id)}/contact`, { phone, address, latitude, longitude });

export const addSlots = (serviceId: string, body: {
  location: string; first_local: string; count: number; provider?: string;
  days?: number; weekdays_only?: boolean;
}) => post<{ created: number }>(`services/${encodeURIComponent(serviceId)}/slots`, body);

/** Take free future times off the calendar for a range of days (both ends included). With
 *  `dry_run` it only counts. Times with a booking are never touched. */
export const withdrawSlots = (serviceId: string, body: {
  first_day: string; last_day: string; provider?: string; dry_run?: boolean;
}) => post<{ count: number; dry_run: boolean }>(`services/${encodeURIComponent(serviceId)}/slots/withdraw`, body);

/** Take ONE free future time off the calendar. Refused if it has a booking. */
export const withdrawSlot = (slotId: string) =>
  post<{ withdrawn: boolean }>(`slots/${encodeURIComponent(slotId)}/withdraw`, {});

export const listIncomingReferrals = async () => (await v1<{ referrals: IncomingReferral[] }>("referrals/incoming")).referrals;
export const listRightsCases = async () =>
  await v1<{ requests: RightsCase[]; can_close: boolean }>("staff/rights");
export const listWorkflows = async (workbench: boolean) =>
  (await v1<{ instances: WorkflowInstance[] }>(`staff/workflows${workbench ? "?view=workbench" : ""}`)).instances;
export const listWorkflowDefinitions = () => v1<WorkflowDefinitions>("staff/workflows/definitions");
/** Add one standard journey (referral or waiting list) and publish it: two audited steps by the
 *  administrator. Its deadlines follow the clinic's own settings (DEV-394). */
export async function addStandardJourney(template: string) {
  const made = await post<{ definition: { public_id: string } }>("staff/workflows/definitions", { template });
  return post(`staff/workflows/definitions/${encodeURIComponent(made.definition.public_id)}/publish`, {});
}
export const getWorkflowHistory = (id: string) =>
  v1<WorkflowHistory>(`staff/workflows/${encodeURIComponent(id)}`);
export const listEscalations = async () =>
  (await v1<{ escalations: Escalation[] }>("staff/workflows/escalations")).escalations;
export const recordEscalation = (id: string, reached: boolean, note: string) =>
  post(`staff/workflows/escalations/${encodeURIComponent(id)}/record`, { reached, note });
export interface WorkflowDefinition {
  public_id: string; key: string; version: number; journey: string; path: string[];
  status: "draft" | "published" | "retired"; clinical: boolean;
  /** GHE-16 TC32: a journey with clinical steps runs only on an approved safety plan. */
  safety_plan: string; safety_plan_status: "absent" | "unapproved" | "approved";
  safety_plan_approved_at: string | null;
}
export const listDefinitions = () =>
  v1<{ definitions: WorkflowDefinition[]; can_write: boolean }>("staff/workflows/definitions");
export const createDefinition = (body: { key: string; journey: string; path: string[]; timer_policies: unknown[] }) =>
  post("staff/workflows/definitions", body);
export const definitionStep = (id: string, step: "publish" | "version" | "retire" | "approve-plan") =>
  post(`staff/workflows/definitions/${encodeURIComponent(id)}/${step}`);
/** Write the journey's safety plan (approved again by a second administrator after any change). */
export const writeSafetyPlan = (id: string, plan: string) =>
  post(`staff/workflows/definitions/${encodeURIComponent(id)}/plan`, { plan });
/** Withdraw the plan's approval: new work on the journey stops at once. */
export const withdrawSafetyPlan = (id: string, reason: string) =>
  post(`staff/workflows/definitions/${encodeURIComponent(id)}/withdraw-plan`, { reason });
export const startWorkflow = (body: {
  definition: string; subject: string; owner: string; evidence: { kind: string; ref: string }[];
  purpose: string; idempotency_key: string;
}) => post("staff/workflows", body);
export const workflowStep = (id: string, step: "advance" | "resume" | "overlay" | "reassign", body: Record<string, unknown>) =>
  post(`staff/workflows/${encodeURIComponent(id)}/${step}`, body);
/** Ask every partner that worked on this workflow for an update (by reference only; once an hour each). */
export const askPartnersForUpdate = (id: string) =>
  post<{ asked: number; already_asked: number }>(`staff/workflows/${encodeURIComponent(id)}/ask-partner`, {});

/** One request to a payment provider to pay one of the clinic's invoices. */
export interface PaymentAttempt {
  public_id: string; invoice_number: string; provider: string; provider_ref: string; amount_minor: number;
  currency: string; status: "pending" | "succeeded" | "failed" | "unknown"; attempts: number; created_at: string;
}
/** An online payment with no final answer for a while, for Finance to check (DEV-737). */
export interface PaymentToCheck extends PaymentAttempt { waiting_minutes: number }
export const getPaymentsToCheck = () =>
  v1<{ payments: PaymentToCheck[]; after_minutes: number }>("staff/billing/payments/to-check");
export const checkPayment = (id: string) =>
  post<{ payment: PaymentAttempt }>(`staff/billing/payments/${encodeURIComponent(id)}/check`, {});
export const getPaymentAttempts = async () =>
  (await v1<{ payments: PaymentAttempt[] }>("staff/billing/payments")).payments;
/** Online payments still unclear a day after they started, for finance to settle by hand (G-03, DEV-800). */
export const getPaymentsToReconcile = () =>
  v1<{ payments: PaymentAttempt[]; after_hours: number }>("staff/billing/payments-to-reconcile");

// ---- the ledger behind the bills (DEV-572) ---------------------------------------------------
export interface LedgerLine { account: string; name: string; person_ref: string; debit_minor: number; credit_minor: number }
export interface LedgerEntry {
  claim_number?: string;
  public_id: string; number: string; kind: string; invoice_ref: string; document_ref: string; currency: string;
  posted_at: string; actor_ref: string; by?: string; invoice_number?: string; lines: LedgerLine[];
}
export interface LedgerAccountRow { account: string; name: string; debit_minor: number; credit_minor: number; balance_minor: number }
export interface LedgerProblem {
  kind: "unbalanced" | "invoice_mismatch" | "not_in_ledger" | "payment_not_posted" | "claims_not_in_ledger" | "claim_mismatch" | "quarantined"; text?: string; number?: string;
  reason?: "unknown" | "differs"; bill_currency?: string;
  expected_minor?: number; ledger_minor?: number; amount_minor?: number; currency?: string; count?: number;
}
export interface MoneyTotals { currency: string; patients_owe_minor: number; to_give_back_minor: number; insurers_owe_minor: number; held_minor: number; received_month_minor: number }
export interface AgeGroup { currency: string; ages: { age: string; count: number; amount_minor: number }[] }
interface Waited { person_ref: string; patient_name?: string | null; days: number; currency: string; amount_minor: number }
/** Where the money stands today (DEV-579). */
export interface MoneyOverview {
  today: string; totals: MoneyTotals[];
  bill_ages: AgeGroup[]; late_bills: (Waited & { number: string })[]; late_bills_total: number;
  claim_ages: AgeGroup[]; waiting_claims: (Waited & { claim_no: string; payer: string })[]; waiting_claims_total: number;
  checks_to_look_at: number;
}
export interface StatementPart { opening_minor: number; changes: { kind: string; amount_minor: number }[]; closing_minor: number }
export interface StatementCurrency {
  currency: string; patients: StatementPart; insurers: StatementPart; held: StatementPart;
  received: { desk: number; online: number; insurers: number; given_back: number; total: number };
  income: { billed: number; reduced: number; claims: number; total: number };
}
export interface Statement { month: string; from: string; to: string; currencies: StatementCurrency[] }
export const getMoney = () => v1<MoneyOverview>("staff/billing/money");
export const getStatement = (month: string) => v1<Statement>(`staff/billing/money/statement?month=${encodeURIComponent(month)}`);

export interface LedgerData {
  /** Approved insurer claims still to be paid (DEV-577). */
  insurers: { claim_no: string; payer: string; person_ref: string; patient_name?: string | null; currency: string; owed_minor: number; approved_at: string }[];
  checks: { ok: boolean; balanced: boolean; problems: LedgerProblem[] };
  trial_balance: {
    balanced: boolean;
    currencies: { currency: string; accounts: LedgerAccountRow[]; debit_minor: number; credit_minor: number; balanced: boolean }[];
  };
  balances: { person_ref: string; patient_name?: string | null; currency: string; owed_minor: number; unapplied_minor: number }[];
  can_post_history: boolean;
}
export const getLedger = () => v1<LedgerData>("staff/billing/ledger");
export interface LedgerFilter { invoice?: string; person?: string; kind?: string; since?: string; until?: string; before?: string; limit?: number }
export const getLedgerJournal = async (f: LedgerFilter = {}) => {
  const q = new URLSearchParams({ limit: String(f.limit ?? 100) });
  for (const [k, v] of Object.entries(f)) if (k !== "limit" && v) q.set(k, String(v));
  return v1<{ entries: LedgerEntry[]; next_before: string | null }>(`staff/billing/ledger/journal?${q.toString()}`);
};
export const postLedgerHistory = () => post<{ entries_written: number }>("staff/billing/ledger/history");
export const applyHeldMoney = (invoice: string) =>
  post<{ invoice: { number: string } }>("staff/billing/ledger/apply", { invoice });
export const refundHeldMoney = (b: { person: string; currency: string; amount_minor: number; reference: string }) =>
  post<{ refunded: boolean; held_minor: number }>("staff/billing/ledger/refund", b);

export interface BookingIntent {
  status: string; label: string; final: boolean; next: string[]; source_confirmation: { by: string } | null;
}
export interface ProviderStage { stage: string; operation: string }
export interface CrossCase {
  id: string; state: "open" | "confirmed" | "not_same"; factors: string[]; person: string;
  my_answer: "" | "same" | "not_same"; their_answer_given: boolean; other_organization: string | null;
  created_at: string; patient: { initials: string; birth_year: string };
  /** A guide for the reviewer only (DEV-621): it never links anything. Weights in bits. */
  score: {
    total: number; band: "strong" | "possible" | "weak" | "below";
    reasons: { field: string; outcome: "agree" | "disagree" | "unknown"; weight: number }[];
  };
}
export const getCrossMatching = () =>
  v1<{ active: boolean; can_set: boolean; cases: CrossCase[] }>("staff/cross-matching");
export const setCrossMatching = (active: boolean) => post("staff/cross-matching", { active });
export const answerCrossMatch = (id: string, answer: "same" | "not_same") =>
  post(`staff/cross-matching/${encodeURIComponent(id)}/${answer}`);
export const getBookingStages = async (id: string) =>
  (await v1<{ stages: StoredStage[] }>(`bookings/${encodeURIComponent(id)}/stages`)).stages;
export const getReferralStages = async (id: string) =>
  (await v1<{ stages: StoredStage[] }>(`referrals/${encodeURIComponent(id)}/stages`)).stages;
export const getBookingIntent = (id: string) => v1<BookingIntent>(`bookings/${encodeURIComponent(id)}/intent`);
export const getProviderStage = async (id: string) =>
  (await v1<{ provider_stage: ProviderStage | null }>(`bookings/${encodeURIComponent(id)}/provider-stage`)).provider_stage;
export interface WaitServiceRule { id: string; name: string; hours: number | null; effective_hours: number }
export interface WaitRules { services: WaitServiceRule[]; clinic_hours: number; can_set: boolean }
export const getWaitRules = () => v1<WaitRules>("staff/waitlist-rules");
export const setWaitRule = (service: string, hours: number | null) =>
  post<WaitRules>("staff/waitlist-rules", { service, hours });
export const getBillingFees = () =>
  v1<{ fees: FeeRow[]; can_set: boolean }>("staff/billing/fees");
export const setFee = (service: string, currency: string, amount_minor: number) =>
  post("staff/billing/fees", { service, currency, amount_minor });
// One page of invoices, newest first (DEV-337); pass the cursor from the last page for older ones.
/** What a list can be searched and filtered by. Empty values are left out of the request. */
export interface ListFilter { q?: string; status?: string; state?: string; person?: string; patient?: string; payer?: string; identity?: string; login?: string; since?: string; until?: string }
/** The query of one page of a filtered list. The path stays written out at each call, so the API
 *  contract check can see which endpoints this app uses. */
const pageQuery = (f: ListFilter, cursor?: string | null) =>
  new URLSearchParams([
    ["limit", "50"],
    ...(Object.entries(f).filter(([, v]) => Boolean(v)) as [string, string][]),
    ...(cursor ? [["cursor", cursor] as [string, string]] : []),
  ]).toString();
export const getInvoices = (cursor?: string, f: ListFilter = {}) =>
  v1<{ invoices: InvoiceRow[]; can_admin: boolean; next_cursor?: string | null }>(
    `staff/billing/invoices?${pageQuery(f, cursor)}`);
export const getInvoice = async (id: string) =>
  (await v1<{ invoice: InvoiceRow }>(`staff/billing/invoices/${encodeURIComponent(id)}`)).invoice;
export const createInvoice = (person: string, lines: { service: string; quantity: number }[]) =>
  post("staff/billing/invoices", { person, lines });
export const billingAction = (id: string, action: "issue" | "pay" | "void" | "credit", body: Record<string, unknown>) =>
  post(`staff/billing/invoices/${encodeURIComponent(id)}/${action}`, body);
export const listPartners = async () =>
  (await v1<{ clients: PartnerClient[] }>("staff/integrations/partners")).clients;
export const addPartner = async (label: string, allowed_types: string[], speaks_for = "") =>
  (await post<{ client: PartnerClient }>("staff/integrations/partners", { label, allowed_types, speaks_for })).client;
export const partnerStep = async (id: string, step: "suspend" | "resume" | "revoke" | "rotate-secret" | "issue-secret" | "approve-subprocessors", body: Record<string, unknown> = {}) =>
  (await post<{ client: PartnerClient }>(`staff/integrations/partners/${encodeURIComponent(id)}/${step}`, body)).client;
/** DEV-826: name the partner an existing results sender speaks for (changeable, never cleared). */
export const setPartnerSource = async (id: string, speaks_for: string) =>
  (await post<{ client: PartnerClient }>(`staff/integrations/partners/${encodeURIComponent(id)}/speaks-for`, { speaks_for })).client;
/** T-09 (DEV-765): where a partner app may be sent back to after a person agrees (exact addresses). */
export const setPartnerRedirects = async (id: string, redirect_uris: string[]) =>
  (await post<{ client: { public_id: string; redirect_uris: string[] } }>(`staff/integrations/partners/${encodeURIComponent(id)}/redirects`, { redirect_uris })).client;
export interface OAuthApp { label: string; environment: string; scopes: string[]; redirect_uris: string[] }
/** What the consent screen shows; nothing is granted by asking. */
export const getOAuthApp = async (clientId: string, scope: string) =>
  (await v1<{ app: OAuthApp }>(`staff/oauth/authorize?${new URLSearchParams({ client_id: clientId, ...(scope ? { scope } : {}) }).toString()}`)).app;
/** A person who manages partners agrees; the answer is where to send the browser, with the code. */
export const approveOAuth = (body: { client_id: string; redirect_uri: string; code_challenge: string; code_challenge_method: string; scope: string; state: string }) =>
  post<{ redirect_to: string; scopes: string[] }>("staff/oauth/authorize", body);
export const setPartnerAuthority = async (id: string, authority: string) =>
  (await post<{ client: PartnerClient }>(`staff/integrations/partners/${encodeURIComponent(id)}/patient-authority`, { authority })).client;
export interface CriticalCover {
  covered_now: boolean;
  shifts: { id: string; doctor: string; starts_at: string; ends_at: string }[];
  protocols: { id: string; partner_name: string; agreement: string; review_on: string; in_force: boolean }[];
  doctors: { id: string; name: string }[];
  partners: { id: string; name: string }[];
}
export const getCriticalCover = () => v1<CriticalCover>("staff/critical-cover");
export const addDutyShift = (body: { doctor: string; ends_at: string }) => post<{ shift: string }>("staff/critical-cover/shifts", body);
export const endDutyShift = (id: string) => post<{ ended: boolean }>(`staff/critical-cover/shifts/${encodeURIComponent(id)}/end`);
export const addCriticalProtocol = (body: { partner: string; agreement: string; review_on: string }) =>
  post<{ protocol: unknown }>("staff/critical-cover/protocols", body);
export const endCriticalProtocol = (id: string) => post<{ ended: boolean }>(`staff/critical-cover/protocols/${encodeURIComponent(id)}/end`);
export const listInboundEvents = async () =>
  (await v1<{ events: InboundEvent[] }>("staff/integrations/inbound")).events;
export const listInboundEventsPage = (cursor?: string | null) =>
  v1<{ events: InboundEvent[]; next_cursor?: string | null }>(pagePath("staff/integrations/inbound", cursor));
/** End every outside connection (DEV-594): all partner keys and webhook addresses revoked, the evidence kept. */
export type OffboardReason = "contract_ended" | "security_concern" | "customer_leaving" | "other";
export interface OffboardResult {
  reason: OffboardReason; at: string;
  revoked: { partner_keys: number; webhook_addresses: number; deliveries_closed: number };
  kept: { partner_keys: number; webhook_addresses: number; deliveries: number; messages_received: number };
}
export const offboardIntegrations = async (reason: OffboardReason, confirm: string) =>
  (await post<{ offboarding: OffboardResult }>("staff/integrations/offboard", { reason, confirm })).offboarding;
export const listWebhooks = async () =>
  (await v1<{ endpoints: WebhookEndpoint[] }>("staff/integrations/webhooks")).endpoints;
export const addWebhook = async (label: string, url: string, topics: string[],
  receiver_kind: NonNullable<WebhookEndpoint["receiver_kind"]> = "clinic_system", partner_client = "") =>
  (await post<{ endpoint: WebhookEndpoint }>("staff/integrations/webhooks",
    { label, url, topics, receiver_kind, ...(partner_client ? { partner_client } : {}) })).endpoint;
export const webhookStep = async (id: string, step: "verify" | "pause" | "resume" | "revoke" | "rotate-secret") =>
  (await post<{ endpoint: WebhookEndpoint }>(`staff/integrations/webhooks/${encodeURIComponent(id)}/${step}`)).endpoint;
// One page of deliveries, newest first (DEV-337); the cursor from the last page gives older ones.
export const listWebhookDeliveries = async (cursor?: string) =>
  v1<{ deliveries: WebhookDelivery[]; next_cursor?: string | null }>(
    `staff/integrations/deliveries?limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
export const redriveDelivery = (id: string) =>
  post(`staff/integrations/deliveries/${encodeURIComponent(id)}/redrive`);
export const rightsStep = (id: string, step: "start" | "verify" | "complete" | "decline" | "hold" | "release", note = "") =>
  post(`staff/rights/${encodeURIComponent(id)}/${step}`, note ? { note } : {});
export const acknowledgeReferral = (id: string) => post(`referrals/${encodeURIComponent(id)}/acknowledge`);
export const getReferralInbox = () => v1<ReferralInbox>("staff/referral-inbox");
export const setReferralInbox = (owner: string, fallback: string) =>
  post<ReferralInbox>("staff/referral-inbox", { owner, fallback });
export const getMe = () => v1<Me>("me");
export const getDashboard = () => v1<Dashboard>("staff/dashboard");
export const getServiceNotices = async () =>
  (await v1<{ notices: { day: string; notice: string }[] }>("service-notices")).notices;
/** The next four weeks, missed visits and the waiting list (DEV-375). Counts only. */
export interface ForecastData {
  method: string;
  ahead: { week: string; booked: number; expected: number }[];
  missed: { week: string; recorded: number; missed: number; rate: number | null }[];
  waitlist: { weeks: { week: string; joined: number; booked: number; left: number }[]; waiting_now: number };
}
export const getForecast = () => v1<ForecastData>("staff/forecast");
export const getCompliance = () => v1<Compliance>("staff/compliance");
export const getDirectory = () => v1<Directory>("staff/directory");
export interface ClinicRota {
  shifts: { public_id: string; owner: string; can_act: boolean; starts_at: string; ends_at: string }[];
  covered_now: boolean; covered_until: string | null; stale: boolean;
  people: { id: string; name: string }[]; can_manage: boolean;
}
export const getOnCall = () => v1<ClinicRota>("staff/on-call");
export const addOnCallShift = (owner: string, starts_at: string, ends_at: string) =>
  post("staff/on-call", { owner, starts_at, ends_at });
export const endOnCallShift = (id: string) => post(`staff/on-call/${encodeURIComponent(id)}/end`);

// ---- the full audit trail (DEV-445): searched by who, what, result, record and day ----
export interface AuditRow {
  seq: number; at: string; actor: string; actor_label: string; actor_kind: string; action: string;
  object_type: string; object_ref: string; outcome: string; reason: string; purpose: string;
}
export interface AuditEntry extends AuditRow {
  details: Record<string, unknown>; request_id: string; session: string; source_service: string;
  origin: "person" | "system" | "other";
  origin_address?: string; source_ref?: string;      // the way in with a hashed address, and what it rested on
  policy_digest: string; hash: string; prev: string; sealed_ok: boolean; linked_ok: boolean;
}
export interface AuditFilter { actor?: string; action?: string; outcome?: string; object?: string; since?: string; until?: string }
export const searchAudit = (filter: AuditFilter, before?: string) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(filter)) if (v) q.set(k, v);
  if (before) q.set("before", before);
  return v1<{ events: AuditRow[]; next: string | null; families: string[] }>(`staff/audit?${q.toString()}`);
};
export const getAuditEntry = (seq: number) => v1<{ event: AuditEntry }>(`staff/audit/${seq}`);
export const getPatients = async () => (await v1<{ patients: PatientRow[] }>("staff/patients")).patients;
/** One page of the patient list, newest first (DEV-794). The pickers on other screens still read all. */
export const getPatientsPage = (cursor?: string | null, search = "") =>
  v1<{ patients: PatientRow[]; next_cursor?: string | null }>(
    pagePath(`staff/patients${search ? `?q=${encodeURIComponent(search)}` : ""}`, cursor));

// ---- team management (administrators only; the server enforces it) ----
export const inviteStaff = (email: string, role: string) => post("staff/members", { email, role });
/** What was moved out of a person's name when they were switched off (DEV-588). */
export interface MovedWork { work_items?: number; handoffs?: number; referral_inboxes?: number; care_tasks?: number }
/** Switching someone off also hands their open work back and moves care offered to them on
 *  (GHE-16 TC11): `moved` counts everything, `member.released` and `.rerouted` the first two. */
export const setMemberStatus = (id: string, status: "active" | "suspended") =>
  post<{ moved: MovedWork; member: { id: string; status: string; released?: number; rerouted?: number } }>(
    `staff/members/${encodeURIComponent(id)}/status`, { status });
export interface DepartedRow { who: string; when?: string; zone?: string }
export type DepartedWork = Record<"appointments" | "results" | "care_tasks" | "handoffs" | "referrals", DepartedRow[]>;
export const getDepartedWork = () => v1<DepartedWork>("staff/departed-work");
/** Give a team member one more role here, or end one with a reason (DEV-444). */
export const addMemberRole = (id: string, role: string) =>
  post(`staff/members/${encodeURIComponent(id)}/roles`, { role });
export const endMemberRole = (id: string, role: string, reason: string) =>
  post(`staff/members/${encodeURIComponent(id)}/roles/${encodeURIComponent(role)}/end`, { reason });
export const resendInvite = (id: string) => post(`staff/members/${encodeURIComponent(id)}/resend-invite`);
export const resetMemberTwoStep = (id: string) =>
  post(`staff/members/${encodeURIComponent(id)}/reset-two-step`);

// ---- links in emails (no sign-in needed): choosing a password from an invitation ----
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
  throw new ApiError("This link has expired or was already used. Ask your administrator to send a new one.", "BAD_LINK");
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

// ---------------------------------------------------------------------------------------
// Partner connections, journeys and integrations (backend/api/console.py).
// ---------------------------------------------------------------------------------------
const enc = encodeURIComponent;

export const getExceptions = () => v1<ExceptionsData>("staff/exceptions");
export const getConnectorHistory = async (id: string) =>
  (await v1<{ history: OperationHistory }>(`staff/connector/${enc(id)}/history`)).history;


export const getBilling = () => v1<BillingData>("staff/billing");
export const getMatches = () => v1<MatchesData>("staff/matches");
export const mergeMatch = (id: string, primary = "") =>
  post<{ merge: MergeInfo }>(`staff/matches/${enc(id)}/merge`, primary ? { primary } : {});
export const unmergeMatch = (id: string) =>
  post<{ merge: MergeInfo }>(`staff/matches/${enc(id)}/unmerge`);
export const decideMatch = (id: string, action: string, note = "") =>
  post(`staff/matches/${enc(id)}/decide`, { action, note });
export const getIdentity = (person: string) => v1<IdentityData>(`people/${enc(person)}/identity`);
export const recordIdentityCheck = (person: string, body: { evidence_type: string; outcome: string; valid_days?: number }) =>
  post(`people/${enc(person)}/identity/check`, body);
export const withdrawIdentityCheck = (person: string, reason: string) =>
  post(`people/${enc(person)}/identity/withdraw`, { reason });
/** A patient's confirmed phone or email reaches the wrong person (GHE-16 TC15, TC46). */
export interface ContactProblem {
  id: string; channel: "phone" | "email"; kind: "recycled" | "wrong_recipient"; source: "self" | "staff";
  note: string; cancelled: number; incident: string; reported_at: string;
}
export const getContactProblems = (person: string) =>
  v1<{ problems: ContactProblem[] }>(`people/${enc(person)}/contact-problems`);
export const reportContactProblem = (person: string, body: { channel: string; kind: string; note: string }) =>
  post<{ problem: ContactProblem }>(`people/${enc(person)}/contact-problems`, body);

/** "Contact this patient another way" (GHE-16 TC39): who, why, their needs and the number on file. */
export interface ContactTask {
  id: string; person: string; name: string; phone: string; notice_kind: string; reason: "asked" | "no_channel";
  status: "open" | "done"; outcome: string; note: string; recorded_by: string;
  needs: { preferred_way: string; needs: string[]; note: string; language?: string };
  /** DEV-620: needs the app cannot meet itself (braille, interpreters): a person arranges them. */
  arrange?: string[];
}
export const getContactTask = (id: string) =>
  v1<{ task: ContactTask; outcomes: string[] }>(`staff/contact-tasks/${enc(id)}`);
/** The printable letter for a contact task (DEV-620), in large print or easy read as the patient
 *  needs. The browser cannot send the login with a plain link, so it is fetched here and shown in
 *  a new tab to print. Making it is audited. */
export async function openContactLetter(id: string): Promise<void> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const tab = window.open("", "_blank");
  if (!tab) throw new ApiError("Allow pop-ups for this site to open the letter");
  try {
    const res = await fetch(`/api/v1/staff/contact-tasks/${enc(id)}/letter`, { headers: { Authorization: `Bearer ${current.token}` } });
    if (!res.ok) throw new ApiError(`Could not make the letter (${res.status})`);
    const url = URL.createObjectURL(new Blob([await res.text()], { type: "text/html" }));
    tab.location.href = url;
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (e) {
    tab.close();
    throw e;
  }
}
export const recordContactTask = (id: string, body: { outcome: string; note: string }) =>
  post<{ task: ContactTask }>(`staff/contact-tasks/${enc(id)}`, body);

/** One notice from the clinic to many patients (GHE-16 TC16). One who is not approved is held back
 *  with a reason; the rest still get it. The key makes a repeated click send nothing twice. */
export interface ClinicNotice { code: string; title: string; body: string }
export interface NoticeWithheld { person: string; reason: "not_found" | "not_this_clinic" | "deceased" | "no_marketing_consent" }
/** A notice already sent, and what its recall did (GHE-16 TC24): what left cannot be taken back. */
export interface NoticeBatch {
  id: string; notice: string; sent: number; withheld: number; sent_at: string; recalled_at: string | null;
  removed_in_app: number; seen_before: number; stopped: number; already_out: number;
}
export const getClinicNotices = () => v1<{ notices: ClinicNotice[]; batches: NoticeBatch[] }>("staff/clinic-notices");
export const recallClinicNotice = (batch: string) =>
  post<{ batch: NoticeBatch }>(`staff/clinic-notices/${enc(batch)}/recall`);
export const sendClinicNotice = (notice: string, people: string[], key: string) =>
  v1<{ result: { batch: string; notice: string; sent: number; withheld: number }; withheld: NoticeWithheld[] }>(
    "staff/clinic-notices",
    { method: "POST", body: JSON.stringify({ notice, people }), headers: { "Idempotency-Key": key } });


export interface ExchangePartner { id: string; name: string; disconnected?: boolean }
export const listExchangePartners = async () =>
  (await v1<{ partners: ExchangePartner[] }>("exchange/partners")).partners;
/** T-39 (DEV-610): the partners, and whether this person may disconnect one (a clinic administrator). */
export const getExchangePartners = () =>
  v1<{ partners: ExchangePartner[]; can_disconnect: boolean }>("exchange/partners");
export const partnerConnection = (id: string, step: "disconnect" | "reconnect", reason = "") =>
  post<{ connection: { partner: string; name: string; disconnected: boolean; held?: number; released?: number } }>(
    `exchange/partners/${encodeURIComponent(id)}/${step}`, step === "disconnect" ? { reason } : {});
export const listExchangeRequests = async () =>
  (await v1<{ requests: ExchangeRequest[] }>("exchange/requests")).requests;
export const listExchangeRequestsPage = (cursor?: string | null) =>
  v1<{ requests: ExchangeRequest[]; next_cursor?: string | null }>(pagePath("exchange/requests", cursor));
export const sendExchangeRequest = async (body: { partner: string; kind: string; label: string; token: string; urgency: string; patient: string }, key: string) =>
  (await v1<{ request: ExchangeRequest }>("exchange/requests",
    { method: "POST", body: JSON.stringify(body), headers: { "Idempotency-Key": key } })).request;
export const listClaimPayers = async () =>
  (await v1<{ payers: { id: string; name: string }[] }>("claims/payers")).payers;
export const listClaims = async () => (await v1<{ claims: Claim[] }>("claims/sent")).claims;
export const listClaimsPage = (cursor?: string | null, f: ListFilter = {}) =>
  v1<{ claims: Claim[]; next_cursor?: string | null }>(`claims/sent?${pageQuery(f, cursor)}`);

// ---- DEV-377 held results, DEV-379 emergency access, DEV-381 urgent, DEV-384 authorizations ----
export interface HeldResult { id: string; request: string; ref_no: string; token: string; label: string; partner: string; reason: string; status: "held" | "proposed"; is_correction?: boolean; replaces?: number; created_at: string }
/** Held results that closed on their own because the request moved on (DEV-584). */
export interface ClosedHeld { id: string; ref_no: string; token: string; label: string; partner: string; why: "delivered" | "withdrawn" | "cancelled"; closed_at: string }
export const getHeldResults = () => v1<{ held: HeldResult[]; closed?: ClosedHeld[] }>("exchange/held");
export const decideHeld = (id: string, step: "propose" | "confirm" | "reject", note = "") =>
  post(`exchange/held/${encodeURIComponent(id)}/${step}`, { note });
export interface EmergencyUse { id: string; doctor: string; doctor_name: string; person: string; reason_text: string; note: string; started_at: string; expires_at: string; active: boolean }
export const getEmergencyUses = async () => (await v1<{ uses: EmergencyUse[] }>("staff/emergency-access")).uses;
export const reviewEmergency = (id: string, outcome: "appropriate" | "not_appropriate", note: string) =>
  post(`staff/emergency-access/${encodeURIComponent(id)}/review`, { outcome, note });
export const resolveUrgent = (id: string, note: string) => post(`staff/urgent-failures/${encodeURIComponent(id)}/resolve`, { note });
export const setUrgentContact = (contact: string) => post("staff/settings", { urgent_contact: contact });
export interface Authorization {
  id: string; auth_no: string; label: string; category: string; member: string; payer: string;
  state: "requested" | "info_needed" | "approved" | "declined" | "expired"; payer_ref: string; valid_until: string | null; reason: string; info_needed: string;
}
export const getAuthorizations = async () => (await v1<{ authorizations: Authorization[] }>("claims/authorizations")).authorizations;
export const requestAuthorization = (body: Record<string, string>) => post("claims/authorizations", body);
export const answerAuthorization = (id: string) => post(`claims/authorizations/${encodeURIComponent(id)}/answer`);
export const getClaimHistory = async (id: string) =>
  (await v1<{ history: Step[] }>(`claims/${encodeURIComponent(id)}/history`)).history;
export const getExchangeHistory = async (id: string) =>
  (await v1<{ history: Step[] }>(`exchange/requests/${encodeURIComponent(id)}/history`)).history;
export const sendClaim = async (body: { payer: string; patient: string; member_id: string; category: string; label: string; amount: number; currency: string; service_date: string; invoice?: string; coverage?: string }) =>
  (await post<{ claim: Claim }>("claims/sent", body)).claim;
export const withdrawClaim = async (id: string) =>
  (await post<{ claim: Claim }>(`claims/sent/${encodeURIComponent(id)}/withdraw`)).claim;
export async function uploadClaimAttachment(claimId: string, file: File): Promise<ClaimAttachment> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/claims/sent/${encodeURIComponent(claimId)}/attachments?filename=${encodeURIComponent(file.name)}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${current.token}`, "Content-Type": file.type || "application/octet-stream" },
    body: file,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new ApiError(err.title ?? `Upload failed (${res.status})`, err.code);
  }
  const body = (await res.json()) as { attachment: ClaimAttachment };
  return body.attachment;
}
export const deleteClaimAttachment = async (claimId: string, attachmentId: string) =>
  v1<{ deleted: boolean }>(`claims/sent/${encodeURIComponent(claimId)}/attachments/${encodeURIComponent(attachmentId)}`, { method: "DELETE" });
export async function downloadClaimAttachmentSent(claimId: string, a: ClaimAttachment): Promise<void> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/claims/sent/${encodeURIComponent(claimId)}/attachments/${encodeURIComponent(a.id)}`, {
    headers: { Authorization: `Bearer ${current.token}` },
  });
  if (!res.ok) throw new ApiError(`Download failed (${res.status})`);
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = a.filename;
  anchor.click();
  URL.revokeObjectURL(url);
}
export const cancelExchangeRequest = async (id: string) =>
  (await post<{ request: ExchangeRequest }>(`exchange/requests/${encodeURIComponent(id)}/cancel`)).request;
/** Insurance status of this clinic's patients and who to ask before a visit (DEV-368). */
export const getInsuranceStatus = () => v1<InsuranceStatusData>("staff/insurance-status");
// ------------------------------------------------------------------ retention (DEV-213)
export interface RetentionRule {
  public_id: string; data_class: string; period_days: number | null; basis: string;
  status: "proposed" | "approved" | "superseded" | "withdrawn";
  proposed_by_ref: string; decided_by_ref: string; decided_at: string | null; created_at: string;
}
export interface RetentionClass {
  data_class: string; label: string; age_from: string;
  rule: RetentionRule | null; proposal: RetentionRule | null; past_period: number | null;
  /** DEV-398: a period proposed for Legal to confirm (never in force by itself). */
  suggested_days: number | null; can_anonymise: boolean;
}
export interface RetentionBatch {
  public_id: string; data_class: string; cutoff: string; expected_count: number; done_count: number | null;
  status: "prepared" | "done" | "withdrawn"; prepared_by_ref: string; decided_by_ref: string;
  decided_at: string | null; created_at: string;
}
export interface RetentionReport {
  classes: RetentionClass[]; patients_on_hold: number; deletes_anything: false; can_set: boolean;
  batches: RetentionBatch[];
}
export const getRetention = () => v1<RetentionReport>("staff/retention");
export const proposeRetention = (data_class: string, period_days: number | null, basis: string) =>
  post<RetentionReport>("staff/retention", { data_class, period_days, basis });
export const decideRetention = (rule: string, step: "approve" | "withdraw") =>
  post<{ rule: RetentionRule }>(`staff/retention/${rule}/${step}`);
/** DEV-398: one administrator prepares a batch; a different one approves it and it runs. */
export const prepareRetentionBatch = (data_class: string) =>
  post<{ batch: RetentionBatch }>("staff/retention-batches", { data_class });
export const decideRetentionBatch = (batch: string, step: "approve" | "withdraw") =>
  post<{ batch: RetentionBatch }>(`staff/retention-batches/${encodeURIComponent(batch)}/${step}`);

// ------------------------------------------------------------------ partner systems (DEV-217)
export interface BookingSystem {
  system: string; options: { key: string; label: string }[]; can_set: boolean;
  partner_decides: boolean;   // DEV-229: false when the system is down or its market lapsed
  /** AT-27 (DEV-630): why it is not deciding, so staff are told. "" when it decides or none is chosen. */
  partner_off_reason?: "" | "down" | "not_certified" | "market";
}
export interface PartnerOperation {
  public_id: string; connector_key: string; operation_type: string; subject_ref: string;
  state: "pending" | "sent" | "accepted" | "confirmed" | "rejected" | "unknown" | "dead" | "cancelled" | "withdrawn";
  attempts: number; polls: number; partner_ref: string; last_code: string; last_error: string;
  created_at: string; sent_at: string | null; finished_at: string | null; source_confirmed: boolean;
  /** T-55/T-63: held because the partner was switched off; settled by a person, from what doubt, and how. */
  held?: boolean; settled_by_person?: boolean; settled_from?: string | null; resolution_note?: string;
  settled: { checked_by: string; reference: string } | null;   // set when a person settled it
}
export interface PartnerOperations {
  can_act: boolean; attention: PartnerOperation[]; waiting: PartnerOperation[]; recent: PartnerOperation[];
}
export const getBookingSystem = () => v1<BookingSystem>("staff/booking-system");
/** DEV-809: follow-ups due or overdue and not booked yet; the desk may close one with a reason. */
export interface FollowUpRow {
  note: string; person: string; patient_name?: string | null; due_date: string; note_date: string;
  in_days: number; service: string | null; service_name: string | null; doctor_name: string; overdue: boolean;
  missed_visit?: boolean;   // DEV-817: the follow-up was booked, then the patient did not come
}
export const getFollowUps = () => v1<{ follow_ups: FollowUpRow[]; today: string; reasons: string[] }>("staff/follow-ups");
export const closeFollowUp = (note: string, reason: string) =>
  post(`staff/follow-ups/${encodeURIComponent(note)}/close`, { reason });
export const setBookingSystem = (system: string) => post<BookingSystem>("staff/booking-system", { system });
export const getPartnerOperations = () => v1<PartnerOperations>("staff/connector");
export const redriveOperation = (id: string) =>
  post<{ operation: PartnerOperation }>(`staff/connector/${encodeURIComponent(id)}/redrive`);
export const resolveOperation = (id: string, outcome: "confirmed" | "rejected", checked_by: string, reference: string) =>
  post<{ operation: PartnerOperation }>(`staff/connector/${encodeURIComponent(id)}/resolve`, { outcome, checked_by, reference });
export const askProvider = (bookingId: string) =>
  post<{ booking: unknown }>(`bookings/${encodeURIComponent(bookingId)}/ask-provider`);
export interface ConnectorCircuit {
  connector_key: string; state: "closed" | "open" | "trial" | "halted";
  failures: number; last_code: string; open_until: string | null;
}
/** What is waiting for one partner (C-02, DEV-639): still to send, or waiting for its answer. */
export interface PartnerBacklog { connector_key: string; waiting: number; waiting_since: string }
export const getCircuits = () => v1<{ circuits: ConnectorCircuit[]; backlog?: PartnerBacklog[]; can_act: boolean }>("staff/connector/circuits");
export const resetCircuit = (key: string) =>
  post<{ circuit: ConnectorCircuit }>(`staff/connector/circuits/${encodeURIComponent(key)}/reset`);

/** What partners asked us to tell this clinic's patients, and what they said happened
 *  (GHE-16 TC57, TC58). Wording is Zoiko's own; no content from the partner is kept. */
export interface PartnerNotice {
  id: string; request: string; notice: "sample_needed" | "appointment_needed" | "please_contact";
  priority: string; state: "sent" | "delivered" | "not_delivered" | "in_progress"; partner: string; sent_at: string;
  fact: { status: string; medium: string; sent_at: string | null; recorded_at: string | null } | null;
}
export const listPartnerNotices = async () =>
  (await v1<{ items: PartnerNotice[] }>("staff/fhir/partner-notices")).items;

/** GHE-13 T-28: imaging studies a partner filed by identity, which passed Zoiko's checks. */
export interface ImagingEvidence {
  id: string; request: string; study_uid: string; version: number; series: number;
  state: "current" | "superseded"; partner: string; received_at: string;
}
export const listImagingEvidence = async () =>
  (await v1<{ items: ImagingEvidence[] }>("staff/fhir/imaging")).items;

/** GHE-06 AT40 (DEV-452): what Zoiko told this clinic about an incident that affects it. */
export interface IncidentNotice {
  public_id: string; title: string; severity: string; message: string; sent_at: string;
  acknowledged_at: string | null; acknowledgment_note: string;
}
export const listIncidentNotices = async () =>
  (await v1<{ notices: IncidentNotice[] }>("staff/incident-notices")).notices;
export const acknowledgeIncidentNotice = (id: string, note: string) =>
  v1<{ notice: IncidentNotice }>(`staff/incident-notices/${encodeURIComponent(id)}/acknowledge`, {
    method: "POST", body: JSON.stringify({ note }) });

// One page of held messages, newest first (DEV-337).
export const listFhirQuarantine = async (state?: string, cursor?: string) => {
  const query = [state ? `state=${encodeURIComponent(state)}` : "", "limit=50",
    cursor ? `cursor=${encodeURIComponent(cursor)}` : ""].filter(Boolean).join("&");
  return v1<{ items: FhirQuarantineItem[]; next_cursor?: string | null }>(`staff/fhir/quarantine?${query}`);
};

export const fhirQuarantineStep = (id: string, step: "discard" | "re-request" | "retry", note?: string) =>
  v1<{ item: FhirQuarantineItem }>(`staff/fhir/quarantine/${encodeURIComponent(id)}/${encodeURIComponent(step)}`, {
    method: "POST",
    body: JSON.stringify({ note }),
  }).then((r) => r.item);

// Recording that a patient has died (DEV-333).
export interface DeathInfo {
  person: string; died_on: string | null; source: string | null; recorded_by: string | null; recorded_by_name: string;
  recorded_at: string | null; recorded_by_me: boolean; can_record: boolean;
}
export const getDeath = (person: string) => v1<{ death: DeathInfo }>(`people/${enc(person)}/death`);
export const recordDeath = (person: string, died_on: string, source: string) =>
  post<{ death: DeathInfo; bookings_cancelled: number; waitlist_closed: number; requests_cancelled: number }>(`people/${enc(person)}/death`, { died_on, source });
export const withdrawDeath = (person: string, reason: string) =>
  post<{ death: DeathInfo }>(`people/${enc(person)}/death/withdraw`, { reason });

// A staff member's own mobile number for urgent texts (DEV-334, DEV-336).
export interface AlertPhone { number: string; verified: boolean; critical_texts: boolean; hold_texts: boolean; texts_available: boolean }
export const getAlertPhone = async () => (await v1<{ alert_phone: AlertPhone }>("staff/alert-phone")).alert_phone;
export const setAlertPhone = async (number: string) =>
  (await v1<{ alert_phone: AlertPhone }>("staff/alert-phone", { method: "POST", body: JSON.stringify({ number }) })).alert_phone;
export const confirmAlertPhone = async (code: string) =>
  (await v1<{ alert_phone: AlertPhone }>("staff/alert-phone/confirm", { method: "POST", body: JSON.stringify({ code }) })).alert_phone;
export const setCriticalTexts = async (critical_texts: boolean) =>
  (await v1<{ alert_phone: AlertPhone }>("staff/alert-phone", { method: "POST", body: JSON.stringify({ critical_texts }) })).alert_phone;
export const setHoldTexts = async (hold_texts: boolean) =>
  (await v1<{ alert_phone: AlertPhone }>("staff/alert-phone", { method: "POST", body: JSON.stringify({ hold_texts }) })).alert_phone;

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
/** The customer's rule: two-step sign-in required for every staff login (DEV-380). */
export interface TwoStepRule { required: boolean; staff_without_two_step: number; can_set: boolean; mine_on: boolean }
export const getTwoStepRule = () => v1<TwoStepRule>("staff/two-step-rule");
export const setTwoStepRule = (required: boolean) => post<TwoStepRule>("staff/two-step-rule", { required });
/** The customer's rule: organization sign-in required for every staff login (DEV-614). */
export interface SsoRule {
  required: boolean; enforced: boolean; providers_offered: number; mine_linked: boolean;
  staff_without_sso: number; can_set: boolean;
  /** AT-38 (DEV-761): until when support has opened the password form because the provider is down; empty = not open. */
  outage_until?: string;
  /** DEV-674 (GHE-06 AT-06): staff organization sign-ins must come from these domains; empty = any. */
  domains?: string[];
}
/** A reviewed result's follow-up nobody accepted in time: the administrator hands it on (DEV-615). */
export const getResultHandoffs = (id: string) => v1<ResultHandoffData>(`exchange/requests/${encodeURIComponent(id)}/handoff`);
export const handOnResult = (id: string, body: { to: string; fallback: string; note: string }) =>
  post<{ handoff: unknown }>(`exchange/requests/${encodeURIComponent(id)}/handoff`, body);
/** The clinic's patients with contact or access needs (TC39, DEV-617), narrowed to one need or way. */
export interface ContactNeedsRow {
  person: string; name: string; preferred_way: string; needs: string[]; note: string; updated_at: string;
  /** DEV-620: the interpreter's language if recorded, and the needs a person must arrange. */
  language?: string; arrange?: string[];
}
export interface ContactNeedsPage { patients: ContactNeedsRow[]; needs: string[]; ways: string[]; next_cursor?: string | null }
/** Paged (DEV-620): 50 at a time, newest recorded first; pass the cursor for older ones. */
export const getContactNeedsList = (need = "", way = "", cursor?: string | null) => {
  const q = new URLSearchParams();
  if (need) q.set("need", need);
  if (way) q.set("way", way);
  const qs = q.toString();
  return v1<ContactNeedsPage>(pagePath(`staff/contact-needs${qs ? `?${qs}` : ""}`, cursor));
};
export const getSsoRule = () => v1<SsoRule>("staff/sso-rule");
/** DEV-671 (GHE-06 AT-01): patients see their clinical records only once their identity is checked. */
export interface IdentityRule { required: boolean; patients_unchecked: number; can_set: boolean }
export const getIdentityRule = () => v1<IdentityRule>("staff/identity-rule");
export const setIdentityRule = (required: boolean) => post<IdentityRule>("staff/identity-rule", { required });
export const setSsoRule = (required: boolean) => post<SsoRule>("staff/sso-rule", { required });
export const setSsoDomains = (domains: string[]) => post<SsoRule>("staff/sso-rule", { domains });

// ------------------------------------------------------------------ short-term support access (DEV-381)
export interface SupportAccessRow {
  working_from?: string;
  id: string; requester: string; ticket: string; reason: string; scopes: string[]; minutes: number;
  state: "requested" | "lapsed" | "active" | "expired" | "refused" | "ended";
  asked_at: string; decided_by: string; decided_at: string | null; ends_at: string | null;
  ended_by: string; ended_at: string | null; uses: number; last_used_at: string | null;
}
export interface SupportAccessData {
  access: SupportAccessRow[]; can_decide: boolean; scopes: { code: string; label: string }[];
}
export const getSupportAccess = () => v1<SupportAccessData>("staff/support-access");
/** Approving re-asks for the two-step code when the last one is old (handled by v1). */
export const supportAccessStep = (id: string, step: "approve" | "refuse" | "end") =>
  post<{ access: SupportAccessRow }>(`staff/support-access/${encodeURIComponent(id)}/${step}`);
/** How the account page's card of outside sign-ins calls the API as this person. */
export const securityCall = <T,>(path: string, body?: unknown): Promise<T> =>
  v1<T>(path, body === undefined ? {} : { method: "POST", body: JSON.stringify(body) });

/** Urgent push alerts on this login's own devices: a fixed line, never details. */
export const getPush = () => v1<PushState>("my/push");
export const setPushSubscription = (subscription: PushSubscriptionJSON, label: string) =>
  v1<PushState>("my/push", { method: "POST", body: JSON.stringify({ subscription, label }) });
export const turnPushOff = (device: string) =>
  v1<PushState>("my/push", { method: "POST", body: JSON.stringify({ off: device }) });
export const pushApi: PushApi = { get: getPush, subscribe: setPushSubscription, off: turnPushOff };
