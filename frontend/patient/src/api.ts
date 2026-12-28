import { t } from "@shared/i18n";
import { noteReadOnly, readOnlyMessage } from "@shared/readOnly";
import { pagePath } from "@shared/paging";
import { isNotSwitchedOn, NOT_SWITCHED_ON } from "@shared/packMessage";
import { finishSignIn, makeTwoStepApi } from "@shared/twoStepApi";
import type { BookingHistoryData } from "@shared/BookingHistory";
import type { AttachmentPayload, AttachmentRef } from "@shared/Attachments";
import { friendlyEmailError } from "@shared/EmailCard";
import { friendlyPasswordError } from "@shared/ChangePassword";
// The only file that talks to the backend. Pages call these functions, never fetch().

export interface Session {
  token: string;        // a signed session token from /auth/login (or a dev token in development)
  tenantName: string;
  login: string;
  expiresAt?: string;   // only on a remembered (30-day) session
}

export interface Me {
  suspended?: boolean;   // the clinic is suspended: data requests only (DEV-603)
  email: { email: string; verified: boolean };
  actor: string;
  type: string;
  tenant: string;
  cell: string;
  purpose: string;
  persons: string[];
  roles: { role: string; organization: { id: string; name: string } }[];
  switched_off?: string[];
}

export interface Service {
  id: string;
  name: string;
  category: string;
  description: string;
  duration_minutes: number;
  mode: string;
  organization: { id: string; name: string };
  next_slot: string | null;
  next_slot_local: string | null;
  next_slot_zone: string | null;
  usual_confirmation_hours?: number | null;
  /** Only when a position was sent: the closest site with a free time (null if none is known). */
  nearest_place?: { id: string; name: string; distance_km: number } | null;
}

/** Where the patient is. Kept in memory only, never saved; sent rounded to about 1 km. */
export interface Near { lat: number; lng: number }

const nearParams = (p: URLSearchParams, near?: Near | null) => {
  if (!near) return;
  p.set("near_lat", near.lat.toFixed(2));
  p.set("near_lng", near.lng.toFixed(2));
};

export interface Slot {
  id: string;
  starts_at: string;
  ends_at: string;
  local_start: string;
  local_zone: string;
  location: string;
  /** Only when a position was sent and the site has one on the map. */
  distance_km?: number | null;
  provider: { id: string; name: string; verified?: boolean } | null;
}

export interface Booking {
  id: string;
  status: "requested" | "confirmed" | "cancelled";
  created_at: string;
  person: string;
  service: { id: string; name: string; mode: string };
  organization: { id: string; name: string };
  location: { id: string; name: string; address: string; phone?: string };
  starts_at: string;
  ends_at: string;
  local_start: string;
  local_zone: string;
  provider: { id: string; name: string; verified?: boolean } | null;
  rescheduled_from: string | null;     // the appointment this one replaced
  follow_up_note?: string | null;      // DEV-812: the visit note whose follow-up this is
  attendance: "attended" | "no_show" | null;   // recorded by the clinic after the visit time
  // A change the patient asked for that the clinic has not answered yet: the appointment stays.
  pending_change: "cancel" | "rebook" | null;
  // DEV-895: the patient said they will be about this many minutes late (null when not).
  running_late?: { minutes: number; said_at: string } | null;
  clinic_delay?: { minutes: number; said_at: string } | null;   // DEV-902: the doctor is behind
  /** DEV-901: when the patient checked in at the front desk. */
  checked_in_at?: string | null;
  /** DEV-900: the clinic has paused this service for a safety check; the appointment is held. */
  held?: boolean;
}

export interface Referral {
  id: string;
  state: "issued" | "accepted" | "needs_info" | "declined";
  urgency: "routine" | "urgent";
  reason: string;
  decision_reason: string;
  created_at: string;
  referrer: { id: string; name: string };
  service: { id: string; name: string };
  organization: { id: string; name: string };
}

export interface ProfileRow {
  person: string;
  own: boolean;                      // this is the login's own record, not a family member's
  editable: boolean;
  name: string;
  birth_date: string;
  phone: string;
  /** Whether a clinic has checked who this patient is. */
  identity?: {
    status: "verified" | "unverified"; checked_on: string | null; valid_until: string | null;
    clinic: string; why_not: "" | "withdrawn" | "check_failed" | "expired" | "details_changed";
  };
}

export interface CoverageRow {
  id: string;
  person: string;
  insurer: string;
  plan: string;
  member_last4: string;               // the member number is never sent in full
  valid_from: string | null;
  valid_until: string | null;
  status: "active" | "ended";
  in_force: boolean;
}

/** What an insurer said when a policy was checked. Indicative: not a promise that a claim is paid. */
export interface CoverCheck {
  id: string; coverage_ref: string; category: string;
  result: "eligible" | "not_eligible" | "unknown";
  reason: string; reason_text: string; checked_at: string; fresh: boolean; disclaimer: string;
  answered_by?: "payer_plans" | "insurer" | "nobody"; plan?: string | null;
}
export const checkCover = async (coverageId: string, category = "") =>
  (await request<{ check: CoverCheck }>(`coverage/${encodeURIComponent(coverageId)}/check`, {
    method: "POST", body: JSON.stringify({ category }) })).body.check;
export const getCoverChecks = async (coverageId: string) =>
  (await request<{ checks: CoverCheck[] }>(`coverage/${encodeURIComponent(coverageId)}/checks`)).body.checks;

export interface CareTeamPerson {
  person: string;
  team: { clinician: string; basis: string; since: string; until: string | null }[];
}

export interface AccessEntry {
  at: string;
  who: string;
  role: string | null;
  operation: string;
  purpose: string;
  allowed: boolean;
  person: string;
}

export interface FamilyRow {
  id: string;
  // proposed, proof_required and approval_pending all mean "waiting for the clinic"; suspended is paused
  status: "proposed" | "proof_required" | "approval_pending" | "active" | "suspended";
  relationship: string;
  person: string;
  name: string;
  birth_date: string;
  valid_until: string | null;
  scopes?: string[];                    // what the clinic allowed this person to do
}

