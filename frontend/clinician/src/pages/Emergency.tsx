import { useState } from "react";
import { emergencySearch, openEmergencyAccess, endEmergencyAccess } from "../api";
import { Card, Pill } from "../ui";
import { t, formatClock } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const REASONS: [string, MessageKey][] = [
  ["unconscious", "clin.emerg.reasonUnconscious"],
  ["urgent_treatment", "clin.emerg.reasonUrgent"],
  ["safeguarding", "clin.emerg.reasonSafeguarding"],
  ["other", "clin.emerg.reasonOther"],
];

/** Emergency ("break-glass") access to a patient you have no care link with (DEV-379). */
export function Emergency({ onOpen }: { onOpen: (person: string) => void }) {
  const [find, setFind] = useState({ name: "", birth_date: "" });
  const [match, setMatch] = useState<{ person: string; initials: string } | null | undefined>(undefined);
  const [form, setForm] = useState({ reason: "unconscious", note: "", password: "" });
  const [opened, setOpened] = useState<{ id: string; person: string; expires_at: string; ended?: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function search(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(""); setOpened(null);
    try { setMatch((await emergencySearch(find.name, find.birth_date)).match); }
    catch (err) {
      const code = (err as { code?: string }).code;
      const fields = (err as { fields?: string[] }).fields ?? [];
      setError(code === "JURISDICTION_INACTIVE" ? t("clin.emerg.notOn") : fields.includes("credentials") ? t("clin.emerg.noRegistration") : err instanceof Error ? err.message : t("clin.emerg.couldNotSearch"));
    } finally { setBusy(false); }
  }
  async function open(e: React.FormEvent) {
    e.preventDefault();
    if (!match) return;
    setBusy(true); setError("");
    try {
      const done = await openEmergencyAccess({ person: match.person, ...form });
      setOpened({ id: done.access.id, person: match.person, expires_at: done.access.expires_at }); setForm({ ...form, password: "" });
    } catch (err) {
      const fields = (err as { fields?: string[] }).fields ?? [];
      setError(fields.includes("credentials") ? t("clin.emerg.noRegistration") : fields.includes("password") ? t("clin.emerg.wrongPassword") : fields.includes("note") ? t("clin.emerg.noteLength") : err instanceof Error ? err.message : t("clin.emerg.couldNotOpen"));
    } finally { setBusy(false); }
  }
  async function endNow() {
    if (!opened) return;
    setBusy(true); setError("");
    try { await endEmergencyAccess(opened.id); setOpened({ ...opened, ended: true }); }
    catch (err) { setError(err instanceof Error ? err.message : t("clin.emerg.couldNotEnd")); }
    finally { setBusy(false); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>{t("clin.emerg.title")}</h1>
        <p>{t("clin.emerg.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("clin.emerg.step1")}>
          <form className="add-form" onSubmit={(e) => void search(e)}>
            <label>{t("clin.emerg.fullName")}<input required minLength={3} value={find.name} onChange={(e) => setFind({ ...find, name: e.target.value })} /></label>
            <label>{t("clin.emerg.birthDate")}<input type="date" required value={find.birth_date} onChange={(e) => setFind({ ...find, birth_date: e.target.value })} /></label>
            <div><button className="btn" type="submit" disabled={busy}>{t("clin.emerg.find")}</button></div>
          </form>
          {match === null && <p>{t("clin.emerg.noMatch")}</p>}
          {match && <p>{t("clin.emerg.found")} <b>{match.initials}</b></p>}
        </Card>
        {match && !opened && (
          <Card title={t("clin.emerg.step2")}>
            <form className="add-form" onSubmit={(e) => void open(e)}>
              <label>{t("clin.emerg.reason")}
                <select value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })}>
                  {REASONS.map(([v, k]) => <option key={v} value={v}>{t(k)}</option>)}
                </select>
              </label>
              <label>{t("clin.emerg.note")}<input required minLength={3} maxLength={300} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
              <label>{t("clin.emerg.password")}<input type="password" required autoComplete="current-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
              <div><button className="btn" type="submit" disabled={busy}>{t("clin.emerg.open")}</button></div>
            </form>
          </Card>
        )}
        {opened && (
          <Card title={t("clin.emerg.accessOpen")}>
            {opened.ended
              ? <p><Pill kind="ok">{t("clin.emerg.endedPill")}</Pill> {t("clin.emerg.endedNote")}</p>
              : <>
                <p><Pill kind="warn">{t("clin.emerg.until", { time: formatClock(opened.expires_at) })}</Pill> {t("clin.emerg.canOpen")}</p>
                <div className="row">
                  <button className="btn" onClick={() => onOpen(opened.person)}>{t("clin.emerg.openPatient")}</button>
                  <button className="btn ghost" disabled={busy} onClick={() => void endNow()}>{t("clin.emerg.endNow")}</button>
                </div>
              </>}
          </Card>
        )}
      </div>
    </>
  );
}
