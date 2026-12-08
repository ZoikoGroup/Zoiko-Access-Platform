import { useCallback, useEffect, useState } from "react";
import { acknowledgeIncidentNotice, listIncidentNotices, type IncidentNotice } from "./api";
import { Card, Pill } from "./ui";
import { formatWhen, t } from "@shared/i18n";

/** GHE-06 AT40 (DEV-452): incident notices from Zoiko, which the clinic's administrator must
 *  acknowledge. Hidden for anyone else (the server refuses them). */
export function IncidentNoticesCard() {
  const [rows, setRows] = useState<IncidentNotice[] | null>(null);
  const [hidden, setHidden] = useState(false);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setRows(await listIncidentNotices()); }
    catch (e) {
      if ((e as { code?: string }).code === "POLICY_DENIED") setHidden(true);
      else setError(e instanceof Error ? e.message : t("common.didNotWork"));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  if (hidden) return null;
  const waiting = rows?.filter((r) => !r.acknowledged_at).length ?? 0;
  async function ack(id: string) {
    setBusy(id); setError("");
    try { await acknowledgeIncidentNotice(id, notes[id] ?? ""); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }
  return (
    <Card title={t("ops.inotice.title")} sub={t("ops.inotice.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows === null ? (!error && <div className="empty">{t("common.loading")}</div>)
        : rows.length === 0 ? <div className="empty">{t("ops.inotice.empty")}</div> : (
        <>
          {waiting > 0 && <div className="notice">{t("ops.inotice.waiting", { count: waiting })}</div>}
          {rows.map((r) => (
            <div key={r.public_id} className="appt">
              <div className="info">
                <b>{r.title}{" "}{r.acknowledged_at
                  ? <Pill kind="ok">{t("ops.inotice.acknowledged")}</Pill>
                  : <Pill kind="bad">{t("ops.inotice.needsAck")}</Pill>}</b>
                <span className="sub">{t("ops.inotice.sent", { when: formatWhen(r.sent_at) })}</span>
                <span style={{ whiteSpace: "pre-wrap" }}>{r.message}</span>
                {r.acknowledged_at ? (
                  <span className="sub">{t("ops.inotice.ackedOn", { when: formatWhen(r.acknowledged_at) })}{r.acknowledgment_note && `: ${r.acknowledgment_note}`}</span>
                ) : (
                  <span className="form-row">
                    <input aria-label={t("ops.inotice.noteLabel")} placeholder={t("ops.inotice.notePlaceholder")} maxLength={300}
                      value={notes[r.public_id] ?? ""} onChange={(e) => setNotes({ ...notes, [r.public_id]: e.target.value })} />
                    <button className="btn" disabled={busy === r.public_id} onClick={() => void ack(r.public_id)}>{t("ops.inotice.ack")}</button>
                  </span>
                )}
              </div>
            </div>
          ))}
        </>
      )}
    </Card>
  );
}
