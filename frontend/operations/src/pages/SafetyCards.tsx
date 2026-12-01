import { useCallback, useEffect, useState } from "react";
import {
  answerAuthorization, decideHeld, getAuthorizations, getEmergencyUses, getHeldResults, requestAuthorization, resolveUrgent, reviewEmergency,
  type Authorization, type EmergencyUse, type HeldResult,
} from "../api";
import type { PatientRow } from "../types";
import { Card, Pill } from "../ui";

const REASON: Record<string, string> = { order_mismatch: "the order number does not match", patient_mismatch: "the patient's date of birth does not match" };

function useRun(load: () => Promise<void>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "POLICY_DENIED" ? "A different person must do this step." : code === "VALIDATION_FAILED" ? "Please give a reason (3 to 200 characters)." : e instanceof Error ? e.message : "That did not work");
    } finally { setBusy(false); }
  }
  return { busy, error, run };
}

/** Results a partner sent that did not match their request (DEV-377): held until two people release
 *  them, or sent back. They reach no doctor and no patient meanwhile. */
export function HeldResults() {
  const [rows, setRows] = useState<HeldResult[] | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const load = useCallback(async () => { setRows(await getHeldResults().catch(() => [])); }, []);
  const { busy, error, run } = useRun(load);
  useEffect(() => { void load(); }, [load]);
  if (!rows || rows.length === 0) return null;
  return (
    <Card title={`Held results (${rows.length})`} sub="A partner's result did not match its request. Nobody was told and nobody sees it until two people release it to the request, or it is sent back.">
      {error && <div className="error" role="alert">{error}</div>}
      {rows.map((h) => (
        <div key={h.id} className="appt">
          <div className="info">
            <b>{h.label} from {h.partner} <Pill kind="warn">{h.status === "proposed" ? "release proposed: needs a second person" : "held"}</Pill></b>
            <small>Order {h.token} ({h.ref_no}): {REASON[h.reason] ?? h.reason}.</small>
          </div>
          <div className="row">
            {h.status === "held" && <button className="btn ghost" disabled={busy} onClick={() => void run(() => decideHeld(h.id, "propose"))}>Propose release</button>}
            {h.status === "proposed" && <button className="btn" disabled={busy} onClick={() => void run(() => decideHeld(h.id, "confirm"))}>Confirm release</button>}
            <input aria-label={`Reason to send back ${h.ref_no}`} placeholder="Reason to send back" maxLength={200} value={note[h.id] ?? ""} onChange={(e) => setNote({ ...note, [h.id]: e.target.value })} />
            <button className="btn ghost" disabled={busy || (note[h.id] ?? "").trim().length < 3} onClick={() => void run(() => decideHeld(h.id, "reject", note[h.id]))}>Send back</button>
          </div>
        </div>
      ))}
    </Card>
  );
}

