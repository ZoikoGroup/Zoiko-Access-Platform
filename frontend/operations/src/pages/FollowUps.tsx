import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { closeFollowUp, getFollowUps, type FollowUpRow } from "../api";
import { Card, Patient, Pill, Table } from "../ui";

const REASON_TEXT: Record<string, MessageKey> = {
  booked_elsewhere: "ops.fu.r.bookedElsewhere", not_needed: "ops.fu.r.notNeeded",
  patient_declined: "ops.fu.r.declined", could_not_reach: "ops.fu.r.couldNotReach",
};

/** DEV-694: follow-ups the clinic's doctors asked for, due within a week or overdue and not yet
 *  booked here, so reception can phone the patient. The doctor's reason is never shown here. */
export function FollowUps() {
  const [rows, setRows] = useState<FollowUpRow[] | null>(null);
  const [reasons, setReasons] = useState<string[]>([]);
  const [closing, setClosing] = useState("");
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { const d = await getFollowUps(); setRows(d.follow_ups); setReasons(d.reasons); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function close(note: string) {
    setBusy(true); setError("");
    try { await closeFollowUp(note, why); setClosing(""); setWhy(""); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  if (rows !== null && rows.length === 0 && !error) return null;   // nothing to chase: no card
  return (
    <Card title={t("ops.fu.title", { count: rows?.length ?? 0 })} sub={t("ops.fu.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows === null ? <div className="empty">{t("common.loading")}</div> : (
        <Table label={t("ops.fu.title", { count: rows.length })}
          headers={[t("ops.fu.colDue"), t("ops.lists.colPatient"), t("ops.services.colService"), t("ops.fu.colDoctor"), t("ops.services.colActions")]}
          empty="" rows={rows.map((r) => [
            <span key="d">{r.due_date} {r.overdue ? <Pill kind="bad">{t("ops.fu.overdue")}</Pill> : <Pill kind="info">{t("ops.fu.soon")}</Pill>}{r.missed_visit && <> <Pill kind="bad">{t("ops.fu.missed")}</Pill></>}
              <small style={{ display: "block" }}>{t("ops.fu.visit", { date: r.note_date, n: r.in_days })}</small></span>,
            <Patient key="p" name={r.patient_name} id={r.person} />,
            <span key="s">{r.service_name ?? t("ops.fu.anyService")}</span>,
            <span key="doc">{r.doctor_name || "-"}</span>,
            closing === r.note ? (
              <span key="a" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <select aria-label={t("ops.fu.why")} value={why} onChange={(e) => setWhy(e.target.value)}>
                  <option value="">{t("ops.fu.why")}</option>
                  {reasons.map((x) => <option key={x} value={x}>{REASON_TEXT[x] ? t(REASON_TEXT[x]) : x}</option>)}
                </select>
                <button className="btn" disabled={busy || !why} onClick={() => void close(r.note)}>{t("ops.fu.closeIt")}</button>
                <button className="btn ghost" onClick={() => { setClosing(""); setWhy(""); }}>{t("appts.cancel")}</button>
              </span>
            ) : (
              <button key="a" className="btn ghost" onClick={() => { setClosing(r.note); setWhy(""); }}>{t("ops.fu.close")}</button>
            ),
          ])} />
      )}
    </Card>
  );
}
