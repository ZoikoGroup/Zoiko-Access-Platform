import { noteReadOnly, readOnlyMessage } from "@shared/readOnly";
import { ssoRequiredMessage } from "@shared/ssoRequired";
import type { Step } from "@shared/StepHistory";
// The only file that talks to the backend. Pages call these functions, never fetch().
import { pagePath } from "@shared/paging";
import { isNotSwitchedOn, NOT_SWITCHED_ON } from "@shared/packMessage";
import { finishSignIn, makeTwoStepApi, needsSetUp, recheckIfAsked, SET_UP_FIRST } from "@shared/twoStepApi";
import { friendlyEmailError } from "@shared/EmailCard";
import { friendlyNameError } from "@shared/NameCard";
import { friendlyPasswordError } from "@shared/ChangePassword";
import type { Claim, ClaimAttachment, ClaimCheck, Dashboard, Delivery, Entitlement, Health, Hook, Incoming, PartnerKey, Overview, PartnerService, Plan, PlanMember, ProgramSummary, TeamMember } from "./types";

export class ApiError extends Error {
  constructor(message: string, readonly code?: string) {
    super(message);
  }
}

export interface Session {
  token: string;
  tenantName: string;
  login: string;
  area: string;
  roles: { role: string; organization: { id: string; name: string } }[];
}

const SESSION_KEY = "zoiko.partners.session.v1";
let current: Session | null = null;

export function loadSession(): Session | null {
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
    throw new ApiError(readOnlyMessage(res.status, body) ?? (isNotSwitchedOn(body.code) ? NOT_SWITCHED_ON : body.title ?? `Request failed (${res.status})`), body.code);
  }
  return body;
}

export const getOverview = () => v1<Overview>("portal/overview");
export const getMe = () => v1<{ cell: string; tenant: string }>("me");
export const getServices = async () => (await v1<{ services: PartnerService[] }>("services?all=1")).services;
export const addService = (body: { organization: string; name: string; category: string; duration_minutes: number; mode: string; description: string }) =>
  v1<{ service: PartnerService }>("services", { method: "POST", body: JSON.stringify(body) });
export const askForListing = (id: string, note: string) =>
  v1<{ service: PartnerService }>(`services/${encodeURIComponent(id)}/listing`, { method: "POST", body: JSON.stringify({ action: "request", note }) });

export const getTeam = async () => (await v1<{ team: TeamMember[] }>("portal/team")).team;
export const inviteColleague = (email: string) => v1<{ member: { id: string } }>("portal/team", { method: "POST", body: JSON.stringify({ email }) });
export const teamStep = (id: string, step: "suspend" | "reinstate" | "resend") =>
  v1<unknown>(`portal/team/${encodeURIComponent(id)}/${step}`, { method: "POST", body: "{}" });

export interface ProgrammeCode { id: string; member_ref: string; state: string; expires_at: string; redeemed_at: string | null }
export interface ProgrammeActivity {
  min_group: number; linked: number | null; linked_hidden: boolean;
  months: { month: string; bookings: number | null; visits: number | null; hidden: boolean }[];
}
export const getProgrammeCodes = async () => (await v1<{ codes: ProgrammeCode[] }>("programme/codes")).codes;
export const getProgrammeActivity = () => v1<ProgrammeActivity>("programme/activity");
export const issueProgrammeCode = async (member_ref: string) =>
  (await v1<{ code: ProgrammeCode & { code: string } }>("programme/codes", { method: "POST", body: JSON.stringify({ member_ref }) })).code;
export const revokeProgrammeCode = async (member_ref: string) =>
  (await v1<{ code: ProgrammeCode }>(`programme/codes/${encodeURIComponent(member_ref)}/revoke`, { method: "POST", body: "{}" })).code;
export const getProgram = () => v1<ProgramSummary>("portal/program");
export const programStep = (step: "enrol" | "withdraw", refs: string[]) =>
  v1<{ added?: number; already_enrolled?: number; withdrawn?: number }>(`portal/program/${step}`, { method: "POST", body: JSON.stringify({ refs }) });

export const getPlans = async () => (await v1<{ plans: Plan[] }>("portal/plans")).plans;
export const addPlan = (body: { code: string; name: string; covered_categories: string[]; copay_percent: number }) =>
  v1<{ plan: Plan }>("portal/plans", { method: "POST", body: JSON.stringify(body) });
export const changePlan = (id: string, body: { active?: boolean; copay_percent?: number }) =>
  v1<{ plan: Plan }>(`portal/plans/${encodeURIComponent(id)}`, { method: "POST", body: JSON.stringify(body) });
export const getPlanMembers = async () => (await v1<{ members: PlanMember[] }>("portal/members")).members;
export const addPlanMember = (body: { plan: string; member_id: string; valid_from?: string; valid_until?: string }) =>
  v1<{ member: PlanMember }>("portal/members", { method: "POST", body: JSON.stringify(body) });
