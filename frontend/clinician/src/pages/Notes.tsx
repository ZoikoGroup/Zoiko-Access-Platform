import { useCallback, useEffect, useState } from "react";
import { ApiError, addNoteAddendum, amendNote, createNote, deleteNoteAttachment, downloadNoteAttachment, editNote, getNote, getNotes, getPatients, setNoteGuardianHidden, signNote, uploadNoteAttachment } from "../api";
import type { Diagnosis, Medication, Note, NoteAttachment, PatientRow } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATE: Record<Note["state"], { text: MessageKey; kind: "ok" | "warn" | "info" }> = {
  draft: { text: "clin.note.draft", kind: "warn" },
  signed: { text: "clin.note.signed", kind: "ok" },
  superseded: { text: "clin.note.superseded", kind: "info" },
};
const REASONS: [string, MessageKey][] = [
  ["clarification", "clin.note.clarification"], ["new_information", "clin.note.newInformation"], ["entered_in_error", "clin.note.enteredInError"],
];
const today = () => new Date().toISOString().slice(0, 10);

function Open({ id, onDone }: { id: string; onDone: (openId?: string) => void }) {
  const [note, setNote] = useState<Note | null>(null);
  const [text, setText] = useState("");
  const [dx, setDx] = useState<Diagnosis[]>([]);
  const [meds, setMeds] = useState<Medication[]>([]);
  const [attachments, setAttachments] = useState<NoteAttachment[]>([]);
  const [reason, setReason] = useState("clarification");
  const [addendum, setAddendum] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    getNote(id).then((n) => {
      setNote(n);
      setText(n.body ?? "");
      setDx(n.diagnoses ?? []);
      setMeds(n.medications ?? []);
      setAttachments(n.attachments ?? []);
    }).catch((e: unknown) => setError(e instanceof Error ? e.message : t("clin.note.couldNotOpen")));
  }, [id]);
  async function run(action: () => Promise<Note>, then?: (n: Note) => void) {
    setBusy(true); setError("");
    try { const n = await action(); then ? then(n) : onDone(id); }
    catch (e) { setError(e instanceof ApiError && e.code === "CONFLICT_VERSION" ? t("clin.note.cannotNow") : e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  if (error && !note) return <div className="error" role="alert">{error}</div>;
  if (!note) return <div className="empty">{t("clin.note.opening")}</div>;
  const state = STATE[note.state];
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{t("clin.note.of", { date: note.note_date, n: note.version })} <Pill kind={state.kind}>{t(state.text)}</Pill></b>
        <small>{t("clin.note.writtenBy", { name: note.author_name || t("clin.note.colleague") })}{note.signed_at ? t("clin.note.signedOn", { date: note.signed_at.slice(0, 10) }) : ""}. {t("clin.note.openingWasRecorded")}</small>
        {note.amend_reason && <small>{t("clin.note.correctionOf", { why: note.amend_reason.replace(/_/g, " ") })}</small>}
        {note.state === "superseded" && <small>{t("clin.note.replaced")}</small>}
        {note.erased && <small>{t("clin.note.erased")}</small>}
      </div>
      {note.identity_check_open && (
        <div className="notice" role="status">
          <b>{t("clin.res.holdDuplicate")}</b> {t("clin.note.holdText")}
        </div>
      )}
      {note.state === "draft" && note.mine ? (
        <>
          <label>{t("clin.note.note")}
            <textarea className="field" rows={8} value={text} onChange={(e) => setText(e.target.value)} style={{ width: "100%" }} />
          </label>
          <DiagnosesEditor rows={dx} onChange={setDx} />
          <MedicationsEditor rows={meds} onChange={setMeds} />
          <AttachmentsEditor noteId={id} items={attachments} onChange={setAttachments} disabled={busy} />
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button className="btn ghost" disabled={busy || !text.trim()} onClick={() => void run(() => editNote(id, text, dx, meds))}>{t("clin.note.saveDraft")}</button>
            <button className="btn" disabled={busy || !text.trim()} onClick={() => void run(async () => { await editNote(id, text, dx, meds); return signNote(id); })}>{t("clin.note.sign")}</button>
          </div>
          <small>{t("clin.note.onceSigned")}</small>
        </>
      ) : (
        <>
          <pre style={{ whiteSpace: "pre-wrap", margin: 0, fontFamily: "inherit" }} aria-label={t("clin.note.text")}>{note.body}</pre>
          <DiagnosesList items={note.diagnoses} />
          <MedicationsList items={note.medications} />
          <AttachmentsList noteId={id} items={note.attachments} />
        </>
      )}
      {note.state === "signed" && note.mine && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <label>{t("clin.note.whyCorrect")}{" "}
            <select value={reason} onChange={(e) => setReason(e.target.value)}>
              {REASONS.map(([v, l]) => <option key={v} value={v}>{t(l)}</option>)}
            </select>
          </label>
          <button className="btn ghost" disabled={busy} onClick={() => void run(() => amendNote(id, reason), (n) => onDone(n.id))}>{t("clin.note.startCorrection")}</button>
        </div>
      )}
      {note.addenda && note.addenda.length > 0 && (
        <div role="region" aria-label={t("clin.note.addenda")}>
          <b>{t("clin.note.addenda")}</b>
          {note.addenda.map((a) => (
            <div key={a.id} style={{ marginTop: 6 }}>
              <small>{t("clin.note.added", { date: a.added_at.slice(0, 10) })}</small>
              <pre style={{ whiteSpace: "pre-wrap", margin: 0, fontFamily: "inherit" }}>{a.body}</pre>
            </div>
          ))}
        </div>
      )}
      {note.state === "signed" && note.mine && (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <label>{t("clin.note.addAddendum")}
            <textarea className="field" rows={3} maxLength={5000} value={addendum} onChange={(e) => setAddendum(e.target.value)} style={{ width: "100%" }} />
          </label>
          <div><button className="btn ghost" disabled={busy || !addendum.trim()} onClick={() => void run(async () => { const n = await addNoteAddendum(id, addendum); setAddendum(""); return n; }, (n) => setNote({ ...n, body: note.body }))}>{t("clin.note.addTheAddendum")}</button></div>
        </div>
      )}
      {note.state !== "superseded" && note.mine && (
        <label>
          <input type="checkbox" checked={!!note.guardian_hidden} disabled={busy}
            onChange={(e) => { const hidden = e.target.checked; void run(() => setNoteGuardianHidden(id, hidden), (n) => setNote({ ...note, guardian_hidden: n.guardian_hidden })); }} />{" "}
          {t("clin.note.guardianHide")}
        </label>
      )}
      {error && <div className="error" role="alert">{error}</div>}
      <div><button className="btn ghost" onClick={() => onDone()}>{t("clin.note.close")}</button></div>
    </div>
  );
}

