import { useState } from "react";
import { t } from "@shared/i18n";
import { recordFollowUp, type IncidentRow } from "../api";
import { Pill } from "../ui";

const STACK = { display: "flex", flexDirection: "column", alignItems: "stretch", gap: 8, alignSelf: "stretch", minWidth: 0 } as const;

/** The follow-up a closed safety or serious incident still owes (DEV-593). */
export function IncidentFollowUp({ r, canAssess, onDone, onError }: {
  r: IncidentRow; canAssess: boolean; onDone: () => Promise<void>; onError: (e: unknown) => void;
}) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  if (!r.followup_due_on) return null;
  async function save() {
    setBusy(true);
    try { await recordFollowUp(r.id, note); setNote(""); await onDone(); }
    catch (e) { onError(e); }
    finally { setBusy(false); }
  }
  return (
    <div style={STACK}>
      <span className="sub">{r.followup_at
        ? t("plat.follow.followUpDone", { who: r.followup_by, note: r.followup_note })
        : <Pill kind="warn">{t("plat.follow.followUpBy", { date: r.followup_due_on })}</Pill>}</span>
      {!r.followup_at && canAssess && (
        <span className="form-row">
          <input aria-label={t("plat.follow.followUpFor", { title: r.title })} placeholder={t("plat.follow.followUpWhat")} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
          <button className="btn" disabled={busy || note.trim().length < 10} onClick={() => void save()}>{t("plat.follow.recordFollowUp")}</button>
        </span>
      )}
    </div>
  );
}