export const endPlanMember = (id: string) => v1<{ member: PlanMember }>(`portal/members/${encodeURIComponent(id)}/end`, { method: "POST", body: "{}" });
export const checkEntitlement = (member_id: string, category: string, on?: string) =>
  v1<Entitlement>("portal/entitlement", { method: "POST", body: JSON.stringify({ member_id, category, ...(on ? { on } : {}) }) });

export const getDashboard = () => v1<Dashboard>("portal/dashboard");

export const getKeys = async () => (await v1<{ clients: PartnerKey[] }>("staff/integrations/partners")).clients;
export const addKey = async (label: string, allowed_types: string[], scopes: string[], environment: "live" | "sandbox") =>
  (await v1<{ client: PartnerKey }>("staff/integrations/partners", { method: "POST", body: JSON.stringify({ label, allowed_types, scopes, environment }) })).client;
export const keyStep = async (id: string, step: "suspend" | "resume" | "revoke" | "rotate-secret" | "issue-secret") =>
  (await v1<{ client: PartnerKey }>(`staff/integrations/partners/${encodeURIComponent(id)}/${step}`, { method: "POST", body: "{}" })).client;
export const getHooks = async () => (await v1<{ endpoints: Hook[] }>("staff/integrations/webhooks")).endpoints;
export const addHook = async (label: string, url: string, topics: string[]) =>
  (await v1<{ endpoint: Hook }>("staff/integrations/webhooks", { method: "POST", body: JSON.stringify({ label, url, topics }) })).endpoint;
export const hookStep = async (id: string, step: "verify" | "pause" | "resume" | "revoke" | "rotate-secret") =>
  (await v1<{ endpoint: Hook }>(`staff/integrations/webhooks/${encodeURIComponent(id)}/${step}`, { method: "POST", body: "{}" })).endpoint;
export const getDeliveries = async () => (await v1<{ deliveries: Delivery[] }>("staff/integrations/deliveries")).deliveries;
export const getDeliveriesPage = (cursor?: string | null) =>
  v1<{ deliveries: Delivery[]; next_cursor?: string | null }>(pagePath("staff/integrations/deliveries", cursor));

export const getIncoming = async () => (await v1<{ requests: Incoming[] }>("exchange/incoming")).requests;
export const getIncomingPage = (cursor?: string | null) =>
  v1<{ requests: Incoming[]; next_cursor?: string | null }>(pagePath("exchange/incoming", cursor));
export const incomingStep = async (id: string, step: "accept" | "decline" | "start" | "deliver" | "correct" | "withdraw", extra: Record<string, unknown> = {}) =>
  (await v1<{ request: Incoming }>(`exchange/incoming/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify(extra) })).request;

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
  throw new ApiError("This link has expired or was already used. Ask Zoiko support to send a new one.", "BAD_LINK");
}

/** Change the signed-in person's password. The server ends every other session and returns a fresh
 *  token for this one, which replaces the stored token so this tab stays signed in. */
export async function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  try {
    const body = await v1<{ token: string }>("auth/change-password", {
      method: "POST", body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    if (current) setSession({ ...current, token: body.token });
  } catch (e) {
    throw friendlyPasswordError(e);
  }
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
export const getNameCheck = async () =>
  (await v1<{ name_check: import("@shared/Account").NameCheckInfo }>("me")).name_check;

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

export const getClaims = async () => (await v1<{ claims: Claim[] }>("claims/incoming")).claims;
export const getClaimsPage = (cursor?: string | null) =>
  v1<{ claims: Claim[]; next_cursor?: string | null }>(pagePath("claims/incoming", cursor));
export const getClaimHistory = async (id: string) =>
  (await v1<{ history: Step[] }>(`claims/${encodeURIComponent(id)}/history`)).history;
export const getRequestHistory = async (id: string) =>
  (await v1<{ history: Step[] }>(`exchange/requests/${encodeURIComponent(id)}/history`)).history;
export const claimCheck = async (id: string) =>
  (await v1<{ check: ClaimCheck }>(`claims/incoming/${encodeURIComponent(id)}/check`)).check;
export const claimStep = async (id: string, step: "approve" | "decline" | "pay", extra: { reason?: string; payment_ref?: string; approved_amount?: number; amount_paid_minor?: number; paid_on?: string; remittance_advice?: string } = {}) =>
  (await v1<{ claim: Claim }>(`claims/incoming/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify(extra) })).claim;

