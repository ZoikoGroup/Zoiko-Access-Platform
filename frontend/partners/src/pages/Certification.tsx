import { useCallback, useEffect, useState } from "react";
import { applyForCertification, getCertification, type CertApplication } from "../api";
import { Card, Pill, type PillKind } from "../ui";

const STATUS: Record<CertApplication["status"], { text: string; kind: PillKind }> = {
  submitted: { text: "Waiting for Zoiko", kind: "warn" },
  accepted: { text: "In certification", kind: "info" },
  declined: { text: "Declined", kind: "bad" },
};
const STAGE: Record<string, { text: string; kind: PillKind }> = {
  sandbox: { text: "Sandbox: synthetic data only", kind: "info" },
  certified: { text: "Certified: waiting to be put live", kind: "warn" },
  live: { text: "Live: clinics may use it", kind: "ok" },
  suspended: { text: "Suspended", kind: "bad" },
};

/** Ask Zoiko to certify your system, and follow each step (DEV-373). Three different Zoiko people stand
 *  behind a live system: who enrolled it, who certified it and who put it live. */
export function Certification() {
  const [rows, setRows] = useState<CertApplication[] | null>(null);
  const [form, setForm] = useState({ connector_key: "", profile_version: "1", note: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const load = useCallback(async () => {
    try { setRows(await getCertification()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not load"); setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(""); setDone("");
    try {
      await applyForCertification(form);
      setDone("Sent. Zoiko support will look at it."); setForm({ ...form, note: "" }); await load();
    } catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "CONFLICT_VERSION" ? "You already have an application for this system and version waiting."
        : code === "VALIDATION_FAILED" ? "Check the system name (lowercase letters, digits, . _ -, 3 to 64) and the version (up to 32 characters)."
        : err instanceof Error ? err.message : "Could not send");
    } finally { setBusy(false); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>Certification</h1>
        <p>Before any clinic can use your system with real patients, Zoiko certifies the exact version of its interface. Apply here; Zoiko support enrols it in the sandbox, a safety officer certifies it, and a third person puts it live. A new version needs certifying again.</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <div className="grid">
        <Card title="Apply" sub="Name your system the way Zoiko's connector for it is named (ask Zoiko support if you are not sure).">
          <form className="add-form" onSubmit={(e) => void submit(e)}>
            <label>System name<input value={form.connector_key} maxLength={64} placeholder="acme-lab" required onChange={(e) => setForm({ ...form, connector_key: e.target.value.trim().toLowerCase() })} /></label>
            <label>Interface version<input value={form.profile_version} maxLength={32} required onChange={(e) => setForm({ ...form, profile_version: e.target.value.trim() })} /></label>
            <label>Anything Zoiko should know (optional)<input value={form.note} maxLength={300} onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
            <div><button className="btn" type="submit" disabled={busy}>{busy ? "Sending…" : "Apply for certification"}</button></div>
          </form>
        </Card>
        <Card title="Your applications">
          {rows === null ? <div className="empty">Loading…</div> : rows.length === 0 ? <div className="empty">No application yet.</div> : rows.map((a) => (
            <div key={a.id} className="appt">
              <div className="info">
                <b>{a.connector_key} (version {a.profile_version}) <Pill kind={STATUS[a.status].kind}>{STATUS[a.status].text}</Pill>
                  {a.stage && <> <Pill kind={STAGE[a.stage]?.kind ?? "info"}>{STAGE[a.stage]?.text ?? a.stage}</Pill></>}</b>
                <small>Sent {new Date(a.created_at).toLocaleDateString()}.{a.note ? ` You wrote: ${a.note}` : ""}</small>
                {a.status === "declined" && a.decision_note && <small>Zoiko's reason: {a.decision_note}</small>}
                {a.status === "submitted" && !a.known_here && <small>Zoiko does not have a connector by this name installed yet; support will tell you what is needed.</small>}
              </div>
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