export interface MessageThread {
  id: string;
  subject: string;
  status: "open" | "closed";
  last_message_at: string;
  erased?: boolean;                     // its content was erased after the retention period
  unread: number;
  unread_for_me?: number;               // what THIS login has not opened
}

export interface ThreadView extends MessageThread {
  messages: { id: string; side: "patient" | "staff"; body: string; at: string; mine: boolean; seen_at?: string | null; attachments?: AttachmentRef[] }[];
}

export interface WaitEntry {
  id: string;
  state: "waiting" | "offered";            // offered = a time opened up for you
  joined_at: string;
  offered_at: string | null;
  service: { id: string; name: string };
  organization: { id: string; name: string };
}

export interface Notice {
  id: string;
  person: string;
  kind: string;
  title: string;
  body: string;
  booking: string;
  created_at: string;
  read: boolean;
}

export class ApiError extends Error {
  constructor(message: string, readonly code: string, readonly status: number, readonly fields: string[] = []) {
    super(message);
  }
}

// ---- session: kept for this browser tab only ----
const SESSION_KEY = "zoiko.patient.session.v2";
let current: Session | null = null;

export function loadSession(): Session | null {
  // DEV ONLY shortcut: /?tenant=<id>&as=<login id> uses the unsigned dev token (backend dev flags).
  const q = new URLSearchParams(window.location.search);
  const tenant = q.get("tenant");
  const subject = q.get("as");
  if (import.meta.env.DEV && tenant && subject) {
    setSession({ token: `dev:${tenant}:${q.get("issuer") ?? "dev-idp"}:${subject}`, tenantName: "(dev link)", login: subject });
    return current;
  }
  try {
    const raw = sessionStorage.getItem(SESSION_KEY) ?? localStorage.getItem(SESSION_KEY);
    const found = raw ? (JSON.parse(raw) as Session) : null;
    if (found?.expiresAt && Date.parse(found.expiresAt) <= Date.now()) {   // a remembered login that ran out
      localStorage.removeItem(SESSION_KEY);
      current = null;
    } else current = found;
  } catch {
    current = null;
  }
  return current;
}

export function setSession(session: Session | null): void {
  current = session;
  if (!session) setActingFor("");          // a new sign-in starts with everyone
  try {
    // A remembered session lives on this device until it expires; any other lasts for this tab only.
    const keep = !!session?.expiresAt;
    if (session) (keep ? localStorage : sessionStorage).setItem(SESSION_KEY, JSON.stringify(session));
    if (!session || keep) sessionStorage.removeItem(SESSION_KEY);
    if (!session || !keep) localStorage.removeItem(SESSION_KEY);
  } catch {
    /* storage blocked: the session lives in memory only */
  }
}

// Whose account a family member is acting in (DEV-443): one person's id, or "" for everyone they
// may act for. Sent with every call; the server only ever NARROWS what this login reaches with it.
const ACTING_KEY = "zoiko.patient.actingFor";
let actingFor = (() => { try { return sessionStorage.getItem(ACTING_KEY) ?? ""; } catch { return ""; } })();
export const getActingFor = () => actingFor;
export function setActingFor(person: string): void {
  actingFor = person;
  try { if (person) sessionStorage.setItem(ACTING_KEY, person); else sessionStorage.removeItem(ACTING_KEY); }
  catch { /* storage blocked: the choice lives in memory only */ }
}

function authHeader(): Record<string, string> {
  if (!current) throw new ApiError("Not signed in", "UNAUTHENTICATED", 401);
  return { Authorization: `Bearer ${current.token}`, ...(actingFor ? { "X-Zoiko-Acting-For": actingFor } : {}) };
}

export interface LoginReply {
  second_step?: boolean;
  ticket?: string;
  token: string;
  expires_at?: string;
  remembered?: boolean;
  home: string;
  tenant: { id: string; name: string };
  actor: { login: string };
}

/** One account offered after the right sign-in code (DEV-896): a shared phone, or two clinics. */
export interface CodeChoice { ticket: string; clinic: string; login: string }