export function Notes() {
  const [patients, setPatients] = useState<PatientRow[] | null>(null);
  const [person, setPerson] = useState("");
  const [notes, setNotes] = useState<Note[] | null>(null);
  const [openId, setOpenId] = useState("");
  const [writing, setWriting] = useState(false);
  const [day, setDay] = useState(today());
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [off, setOff] = useState(false);

  useEffect(() => { getPatients().then(setPatients).catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad"))); }, []);
  const load = useCallback(async (p: string) => {
    if (!p) { setNotes(null); return; }
    try { setNotes(await getNotes(p)); setError(""); setOff(false); }
    catch (e) {
      if (e instanceof ApiError && e.code === "NOT_FOUND") setOff(true);
      else setError(e instanceof ApiError && e.code === "POLICY_DENIED" ? t("clin.note.onlyTreating") : e instanceof Error ? e.message : t("common.couldNotLoad"));
      setNotes(null);
    }
  }, []);
  useEffect(() => { void load(person); }, [person, load]);

  async function start() {
    setBusy(true); setError("");
    try { const n = await createNote(person, day, text); setWriting(false); setText(""); await load(person); setOpenId(n.id); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  return (
    <>
      <div className="hero"><div>
        <h1>{t("clin.nav.notes")}</h1>
        <p>{t("clin.note.lead")}</p>
      </div></div>
      {off && <div className="notice" role="status">{t("clin.note.off")}</div>}
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("clin.colPatient")}>
          <label>{t("clin.colPatient")}{" "}
            <select value={person} onChange={(e) => { setPerson(e.target.value); setOpenId(""); setWriting(false); }}>
              <option value="">{t("clin.rx.choosePatient")}</option>
              {(patients ?? []).map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
            </select>
          </label>
          {person && !off && !writing && <div style={{ marginTop: 8 }}><button className="btn" onClick={() => setWriting(true)}>{t("clin.note.writeNew")}</button></div>}
          {writing && (
            <div style={{ display: "flex", flexDirection: "column", gap: 8, marginTop: 8 }}>
              <label>{t("clin.note.date")} <input className="field" type="date" value={day} max={today()} onChange={(e) => setDay(e.target.value)} /></label>
              <label>{t("clin.note.note")}
                <textarea className="field" rows={8} value={text} onChange={(e) => setText(e.target.value)} style={{ width: "100%" }} />
              </label>
              <div style={{ display: "flex", gap: 8 }}>
                <button className="btn" disabled={busy || !text.trim()} onClick={() => void start()}>{t("clin.note.saveAsDraft")}</button>
                <button className="btn ghost" onClick={() => setWriting(false)}>{t("appts.cancel")}</button>
              </div>
            </div>
          )}
        </Card>
        {person && !off && (
          <Card title={t("clin.note.notes", { n: notes?.length ?? 0 })}>
            {notes === null ? <div className="empty">{t("common.loading")}</div> : notes.length === 0
              ? <div className="empty">{t("clin.note.none")}</div>
              : notes.map((n) => (
                <div className="appt" key={n.id}>
                  <div className="info">
                    <b>{t("clin.note.dateVersion", { date: n.note_date, n: n.version })} <Pill kind={STATE[n.state].kind}>{t(STATE[n.state].text)}</Pill></b>
                    <small>{n.mine ? t("clin.note.byYou") : t("clin.note.writtenBy", { name: n.author_name || t("clin.note.colleague") })}</small>
                  </div>
                  <button className="btn ghost" onClick={() => setOpenId(n.id)}>{t("clin.msg.open")}</button>
                </div>
              ))}
          </Card>
        )}
        {openId && <Card title={t("clin.note.note")}><Open key={openId} id={openId} onDone={(next) => { setOpenId(next ?? ""); void load(person); }} /></Card>}
      </div>
    </>
  );
}


const DX_STATUS: Record<Diagnosis["status"], MessageKey> = { confirmed: "appts.statusConfirmed", provisional: "clin.note.provisional", ruled_out: "clin.note.ruledOut" };

/** The visit's coded diagnoses, as signed (DEV-344). */
export function DiagnosesList({ items }: { items?: Diagnosis[] }) {
  if (!items || items.length === 0) return null;
  return (
    <div role="region" aria-label={t("clin.note.diagnoses")} style={{ marginTop: 6 }}>
      <b>{t("clin.note.diagnoses")}</b>
      <ul style={{ margin: "4px 0" }}>
        {items.map((d) => <li key={d.code}>{d.text} <small>{t("clin.note.dxMeta", { status: t(DX_STATUS[d.status]), code: d.code })}</small></li>)}
      </ul>
    </div>
  );
}

/** Up to 10 coded diagnoses on a draft: a SNOMED CT concept id, its words and a status. */
function DiagnosesEditor({ rows, onChange }: { rows: Diagnosis[]; onChange: (rows: Diagnosis[]) => void }) {
  const set = (i: number, d: Partial<Diagnosis>) => onChange(rows.map((r, n) => (n === i ? { ...r, ...d } : r)));
  return (
    <div role="group" aria-label={t("clin.note.diagnoses")}>
      <b>{t("clin.note.diagnosesOptional")}</b>
      {rows.map((d, i) => (
        <div key={i} style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 4 }}>
          <input className="field" aria-label={t("clin.note.dxCode", { n: i + 1 })} placeholder={t("clin.note.dxCodePh")} value={d.code} maxLength={18} onChange={(e) => set(i, { code: e.target.value.trim() })} style={{ width: 170 }} />
          <input className="field" aria-label={t("clin.note.dxWords", { n: i + 1 })} placeholder={t("clin.note.dxWordsPh")} value={d.text} maxLength={120} onChange={(e) => set(i, { text: e.target.value })} style={{ flex: 1, minWidth: 160 }} />
          <select aria-label={t("clin.note.dxStatus", { n: i + 1 })} value={d.status} onChange={(e) => set(i, { status: e.target.value as Diagnosis["status"] })}>
            <option value="confirmed">{t("appts.statusConfirmed")}</option><option value="provisional">{t("clin.note.provisional")}</option><option value="ruled_out">{t("clin.note.ruledOut")}</option>
          </select>
          <button className="btn ghost" aria-label={t("clin.note.dxRemove", { n: i + 1 })} onClick={() => onChange(rows.filter((_, n) => n !== i))}>×</button>
        </div>
      ))}
      {rows.length < 10 && <div><button className="btn ghost" onClick={() => onChange([...rows, { code: "", text: "", status: "confirmed" }])}>{t("clin.note.dxAdd")}</button></div>}
    </div>
  );
}

const MED_STATUS: Record<Medication["status"], MessageKey> = { active: "clin.note.active", suspended: "clin.note.suspended", stopped: "clin.note.stopped" };

/** The visit's structured active medications, as signed (DEV-375). */
export function MedicationsList({ items }: { items?: Medication[] }) {
  if (!items || items.length === 0) return null;
  return (
    <div role="region" aria-label={t("clin.note.medications")} style={{ marginTop: 6 }}>
      <b>{t("clin.note.activeMeds")}</b>
      <ul style={{ margin: "4px 0" }}>
        {items.map((m, idx) => (
          <li key={m.code || idx}>
            <strong>{m.name}</strong>{m.dose ? ` — ${m.dose}` : ""} <small>{t("clin.note.medMeta", { status: t(MED_STATUS[m.status]), code: m.code })}</small>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Up to 10 structured active medications on a draft: dm+d / SNOMED CT concept id, name, dose, and status. */
function MedicationsEditor({ rows, onChange }: { rows: Medication[]; onChange: (rows: Medication[]) => void }) {
  const set = (i: number, m: Partial<Medication>) => onChange(rows.map((r, n) => (n === i ? { ...r, ...m } : r)));
  return (
    <div role="group" aria-label={t("clin.note.medications")} style={{ marginTop: 8 }}>
      <b>{t("clin.note.activeMedsOptional")}</b>
      {rows.map((m, i) => (
        <div key={i} style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 4 }}>
          <input className="field" aria-label={t("clin.note.medCode", { n: i + 1 })} placeholder={t("clin.note.medCodePh")} value={m.code} maxLength={18} onChange={(e) => set(i, { code: e.target.value.trim() })} style={{ width: 170 }} />
          <input className="field" aria-label={t("clin.note.medName", { n: i + 1 })} placeholder={t("clin.note.medNamePh")} value={m.name} maxLength={120} onChange={(e) => set(i, { name: e.target.value })} style={{ flex: 1, minWidth: 160 }} />
          <input className="field" aria-label={t("clin.note.medDose", { n: i + 1 })} placeholder={t("clin.note.medDosePh")} value={m.dose ?? ""} maxLength={120} onChange={(e) => set(i, { dose: e.target.value })} style={{ width: 200 }} />
          <select aria-label={t("clin.note.medStatus", { n: i + 1 })} value={m.status} onChange={(e) => set(i, { status: e.target.value as Medication["status"] })}>
            <option value="active">{t("clin.note.active")}</option><option value="suspended">{t("clin.note.suspended")}</option><option value="stopped">{t("clin.note.stopped")}</option>
          </select>
          <button className="btn ghost" aria-label={t("clin.note.medRemove", { n: i + 1 })} onClick={() => onChange(rows.filter((_, n) => n !== i))}>×</button>
        </div>
      ))}
      {rows.length < 10 && <div><button className="btn ghost" onClick={() => onChange([...rows, { code: "", name: "", dose: "", status: "active" }])}>{t("clin.note.medAdd")}</button></div>}
    </div>
  );
}

/** The visit's attached documents and images (DEV-376). */
export function AttachmentsList({ noteId, items }: { noteId: string; items?: NoteAttachment[] }) {
  const [err, setErr] = useState("");
  if (!items || items.length === 0) return null;
  return (
    <div role="region" aria-label={t("clin.note.attachments")} style={{ marginTop: 6 }}>
      <b>{t("clin.note.attachments")}</b>
      {err && <div className="error" role="alert" style={{ marginTop: 4 }}>{err}</div>}
      <ul style={{ margin: "4px 0" }}>
        {items.map((a) => (
          <li key={a.id} style={{ margin: "2px 0" }}>
            {a.scan === "clean" ? (
              <button className="btn ghost" onClick={() => void downloadNoteAttachment(noteId, a).catch((e: unknown) => setErr(e instanceof Error ? e.message : t("clin.res.downloadFailed")))}>
                {t("clin.res.download", { name: a.filename })}
              </button>
            ) : (
              <span>{a.filename}: {a.scan === "pending" ? t("clin.res.scanPending") : t("clin.note.virus")}</span>
            )}
            <small> ({t("clin.res.kb", { n: Math.ceil(a.size / 1024) })}). {t("clin.res.openingRecorded")}</small>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Up to 5 document or image attachments on a draft note (DEV-376). */
function AttachmentsEditor({ noteId, items, onChange, disabled }: {
  noteId: string;
  items: NoteAttachment[];
  onChange: (items: NoteAttachment[]) => void;
  disabled?: boolean;
}) {
  const [uploading, setUploading] = useState(false);
  const [err, setErr] = useState("");
  async function onUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true); setErr("");
    try {
      const added = await uploadNoteAttachment(noteId, file);
      onChange([...items, added]);
      e.target.value = "";
    } catch (e) {
      setErr(e instanceof Error ? e.message : t("clin.note.uploadFailed"));
    } finally {
      setUploading(false);
    }
  }
  async function onRemove(attId: string) {
    setErr("");
    try {
      await deleteNoteAttachment(noteId, attId);
      onChange(items.filter((a) => a.id !== attId));
    } catch (e) {
      setErr(e instanceof Error ? e.message : t("clin.note.removeFailed"));
    }
  }
  return (
    <div role="group" aria-label={t("clin.note.attachments")} style={{ marginTop: 8 }}>
      <b>{t("clin.note.attachedOptional")}</b>
      {err && <div className="error" role="alert" style={{ marginTop: 4 }}>{err}</div>}
      {items.map((a) => (
        <div key={a.id} style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 4 }}>
          <span>{a.filename} <small>({t("clin.res.kb", { n: Math.ceil(a.size / 1024) })}, {a.scan === "clean" ? t("clin.note.scannedClean") : a.scan})</small></span>
          <button className="btn ghost" disabled={disabled} onClick={() => void onRemove(a.id)}>{t("clin.note.remove")}</button>
        </div>
      ))}
      {items.length < 5 && (
        <div style={{ marginTop: 6 }}>
          <label className="btn ghost" style={{ cursor: disabled || uploading ? "default" : "pointer" }}>
            {uploading ? t("clin.note.uploading") : t("clin.note.attach")}
            <input type="file" accept=".pdf,image/png,image/jpeg" disabled={disabled || uploading} onChange={(e) => void onUpload(e)} style={{ display: "none" }} />
          </label>
          <small style={{ display: "block", marginTop: 2 }}>{t("clin.note.atMost")}</small>
        </div>
      )}
    </div>
  );
}
