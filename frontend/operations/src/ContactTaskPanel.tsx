import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getContactTask, openContactLetter, recordContactTask, type ContactTask } from "./api";
import { Card } from "./ui";

/** A "contact this patient another way" task (GHE-16 TC39): who, why, how they need to be
 *  contacted, and a form to record what was done. "Couldn't reach them" keeps it open. DEV-867:
 *  a printable letter (large print or easy read as needed), and braille or an interpreter flagged
 *  for a person to arrange. */
export function ContactTaskPanel({ id, onClose, onDone }: { id: string; onClose: () => void; onDone: () => void }) {
  const [task, setTask] = useState<ContactTask | null>(null);
  const [outcomes, setOutcomes] = useState<string[]>([]);
  const [outcome, setOutcome] = useState("reached");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    getContactTask(id)
      .then((r) => { if (live) { setTask(r.task); setOutcomes(r.outcomes); } })
      .catch(() => { if (live) setError(t("ops.contactTask.couldNotLoad")); });
    return () => { live = false; };
  }, [id]);

  const noteNeeded = outcome === "not_reached" && note.trim().length < 3;

  async function printLetter() {
    setError("");
    try { await openContactLetter(id); }
    catch (err) { setError(err instanceof Error ? err.message : t("ops.contactTask.letterFailed")); }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      const r = await recordContactTask(id, { outcome, note });
      setTask({ ...(task as ContactTask), ...r.task });
      setNote("");
      onDone();
    } catch (err) { setError(err instanceof Error ? err.message : t("ops.contactTask.couldNotLoad")); }
    finally { setBusy(false); }
  }

  const wayKey = (w: string) => `contactNeeds.way.${w}` as MessageKey;
  const needKey = (n: string) => `contactNeeds.need.${n}` as MessageKey;
  return (
    <Card title={t("ops.contactTask.title")} sub={t("ops.contactTask.sub")}
      action={<button className="btn ghost" onClick={onClose}>{t("ops.appts.close")}</button>}>
      {error && <div className="error" role="alert">{error}</div>}
      {!task ? (!error && <div className="empty">{t("common.loading")}</div>) : (
        <>
          <p><b>{t("ops.contactTask.patient")}:</b> {task.name || task.person}</p>
          <p><b>{t("ops.contactTask.phone")}:</b> {task.phone ? <span className="mono">{task.phone}</span> : t("ops.contactTask.noPhone")}</p>
          <p><b>{t("ops.contactTask.what")}:</b> {t(`ops.contactTask.kind.${task.notice_kind}` as MessageKey)}</p>
          <p><b>{t("ops.contactTask.why")}:</b> {t(`ops.contactTask.reason.${task.reason}` as MessageKey)}</p>
          <p>{t("ops.contactTask.wayLine", { way: t(wayKey(task.needs.preferred_way)) })}
            {task.needs.needs.length > 0 && <><br />{t("ops.contactTask.needsLine", { needs: task.needs.needs.map((n) => t(needKey(n))).join(", ") })}</>}
            {task.needs.note && <><br /><i>{task.needs.note}</i></>}</p>
          {(task.arrange ?? []).length > 0 && (
            <div className="notice" role="note">
              <b>{t("ops.contactTask.arrangeTitle")}</b>
              <ul>
                {(task.arrange ?? []).map((n) => (
                  <li key={n}>{n === "braille" ? t("ops.contactTask.arrange.braille")
                    : task.needs.language ? t("ops.contactTask.arrange.interpreterIn", { need: t(needKey(n)), language: task.needs.language })
                    : t("ops.contactTask.arrange.interpreter", { need: t(needKey(n)) })}</li>
                ))}
              </ul>
            </div>
          )}
          <p><button className="btn ghost" type="button" onClick={() => void printLetter()}>{t("ops.contactTask.printLetter")}</button>{" "}
            <small className="muted">{t("ops.contactTask.printLetterHint")}</small></p>
          {task.outcome === "not_reached" && task.note && <p className="muted">{t("ops.contactTask.lastTry", { note: task.note })}</p>}
          {task.status === "open" ? (
            <form className="profile-form" onSubmit={(e) => void submit(e)}>
              <label>{t("ops.contactTask.outcome")}
                <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
                  {outcomes.map((o) => <option key={o} value={o}>{t(`ops.contactTask.outcome.${o}` as MessageKey)}</option>)}
                </select>
              </label>
              <label>{t("ops.contactTask.note")}
                <input value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} />
              </label>
              {noteNeeded && <small>{t("ops.contactTask.noteNeeded")}</small>}
              <div><button className="btn" type="submit" disabled={busy || noteNeeded}>{t("ops.contactTask.save")}</button></div>
            </form>
          ) : (
            <div className="success" role="status">{t(`ops.contactTask.outcome.${task.outcome}` as MessageKey)}</div>
          )}
        </>
      )}
    </Card>
  );
}
