import { noteReadOnly, readOnlyMessage } from "@shared/readOnly";
import type { ResultHandoffData } from "@shared/ResultHandoff";
import type { Vitals } from "@shared/Vitals";
import type { FollowUp } from "@shared/FollowUp";
import { ssoRequiredMessage } from "@shared/ssoRequired";
import type { NewQualification, Privilege, Qualification } from "@shared/Qualifications";
import type { PushApi, PushState } from "@shared/PushCard";
import type { AttachmentPayload, AttachmentRef } from "@shared/Attachments";
// The only file that talks to the backend. Pages call these functions, never fetch().
import { pagePath } from "@shared/paging";
import { t } from "@shared/i18n";
import { isNotSwitchedOn, NOT_SWITCHED_ON } from "@shared/packMessage";
import { finishSignIn, makeTwoStepApi, needsSetUp, recheckIfAsked, SET_UP_FIRST } from "@shared/twoStepApi";
import { friendlyEmailError } from "@shared/EmailCard";
import { friendlyNameError } from "@shared/NameCard";
import { friendlyPasswordError } from "@shared/ChangePassword";
import type { Diagnosis, Medication, NoteAttachment, Appointment, Health, Note, PartnerRequest, ResultSummary, PatientRow, Referral, ServiceOption, Thread, ThreadView } from "./types";

export class ApiError extends Error {
  constructor(message: string, readonly code?: string, readonly fields: string[] = []) {
    super(message);
  }
}

export interface Session {
  token: string;
  tenantName: string;
  login: string;
  roles: { role: string; organization: { id: string; name: string } }[];
}

const SESSION_KEY = "zoiko.clinician.session.v1";
let current: Session | null = null;

