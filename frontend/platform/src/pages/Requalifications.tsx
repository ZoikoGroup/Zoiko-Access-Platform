import { useCallback, useEffect, useState } from "react";
import { getRequalifications, recordRequalification, recordRequalificationFollowup, type IncidentRow, type RequalificationRow } from "../api";
import { Card, Pill } from "../ui";

import { t, formatWhen } from "@shared/i18n";

const EMPTY = () => ({ subject_kind: "connector", subject: "", outcome: "passed", trigger: "change", incident: "", note: "" });

/** AT54 (DEV-866): requalifications and the post-market follow-up a passed one starts. Shown under
 * the incident log, where the incidents' own follow-ups are. */
export function Requalifications({ canAssess, incidents }: { canAssess: boolean; incidents: IncidentRow[] }) {
  const [rows, setRows] = useState<RequalificationRow[] | null>(null);
  const [form, setForm] = useState(EMPTY());
  const [following, setFollowing] = useState<{ id: string; note: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  const load = useCallback(async () => {
    try { setRows((await getRequalifications()).requalifications); }
    catch { setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function run(work: () => Promise<unknown>, success: string, after?: () => void) {
    setBusy(true); setError(""); setDone("");
    try { await work(); setDone(success); after?.(); await load(); }
    catch { setError(t("plat.requal.refused")); }
    finally { setBusy(false); }
  }

  return (
    <Card title={t("plat.requal.title")} sub={t("plat.requal.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="notice" role="status">{done}</div>}
      {rows !== null && rows.length === 0 && <p className="sub">{t("plat.requal.none")}</p>}
      {rows?.map((r) => (
        <div key={r.id} className="appt">
          <div className="info" style={{ display: "flex", flexDirection: "column", alignItems: "flex-start", gap: 8, minWidth: 0 }}>
            <b>
              <Pill kind={r.outcome === "passed" ? "ok" : "bad"}>{t(r.outcome === "passed" ? "plat.requal.passed" : "plat.requal.failed")}</Pill>{" "}
              {t(r.subject_kind === "connector" ? "plat.requal.connector" : "plat.requal.countryPack")}: {r.subject} {r.subject_version}{" "}
              <span className="sub">{r.trigger === "incident" ? t("plat.requal.afterIncident", { incident: r.incident ?? "" }) : t("plat.requal.afterChange")}</span>
            </b>
            <span>{r.note}</span>
            <span className="sub">{t("plat.requal.recordedBy", { by: r.recorded_by, when: formatWhen(r.recorded_at) })}</span>
            {r.standing_failure && <span><Pill kind="bad">{t("plat.requal.standingFailure")}</Pill></span>}
            {r.followup_due_on && (r.followup_at ? (
              <span className="sub">{t("plat.incidents.followupRecordedBy", { by: r.followup_by, note: r.followup_note })}</span>
            ) : (
              <span className="sub">{r.followup_overdue && <><Pill kind="bad">{t("plat.incidents.followupLate")}</Pill>{" "}</>}{t("plat.incidents.followupDue", { date: r.followup_due_on })}</span>
            ))}
            {canAssess && r.followup_due_on && !r.followup_at && (following?.id === r.id ? (
              <span>
                <input aria-label={t("plat.requal.followupFor", { subject: r.subject })} placeholder={t("plat.requal.whatWasChecked")} maxLength={600}
                  value={following.note} onChange={(e) => setFollowing({ id: r.id, note: e.target.value })} />
                <button className="btn" disabled={busy || following.note.trim().length < 10}
                  onClick={() => void run(() => recordRequalificationFollowup(r.id, following.note), t("plat.incidents.followupRecorded"), () => setFollowing(null))}>{t("plat.incidents.recordFollowup")}</button>
                <button className="btn ghost" onClick={() => setFollowing(null)}>{t("appts.cancel")}</button>
              </span>
            ) : (
              <span><button className="btn" onClick={() => setFollowing({ id: r.id, note: "" })}>{t("plat.incidents.recordFollowup")}</button></span>
            ))}
          </div>
        </div>
      ))}
      {canAssess && (
        <form className="add-form" onSubmit={(e) => {
          e.preventDefault();
          const { incident, ...rest } = form;
          void run(() => recordRequalification(form.trigger === "incident" ? { ...rest, incident } : rest), t("plat.requal.recorded"), () => setForm(EMPTY()));
        }}>
          <h3>{t("plat.requal.record")}</h3>
          <p className="sub">{t("plat.requal.recordSub")}</p>
          <label>{t("plat.requal.kind")}<select value={form.subject_kind} onChange={(e) => setForm({ ...form, subject_kind: e.target.value })}>
              <option value="connector">{t("plat.requal.connector")}</option>
              <option value="country_pack">{t("plat.requal.countryPack")}</option>
            </select>
          </label>
          <label>{t("plat.requal.subject")}<input value={form.subject} maxLength={64} onChange={(e) => setForm({ ...form, subject: e.target.value })} required />
          </label>
          <label>{t("plat.requal.outcome")}<select value={form.outcome} onChange={(e) => setForm({ ...form, outcome: e.target.value })}>
              <option value="passed">{t("plat.requal.passed")}</option>
              <option value="failed">{t("plat.requal.failed")}</option>
            </select>
          </label>
          <label>{t("plat.requal.trigger")}<select value={form.trigger} onChange={(e) => setForm({ ...form, trigger: e.target.value })}>
              <option value="change">{t("plat.requal.triggerChange")}</option>
              <option value="incident">{t("plat.requal.triggerIncident")}</option>
            </select>
          </label>
          {form.trigger === "incident" && (
            <label>{t("plat.requal.incident")}<select value={form.incident} onChange={(e) => setForm({ ...form, incident: e.target.value })} required>
                <option value="" />
                {incidents.map((i) => <option key={i.id} value={i.id}>{i.title} ({i.happened_on})</option>)}
              </select>
            </label>
          )}
          <label>{t("plat.requal.note")}<textarea rows={2} maxLength={600} placeholder={t("plat.requal.whatWasChecked")} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} required />
          </label>
          <button className="btn" type="submit" disabled={busy || !form.subject.trim() || form.note.trim().length < 10 || (form.trigger === "incident" && !form.incident)}>{t("plat.requal.record")}</button>
        </form>
      )}
    </Card>
  );
}