async function authPost<T>(path: string, body: unknown, refused: string): Promise<T> {
  const res = await fetch(`/api/v1/auth/${path}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!(res.headers.get("Content-Type") ?? "").includes("json")) {
    throw new ApiError("Cannot reach the server", "BAD_RESPONSE", res.status);
  }
  const data = (await res.json()) as T & { title?: string; code?: string };
  if (res.status === 401) throw new ApiError(refused, "UNAUTHENTICATED", 401);
  if (res.status === 422) throw new ApiError(t("pat.code.badContact"), "VALIDATION_FAILED", 422);
  if (res.status === 429) throw new ApiError(t("pat.code.tooMany"), "RATE_LIMITED", 429);
  if (!res.ok) throw new ApiError(data.title ?? `Sign-in failed (${res.status})`, data.code ?? "ERROR", res.status);
  return data;
}

/** Ask for a sign-in code by email address or mobile number (with its country code). */
export const askSignInCode = (contact: string) =>
  authPost<{ sent: boolean }>("code", { contact }, t("pat.code.wrong"));
/** The code typed back: a session, the two-step ticket, or the accounts to choose from. */
export const verifySignInCode = (contact: string, code: string, remember: boolean) =>
  authPost<LoginReply | { choose: CodeChoice[] }>("code/verify", { contact, code, remember }, t("pat.code.wrong"));
export const chooseCodeAccount = (ticket: string) =>
  authPost<LoginReply>("code/choose", { ticket }, t("pat.code.expired"));

/** Sign in. Every failure is the same message on purpose: the server does not say which part was wrong. */
export async function signIn(organization: string, login: string, password: string, remember = false): Promise<LoginReply> {
  const res = await fetch("/api/v1/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ organization, login, password, remember }),
  });
  if (!(res.headers.get("Content-Type") ?? "").includes("json")) {
    throw new ApiError("Cannot reach the server", "BAD_RESPONSE", res.status);
  }
  const body = (await res.json()) as LoginReply & { title?: string; code?: string };
  if (res.status === 401) throw new ApiError("Wrong organization, login or password.", "UNAUTHENTICATED", 401);
  if (!res.ok) throw new ApiError(body.title ?? `Sign-in failed (${res.status})`, body.code ?? "ERROR", res.status);
  return body;
}

/** The clinics where a patient may create their own account (DEV-475). null when the list cannot be
 *  read, so the form falls back to typing the name; an empty list means nobody signs up here alone. */
export interface SignUpClinic { name: string; country: string }
export async function listSignUpClinics(): Promise<SignUpClinic[] | null> {
  try {
    const res = await fetch("/api/v1/public/clinics");
    if (!res.ok || !(res.headers.get("Content-Type") ?? "").includes("json")) return null;
    const body = (await res.json()) as { clinics?: SignUpClinic[] };
    return Array.isArray(body.clinics) ? body.clinics : null;
  } catch {
    return null;
  }
}

/** Ask for a patient account (only where the organization has turned self-registration on). The
 *  answer is always "check your email", whether or not the address already has an account (GHE-06
 *  AT-28, DEV-669): the sign-up is finished, and the password chosen, from the emailed link. */
export async function registerAccount(organization: string, login: string): Promise<void> {
  const res = await fetch("/api/v1/auth/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ organization, login }),
  });
  if (!(res.headers.get("Content-Type") ?? "").includes("json")) {
    throw new ApiError("Cannot reach the server", "BAD_RESPONSE", res.status);
  }
  const body = (await res.json()) as { title?: string; code?: string; fields?: string[] };
  if (res.ok) return;
  const messages: Record<number, string> = {
    403: "This organization does not accept new sign-ups. Ask them for an invitation.",
    429: "Too many sign-ups right now. Please try again in a few minutes.",
  };
  if (res.status === 422) {
    const field = body.fields?.[0];
    throw new ApiError(field === "login" ? "Enter a valid email address." : "Please check what you entered.", "VALIDATION_FAILED", 422);
  }
  throw new ApiError(messages[res.status] ?? body.title ?? `Sign-up failed (${res.status})`, body.code ?? "ERROR", res.status);
}

/** Sign out everywhere: the server revokes every token this person was issued. */
export async function signOutEverywhere(): Promise<void> {
  try {
    await fetch("/api/v1/auth/logout", { method: "POST", headers: { ...authHeader() } });
  } catch {
    /* even if the server cannot be reached, we still forget the token below */
  }
  setSession(null);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<{ body: T; replayed: boolean }> {
  const res = await fetch(`/api/v1/${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...authHeader(), ...(init.headers ?? {}) },
  });
  noteReadOnly(res);
  if (!(res.headers.get("Content-Type") ?? "").includes("json")) {
    throw new ApiError("The server sent something that is not JSON (is the backend reachable?)", "BAD_RESPONSE", res.status);
  }
  const body = (await res.json()) as T & { title?: string; code?: string; fields?: string[] };
  if (!res.ok) {
    throw new ApiError(readOnlyMessage(res.status, body) ?? (isNotSwitchedOn(body.code) ? NOT_SWITCHED_ON : body.title ?? `Request failed (${res.status})`), body.code ?? "ERROR", res.status, body.fields ?? []);
  }
  return { body, replayed: res.headers.get("Idempotent-Replayed") === "true" };
}

/** Download one appointment as a calendar file (.ics). The browser cannot send the login with a
 *  plain link, so the file is fetched here and saved from memory. */
export async function downloadCalendar(id: string): Promise<void> {
  const res = await fetch(`/api/v1/bookings/${id}/calendar`, { headers: { ...authHeader() } });
  if (!res.ok) throw new ApiError("Could not make the calendar file", "ERROR", res.status);
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = "appointment.ics";
  link.click();
  URL.revokeObjectURL(url);
}

/** Save everything the system holds about this person as one JSON file (see my/export). */
export async function downloadMyData(): Promise<void> {
  const res = await fetch("/api/v1/my/export", { headers: { ...authHeader() } });
  if (!res.ok) throw new ApiError("Could not prepare your data", "ERROR", res.status);
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = "my-zoiko-data.json";
  link.click();
  URL.revokeObjectURL(url);
}

/** Change the signed-in person's password. The server ends every other session and returns a fresh
 *  token for this one, which replaces the stored token so this tab stays signed in. */