export function loadSession(): Session | null {
  // DEV ONLY shortcut: /?tenant=<id>&as=<login>[&issuer=local] uses the unsigned dev token.
  const q = new URLSearchParams(window.location.search);
  const tenant = q.get("tenant");
  const subject = q.get("as");
  if (import.meta.env.DEV && tenant && subject) {
    setSession({
      token: `dev:${tenant}:${q.get("issuer") ?? "dev-idp"}:${subject}`, tenantName: "(dev link)",
      login: subject, roles: [{ role: "R03", organization: { id: "", name: "" } }],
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

/** Why this doctor is working right now. The server records it with every look at a patient and
 * refuses it unless the role may act under it; "continuity of care" is read only (DEV-111). */
export type Purpose = "DIRECT_CARE" | "CONTINUITY_OF_CARE";
let purpose: Purpose = "DIRECT_CARE";
export const getPurpose = (): Purpose => purpose;
export const setPurpose = (p: Purpose) => { purpose = p; };

async function v1<T>(path: string, init: RequestInit = {}, retried = false): Promise<T> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json", Authorization: `Bearer ${current.token}`, "X-Zoiko-Purpose": purpose,
      ...((init.headers as Record<string, string> | undefined) ?? {}),
    },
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
    // AT11: say why, whatever page the refused action was on.
    if (sent.fields?.includes("credentials")) throw new ApiError(t("clin.cred.refused"), "CREDENTIALS_NOT_IN_FORCE", sent.fields);
    if (needsSetUp(res.status, sent)) throw new ApiError(SET_UP_FIRST, "STEP_UP_REQUIRED");
    throw new ApiError(readOnlyMessage(res.status, body) ?? (isNotSwitchedOn(body.code) ? NOT_SWITCHED_ON : body.title ?? `Request failed (${res.status})`), body.code, sent.fields ?? []);
  }
  return body;
}

export const getSchedule = async () => (await v1<{ appointments: Appointment[] }>("clinician/schedule")).appointments;
export interface OwnTime {
  id: string; starts_at: string; ends_at: string; local_start: string; local_zone: string;
  service: { id: string; name: string }; location: { id: string; name: string };
}
export interface OwnTimes {
  times: OwnTime[];
  services: { id: string; name: string; duration_minutes: number; organization: string }[];
  locations: { id: string; name: string; organization: string }[];
}
// The doctor's own free times (DEV-736): list, add more, take one off.
export const getOwnTimes = () => v1<OwnTimes>("clinician/times");
export const addOwnTimes = (body: { service: string; location: string; first_local: string; count: number; days: number; weekdays_only: boolean }) =>
  v1<{ created: number }>("clinician/times", { method: "POST", body: JSON.stringify(body) });
export const withdrawOwnTime = (id: string) =>
  v1<{ withdrawn: boolean }>(`clinician/times/${encodeURIComponent(id)}/withdraw`, { method: "POST" });
export const getPatients = async () => (await v1<{ patients: PatientRow[] }>("clinician/patients")).patients;
export const getReferrals = async () => (await v1<{ referrals: Referral[] }>("clinician/referrals")).referrals;
// One page of a referral list, newest first (DEV-337); the cursor from the last page gives older ones.
export interface ReferralPage { referrals: Referral[]; next_cursor?: string | null }
const page = (path: string, cursor?: string | null) =>
  v1<ReferralPage>(`${path}?limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
export const getReferralsPage = (cursor?: string | null) => page("clinician/referrals", cursor);
export const getAnswerInboxPage = (cursor?: string | null) => page("clinician/referral-inbox", cursor);
export const getAnswerInbox = async () => (await v1<{ referrals: Referral[] }>("clinician/referral-inbox")).referrals;
export const decideReferral = (id: string, decision: "accepted" | "needs_info" | "declined", reason: string) =>
  v1<{ referral: Referral }>(`referrals/${encodeURIComponent(id)}/decide`, { method: "POST", body: JSON.stringify({ decision, reason }) });
export const getServices = async () => (await v1<{ services: ServiceOption[] }>("services")).services;
export const sendReferral = (body: { patient: string; service: string; reason: string; urgency: string }) =>
  v1<{ referral: Referral }>("clinician/referrals", { method: "POST", body: JSON.stringify(body) });
export const getThreads = async () => (await v1<{ threads: Thread[] }>("clinician/messages")).threads;
export const getThreadsPage = (cursor?: string | null) =>
  v1<{ threads: Thread[]; next_cursor?: string | null }>(pagePath("clinician/messages", cursor));
export const getThread = async (id: string) =>
  (await v1<{ thread: ThreadView }>(`messages/threads/${encodeURIComponent(id)}`)).thread;
export const replyToThread = (id: string, body: string, key: string, attachments?: AttachmentPayload[]) =>
  v1<unknown>(`messages/threads/${encodeURIComponent(id)}/reply`, {
    method: "POST", body: JSON.stringify({ body, attachments }), headers: { "Idempotency-Key": key } });
/** Save one attached file. The browser cannot send the login with a plain link, so it is fetched here,
 *  with the same reason for working as every other look at a patient. */
export async function downloadMessageAttachment(a: AttachmentRef): Promise<void> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/messages/attachments/${encodeURIComponent(a.id)}`, {
    headers: { Authorization: `Bearer ${current.token}`, "X-Zoiko-Purpose": purpose } });
  if (!res.ok) throw new ApiError("Could not download the file");
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = a.name;
  link.click();
  URL.revokeObjectURL(url);
}
/** A pointer to a record held in a clinic's own system: never the record. */
export interface RecordReference {
  id: string; kind: string; refers_to: string; system: string; external_id: string;
  status: "active" | "withdrawn"; withdrawn_reason: string | null; organization: { id: string; name: string };
}
export const getReferences = async (person: string) =>
  (await v1<{ references: RecordReference[] }>(`clinician/patients/${encodeURIComponent(person)}/references`)).references;
export const addReference = (person: string, body: { system: string; external_id: string; kind: string; refers_to: string }) =>
  v1<unknown>(`clinician/patients/${encodeURIComponent(person)}/references`, { method: "POST", body: JSON.stringify(body) });
