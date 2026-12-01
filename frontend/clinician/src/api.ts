// The only file that talks to the backend. Pages call these functions, never fetch().
import { pagePath } from "@shared/paging";
import { isNotSwitchedOn, NOT_SWITCHED_ON } from "@shared/packMessage";
import { finishSignIn, makeTwoStepApi, needsSetUp, recheckIfAsked, SET_UP_FIRST } from "@shared/twoStepApi";
import { friendlyEmailError } from "@shared/EmailCard";
import { friendlyNameError } from "@shared/NameCard";
import { friendlyPasswordError } from "@shared/ChangePassword";
import type { Diagnosis, Medication, NoteAttachment, Appointment, Health, Note, PartnerRequest, Prescription, ResultSummary, PatientRow, Referral, ServiceOption, Thread, ThreadView } from "./types";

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
  const body = (await res.json()) as LoginReply & { title?: string; code?: string };
  if (res.status === 401) throw new ApiError("Wrong organization, login or password.", "UNAUTHENTICATED");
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
    throw new ApiError(isNotSwitchedOn(body.code) ? NOT_SWITCHED_ON : body.title ?? `Request failed (${res.status})`, body.code, sent.fields ?? []);
  }
  return body;
}

export const getSchedule = async () => (await v1<{ appointments: Appointment[] }>("clinician/schedule")).appointments;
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
export const replyToThread = (id: string, body: string, key: string) =>
  v1<unknown>(`messages/threads/${encodeURIComponent(id)}/reply`, {
    method: "POST", body: JSON.stringify({ body }), headers: { "Idempotency-Key": key } });
export const getPartnerRequests = async () => (await v1<{ requests: PartnerRequest[] }>("exchange/requests")).requests;
export const getPartnerRequestsPage = (cursor?: string | null) =>
  v1<{ requests: PartnerRequest[]; next_cursor?: string | null }>(pagePath("exchange/requests", cursor));
/** Mark a result reviewed, naming the version the doctor read: any other version is refused (DEV-373). */
export const reviewPartnerResult = (id: string, version: number) =>
  v1<{ request: PartnerRequest }>(`exchange/requests/${encodeURIComponent(id)}/review`, { method: "POST", body: JSON.stringify({ version }) });
export const getMe = () => v1<{ cell: string; tenant: string; switched_off?: string[] }>("me");
/** Decide a patient's dispute of a result (DEV-385): it is theirs, or it is not (a note needed). */
export const decidePartnerDispute = (id: string, outcome: "confirmed" | "not_theirs", note: string) =>
  v1<{ request: PartnerRequest }>(`exchange/requests/${encodeURIComponent(id)}/dispute`, { method: "POST", body: JSON.stringify({ outcome, note }) });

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
export const createNote = async (patient: string, note_date: string, body: string, diagnoses?: Diagnosis[], medications?: Medication[]) =>
  (await v1<{ note: Note }>("clinician/notes", {
    method: "POST",
    body: JSON.stringify({
      patient,
      note_date,
      body,
      ...(diagnoses ? { diagnoses } : {}),
      ...(medications ? { medications } : {}),
    }),
  })).note;
export const editNote = async (id: string, body: string, diagnoses?: Diagnosis[], medications?: Medication[]) =>
  (await v1<{ note: Note }>(`clinician/notes/${encodeURIComponent(id)}/edit`, {
    method: "POST",
    body: JSON.stringify({
      body,
      ...(diagnoses ? { diagnoses } : {}),
      ...(medications ? { medications } : {}),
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
export const getPartners = async () => (await v1<{ partners: PartnerChoice[] }>("exchange/partners")).partners;
export const placeOrder = async (o: { partner: string; kind: string; label: string; token: string; urgency: string; patient: string; order_code?: string }) =>
  (await v1<{ request: PartnerRequest }>("exchange/requests", { method: "POST", body: JSON.stringify(o) })).request;

// Prescriptions to the patient's pharmacy (DEV-405): a copy; the legal prescription is named by reference.
export interface NewPrescriptionItem { code: string; name: string; dose: string; directions: string; quantity: number; unit: string; days?: number }
export const sendPrescription = async (p: { patient: string; items: NewPrescriptionItem[]; legal_kind: string; legal_ref: string; urgency: string }) =>
  (await v1<{ request: PartnerRequest }>("clinician/prescriptions", { method: "POST", body: JSON.stringify(p) })).request;
export const getPrescription = async (id: string) =>
  (await v1<{ prescription: Prescription }>(`exchange/requests/${encodeURIComponent(id)}/prescription`)).prescription;
export const getNominatedPharmacy = async (patient: string) =>
  (await v1<{ nomination: { pharmacy: string; name: string } | null }>(`exchange/nomination?patient=${encodeURIComponent(patient)}`)).nomination;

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