/** Critical results whose doctor no channel reached (DEV-381): a person must reach them another way. */
export function UrgentUnreached({ items, contact, onDone }: { items: { id: string; doctor: string; created_at: string }[]; contact: { contact: string; stale: boolean } | null; onDone: () => void }) {
  const [note, setNote] = useState<Record<string, string>>({});
  const { busy, error, run } = useRun(async () => onDone());
  if (items.length === 0 && !contact?.stale) return null;
  return (
    <Card title="Urgent" sub="Critical results whose doctor could not be reached by app, email or text. Reach them another way and record how.">
      {error && <div className="error" role="alert">{error}</div>}
      {contact?.stale && <div className="notice" role="status">The clinic's urgent contact {contact.contact ? `(${contact.contact}) has not been confirmed in 30 days` : "is not set"}. An administrator can confirm it in Settings.</div>}
      {items.map((u) => (
        <div key={u.id} className="appt">
          <div className="info">
            <b><Pill kind="bad">not delivered</Pill> A critical result for {u.doctor}</b>
            <small>Since {new Date(u.created_at).toLocaleString()}.{contact?.contact ? ` Urgent contact: ${contact.contact}.` : ""}</small>
          </div>
          <div className="row">
            <input aria-label="How they were reached" placeholder="Who reached them, and how" maxLength={200} value={note[u.id] ?? ""} onChange={(e) => setNote({ ...note, [u.id]: e.target.value })} />
            <button className="btn" disabled={busy || (note[u.id] ?? "").trim().length < 3} onClick={() => void run(() => resolveUrgent(u.id, note[u.id]))}>Doctor reached</button>
          </div>
        </div>
      ))}
    </Card>
  );
}

/** Every use of emergency access, for the clinic's administrator to review (DEV-379). */
export function EmergencyReviews() {
  const [rows, setRows] = useState<EmergencyUse[] | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const load = useCallback(async () => { setRows(await getEmergencyUses().catch(() => null)); }, []);
  const { busy, error, run } = useRun(load);
  useEffect(() => { void load(); }, [load]);
  if (rows === null) return null;
  return (
    <Card title={`Emergency access to review (${rows.length})`} sub="A doctor opened a patient they had no care link with. Look at each use: was it appropriate? The patient sees that it happened.">
      {error && <div className="error" role="alert">{error}</div>}
      {rows.length === 0 ? <div className="empty">Nothing to review.</div> : rows.map((u) => (
        <div key={u.id} className="appt">
          <div className="info">
            <b>{u.doctor_name} {u.active && <Pill kind="warn">still open</Pill>}</b>
            <small>{u.reason_text}: “{u.note}”. {new Date(u.started_at).toLocaleString()} until {new Date(u.expires_at).toLocaleTimeString()}.</small>
          </div>
          <div className="row">
            <button className="btn ghost" disabled={busy} onClick={() => void run(() => reviewEmergency(u.id, "appropriate", note[u.id] ?? ""))}>Appropriate</button>
            <input aria-label="Review note" placeholder="Note (needed if not appropriate)" maxLength={300} value={note[u.id] ?? ""} onChange={(e) => setNote({ ...note, [u.id]: e.target.value })} />
            <button className="btn ghost" disabled={busy || (note[u.id] ?? "").trim().length < 3} onClick={() => void run(() => reviewEmergency(u.id, "not_appropriate", note[u.id]))}>Not appropriate</button>
          </div>
        </div>
      ))}
    </Card>
  );
}

const AUTH_STATE: Record<string, string> = { requested: "Waiting for the payer", info_needed: "The payer needs more information", approved: "Approved", declined: "Declined", expired: "Expired" };

/** Prior authorization: ask a payer to approve a service before it happens (DEV-384). */
export function Authorizations({ payers, patients }: { payers: { id: string; name: string }[]; patients: PatientRow[] }) {
  const [rows, setRows] = useState<Authorization[] | null>(null);
  const [f, setF] = useState({ payer: payers[0]?.id ?? "", patient: patients[0]?.id ?? "", member_id: "", category: "general_physician", label: "" });
  const load = useCallback(async () => { setRows(await getAuthorizations().catch(() => [])); }, []);
  const { busy, error, run } = useRun(load);
  useEffect(() => { void load(); }, [load]);
  return (
    <Card title={`Prior authorizations (${rows?.length ?? 0})`} sub="Ask a payer to approve a service before it happens. An approved one carries the payer's reference and an end date; a claim can then rely on it.">
      {error && <div className="error" role="alert">{error}</div>}
      <form className="add-form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await requestAuthorization(f); setF({ ...f, label: "", member_id: "" }); }); }}>
        <label>Insurer to ask<select value={f.payer} onChange={(e) => setF({ ...f, payer: e.target.value })}>{payers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label>For which patient<select value={f.patient} onChange={(e) => setF({ ...f, patient: e.target.value })}>{patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}</select></label>
        <label>Membership number at the insurer<input required maxLength={40} value={f.member_id} onChange={(e) => setF({ ...f, member_id: e.target.value })} /></label>
        <label>Type of service<input required maxLength={40} value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} /></label>
        <label>Service to approve<input required maxLength={80} value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} /></label>
        <div><button className="btn" type="submit" disabled={busy}>Ask for authorization</button></div>
      </form>
      {(rows ?? []).map((a) => (
        <div key={a.id} className="appt">
          <div className="info">
            <b>{a.label} <Pill kind={a.state === "approved" ? "ok" : a.state === "declined" || a.state === "expired" ? "bad" : "warn"}>{AUTH_STATE[a.state] ?? a.state}</Pill></b>
            <small>{a.payer} · member {a.member} · {a.auth_no}{a.payer_ref ? ` · payer reference ${a.payer_ref}` : ""}{a.valid_until ? ` · valid until ${a.valid_until}` : ""}{a.reason ? ` · reason: ${a.reason.replace(/_/g, " ")}` : ""}{a.info_needed ? ` · needs: ${a.info_needed.replace(/_/g, " ")}` : ""}</small>
          </div>
          {a.state === "info_needed" && <button className="btn ghost" disabled={busy} onClick={() => void run(() => answerAuthorization(a.id))}>We sent what was asked</button>}
        </div>
      ))}
    </Card>
  );
}
