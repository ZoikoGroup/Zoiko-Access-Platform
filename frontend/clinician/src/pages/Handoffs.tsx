import { useCallback, useEffect, useState } from "react";
import { getHandoffs, getPatients, handoffStep, offerHandoff, type Handoff, type HandoffData } from "../api";
import type { PatientRow } from "../types";
import { Card, Pill, type PillKind } from "../ui";

const STATE: Record<Handoff["state"], { text: string; kind: PillKind }> = {
  offered: { text: "Waiting for an answer", kind: "warn" },
  accepted: { text: "Accepted", kind: "ok" },
  declined: { text: "Declined", kind: "bad" },
  timed_out: { text: "Nobody answered: back with you", kind: "bad" },
  cancelled: { text: "Withdrawn", kind: "info" },
};
const when = (iso: string) => new Date(iso).toLocaleString();

/** Hand a patient's care to a named colleague, who accepts or declines (DEV-380, DEV-383). */
export function Handoffs() {
  const [data, setData] = useState<HandoffData | null>(null);
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState<Record<string, string>>({});
  const [form, setForm] = useState({ person: "", to: "", fallback: "", kind: "care", note: "", start_date: "", safeguarding_contact: "" });
  const load = useCallback(async () => {
    try { setData(await getHandoffs()); setError(""); } catch (e) { setError(e instanceof Error ? e.message : "Could not load"); }
  }, []);
  useEffect(() => { void load(); getPatients().then(setPatients).catch(() => undefined); }, [load]);
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) {
      const code = (e as { code?: string; fields?: string[] }).code;
      setError(code === "POLICY_DENIED" ? "Not allowed: your registration may need to be checked and in force (see My qualifications)."
        : code === "VALIDATION_FAILED" ? "Check the form: a patient, a colleague, a note (3 to 300 characters), and for a discharge the start date and a safeguarding contact."
        : e instanceof Error ? e.message : "That did not work");
    } finally { setBusy(false); }
  }
  async function send(e: React.FormEvent) {
    e.preventDefault();
    await run(async () => { await offerHandoff(form); setForm({ ...form, note: "" }); });
  }
  return (
    <>
      <div className="hero"><div>
        <h1>Handoffs</h1>
        <p>Hand a patient's care to a named colleague. They accept or decline with a reason; a decline, or no answer within a day, goes to your fallback once, then comes back to you. You always see who holds it now.</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={`Offered to you (${data?.incoming.length ?? 0})`}>
          {data === null ? <div className="empty">Loading…</div> : data.incoming.length === 0 ? <div className="empty">Nothing waiting for you.</div> : data.incoming.map((h) => (
            <div key={h.id} className="appt">
              <div className="info">
                <b>{h.patient_name || "A patient"} from {h.from_name} {h.kind === "discharge" && <Pill kind="info">discharge</Pill>}</b>
                <small>{h.note}</small>
                {h.kind === "discharge" && <small>Care starts {h.start_date}. Safeguarding contact: {h.safeguarding_contact}</small>}
                <small>Answer by {when(h.due_at)}.</small>
              </div>
              <div className="row">
                <button className="btn" disabled={busy} onClick={() => void run(() => handoffStep(h.id, "accept"))}>Accept</button>
                <input aria-label={`Reason to decline ${h.patient_name ?? ""}`} placeholder="Reason to decline" value={reason[h.id] ?? ""} maxLength={200}
                  onChange={(e) => setReason({ ...reason, [h.id]: e.target.value })} />
                <button className="btn ghost" disabled={busy || (reason[h.id] ?? "").trim().length < 3}
                  onClick={() => void run(() => handoffStep(h.id, "decline", { reason: reason[h.id] }))}>Decline</button>
              </div>
            </div>
          ))}
        </Card>
        <Card title="Hand a patient over">
          <form className="add-form" onSubmit={(e) => void send(e)}>
            <label>Patient
              <select value={form.person} required onChange={(e) => setForm({ ...form, person: e.target.value })}>
                <option value="">Choose…</option>
                {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
              </select>
            </label>
            <label>Kind
              <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
                <option value="care">Care handoff</option><option value="discharge">Discharge to home or community care</option>
              </select>
            </label>
            <label>To
              <select value={form.to} required onChange={(e) => setForm({ ...form, to: e.target.value })}>
                <option value="">Choose…</option>
                {(data?.colleagues ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
            <label>Fallback (optional)
              <select value={form.fallback} onChange={(e) => setForm({ ...form, fallback: e.target.value })}>
                <option value="">None</option>
                {(data?.colleagues ?? []).filter((c) => c.id !== form.to).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
            {form.kind === "discharge" && (
              <>
                <label>Care starts<input type="date" required value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} /></label>
                <label>Safeguarding contact<input required maxLength={120} placeholder="Name and phone" value={form.safeguarding_contact} onChange={(e) => setForm({ ...form, safeguarding_contact: e.target.value })} /></label>
              </>
            )}
            <label>Note for them<input required maxLength={300} value={form.note} placeholder="What they need to know (no more than needed)" onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
            <div><button className="btn" type="submit" disabled={busy}>Offer the handoff</button></div>
          </form>
        </Card>
        <Card title={`Sent by you (${data?.sent.length ?? 0})`}>
          {data && data.sent.length === 0 ? <div className="empty">Nothing sent yet.</div> : data?.sent.map((h) => (
            <div key={h.id} className="appt">
              <div className="info">
                <b>{h.patient_name || "A patient"} to {h.to_name} <Pill kind={STATE[h.state].kind}>{STATE[h.state].text}</Pill></b>
                <small>Now with: {h.holder_name || "you"}.{h.decline_reason ? ` Reason given: ${h.decline_reason}` : ""}</small>
              </div>
              {h.state === "offered" && <button className="btn ghost" disabled={busy} onClick={() => void run(() => handoffStep(h.id, "cancel"))}>Withdraw</button>}
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
