import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import { ApiError, downloadMyNoteAttachment, getMyNote, getMyNotesPage, type MyNote } from "../api";
import { Card, Pill } from "../ui";

const getNoteRows = (p: { notes: MyNote[] }) => p.notes;
const noteKey = (n: MyNote) => n.id;

// Clinical wording: a translation of these entries needs an approved medical translator (DEV-402).
export function MyNotes() {
  const { rows, applyFirst, loadOlder, hasMore, busy, error: moreError } = usePagedList(getMyNotesPage, getNoteRows, noteKey);
  const [open, setOpen] = useState<MyNote | null>(null);
  const [error, setError] = useState("");
  const [off, setOff] = useState(false);
  useEffect(() => {
    getMyNotesPage().then((d) => { applyFirst(d); if (d.enabled === false) setOff(true); }).catch((e: unknown) => {
      if (e instanceof ApiError && e.code === "NOT_FOUND") setOff(true);
      else setError(e instanceof Error ? e.message : t("common.couldNotLoad"));
      applyFirst({ notes: [], next_cursor: null });
    });
  }, [applyFirst]);
  async function show(id: string) {
    setError("");
    try { setOpen(await getMyNote(id)); }
    catch (e) { setError(e instanceof Error ? e.message : t("notes.couldNotOpen")); }
  }
  const medStatus = (s: string) =>
    s === "suspended" ? t("notes.medPaused") : s === "stopped" ? t("notes.medStopped") : t("notes.medActive");
  return (
    <>
      <div className="hero"><div>
        <h1>{t("notes.title")}</h1>
        <p>{t("notes.lead")}</p>
      </div></div>
      {off && <div className="notice" role="status">{t("notes.notAvailable")}</div>}
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("notes.count", { count: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
            ? <div className="empty">{t("notes.none")}</div>
            : rows.map((n) => (
              <div className="appt" key={n.id}>
                <div className="info">
                  <b>{t("notes.visitOn", { date: n.note_date })} {n.corrected && <Pill kind="info">{t("notes.correctedLater")}</Pill>}{n.held === "identity_check" && <Pill kind="warn">{t("notes.onHold")}</Pill>}</b>
                  {n.for_name && <small>{t("notes.about", { name: n.for_name })}</small>}
                  <small>{t("notes.writtenBy", { author: n.author_name || t("notes.yourDoctor"), version: n.version })}{n.amend_reason ? ` (${n.amend_reason.replace(/_/g, " ")})` : ""}</small>
                  {n.held === "identity_check" && (
                    <small>{t("notes.heldExplained")}</small>
                  )}
                </div>
                {n.held !== "identity_check" && (
                  <button className="btn ghost" onClick={() => void show(n.id)}>{t("notes.read")}</button>
                )}
              </div>
            ))}
          <OlderButton hasMore={hasMore} busy={busy} error={moreError} label={t("common.showOlderNotes")} onMore={loadOlder} />
        </Card>
        {open && (
          <Card title={t("notes.visitOn", { date: open.note_date })}>
            <pre style={{ whiteSpace: "pre-wrap", margin: 0, fontFamily: "inherit" }} aria-label={t("notes.textLabel")}>{open.erased ? t("notes.erased") : open.body}</pre>
            {open.diagnoses && open.diagnoses.length > 0 && (
              <div role="region" aria-label={t("notes.diagnoses")} style={{ marginTop: 8 }}>
                <b>{t("notes.recorded")}</b>
                <ul style={{ margin: "4px 0" }}>
                  {open.diagnoses.map((d) => <li key={d.code}>{d.text}{d.status === "provisional" ? ` ${t("notes.provisional")}` : d.status === "ruled_out" ? ` ${t("notes.ruledOut")}` : ""}</li>)}
                </ul>
              </div>
            )}
            {open.medications && open.medications.length > 0 && (
              <div role="region" aria-label={t("notes.medications")} style={{ marginTop: 8 }}>
                <b>{t("notes.activeMeds")}</b>
                <ul style={{ margin: "4px 0" }}>
                  {open.medications.map((m, idx) => (
                    <li key={m.code || idx}>
                      <strong>{m.name}</strong>{m.dose ? ` — ${m.dose}` : ""} <small>{medStatus(m.status)}</small>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {open.attachments && open.attachments.length > 0 && (
              <div role="region" aria-label={t("notes.attachments")} style={{ marginTop: 8 }}>
                <b>{t("notes.attached")}</b>
                <ul style={{ margin: "4px 0" }}>
                  {open.attachments.map((a) => (
                    <li key={a.id} style={{ margin: "2px 0" }}>
                      <button className="btn ghost" onClick={() => void downloadMyNoteAttachment(open.id, a).catch((e: unknown) => setError(e instanceof Error ? e.message : t("notes.downloadFailed")))}>
                        {t("notes.download", { file: a.filename })}
                      </button>
                      <small> ({Math.ceil(a.size / 1024)} KB)</small>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {open.addenda && open.addenda.length > 0 && (
              <div role="region" aria-label={t("notes.addenda")} style={{ marginTop: 8 }}>
                <b>{t("notes.addedLater")}</b>
                {open.addenda.map((a) => (
                  <div key={a.id} style={{ marginTop: 6 }}>
                    <small>{a.added_at.slice(0, 10)}</small>
                    <pre style={{ whiteSpace: "pre-wrap", margin: 0, fontFamily: "inherit" }}>{a.body}</pre>
                  </div>
                ))}
              </div>
            )}
            <small style={{ display: "block", marginTop: 8 }}>{t("notes.logged")}</small>
            <div style={{ marginTop: 8 }}><button className="btn ghost" onClick={() => setOpen(null)}>{t("notes.close")}</button></div>
          </Card>
        )}
      </div>
    </>
  );
}
