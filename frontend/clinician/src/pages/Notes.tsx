import { useCallback, useEffect, useState } from "react";
import type { NoteStart } from "./Schedule";
import { ApiError, addNoteAddendum, amendNote, createNote, deleteNoteAttachment, downloadNoteAttachment, editNote, getNote, getNotes, getPatients, getServices, setNoteGuardianHidden, signNote, uploadNoteAttachment } from "../api";
import type { Diagnosis, Medication, Note, NoteAttachment, PatientRow, ServiceOption } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import { VITAL_FIELDS, VitalsList, type Vitals } from "@shared/Vitals";
import { FollowUpBox, type FollowUp } from "@shared/FollowUp";
import { Episode } from "./Episode";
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
  const [vitals, setVitals] = useState<VitalsForm>({});
  const [followUp, setFollowUp] = useState<FollowUp>({});
  const [episode, setEpisode] = useState(false);       // DEV-814: the whole story of this problem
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
      setVitals(toForm(n.vitals));
      setFollowUp(n.follow_up ?? {});
      setAttachments(n.attachments ?? []);
    }).catch((e: unknown) => setError(e instanceof Error ? e.message : t("clin.note.couldNotOpen")));
  }, [id]);
  async function run(action: () => Promise<Note>, then?: (n: Note) => void) {
    setBusy(true); setError("");
    try { const n = await action(); then ? then(n) : onDone(id); }
    catch (e) { setError(e instanceof ApiError && e.code === "CONFLICT_VERSION" ? t("clin.note.cannotNow") : e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  /** Save, saying plainly when the check-in readings were refused (the server answers VALIDATION_FAILED, field "vitals"). */
  function save(action: () => Promise<Note>) {
    return run(async () => {
      try { return await action(); }
      catch (e) {
        if (e instanceof ApiError && e.code === "VALIDATION_FAILED" && e.fields.includes("vitals")) throw new Error(t("vitals.bad"));
        if (e instanceof ApiError && e.code === "VALIDATION_FAILED" && e.fields.includes("follow_up")) throw new Error(t("followUp.bad"));
        throw e;
      }
    });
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
        {note.follows_up && (
          <small>{t("clin.note.followsUpOf", { date: note.follows_up_date ?? "" })}{" "}
            <button className="btn ghost" onClick={() => onDone(note.follows_up ?? undefined)}>{t("clin.note.openEarlier")}</button></small>
        )}
        {(note.followed_up_by ?? []).map((x) => (
          <small key={x.id}>{t("clin.note.followedUpOn", { date: x.note_date })}{" "}
            <button className="btn ghost" onClick={() => onDone(x.id)}>{t("clin.msg.open")}</button></small>
        ))}
        <small><button className="btn ghost" aria-expanded={episode} onClick={() => setEpisode(!episode)}>
          {episode ? t("clin.ep.hide") : t("clin.ep.show")}</button></small>
      </div>
      {episode && <Episode noteId={note.id} person={note.person} onOpen={(nid) => onDone(nid)} />}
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
          <VitalsEditor form={vitals} onChange={setVitals} />
          <FollowUpEditor value={followUp} organization={note.organization} onChange={setFollowUp} />
          <DiagnosesEditor rows={dx} onChange={setDx} />
          <MedicationsEditor rows={meds} onChange={setMeds} />
          <AttachmentsEditor noteId={id} items={attachments} onChange={setAttachments} disabled={busy} />
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button className="btn ghost" disabled={busy || !text.trim()} onClick={() => void save(() => editNote(id, text, dx, meds, fromForm(vitals), followUpOut(followUp)))}>{t("clin.note.saveDraft")}</button>
            <button className="btn" disabled={busy || !text.trim()} onClick={() => void save(async () => { await editNote(id, text, dx, meds, fromForm(vitals), followUpOut(followUp)); return signNote(id); })}>{t("clin.note.sign")}</button>
          </div>
          <small>{t("clin.note.onceSigned")}</small>
        </>
      ) : (
        <>
          <pre style={{ whiteSpace: "pre-wrap", margin: 0, fontFamily: "inherit" }} aria-label={t("clin.note.text")}>{note.body}</pre>
          <VitalsList vitals={note.vitals} />
          <FollowUpBox followUp={note.follow_up} />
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

export function Notes({ start: begin }: { start?: NoteStart } = {}) {
  const [patients, setPatients] = useState<PatientRow[] | null>(null);
  const [person, setPerson] = useState(begin?.person ?? "");
  const [notes, setNotes] = useState<Note[] | null>(null);
  const [openId, setOpenId] = useState("");
  const [rev, setRev] = useState(0);   // reopens the same note fresh after a step on it
  const [writing, setWriting] = useState(!!begin);   // DEV-816: opened from a schedule booking
  const [day, setDay] = useState(begin?.day ?? today());
  const [text, setText] = useState("");
  const [followsUp, setFollowsUp] = useState(begin?.followsUp ?? "");  // DEV-813: the earlier visit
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
  // A follow-up booking names the earlier visit; keep it only while it is one the doctor can pick.
  useEffect(() => {
    if (notes && followsUp && !notes.some((n) => n.id === followsUp && n.state === "signed" && n.note_date <= day)) setFollowsUp("");
  }, [notes, followsUp, day]);

  async function start() {
    setBusy(true); setError("");
    try { const n = await createNote(person, day, text, undefined, undefined, followsUp || undefined); setWriting(false); setText(""); setFollowsUp(""); await load(person); setOpenId(n.id); }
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
              {(notes ?? []).some((n) => n.state === "signed" && n.note_date <= day) && (
                <label>{t("clin.note.followsUp")}{" "}
                  <select value={followsUp} onChange={(e) => setFollowsUp(e.target.value)}>
                    <option value="">{t("clin.note.firstVisit")}</option>
                    {(notes ?? []).filter((n) => n.state === "signed" && n.note_date <= day).map((n) => (
                      <option key={n.id} value={n.id}>{t(n.has_follow_up ? "clin.note.visitAsked" : "clin.note.visitOn", { date: n.note_date })}</option>
                    ))}
                  </select>
                </label>
              )}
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
                  <button className="btn ghost" onClick={() => { setOpenId(n.id); setRev((r) => r + 1); }}>{t("clin.msg.open")}</button>
                </div>
              ))}
          </Card>
        )}
        {openId && <Card title={t("clin.note.note")}><Open key={`${openId}:${rev}`} id={openId} onDone={(next) => { setOpenId(next ?? ""); setRev((r) => r + 1); void load(person); }} /></Card>}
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

/** What is sent: only the parts the server keeps ({} takes the follow-up off). */
const followUpOut = (f: FollowUp): FollowUp =>
  f.in_days ? { in_days: f.in_days, ...(f.service ? { service: f.service } : {}), ...(f.reason?.trim() ? { reason: f.reason.trim() } : {}) } : {};

const FOLLOW_UP_DAYS = [3, 7, 14, 28, 42, 90];

/** The doctor's follow-up (DEV-808): come back in N days, for one of this clinic's services, why. */
function FollowUpEditor({ value, organization, onChange }: { value: FollowUp; organization?: string; onChange: (f: FollowUp) => void }) {
  const [services, setServices] = useState<ServiceOption[]>([]);
  useEffect(() => {
    getServices().then((all) => setServices(all.filter((s) => !organization || s.organization.id === organization))).catch(() => setServices([]));
  }, [organization]);
  const days = value.in_days ? [...new Set([...FOLLOW_UP_DAYS, value.in_days])].sort((a, b) => a - b) : FOLLOW_UP_DAYS;
  return (
    <div role="group" aria-label={t("followUp.title")} style={{ marginTop: 8 }}>
      <b>{t("followUp.titleOptional")}</b>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", marginTop: 4 }}>
        <label>{t("followUp.days")}{" "}
          <select value={value.in_days ?? ""} onChange={(e) => onChange({ ...value, in_days: e.target.value ? Number(e.target.value) : undefined })}>
            <option value="">{t("followUp.none")}</option>
            {days.map((n) => <option key={n} value={n}>{t("followUp.nDays", { n })}</option>)}
          </select>
        </label>
        {!!value.in_days && (
          <label>{t("followUp.service")}{" "}
            <select value={value.service ?? ""} onChange={(e) => onChange({ ...value, service: e.target.value || undefined })}>
              <option value="">{t("followUp.anyService")}</option>
              {services.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
          </label>
        )}
      </div>
      {!!value.in_days && (
        <label style={{ display: "block", marginTop: 4 }}>{t("followUp.reason")}
          <input className="field" maxLength={200} placeholder={t("followUp.reasonPh")} value={value.reason ?? ""} onChange={(e) => onChange({ ...value, reason: e.target.value })} style={{ width: "100%" }} />
        </label>
      )}
    </div>
  );
}

type VitalsForm = Partial<Record<keyof Vitals, string>>;
const toForm = (v?: Vitals): VitalsForm =>
  Object.fromEntries(Object.entries(v ?? {}).map(([k, x]) => [k, String(x)])) as VitalsForm;
/** The form as the API wants it: numbers, and empty boxes left out. A box that is not a number is
 *  sent as-is so the server refuses it instead of it being dropped silently. */
function fromForm(f: VitalsForm): Vitals {
  const out: Record<string, string | number> = {};
  for (const [k, raw] of Object.entries(f)) {
    const x = (raw ?? "").trim();
    if (!x) continue;
    out[k] = k === "complaint" ? x : Number.isFinite(Number(x)) ? Number(x) : x;
  }
  return out as Vitals;
}

/** The visit's check-in (DEV-805): the main complaint and the readings taken at the start. */
function VitalsEditor({ form, onChange }: { form: VitalsForm; onChange: (f: VitalsForm) => void }) {
  const set = (k: keyof Vitals, v: string) => onChange({ ...form, [k]: v });
  const num = (k: keyof Vitals, label: string, unit: string, width = 90) => (
    <label key={k} style={{ display: "flex", flexDirection: "column", fontSize: 13 }}>{label} ({unit})
      <input className="field" inputMode="decimal" value={form[k] ?? ""} onChange={(e) => set(k, e.target.value)} style={{ width }} />
    </label>
  );
  return (
    <div role="group" aria-label={t("vitals.title")} style={{ marginTop: 8 }}>
      <b>{t("vitals.titleOptional")}</b>
      <label style={{ display: "block", marginTop: 4 }}>{t("vitals.complaint")}
        <textarea className="field" rows={2} maxLength={300} placeholder={t("vitals.complaintPh")} value={form.complaint ?? ""} onChange={(e) => set("complaint", e.target.value)} style={{ width: "100%" }} />
      </label>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginTop: 4, alignItems: "flex-end" }}>
        {num("temperature_c", t("vitals.temperature"), "°C")}
        {num("systolic", t("vitals.systolic"), "mmHg", 120)}
        {num("diastolic", t("vitals.diastolic"), "mmHg", 120)}
        {VITAL_FIELDS.slice(1).map(([k, label, unit]) => num(k, t(label), unit))}
      </div>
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