export async function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  if (current?.token.startsWith("dev:")) {
    throw new Error("A development link has no password. Sign in with your login and password to change it.");
  }
  try {
    const { body } = await request<{ token: string }>("auth/change-password", {
      method: "POST", body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    if (current) setSession({ ...current, token: body.token });
  } catch (e) {
    throw friendlyPasswordError(e);
  }
}

export const getMe = async () => (await request<Me>("me")).body;

export interface ServiceFilters {
  q?: string;
  category?: string;
  mode?: "" | "in_person" | "video";
  available?: boolean;          // only services that have a free time
  sort?: "name" | "soonest" | "nearest";
  near?: Near | null;           // sort and filter by distance from here
  withinKm?: number | null;     // with `near`: only in-person services this close (video stays)
}

export interface CategoryOption { category: string; count: number }

/** Search the directory. Also returns the categories that have services, for the filter menu. */
export async function searchServices(f: ServiceFilters = {}): Promise<{ services: Service[]; categories: CategoryOption[] }> {
  const p = new URLSearchParams();
  if (f.q?.trim()) p.set("q", f.q.trim());
  if (f.category) p.set("category", f.category);
  if (f.mode) p.set("mode", f.mode);
  if (f.available) p.set("available", "1");
  if (f.sort && f.sort !== "name") p.set("sort", f.sort);
  nearParams(p, f.near);
  if (f.near && f.withinKm) p.set("within_km", String(f.withinKm));
  const query = p.toString();
  return (await request<{ services: Service[]; categories: CategoryOption[] }>(`services${query ? `?${query}` : ""}`)).body;
}

/** Every step of one appointment, worded for the patient (no staff names). */
export const getBookingHistory = async (id: string) =>
  (await request<BookingHistoryData>(`bookings/${encodeURIComponent(id)}/history`)).body;

export const getServices = async (q = "") => (await searchServices({ q })).services;

/** One site near the patient, with the services that have a free time there (DEV-893). */
export interface NearbyPlace {
  id: string; name: string; address: string; phone: string;
  organization: { id: string; name: string };
  latitude: number; longitude: number; distance_km: number;
  services: { id: string; name: string; category: string; duration_minutes: number;
    next_slot: string; next_slot_local: string; next_slot_zone: string }[];
}

/** Sites within `withinKm` of the patient. Only the rounded position leaves the device. */
export async function getNearby(near: Near, withinKm?: number): Promise<{ within_km: number; places: NearbyPlace[] }> {
  const p = new URLSearchParams();
  nearParams(p, near);
  if (withinKm) p.set("within_km", String(withinKm));
  return (await request<{ within_km: number; places: NearbyPlace[] }>(`nearby?${p.toString()}`)).body;
}

export const getSlots = async (serviceId: string, near?: Near | null) => {
  const p = new URLSearchParams();
  nearParams(p, near);
  // Always "?…" (empty when not near anywhere): one plain path, so the API contract can read it.
  return (await request<{ slots: Slot[] }>(
    `services/${encodeURIComponent(serviceId)}/slots?${p.toString()}`)).body.slots;
};

export const getReferrals = async () => (await request<{ referrals: Referral[] }>("referrals")).body.referrals;

export const getBookings = async () => (await request<{ bookings: Booking[] }>("bookings")).body.bookings;

export async function createBooking(slot: string, person?: string, followUpNote?: string): Promise<Booking> {
  // One key per click: retrying the SAME click can never book twice.
  const key = crypto.randomUUID().replace(/-/g, "");
  const { body } = await request<{ booking: Booking }>("bookings", {
    method: "POST",
    headers: { "Idempotency-Key": key },
    body: JSON.stringify({ slot, ...(person ? { person } : {}), ...(followUpNote ? { follow_up_note: followUpNote } : {}) }),
  });
  return body.booking;
}

export async function cancelBooking(id: string, reason = ""): Promise<Booking> {
  const { body } = await request<{ booking: Booking }>(`bookings/${encodeURIComponent(id)}/cancel`, {
    method: "POST",
    body: JSON.stringify(reason ? { reason } : {}),
  });
  return body.booking;
}

/** Take back a request to cancel a confirmed appointment, before the clinic answers (DEV-390). */
export async function keepBooking(id: string): Promise<Booking> {
  const { body } = await request<{ booking: Booking }>(`bookings/${encodeURIComponent(id)}/keep`, {
    method: "POST", body: "{}",
  });
  return body.booking;
}

/** "I'm running late" (DEV-895): about this many minutes; 0 takes it back. The time is kept. */
/** "I'm here" from the desk QR (DEV-901): one appointment checked in, or a choice when several fit. */
export async function checkIn(code: string, booking?: string): Promise<{ booking?: Booking; choose?: Booking[] }> {
  const { body } = await request<{ booking?: Booking; choose?: Booking[] }>("check-in", {
    method: "POST", body: JSON.stringify(booking ? { code, booking } : { code }),
  });
  return body;
}

/** The appointment a link in a reminder or confirmation names (DEV-898), for the signed-in person. */
export async function openAppointmentLink(token: string): Promise<{ booking: string; person: string }> {
  const { body } = await request<{ booking: string; person: string }>("appointment-links/open", {
    method: "POST", body: JSON.stringify({ token }),
  });
  return body;
}

export async function sayRunningLate(id: string, minutes: number): Promise<Booking> {
  const { body } = await request<{ booking: Booking }>(`bookings/${encodeURIComponent(id)}/running-late`, {
    method: "POST", body: JSON.stringify({ minutes }),
  });
  return body.booking;
}

export async function rescheduleBooking(id: string, slot: string): Promise<Booking> {
  const { body } = await request<{ booking: Booking }>(`bookings/${encodeURIComponent(id)}/reschedule`, {
    method: "POST",
    body: JSON.stringify({ slot }),
  });
  return body.booking;
}

/** Everyone this login may act for, whatever is chosen right now: the choices (DEV-443). */
export const getAllProfiles = async () =>
  (await request<{ profiles: ProfileRow[] }>("profile", { headers: { "X-Zoiko-Acting-For": "" } })).body.profiles;
export const getProfiles = async () => (await request<{ profiles: ProfileRow[] }>("profile")).body.profiles;

export async function saveProfile(person: string, body: { name: string; birth_date: string; phone: string }) {
  await request(`people/${encodeURIComponent(person)}/profile`, { method: "POST", body: JSON.stringify(body) });
}

/** How this patient needs to be contacted, and their access needs (GHE-16 TC39). */
export interface ContactNeeds { preferred_way: string; needs: string[]; note: string; language?: string; updated_at: string | null }
export interface ContactNeedsView { contact: ContactNeeds; ways: string[]; needs: string[] }
export const getContactNeeds = async (person: string) =>
  (await request<ContactNeedsView>(`people/${encodeURIComponent(person)}/contact-needs`)).body;
export const saveContactNeeds = async (person: string, body: { preferred_way: string; needs: string[]; note: string; language?: string }) =>
  (await request<ContactNeedsView>(`people/${encodeURIComponent(person)}/contact-needs`, { method: "POST", body: JSON.stringify(body) })).body;

export const getCoverage = async () => (await request<{ coverage: CoverageRow[] }>("coverage")).body.coverage;

export interface SharingChoice { person: string; share_with_staff: boolean }
export const getSharing = async () =>
  (await request<{ sharing: SharingChoice[] }>("coverage/sharing")).body.sharing;
export async function setSharing(person: string, share: boolean): Promise<void> {
  await request("coverage/sharing", { method: "POST", body: JSON.stringify({ person, share }) });
}

export async function addCoverage(body: {
  insurer: string; plan: string; member_id: string; valid_from: string; valid_until: string;
  person?: string;                        // whose insurance, when the login reaches more than one person
}): Promise<void> {
  await request("coverage", { method: "POST", body: JSON.stringify(body) });
}

export async function endCoverage(id: string): Promise<void> {
  await request(`coverage/${encodeURIComponent(id)}/end`, { method: "POST", body: "{}" });
}

export const getCareTeam = async () => (await request<{ people: CareTeamPerson[] }>("care-team")).body.people;
/** One doctor in the provider directory, with where each claim comes from and when. */
export interface DirectoryDoctor {
  id: string; name: string; verified: boolean;
  name_check: { state: "none" } | { state: "verified"; basis: string; checked_on: string };
  organization: { id: string; name: string };
  services: { id: string; name: string }[];
  places: { id: string; name: string; address: string; phone: string }[];
  free_times: number;
  next_free: { local_start: string; zone: string; service: string } | null;
  booking_method: "clinic" | "booking_system";
  qualifications: { title: string; issuer: string; kind: string; checked_on: string | null }[];
}
export interface Directory {
  doctors: DirectoryDoctor[]; disclaimer: string;
  availability: { as_of: string; source: string };
}
export const getDirectory = async (q = "") =>
  (await request<Directory>(q ? "directory/doctors?q=" + encodeURIComponent(q) : "directory/doctors")).body;

/** One time information about me was sent to another organization (the disclosure log). */
export interface DisclosureEntry {
  id: string; kind: "referral" | "request" | "claim"; person: string; at: string;
  to: string; what: string; state: string;
  /** Whether that organization can see my details now (after I agreed, where I must agree). */
  shared: boolean;
}
export const getDisclosures = async () => (await request<{ entries: DisclosureEntry[] }>("disclosures")).body.entries;

export const getAccessLog = async () => (await request<{ entries: AccessEntry[] }>("access-log")).body.entries;

export interface Invoice {
  public_id: string;
  number: string;
  currency: string;
  lines: { name: string; quantity: number; unit_minor: number }[];
  total_minor: number;
  credited_minor: number;
  balance_minor: number;
  insurer_minor?: number;
  insurer_back_minor?: number;
  status: "draft" | "issued" | "paid" | "void";
  due_on: string | null;
}
export const getInvoices = async () => (await request<{ invoices: Invoice[] }>("billing/invoices")).body.invoices;

/** Where one of the patient's records is held: never the record, nor its number in that system. */
export interface RecordReference {
  id: string; kind: string; refers_to: string; system: string; status: "active" | "withdrawn";
  organization: { id: string; name: string };
}
export interface MyHealth {
  notes: MyNote[]; notes_enabled: boolean; results: MyRequest[];
  references: RecordReference[] | { available: false };
  counts: { notes: number; results: number; values_ready: number; references: number };
}
export const getMyHealth = async () => (await request<MyHealth>("my/health")).body;
export const getMyReferences = async () =>
  (await request<{ references: RecordReference[] }>("my/references")).body.references;

export interface PaymentAttempt {
  /** DEV-400: the provider's own payment page (Stripe), when the patient pays there. */
  pay_url?: string | null;
  public_id: string;
  invoice_ref: string;
  invoice_number: string;
  provider: string;
  provider_ref: string;
  amount_minor: number;
  currency: string;
  status: "pending" | "succeeded" | "failed" | "unknown";
  attempts: number;
  created_at: string;
  updated_at: string;
}

export const getInvoicePayments = async (invoiceId: string) =>
  (await request<{ payments: PaymentAttempt[] }>(`billing/invoices/${encodeURIComponent(invoiceId)}/payments`)).body.payments;

export const payInvoice = async (invoiceId: string, idempotencyKey: string) =>
  (await request<{ payment: PaymentAttempt }>(`billing/invoices/${encodeURIComponent(invoiceId)}/payments`, {
    method: "POST",
    body: JSON.stringify({ idempotency_key: idempotencyKey }),
  })).body.payment;

export const refreshPayment = async (paymentId: string) =>
  (await request<{ payment: PaymentAttempt }>(`billing/payments/${encodeURIComponent(paymentId)}/refresh`, {
    method: "POST",
    body: "{}",
  })).body.payment;

export interface RightsRequest {
  id: string;
  ref: string;
  type: string;
  state: "received" | "in_progress" | "completed" | "declined" | "withdrawn";
  note: string;
  created_at: string;
  identity_checked_at: string | null;
  decision_note: string;
  decided_at: string | null;
  due_at: string | null;
  lawful_hold: boolean;
}
export const getRights = async () => (await request<{ requests: RightsRequest[] }>("rights")).body.requests;
export const fileRights = async (type: string, note: string) =>
  (await request<{ request: RightsRequest }>("rights", { method: "POST", body: JSON.stringify({ type, note }) })).body.request;
export const withdrawRights = async (id: string) =>
  request(`rights/${encodeURIComponent(id)}/withdraw`, { method: "POST", body: "{}" });

export const getFamily = async () => (await request<{ family: FamilyRow[] }>("family")).body.family;

export async function requestFamily(body: { relationship: string; name: string; birth_date: string }) {
  await request("family", { method: "POST", body: JSON.stringify(body) });
}

export async function withdrawFamily(id: string): Promise<void> {
  await request(`family/${encodeURIComponent(id)}/withdraw`, { method: "POST", body: "{}" });
}

export const getThreads = async () => (await request<{ threads: MessageThread[] }>("messages/threads")).body.threads;
export const getThreadsPage = async (cursor?: string | null) =>
  (await request<{ threads: MessageThread[]; next_cursor?: string | null }>(pagePath("messages/threads", cursor))).body;
export const getThread = async (id: string) =>
  (await request<{ thread: ThreadView }>(`messages/threads/${encodeURIComponent(id)}`)).body.thread;

export async function startThread(body: { subject: string; body: string; attachments?: AttachmentPayload[] }, key?: string): Promise<string> {
  const { body: made } = await request<{ thread: { id: string } }>("messages/threads", {
    method: "POST", body: JSON.stringify(body), headers: key ? { "Idempotency-Key": key } : {},
  });
  return made.thread.id;
}

export async function replyToThread(id: string, body: string, key?: string, attachments?: AttachmentPayload[]): Promise<void> {
  await request(`messages/threads/${encodeURIComponent(id)}/reply`, {
    method: "POST", body: JSON.stringify({ body, attachments }), headers: key ? { "Idempotency-Key": key } : {} });
}

/** Save one attached file. The browser cannot send the login with a plain link, so it is fetched here. */
export async function downloadMessageAttachment(a: AttachmentRef): Promise<void> {
  const res = await fetch(`/api/v1/messages/attachments/${encodeURIComponent(a.id)}`, { headers: { ...authHeader() } });
  if (!res.ok) throw new ApiError("Could not download the file", "ERROR", res.status);
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = a.name;
  link.click();
  URL.revokeObjectURL(url);
}

export const getWaitlist = async () => (await request<{ entries: WaitEntry[] }>("waitlist")).body.entries;

export async function joinWaitlist(service: string, person?: string): Promise<WaitEntry> {
  const { body } = await request<{ entry: WaitEntry }>("waitlist", {
    method: "POST", body: JSON.stringify({ service, ...(person ? { person } : {}) }),
  });
  return body.entry;
}

export async function leaveWaitlist(id: string): Promise<void> {
  await request(`waitlist/${encodeURIComponent(id)}/leave`, { method: "POST", body: "{}" });
}

export async function getNotifications(): Promise<{ notifications: Notice[]; unread: number }> {
  return (await request<{ notifications: Notice[]; unread: number }>("notifications")).body;
}

export async function markNotificationRead(id: string): Promise<void> {
  await request(`notifications/${encodeURIComponent(id)}/read`, { method: "POST", body: "{}" });
}

// ---- email links and password reset (no sign-in needed) ----
async function publicPost(path: string, body: unknown): Promise<Response> {
  return fetch(`/api/v1/auth/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

/** True if the link worked. A link works once, so callers must not call this twice. */
export async function verifyEmail(token: string): Promise<boolean> {
  try {
    return (await publicPost("verify-email", { token })).ok;
  } catch {
    return false;
  }
}

/** Always looks the same to the person, whether or not an account exists. */
export async function forgotPassword(organization: string, login: string): Promise<void> {
  const res = await publicPost("forgot-password", { organization, login });
  if (res.status === 422) throw new ApiError("Enter your organization and email.", "VALIDATION_FAILED", 422);
}

export async function resetPassword(token: string, password: string): Promise<void> {
  const res = await publicPost("reset-password", { token, password });
  if (res.ok) return;
  const body = (await res.json().catch(() => ({}))) as { fields?: string[] };
  if (res.status === 422 && body.fields?.[0] === "password") {
    throw new ApiError("That password is too short or too easy to guess. Use a longer one that is not your email.", "VALIDATION_FAILED", 422);
  }
  throw new ApiError("This link has expired or was already used. Ask for a new one.", "BAD_LINK", res.status);
}

export async function resendVerification(): Promise<"sent" | "wait"> {
  try {
    await request("auth/resend-verification", { method: "POST", body: "{}" });
    return "sent";
  } catch (e) {
    if (e instanceof ApiError && e.status === 429) return "wait";
    throw e;
  }
}

export interface QuietHours { start: string; end: string; zone: string }
export interface EmailNotices { enabled: boolean; can_email: boolean; market_open?: boolean; quiet: QuietHours | null; texts: boolean; phone_verified: boolean }

/** Does this patient get short emails about their care, and could one be sent (a confirmed address)? */
export const getEmailNotices = async () => (await request<EmailNotices>("my/email-notices")).body;

export const setEmailNotices = async (enabled: boolean) =>
  (await request<EmailNotices>("my/email-notices", { method: "POST", body: JSON.stringify({ enabled }) })).body;

export const getEmailStatus = async () => (await getMe()).email;

/** Set or change this person's email address (the current password is required). */
export async function setEmail(email: string, currentPassword: string) {
  try {
    const { body } = await request<{ email: string; verified: boolean; sent: boolean }>("auth/email", {
      method: "POST", body: JSON.stringify({ email, current_password: currentPassword }),
    });
    return body;
  } catch (e) {
    throw friendlyEmailError(e);
  }
}

export interface MyRequest {
  id: string; kind: "lab_order" | "pharmacy_request" | "homecare_referral"; partner: string; label: string;
  urgency: "routine" | "urgent";
  /** Nothing more can be shared while the clinic or partner is suspended. */
  on_hold?: boolean;
  /** "withdrawn": the lab or service took the report back; never shown as reviewed (AT14). */
  state: "requested" | "accepted" | "declined" | "in_progress" | "result_available" | "reviewed" | "cancelled" | "withdrawn";
  /** Reviewed by a doctor, final, current version, not withdrawn (GHE-08 AT14, DEV-493). */
  reviewed_final?: boolean;
  /** A clinician has taken on what happens next (T-57). */
  followup_accepted?: boolean;
  consent: "pending" | "granted" | "declined" | "withdrawn" | "expired"; consent_expires_at: string | null;
  created_at: string; result_at: string | null; reviewed_at: string | null;
  values_ready?: boolean;
  fulfilment?: string | null;           // a pharmacy request: dispensed, partly or not
  /** The result has measured values (false: a report only, such as an X-ray; DEV-806). */
  has_values?: boolean;
  /** Held from you (DEV-385): while your records are being checked, while your dispute is open,
   *  or because your clinic agreed it is not yours. */
  held?: "identity_check" | "identity_unverified" | "dispute" | "not_theirs" | null;
  dispute?: "open" | "confirmed" | "not_theirs" | null;
  /** Someone at the clinic accepted the follow-up after the review (DEV-862); empty until then. */
  followup_by?: string; followup_since?: string | null;
}
export type DisputeReason = "not_me" | "wrong_values" | "wrong_test";
export const disputeMyResult = async (id: string, reason: DisputeReason) =>
  (await request<{ dispute: { dispute: string } }>(`exchange/mine/${encodeURIComponent(id)}/dispute`, { method: "POST", body: JSON.stringify({ reason }) })).body.dispute;
// The measured values of a reviewed result, a day after the doctor's review (DEV-332).
export interface MyValue { name: string; code?: string; value: number | string; unit?: string; low?: number | null; high?: number | null; flag?: string }
export const getMyValues = async (id: string) =>
  (await request<{ result: { id: string; label: string; reviewed_at: string | null; values: MyValue[] } }>(`exchange/mine/${encodeURIComponent(id)}/values`)).body.result;
export interface TrendPoint {
  request: string; label: string; at: string | null; value: number | string | null;
  unit: string; low: number | null; high: number | null; flag: string; reviewed: boolean; version: number;
}
export const getMyTrend = async (id: string, key: string) =>
  (await request<{ points: TrendPoint[] }>(`exchange/mine/${encodeURIComponent(id)}/trend?key=${encodeURIComponent(key)}`)).body.points;
export const answerMyRequest = async (id: string, step: "agree" | "decline" | "withdraw") =>
  (await request<{ request: MyRequest }>(`exchange/mine/${encodeURIComponent(id)}/${step}`, { method: "POST", body: "{}" })).body.request;

// The language of your own emails and texts (DEV-410). "" means not chosen: English.
export interface MessageLanguage { code: string; name: string }
export const getMessageLanguage = async () => (await request<{ language: string; available: MessageLanguage[] }>("my/language")).body;
export const setMessageLanguage = async (language: string) =>
  (await request<{ language: string; available: MessageLanguage[] }>("my/language", { method: "POST", body: JSON.stringify({ language }) })).body;
export interface MyMedication {
  code: string;
  name: string;
  dose?: string;
  status: "active" | "suspended" | "stopped";
}

export interface MyNoteAttachment {
  id: string;
  filename: string;
  content_type: string;
  size: number;
  scan: "pending" | "clean" | "infected";
  uploaded_at: string;
}

export interface MyNote {
  id: string; note_date: string; version: number; corrected: boolean; amend_reason: string | null;
  author_name: string; signed_at: string | null; body?: string;
  for_name?: string | null; erased?: boolean;
  held?: string;
  diagnoses?: { code: string; text: string; status: string }[];
  medications?: MyMedication[];
  vitals?: import("@shared/Vitals").Vitals;
  follow_up?: import("@shared/FollowUp").FollowUp;
  follows_up_date?: string | null;                       // DEV-813: this visit follows up that one
  follows_up?: string | null; has_follow_up?: boolean;   // DEV-815: for the episode view
  followed_up_by?: { id: string; note_date: string }[];  // later visits that followed this one up
  attachments?: MyNoteAttachment[];
  addenda?: { id: string; added_at: string; body: string }[];
}
export const getMyNotes = async () => (await request<{ notes: MyNote[]; enabled?: boolean }>("my/notes")).body;
export const getMyNotesPage = async (cursor?: string | null) =>
  (await request<{ notes: MyNote[]; enabled?: boolean; next_cursor?: string | null }>(pagePath("my/notes", cursor))).body;
export const getMyNote = async (id: string) => (await request<{ note: MyNote }>(`my/notes/${encodeURIComponent(id)}`)).body.note;

export async function downloadMyNoteAttachment(noteId: string, a: MyNoteAttachment): Promise<void> {
  const res = await fetch(`/api/v1/my/notes/${encodeURIComponent(noteId)}/attachments/${encodeURIComponent(a.id)}`, {
    headers: { ...authHeader() },
  });
  if (!res.ok) throw new ApiError("Could not download the attachment", "ERROR", res.status);
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = a.filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
export interface MyClaim {
  id: string; payer: string; label: string; category: string; amount_minor: number; currency: string;
  service_date: string; state: "submitted" | "approved" | "declined" | "paid" | "withdrawn";
  consent: "pending" | "granted" | "declined" | "withdrawn"; created_at: string;
  /** DEV-384: the explanation of benefits, once the payer decided. */
  approved_minor?: number | null; patient_share_minor?: number | null; decline_reason?: string; paid_at?: string | null;
}
// ---- DEV-379, DEV-380, DEV-385, DEV-386 ----------------------------------------------------------
export interface MyPrescription { id: string; medicine: string; quantity: string; pharmacy: string | null; state: string; fulfilment: string | null; created_at: string }
/** `held` (DEV-671): the clinic requires a checked identity before your records are shown and yours is not checked yet. */
export const getMyPrescriptions = async () => (await request<{ prescriptions: MyPrescription[]; held?: string | null }>("my/prescriptions")).body;
export interface MyCareTask { id: string; title: string; owner_kind: "staff" | "patient"; owner_name?: string; due_on: string | null; status: "open" | "done" | "cancelled"; overdue: boolean }
export interface MyCarePlan { id: string; title: string; goals: string[]; tasks: MyCareTask[] }
export const getMyCarePlans = async () => (await request<{ plans: MyCarePlan[]; held?: string | null }>("my/care-plans")).body;
export const markMyTaskDone = async (id: string) => (await request<{ task: MyCareTask }>(`care-tasks/${encodeURIComponent(id)}/done`, { method: "POST", body: "{}" })).body.task;
export interface MyHandoff { person: string; kind: "care" | "discharge"; now_with: string; since: string | null; start_date: string | null }
export const getMyCareHandoffs = async () => (await request<{ handoffs: MyHandoff[] }>("my/care-handoffs")).body.handoffs;
export const getMyEmergencyAccess = async () =>
  (await request<{ uses: { doctor: string; reason: string; started_at: string; reviewed: boolean }[] }>("my/emergency-access")).body.uses;
export const getMyClaims = async () => (await request<{ claims: MyClaim[] }>("claims/mine")).body.claims;
export const getMyClaimsPage = async (cursor?: string | null) =>
  (await request<{ claims: MyClaim[]; next_cursor?: string | null }>(pagePath("claims/mine", cursor))).body;
export const answerMyClaim = async (id: string, step: "agree" | "decline" | "withdraw") =>
  (await request<{ claim: MyClaim }>(`claims/mine/${encodeURIComponent(id)}/${step}`, { method: "POST", body: "{}" })).body.claim;
export interface MyProgramme { id: string; employer: string; linked_at: string | null }
export const getMyProgrammes = async () => (await request<{ programmes: MyProgramme[] }>("programme/mine")).body.programmes;
export const joinProgramme = async (code: string) =>
  (await request<{ programme: MyProgramme }>("programme/redeem", { method: "POST", body: JSON.stringify({ code }) })).body.programme;
export const leaveProgramme = async (id: string) =>
  (await request<{ programme: MyProgramme }>(`programme/mine/${encodeURIComponent(id)}/leave`, { method: "POST", body: "{}" })).body.programme;
export const getMyRequests = async () => (await request<{ requests: MyRequest[] }>("exchange/mine")).body.requests;
// One page, newest first (DEV-337); the cursor from the last page gives older ones.
/** One of my results with where it came from (DEV-441): who asked, which lab sent it, each version
 *  and correction, who reviewed it, and its values once I may see them (null before). */
export interface MyResultDetail extends MyRequest {
  ordered_by: string; source: string; version: number; preliminary: boolean; withdrawn: boolean;
  reviewed_version: number | null; reviewed_by: string;
  versions: { version: number; received_at: string | null; correction: string | null; preliminary: boolean; current: boolean }[];
  values: MyValue[] | null;
  doctor_message?: string | null;       // DEV-811: the reviewing doctor's words, a day after review
}
export const getMyResult = async (id: string) =>
  (await request<{ result: MyResultDetail }>(`exchange/mine/${encodeURIComponent(id)}`)).body.result;

/** An approval the clinic asked a payer for, before a service (DEV-442). */
export interface MyAuthorization {
  id: string; auth_no: string; label: string; category: string; payer: string; clinic: string; member: string;
  state: "requested" | "info_needed" | "approved" | "declined" | "expired";
  payer_ref: string; valid_until: string | null; reason: string; info_needed: string;
  created_at: string; decided_at: string | null;
  claims?: { id: string; label: string; service_date: string; state: string; amount_minor: number; currency: string }[];
}
export const getMyAuthorizations = async () =>
  (await request<{ authorizations: MyAuthorization[] }>("claims/authorizations/mine")).body.authorizations;
export const getMyAuthorization = async (id: string) =>
  (await request<{ authorization: MyAuthorization }>(`claims/authorizations/mine/${encodeURIComponent(id)}`)).body.authorization;

export const getMyRequestsPage = async (cursor?: string | null) =>
  (await request<{ requests: MyRequest[]; next_cursor?: string | null }>(
    `exchange/mine?limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`)).body;

// ---- who can see my information (backend/api/access.py) ----------------------------------------------
export interface DelegateRow {
  id: string; who: string; relationship: string; status: "active" | "suspended" | "expired";
  scopes: string[]; valid_until: string | null; proof_kind: string;
  /** After coming of age: this person's access is paused until you decide. */
  waiting_for_you: boolean; review_reason: string;
}
export interface ConsentRow {
  purpose: string; audience: string; label: string; state: "granted" | "withdrawn" | "expired";
  /** What the buttons for this choice say (for example "Allow emails" and "Stop the emails"). */
  yes_label?: string; no_label?: string;
  shared: boolean; expires_at: string | null; changed_at: string | null; changed_by: string;
  /** On until the patient says no (it was already happening before patients could choose). */
  default_on?: boolean; chosen?: boolean;
}
export interface AccessData {
  person: string | null; delegates: DelegateRow[]; consents: ConsentRow[]; age_of_majority: number;
}
export const getAccess = async () => (await request<AccessData>("access")).body;
export async function setConsent(purpose: string, grant: boolean, days?: number): Promise<void> {
  await request("access/consent", {
    method: "POST", body: JSON.stringify({ purpose, grant, ...(grant && days ? { days } : {}) }),
  });
}
export async function delegateAction(
  id: string, action: "narrow" | "end" | "keep", body: { scopes?: string[]; valid_until?: string } = {},
): Promise<void> {
  await request(`access/delegates/${encodeURIComponent(id)}/${action}`, { method: "POST", body: JSON.stringify(body) });
}
/** Routine reminder emails wait until these quiet hours end; null clears them. */
export const setQuietHours = async (quiet: QuietHours | null) =>
  (await request<EmailNotices>("my/email-notices", { method: "POST", body: JSON.stringify({ quiet }) })).body;

/** The local emergency number and approved wording in one of these languages (best first), only
 *  when a signed country pack for the clinic's country states them. */
export interface Emergency { number: string | null; text: { language: string; wording: string } | null; alternatives?: { name: string; phone: string }[] }
export const getEmergency = async (languages: readonly string[]) => {
  // Joined here: a quote mark inside the path hides the call from scripts/consumer_contract.py.
  const asked = encodeURIComponent(languages.slice(0, 8).join(","));
  return (await request<Emergency>(`my/emergency?language=${asked}`)).body;
};

/** Also send a short text ("there is an update, sign in to see it"), never with care details. */
/** Push notifications on this patient's own devices (A11): a fixed "update" line, never details. */
export interface PushDevice { id: string; label: string; since: string }
export interface PushState { available: boolean; public_key: string; devices: PushDevice[]; this_device?: string }
export const getPush = async () => (await request<PushState>("my/push")).body;
export const setPushSubscription = async (subscription: PushSubscriptionJSON, label: string) =>
  (await request<PushState>("my/push", { method: "POST", body: JSON.stringify({ subscription, label }) })).body;
export const turnPushOff = async (device: string) =>
  (await request<PushState>("my/push", { method: "POST", body: JSON.stringify({ off: device }) })).body;

export const setTexts = async (texts: boolean) =>
  (await request<EmailNotices>("my/email-notices", { method: "POST", body: JSON.stringify({ texts }) })).body;

/** Text a six-digit code to the number on the patient's profile, then confirm it (DEV-198). */
export const sendPhoneCode = async () => { await request("my/phone-check", { method: "POST", body: "{}" }); };
export const confirmPhoneCode = async (code: string) => {
  await request("my/phone-check/confirm", { method: "POST", body: JSON.stringify({ code }) });
};
/** "This number is no longer mine" (GHE-16 TC15): it stops counting as confirmed and nothing
 *  waiting for it is sent. The patient proves a new number when they are ready. */
export const reportNumberNotMine = async () => {
  await request("my/contact-problem", { method: "POST", body: JSON.stringify({ channel: "phone" }) });
};

// Two-step sign-in (DEV-380, optional for patients).
export const finishSecondStep = (ticket: string, code: string) => finishSignIn<LoginReply>(ticket, code);
export const twoStepApi = makeTwoStepApi(
  async <T,>(path: string, body?: unknown) =>
    (await request<T>(path, body === undefined ? {} : { method: "POST", body: JSON.stringify(body) })).body,
  (token) => { if (current) setSession({ ...current, token }); },
);

/** How the account page's security cards call the API as this person. */
export const securityCall = async <T,>(path: string, body?: unknown): Promise<T> =>
  (await request<T>(path, body === undefined ? {} : { method: "POST", body: JSON.stringify(body) })).body;
