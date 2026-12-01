import { useState } from "react";
import { emergencySearch, openEmergencyAccess } from "../api";
import { Card, Pill } from "../ui";

const REASONS: [string, string][] = [
  ["unconscious", "The patient cannot speak for themselves"],
  ["urgent_treatment", "Treatment is needed now and their usual doctor is not available"],
  ["safeguarding", "A safeguarding concern needs action now"],
  ["other", "Another urgent clinical reason"],
];

/** Emergency ("break-glass") access to a patient you have no care link with (DEV-379). */
export function Emergency({ onOpen }: { onOpen: (person: string) => void }) {
  const [find, setFind] = useState({ name: "", birth_date: "" });
  const [match, setMatch] = useState<{ person: string; initials: string } | null | undefined>(undefined);
  const [form, setForm] = useState({ reason: "unconscious", note: "", password: "" });
  const [opened, setOpened] = useState<{ person: string; expires_at: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function search(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(""); setOpened(null);
    try { setMatch((await emergencySearch(find.name, find.birth_date)).match); }
    catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "JURISDICTION_INACTIVE" ? "Emergency access is not switched on in this country." : err instanceof Error ? err.message : "Could not search");
    } finally { setBusy(false); }
  }
  async function open(e: React.FormEvent) {
    e.preventDefault();
    if (!match) return;
    setBusy(true); setError("");
    try {
      const done = await openEmergencyAccess({ person: match.person, ...form });
      setOpened({ person: match.person, expires_at: done.access.expires_at }); setForm({ ...form, password: "" });
    } catch (err) {
      const fields = (err as { fields?: string[] }).fields ?? [];
      setError(fields.includes("password") ? "That password is not right." : fields.includes("note") ? "Write a short note (3 to 300 characters)." : err instanceof Error ? err.message : "Could not open access");
    } finally { setBusy(false); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>Emergency access</h1>
        <p>For a patient you must act for now but have no care link with. Find them by their full name and date of birth (an exact match only), say why, and sign in again. Access ends by itself after an hour. Every use is reviewed by your clinic's administrator and shown to the patient.</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title="1. Find the patient">
          <form className="add-form" onSubmit={(e) => void search(e)}>
            <label>Full name<input required minLength={3} value={find.name} onChange={(e) => setFind({ ...find, name: e.target.value })} /></label>
            <label>Date of birth<input type="date" required value={find.birth_date} onChange={(e) => setFind({ ...find, birth_date: e.target.value })} /></label>
            <div><button className="btn" type="submit" disabled={busy}>Find</button></div>
          </form>
          {match === null && <p>No single exact match. Check the spelling and date, or ask the clinic.</p>}
          {match && <p>Found: <b>{match.initials}</b></p>}
        </Card>
        {match && !opened && (
          <Card title="2. Say why, and sign in again">
            <form className="add-form" onSubmit={(e) => void open(e)}>
              <label>Reason
                <select value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })}>
                  {REASONS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
                </select>
              </label>
              <label>Note<input required minLength={3} maxLength={300} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
              <label>Your password<input type="password" required autoComplete="current-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
              <div><button className="btn" type="submit" disabled={busy}>Open emergency access</button></div>
            </form>
          </Card>
        )}
        {opened && (
          <Card title="Access open">
            <p><Pill kind="warn">until {new Date(opened.expires_at).toLocaleTimeString()}</Pill> You can open this patient now.</p>
            <button className="btn" onClick={() => onOpen(opened.person)}>Open the patient</button>
          </Card>
        )}
      </div>
    </>
  );
}