export const withdrawReference = (id: string, reason: string) =>
  v1<unknown>(`clinician/references/${encodeURIComponent(id)}/withdraw`, { method: "POST", body: JSON.stringify({ reason }) });
/** Coded condition flags on a patient (DEV-786): a code from a short list, never text. */
export interface ConditionFlag { id: string; code: string; label: string; status: "active" | "cleared"; set_at: string }
export const getConditions = (person: string) =>
  v1<{ conditions: ConditionFlag[]; codes: Record<string, string> }>(`clinician/patients/${encodeURIComponent(person)}/conditions`);
export const setCondition = (person: string, code: string) =>
  v1<unknown>(`clinician/patients/${encodeURIComponent(person)}/conditions`, { method: "POST", body: JSON.stringify({ code }) });
export const clearCondition = (id: string) =>
  v1<unknown>(`clinician/conditions/${encodeURIComponent(id)}/clear`, { method: "POST", body: "{}" });
export const getMyCredentials = () =>
  v1<{ qualifications: Qualification[]; privileges: Privilege[]; blocked?: boolean; registration_in_force?: boolean; registration_expires_soon?: string | null }>("clinician/qualifications");
export const addQualification = (q: NewQualification) =>
  v1<unknown>("clinician/qualifications", { method: "POST", body: JSON.stringify(q) });
export const getPartnerRequests = async () => (await v1<{ requests: PartnerRequest[] }>("exchange/requests")).requests;
/** One patient's requests, for the episode view (DEV-814). */
export const getPatientRequests = async (person: string) =>
  (await v1<{ requests: PartnerRequest[] }>(`exchange/requests?patient=${encodeURIComponent(person)}`)).requests;
export const getPartnerRequestsPage = (cursor?: string | null) =>
  v1<{ requests: PartnerRequest[]; next_cursor?: string | null }>(pagePath("exchange/requests", cursor));
/** Mark a result reviewed, naming the version the doctor read: any other version is refused (DEV-373). */
export const reviewPartnerResult = (id: string, version: number, message = "") =>
  v1<{ request: PartnerRequest }>(`exchange/requests/${encodeURIComponent(id)}/review`, { method: "POST", body: JSON.stringify({ version, ...(message.trim() ? { message: message.trim() } : {}) }) });
/** The follow-up of a reviewed result, handed on to a colleague who accepts it (DEV-615). */
export const getResultHandoffs = (id: string) => v1<ResultHandoffData>(`exchange/requests/${encodeURIComponent(id)}/handoff`);
export const handOnResult = (id: string, body: { to: string; fallback: string; note: string }) =>
  v1<{ handoff: unknown }>(`exchange/requests/${encodeURIComponent(id)}/handoff`, { method: "POST", body: JSON.stringify(body) });
export const acceptFollowup = (id: string) =>
  v1<{ request: PartnerRequest }>(`exchange/requests/${encodeURIComponent(id)}/followup`, { method: "POST", body: "{}" });
export const getMe = () => v1<{ cell: string; tenant: string; switched_off?: string[] }>("me");
/** Decide a patient's dispute of a result (DEV-385): it is theirs, or it is not (a note needed). */
export const decidePartnerDispute = (id: string, outcome: "confirmed" | "not_theirs", note: string) =>
  v1<{ request: PartnerRequest }>(`exchange/requests/${encodeURIComponent(id)}/dispute`, { method: "POST", body: JSON.stringify({ outcome, note }) });