export async function downloadClaimAttachmentIncoming(claimId: string, a: ClaimAttachment): Promise<void> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/claims/incoming/${encodeURIComponent(claimId)}/attachments/${encodeURIComponent(a.id)}`, {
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

// The system this partner receives orders in (DEV-323); "" = the partner app only.
export interface OrderSystem { system: string; choices: { key: string; simulated: boolean }[] }
export const getOrderSystem = () => v1<OrderSystem>("portal/order-system");
export const setOrderSystem = (system: string) =>
  v1<OrderSystem>("portal/order-system", { method: "POST", body: JSON.stringify({ system }) });

// A developer's sandbox (DEV-329): synthetic patients and a message checker. Nothing is stored.
export interface SandboxPatient {
  id: string; name: string; birth_date: string; scenario: string; expect: "accepted" | "held";
  order: Record<string, unknown>; report: Record<string, unknown>;
}
export interface SandboxCheck { result: "accepted" | "held"; issues: { path: string; code: string; text: string }[] }
export const getSandbox = async () => (await v1<{ patients: SandboxPatient[] }>("portal/sandbox")).patients;
export const checkSandboxMessage = (raw: string) => v1<SandboxCheck>("portal/sandbox/check", { method: "POST", body: raw });

export interface SandboxOrder {
  id: string;
  ref_no: string;
  kind: string;
  from: string;
  token: string;
  label: string;
  urgency: string;
  state: string;
  decision_note: string;
  result_ref: string;
  result_flag?: string;
  consent: string;
  identity: { name: string; birth_date: string } | null;
  created_at: string;
  accepted_at: string | null;
  result_at: string | null;
}

export interface CreateSandboxOrderParams {
  patient?: string;
  kind?: string;
  test_code?: string;
  urgency?: string;
}

export const getSandboxOrders = async () =>
  (await v1<{ orders: SandboxOrder[] }>("portal/sandbox/orders")).orders;

export const createSandboxOrder = async (params: CreateSandboxOrderParams) =>
  await v1<{ order: SandboxOrder; fhir_order: Record<string, unknown> }>("portal/sandbox/orders", {
    method: "POST",
    body: JSON.stringify(params),
  });

export const simulateSandboxReview = async (orderId: string) =>
  (await v1<{ order: SandboxOrder }>(`portal/sandbox/orders/${encodeURIComponent(orderId)}/review`, {
    method: "POST",
    body: "{}",
  })).order;

export const simulateSandboxCancel = async (orderId: string) =>
  (await v1<{ order: SandboxOrder }>(`portal/sandbox/orders/${encodeURIComponent(orderId)}/cancel`, {
    method: "POST",
    body: "{}",
  })).order;

// One measured value of a result (DEV-330): a number or a short text, with unit, normal range, flag.
export interface ResultValue { name: string; value: number | string; unit?: string; low?: number | null; high?: number | null; flag?: string; code?: string }

// The lab's PDF report on a delivered result (DEV-345): virus-scanned before anyone can open it.
export interface Attachment { id: string; filename: string; size: number; scan: "pending" | "clean" | "infected"; result_version: number; uploaded_at: string }
export async function uploadReportPdf(requestId: string, file: File): Promise<Attachment> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/exchange/incoming/${encodeURIComponent(requestId)}/attachment?filename=${encodeURIComponent(file.name)}`, {
    method: "POST", body: file, headers: { "Content-Type": "application/pdf", Authorization: `Bearer ${current.token}` },
  });
  const body = (await res.json()) as { attachment?: Attachment; title?: string; code?: string };
  if (!res.ok || !body.attachment) throw new ApiError(body.title ?? `Upload failed (${res.status})`, body.code);
  return body.attachment;
}
export const getAttachments = async (requestId: string) =>
  (await v1<{ attachments: Attachment[] }>(`exchange/requests/${encodeURIComponent(requestId)}/attachments`)).attachments;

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
/** An application to have the partner's system certified, and how far it has got (DEV-373). */
export interface CertApplication {
  id: string; connector_key: string; profile_version: string; note: string;
  status: "submitted" | "accepted" | "declined"; applicant: string; decision_note: string;
  created_at: string; stage: string | null; known_here: boolean;
}
export const getCertification = async () => (await v1<{ applications: CertApplication[] }>("portal/certification")).applications;
export const applyForCertification = (body: { connector_key: string; profile_version: string; note: string }) =>
  v1<{ application: CertApplication }>("portal/certification", { method: "POST", body: JSON.stringify(body) });
/** A clinic's prior authorization request, as a payer sees it (DEV-384). */
export interface PayerAuthorization {
  id: string; auth_no: string; label: string; category: string; member: string; from: string;
  state: "requested" | "info_needed" | "approved" | "declined" | "expired"; payer_ref: string; valid_until: string | null; reason: string; info_needed: string;
}
export const getPayerAuthorizations = () =>
  v1<{ authorizations: PayerAuthorization[]; decline_reasons: string[]; info_needed: string[] }>("claims/payer-authorizations");
export const authorizationStep = (id: string, step: "approve" | "decline" | "ask", body: Record<string, string>) =>
  v1<{ authorization: PayerAuthorization }>(`claims/payer-authorizations/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify(body) });
/** How the account page's security cards call the API as this person. */
export const securityCall = <T,>(path: string, body?: unknown): Promise<T> =>
  v1<T>(path, body === undefined ? {} : { method: "POST", body: JSON.stringify(body) });

export const getServiceNotices = async () =>
  (await v1<{ notices: { day: string; notice: string }[] }>("service-notices")).notices;
