import { useCallback, useEffect, useState } from "react";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getContactProblems, reportContactProblem, type ContactProblem } from "../api";
import { Card, Pill } from "../ui";

const KIND: Record<ContactProblem["kind"], MessageKey> = { recycled: "ops.contact.kindRecycled", wrong_recipient: "ops.contact.kindWrong" };
const CHANNEL: Record<ContactProblem["channel"], MessageKey> = { phone: "ops.contact.phone", email: "ops.contact.email" };

/** A patient's confirmed phone or email reaches the wrong person (GHE-16 TC15, TC46): withdraw it,
 *  stop what is waiting for it, and keep the report. A wrong recipient also opens a safety incident. */
export function PatientContact({ person }: { person: string }) {
  const [rows, setRows] = useState<ContactProblem[] | null>(null);
  const [form, setForm] = useState({ channel: "phone", kind: "recycled", note: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const load = useCallback(async () => {
    try { setRows((await getContactProblems(person)).problems); } catch { setRows([]); }
  }, [person]);
  useEffect(() => { void load(); }, [load]);
  async function send() {
    setBusy(true); setError(""); setDone("");
    try {
      const { problem } = await reportContactProblem(person, form);
      setDone(t(problem.incident ? "ops.contact.doneIncident" : "ops.contact.done", { n: problem.cancelled }));
      setForm({ ...form, note: "" }); await load();
    } catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "CONFLICT_VERSION" ? t("ops.contact.nothingConfirmed")
        : code === "VALIDATION_FAILED" ? t("ops.contact.needNote")
        : code === "POLICY_DENIED" ? t("ops.contact.notAllowed")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const wrong = form.kind === "wrong_recipient";
  return (
    <Card title={t("ops.contact.title")} sub={t("ops.contact.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <div className="profile-form">
        <label>{t("ops.contact.which")}
          <select value={form.channel} onChange={(e) => setForm({ ...form, channel: e.target.value })}>
            <option value="phone">{t("ops.contact.phone")}</option><option value="email">{t("ops.contact.email")}</option>
          </select>
        </label>
        <label>{t("ops.contact.what")}
          <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            <option value="recycled">{t("ops.contact.kindRecycled")}</option><option value="wrong_recipient">{t("ops.contact.kindWrong")}</option>
          </select>
        </label>
        <label>{wrong ? t("ops.contact.noteNeeded") : t("ops.contact.noteOptional")}
          <input value={form.note} maxLength={200} onChange={(e) => setForm({ ...form, note: e.target.value })} />
        </label>
        {wrong && <small>{t("ops.contact.wrongWarning")}</small>}
        <div><button className="btn" disabled={busy || (wrong && form.note.trim().length < 3)} onClick={() => void send()}>{t("ops.contact.report")}</button></div>
      </div>
      {rows && rows.length > 0 && (
        <ul style={{ marginBottom: 0 }}>
          {rows.map((r) => (
            <li key={r.id}>
              {t(CHANNEL[r.channel])}: {t(KIND[r.kind])}{" "}
              <Pill kind={r.kind === "wrong_recipient" ? "bad" : "warn"}>{r.source === "self" ? t("ops.contact.byPatient") : t("ops.contact.byClinic")}</Pill>{" "}
              <small>{formatWhen(r.reported_at)} · {t("ops.contact.stopped", { n: r.cancelled })}{r.note ? ` · ${r.note}` : ""}</small>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