// ---- handoffs (DEV-380, DEV-383) -------------------------------------------------------------
export interface Handoff {
  id: string; person: string; patient_name?: string; kind: "care" | "discharge" | "result"; from: string; from_name?: string;
  to: string; to_name?: string; fallback: string; holder: string; holder_name?: string;
  state: "offered" | "accepted" | "declined" | "timed_out" | "cancelled"; note: string; decline_reason: string;
  offered_at: string; due_at: string; start_date: string | null; safeguarding_contact: string;
}
export interface HandoffData { incoming: Handoff[]; sent: Handoff[]; colleagues: { id: string; name: string }[] }
export const getHandoffs = () => v1<HandoffData>("clinician/handoffs");
export const offerHandoff = (body: Record<string, string>) => v1<{ handoff: Handoff }>("clinician/handoffs", { method: "POST", body: JSON.stringify(body) });
export const handoffStep = (id: string, step: "accept" | "decline" | "cancel", body: Record<string, string> = {}) =>
  v1<{ handoff: Handoff }>(`clinician/handoffs/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify(body) });

// ---- emergency access (DEV-379) --------------------------------------------------------------
export const emergencySearch = (name: string, birth_date: string) =>
  v1<{ match: { person: string; initials: string } | null }>("clinician/emergency-access/search", { method: "POST", body: JSON.stringify({ name, birth_date }) });
export const openEmergencyAccess = (body: { person: string; reason: string; note: string; password: string }) =>
  v1<{ access: { id: string; expires_at: string } }>("clinician/emergency-access", { method: "POST", body: JSON.stringify(body) });
export const endEmergencyAccess = (id: string) =>
  v1<{ access: { active: boolean } }>(`clinician/emergency-access/${id}/end`, { method: "POST", body: "{}" });

// ---- prescriptions (DEV-385) -----------------------------------------------------------------
export interface Prescription {
  id: string; person: string; prescriber: string; prescriber_name?: string; medicine: string; code: string; quantity: string;
  dose?: string; source_ref: string; state: "recorded" | "sent" | "cancelled"; request_ref: string; created_at: string;
  pharmacy?: string | null; pharmacy_state?: string | null; fulfilment?: string | null; pharmacy_note?: string | null;
}
export const getPrescriptions = async (person: string) =>
  (await v1<{ prescriptions: Prescription[] }>(`clinician/patients/${encodeURIComponent(person)}/prescriptions`)).prescriptions;
export const recordPrescription = (person: string, body: Record<string, string>) =>
  v1<{ prescription: Prescription }>(`clinician/patients/${encodeURIComponent(person)}/prescriptions`, { method: "POST", body: JSON.stringify(body) });
export const prescriptionStep = (id: string, step: "send" | "cancel", body: Record<string, string> = {}) =>
  v1<{ prescription: Prescription }>(`clinician/prescriptions/${encodeURIComponent(id)}/${step}`, { method: "POST", body: JSON.stringify(body) });

// ---- care plans (DEV-386) --------------------------------------------------------------------
export interface CareTask { id: string; title: string; owner_kind: "staff" | "patient"; owner: string; owner_name?: string; due_on: string | null; status: "open" | "done" | "cancelled"; overdue: boolean }
export interface CarePlan {
  id: string; person: string; title: string; version: number; status: "active" | "closed"; goals: string[];
  changed_by_name?: string; tasks: CareTask[]; earlier?: { version: number; goals: string[] }[];
}
export interface CarePlansData { plans: CarePlan[]; staff: { id: string; name: string }[] }
export const getCarePlans = (person: string) => v1<CarePlansData>(`clinician/patients/${encodeURIComponent(person)}/care-plans`);
export const createCarePlan = (person: string, title: string, goals: string[]) =>
  v1<{ plan: CarePlan }>(`clinician/patients/${encodeURIComponent(person)}/care-plans`, { method: "POST", body: JSON.stringify({ title, goals }) });
export const changeGoals = (plan: string, goals: string[], version: number) =>
  v1<{ plan: CarePlan }>(`care-plans/${encodeURIComponent(plan)}/goals`, { method: "POST", body: JSON.stringify({ goals, version }) });
export const addCareTask = (plan: string, body: Record<string, string>) =>
  v1<{ task: CareTask }>(`care-plans/${encodeURIComponent(plan)}/task`, { method: "POST", body: JSON.stringify(body) });
export const setCareTask = (task: string, status: "done" | "cancelled" | "open") =>
  v1<{ task: CareTask }>(`care-tasks/${encodeURIComponent(task)}/${status}`, { method: "POST", body: "{}" });
export const assignCareTask = (task: string, owner: string) =>
  v1<{ task: CareTask }>(`care-tasks/${encodeURIComponent(task)}/owner`, { method: "POST", body: JSON.stringify({ owner }) });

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
  throw new ApiError("This link has expired or was already used. Ask your administrator to send a new one.", "BAD_LINK");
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

// Consultation notes (DEV-304): the text is encrypted at rest, a signed note is never edited.
export const getNotes = async (patient: string) =>
  (await v1<{ notes: Note[] }>(`clinician/notes?patient=${encodeURIComponent(patient)}`)).notes;
export const getNote = async (id: string) => (await v1<{ note: Note }>(`clinician/notes/${encodeURIComponent(id)}`)).note;
export const createNote = async (patient: string, note_date: string, body: string, diagnoses?: Diagnosis[], medications?: Medication[], follows_up?: string) =>
  (await v1<{ note: Note }>("clinician/notes", {
    method: "POST",
    body: JSON.stringify({
      patient,
      note_date,
      body,
      ...(diagnoses ? { diagnoses } : {}),
      ...(medications ? { medications } : {}),
      ...(follows_up ? { follows_up } : {}),
    }),
  })).note;
export const editNote = async (id: string, body: string, diagnoses?: Diagnosis[], medications?: Medication[], vitals?: Vitals, follow_up?: FollowUp) =>
  (await v1<{ note: Note }>(`clinician/notes/${encodeURIComponent(id)}/edit`, {
    method: "POST",
    body: JSON.stringify({
      body,
      ...(diagnoses ? { diagnoses } : {}),
      ...(medications ? { medications } : {}),
      ...(vitals ? { vitals } : {}),
      ...(follow_up ? { follow_up } : {}),
    }),
  })).note;
export const signNote = async (id: string) =>
  (await v1<{ note: Note }>(`clinician/notes/${encodeURIComponent(id)}/sign`, { method: "POST", body: "{}" })).note;
export const addNoteAddendum = async (id: string, body: string) =>
  (await v1<{ note: Note }>(`clinician/notes/${encodeURIComponent(id)}/addendum`, { method: "POST", body: JSON.stringify({ body }) })).note;
// Keep one note from a child's guardian, or show it again (DEV-324). The patient still sees it.
export const setNoteGuardianHidden = async (id: string, hidden: boolean) =>
  (await v1<{ note: Note }>(`clinician/notes/${encodeURIComponent(id)}/guardian`, { method: "POST", body: JSON.stringify({ hidden }) })).note;
export const amendNote = async (id: string, reason: string) =>
  (await v1<{ note: Note }>(`clinician/notes/${encodeURIComponent(id)}/amend`, { method: "POST", body: JSON.stringify({ reason }) })).note;

// Attachments on a consultation note (DEV-376). Uploaded while a draft; sealed when signed.
export async function uploadNoteAttachment(noteId: string, file: File): Promise<NoteAttachment> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/clinician/notes/${encodeURIComponent(noteId)}/attachments?filename=${encodeURIComponent(file.name)}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${current.token}`, "X-Zoiko-Purpose": purpose, "Content-Type": file.type || "application/octet-stream" },
    body: file,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new ApiError(err.title ?? `Upload failed (${res.status})`, err.code);
  }
  const body = (await res.json()) as { attachment: NoteAttachment };
  return body.attachment;
}

