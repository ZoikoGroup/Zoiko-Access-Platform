import { useCallback, useEffect, useState } from "react";
import { authorizationStep, getPayerAuthorizations, type PayerAuthorization } from "../api";
import { Card, Pill } from "../ui";

const STATE: Record<string, string> = { requested: "To decide", info_needed: "Waiting for the clinic", approved: "Approved", declined: "Declined", expired: "Expired" };
const words = (s: string) => s.replace(/_/g, " ");

/** Prior authorization requests from clinics (DEV-384): approve with your reference and an end date,
 *  decline with a reason, or ask for more information. Approving pays nothing: it is not a claim. */
export function Authorizations() {
  const [data, setData] = useState<{ authorizations: PayerAuthorization[]; decline_reasons: string[]; info_needed: string[] } | null>(null);
  const [form, setForm] = useState<Record<string, { payer_ref: string; valid_until: string; reason: string; info_needed: string }>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setData(await getPayerAuthorizations()); setError(""); } catch (e) { setError(e instanceof Error ? e.message : "Could not load"); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function run(id: string, step: "approve" | "decline" | "ask") {
    const f = form[id] ?? { payer_ref: "", valid_until: "", reason: "", info_needed: "" };
    setBusy(true); setError("");
    try { await authorizationStep(id, step, f); await load(); }
    catch (e) {
      const fields = (e as { fields?: string[] }).fields ?? [];
      setError(fields.length ? `Please check: ${fields.map(words).join(", ")}.` : e instanceof Error ? e.message : "That did not work");
    } finally { setBusy(false); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>Authorizations</h1>
        <p>Clinics ask you to approve a service before it happens. You see the member, the kind of service and the service, never the patient. Approving gives your reference and an end date; it pays nothing.</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={`Requests (${data?.authorizations.length ?? 0})`}>
          {data === null ? <div className="empty">Loading…</div> : data.authorizations.length === 0 ? <div className="empty">No requests yet.</div> : data.authorizations.map((a) => {
            const f = form[a.id] ?? { payer_ref: "", valid_until: "", reason: data.decline_reasons[0] ?? "", info_needed: data.info_needed[0] ?? "" };
            const set = (k: string, v: string) => setForm({ ...form, [a.id]: { ...f, [k]: v } });
            return (
              <div key={a.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
                <div className="info">
                  <b>{a.label} <Pill kind={a.state === "approved" ? "ok" : a.state === "requested" ? "warn" : "info"}>{STATE[a.state] ?? a.state}</Pill></b>
                  <small>From {a.from} · member {a.member} · {words(a.category)} · {a.auth_no}{a.payer_ref ? ` · your reference ${a.payer_ref}` : ""}{a.valid_until ? ` · until ${a.valid_until}` : ""}</small>
                </div>
                {a.state === "requested" && (
                  <div className="form-row">
                    <input aria-label="Your reference" placeholder="Your reference" maxLength={40} value={f.payer_ref} onChange={(e) => set("payer_ref", e.target.value)} />
                    <input aria-label="Valid until" type="date" value={f.valid_until} onChange={(e) => set("valid_until", e.target.value)} />
                    <button className="btn" disabled={busy || !f.payer_ref || !f.valid_until} onClick={() => void run(a.id, "approve")}>Approve</button>
                    <select aria-label="Reason to decline" value={f.reason} onChange={(e) => set("reason", e.target.value)}>{data.decline_reasons.map((r) => <option key={r} value={r}>{words(r)}</option>)}</select>
                    <button className="btn ghost" disabled={busy} onClick={() => void run(a.id, "decline")}>Decline</button>
                    <select aria-label="Information needed" value={f.info_needed} onChange={(e) => set("info_needed", e.target.value)}>{data.info_needed.map((r) => <option key={r} value={r}>{words(r)}</option>)}</select>
                    <button className="btn ghost" disabled={busy} onClick={() => void run(a.id, "ask")}>Ask for this</button>
                  </div>
                )}
              </div>
            );
          })}
        </Card>
      </div>
    </>
  );
}
