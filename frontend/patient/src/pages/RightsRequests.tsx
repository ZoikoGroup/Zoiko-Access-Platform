import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { ApiError, fileRights, getRights, withdrawRights, type RightsRequest } from "../api";
import { Card, Pill } from "../ui";

// The kinds of request the specification lists (GHE-06, data rights). Keys only: the words
// are looked up when the screen is drawn, in the chosen language.
const TYPES: [string, MessageKey][] = [
  ["access", "rights.type.access"],
  ["correction", "rights.type.correction"],
  ["identity", "rights.type.identity"],
  ["portability", "rights.type.portability"],
  ["restriction", "rights.type.restriction"],
  ["objection", "rights.type.objection"],
  ["consent_withdrawal", "rights.type.consentWithdrawal"],
  ["erasure", "rights.type.erasure"],
];
const WORDS: Record<string, MessageKey> = Object.fromEntries(TYPES);

const STATE: Record<RightsRequest["state"], { text: MessageKey; kind: "warn" | "info" | "ok" | "bad" }> = {
  received: { text: "rights.state.received", kind: "warn" },
  in_progress: { text: "rights.state.inProgress", kind: "info" },
  completed: { text: "rights.state.completed", kind: "ok" },
  declined: { text: "rights.state.declined", kind: "bad" },
  withdrawn: { text: "rights.state.withdrawn", kind: "info" },
};

function friendly(e: unknown): string {
  if (e instanceof ApiError && e.status === 409) return t("rights.alreadyOpen");
  if (e instanceof ApiError && e.status === 429) return t("rights.tooMany");
  if (e instanceof ApiError && e.status === 403) return t("rights.onlyYou");
  return e instanceof Error ? e.message : t("common.didNotWork");
}

/** Formal requests about the patient's own data, and where each one stands. */
export function RightsRequests() {
  const [rows, setRows] = useState<RightsRequest[] | null>(null);
  const [type, setType] = useState("access");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  const load = useCallback(async () => {
    try { setRows(await getRights()); }
    catch { setRows([]); }                       // a guardian, or someone without a record, has none
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(""); setDone("");
    try { const made = await fileRights(type, note); setDone(t("rights.sent", { ref: made.ref })); setNote(""); await load(); }
    catch (err) { setError(friendly(err)); }
    finally { setBusy(false); }
  }

  async function withdraw(id: string) {
    setError("");
    try { await withdrawRights(id); await load(); } catch (err) { setError(friendly(err)); }
  }

  return (
    <Card title={t("rights.title")} sub={t("rights.sub")}>
      <form className="profile-form" onSubmit={(e) => void send(e)}>
        <label>{t("rights.whatLabel")}
          <select value={type} onChange={(e) => setType(e.target.value)}>
            {TYPES.map(([code, key]) => <option key={code} value={code}>{t(key)}</option>)}
          </select>
        </label>
        <label>{t("rights.noteLabel")}
          <textarea value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} style={{ minHeight: 70 }} />
        </label>
        {error && <div className="error" role="alert">{error}</div>}
        {done && <div className="success" role="status">{done}</div>}
        <div><button className="btn" type="submit" disabled={busy}>{busy ? t("rights.sending") : t("rights.send")}</button></div>
      </form>
      {rows && rows.length > 0 && (
        <div style={{ marginTop: 14 }}>
          {rows.map((r) => (
            <div key={r.id} className="appt">
              <div className="info">
                <b>{r.ref} <Pill kind={STATE[r.state].kind}>{t(STATE[r.state].text)}</Pill></b>
                <small>{t("rights.line", { what: WORDS[r.type] ? t(WORDS[r.type]) : r.type, date: r.created_at.slice(0, 10) })}</small>
                {r.due_at && (r.state === "received" || r.state === "in_progress") && <small>{t("rights.dueBy", { date: r.due_at.slice(0, 10) })}</small>}
                {r.identity_checked_at && r.state !== "withdrawn" && <small>{t("rights.identityChecked")}</small>}
                {r.lawful_hold && (r.state === "received" || r.state === "in_progress") && <small>{t("rights.lawfulHold")}</small>}
                {r.decision_note && <small>{t("rights.clinicSays", { note: r.decision_note })}</small>}
              </div>
              {(r.state === "received" || r.state === "in_progress") && (
                <button className="btn ghost" onClick={() => void withdraw(r.id)}>{t("rights.withdraw")}</button>
              )}
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