export const deleteNoteAttachment = async (noteId: string, attachmentId: string) =>
  v1<{ deleted: boolean }>(`clinician/notes/${encodeURIComponent(noteId)}/attachments/${encodeURIComponent(attachmentId)}`, { method: "DELETE" });

export async function downloadNoteAttachment(noteId: string, a: NoteAttachment): Promise<void> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/clinician/notes/${encodeURIComponent(noteId)}/attachments/${encodeURIComponent(a.id)}`, {
    headers: { Authorization: `Bearer ${current.token}`, "X-Zoiko-Purpose": purpose },
  });
  if (!res.ok) throw new ApiError(res.status === 409 ? "It has not passed the virus check." : `Download failed (${res.status})`);
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url; link.download = a.filename; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

// Orders to a laboratory, pharmacy or home-care partner (the exchange; status and references only).
export interface PartnerChoice { id: string; name: string }
export const getPartners = async () =>
  (await v1<{ partners: (PartnerChoice & { disconnected?: boolean })[] }>("exchange/partners")).partners
    .filter((p) => !p.disconnected);                       // T-39 (DEV-610): no new requests to it
export const placeOrder = async (o: { partner: string; kind: string; label: string; token: string; urgency: string; patient: string; order_code?: string }, key: string) =>
  (await v1<{ request: PartnerRequest }>("exchange/requests", { method: "POST", body: JSON.stringify(o), headers: { "Idempotency-Key": key } })).request;


// The lab's summary of a delivered result (encrypted at rest; opening it is recorded).
export const getResultSummary = async (id: string) =>
  (await v1<{ result: ResultSummary }>(`exchange/requests/${encodeURIComponent(id)}/result`)).result;

// A doctor's own mobile number for critical-result texts (DEV-334).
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

// One value across a patient's results at this clinic, oldest first (DEV-339).
export interface TrendPoint {
  request: string; label: string; at: string | null; value: number | string; unit: string;
  low: number | null; high: number | null; flag: string; reviewed: boolean; version: number;
}
export const getTrend = async (requestId: string, key: string) =>
  (await v1<{ points: TrendPoint[] }>(`exchange/requests/${encodeURIComponent(requestId)}/trend?key=${encodeURIComponent(key)}`)).points;

// The lab's PDF reports on a result (DEV-345). Downloaded, never shown inside the app.
export interface Attachment { id: string; filename: string; size: number; scan: "pending" | "clean" | "infected"; result_version: number; uploaded_at: string }
export const getAttachments = async (requestId: string) =>
  (await v1<{ attachments: Attachment[] }>(`exchange/requests/${encodeURIComponent(requestId)}/attachments`)).attachments;
export async function downloadAttachment(requestId: string, a: Attachment): Promise<void> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED");
  const res = await fetch(`/api/v1/exchange/requests/${encodeURIComponent(requestId)}/attachments/${encodeURIComponent(a.id)}`, {
    headers: { Authorization: `Bearer ${current.token}`, "X-Zoiko-Purpose": purpose },
  });
  if (!res.ok) throw new ApiError(res.status === 409 ? "It has not passed the virus check." : `Download failed (${res.status})`);
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url; link.download = a.filename; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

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
/** How the account page's security cards call the API as this person. */
export const securityCall = <T,>(path: string, body?: unknown): Promise<T> =>
  v1<T>(path, body === undefined ? {} : { method: "POST", body: JSON.stringify(body) });

/** Urgent push alerts on this login's own devices: a fixed line, never details. */
export const getPush = () => v1<PushState>("my/push");
export const setPushSubscription = (subscription: PushSubscriptionJSON, label: string) =>
  v1<PushState>("my/push", { method: "POST", body: JSON.stringify({ subscription, label }) });
export const turnPushOff = (device: string) =>
  v1<PushState>("my/push", { method: "POST", body: JSON.stringify({ off: device }) });
export const pushApi: PushApi = { get: getPush, subscribe: setPushSubscription, off: turnPushOff };

export const getServiceNotices = async () =>
  (await v1<{ notices: { day: string; notice: string }[] }>("service-notices")).notices;
