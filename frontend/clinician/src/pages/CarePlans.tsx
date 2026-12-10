import { useCallback, useEffect, useState } from "react";
import { addCareTask, assignCareTask, changeGoals, createCarePlan, getCarePlans, getPatients, setCareTask, type CarePlan, type CarePlansData } from "../api";
import type { PatientRow } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";

const unowned = (k: CarePlan["tasks"][number]) => k.status === "open" && k.owner_kind === "staff" && !k.owner;

/** Care plans: goals you set for a patient and tasks someone owns (DEV-386). Only a doctor with a care
 *  link changes the goals; every change is a new version and the earlier one is kept. */
export function CarePlans() {
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [person, setPerson] = useState("");
  const [data, setData] = useState<CarePlansData | null>(null);
  const [newPlan, setNewPlan] = useState({ title: "", goals: "" });
  const [editing, setEditing] = useState<Record<string, string>>({});
  const [task, setTask] = useState<Record<string, { title: string; owner_kind: string; owner: string; due_on: string }>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { getPatients().then(setPatients).catch(() => undefined); }, []);
  const load = useCallback(async () => {
    if (!person) { setData(null); return; }
    try { setData(await getCarePlans(person)); setError(""); } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [person]);
  useEffect(() => { void load(); }, [load]);
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) {
      const code = (e as { code?: string; fields?: string[] }).code;
      setError(code === "CONFLICT_VERSION" ? t("clin.plan.conflict")
        : code === "POLICY_DENIED" ? t("clin.plan.notTreating")
        : code === "VALIDATION_FAILED" ? t("clin.plan.checkForm")
        : e instanceof Error ? e.message : t("common.didNotWork"));
      await load();
    } finally { setBusy(false); }
  }
  const lines = (text: string) => text.split("\n").map((l) => l.trim()).filter(Boolean);
  const blankTask = { title: "", owner_kind: "patient", owner: "", due_on: "" };
  return (
    <>
      <div className="hero"><div>
        <h1>{t("clin.plan.title")}</h1>
        <p>{t("clin.plan.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("clin.plan.patient")}>
          <label>{t("clin.plan.patient")}
            <select value={person} onChange={(e) => setPerson(e.target.value)}>
              <option value="">{t("clin.plan.choose")}</option>
              {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
            </select>
          </label>
        </Card>
        {person && (
          <Card title={t("clin.plan.start")}>
            <form className="add-form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await createCarePlan(person, newPlan.title, lines(newPlan.goals)); setNewPlan({ title: "", goals: "" }); }); }}>
              <label>{t("clin.plan.titleField")}<input required maxLength={120} value={newPlan.title} onChange={(e) => setNewPlan({ ...newPlan, title: e.target.value })} /></label>
              <label>{t("clin.plan.goals")}<textarea className="field" rows={3} required value={newPlan.goals} onChange={(e) => setNewPlan({ ...newPlan, goals: e.target.value })} /></label>
              <div><button className="btn" type="submit" disabled={busy}>{t("clin.plan.startButton")}</button></div>
            </form>
          </Card>
        )}
        {(data?.plans ?? []).map((p: CarePlan) => {
          const draft = task[p.id] ?? blankTask;
          return (
            <Card key={p.id} title={<>{p.title} <Pill kind={p.status === "active" ? "ok" : "info"}>{p.status === "active" ? t("clin.plan.version", { n: p.version }) : t("clin.plan.closed")}</Pill></>}
              sub={t("clin.plan.lastChanged", { who: p.changed_by_name || t("clin.plan.aDoctor") })}>
              {editing[p.id] === undefined ? (
                <>
                  <ul>{p.goals.map((g, i) => <li key={i}>{g}</li>)}</ul>
                  {p.status === "active" && <button className="btn ghost" onClick={() => setEditing({ ...editing, [p.id]: p.goals.join("\n") })}>{t("clin.plan.changeGoals")}</button>}
                </>
              ) : (
                <div className="add-form">
                  <label>{t("clin.plan.goals")}<textarea className="field" rows={4} value={editing[p.id]} onChange={(e) => setEditing({ ...editing, [p.id]: e.target.value })} /></label>
                  <div className="row">
                    <button className="btn" disabled={busy} onClick={() => void run(async () => { await changeGoals(p.id, lines(editing[p.id]), p.version); const next = { ...editing }; delete next[p.id]; setEditing(next); })}>{t("clin.plan.saveAs", { n: p.version + 1 })}</button>
                    <button className="btn ghost" onClick={() => { const next = { ...editing }; delete next[p.id]; setEditing(next); }}>{t("clin.plan.cancel")}</button>
                  </div>
                </div>
              )}
              <b>{t("clin.plan.tasks")}</b>
              {p.tasks.length === 0 ? <div className="empty">{t("clin.plan.noTasks")}</div> : p.tasks.map((k) => (
                <div key={k.id} className="appt">
                  <div className="info">
                    <b>{k.title} <Pill kind={k.status === "done" ? "ok" : k.overdue ? "bad" : k.status === "cancelled" ? "info" : "warn"}>{k.status === "open" ? (k.overdue ? t("clin.plan.overdue") : t("clin.plan.toDo")) : k.status === "done" ? t("clin.plan.done") : t("clin.plan.notNeededPill")}</Pill></b>
                    <small>{unowned(k) ? <Pill kind="bad">{t("clin.plan.needsOwner")}</Pill> : t("clin.plan.owner", { who: k.owner_kind === "patient" ? t("clin.plan.thePatient") : k.owner_name || t("clin.plan.clinicStaff") })}{k.due_on ? ` · ${t("clin.plan.due", { date: k.due_on })}` : ""}</small>
                  </div>
                  {k.status === "open" && (
                    <div className="row">
                      {unowned(k) && (
                        <select aria-label={t("clin.plan.giveTo")} value="" disabled={busy}
                          onChange={(e) => { const owner = e.target.value; if (owner) void run(() => assignCareTask(k.id, owner)); }}>
                          <option value="">{t("clin.plan.giveTo")}</option>
                          {(data?.staff ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                        </select>
                      )}
                      <button className="btn ghost" disabled={busy} onClick={() => void run(() => setCareTask(k.id, "done"))}>{t("clin.plan.doneButton")}</button>
                      <button className="btn ghost" disabled={busy} onClick={() => void run(() => setCareTask(k.id, "cancelled"))}>{t("clin.plan.notNeeded")}</button>
                    </div>
                  )}
                </div>
              ))}
              {p.status === "active" && (
                <form className="form-row" onSubmit={(e) => { e.preventDefault(); void run(async () => { await addCareTask(p.id, draft); setTask({ ...task, [p.id]: blankTask }); }); }}>
                  <input aria-label={t("clin.plan.task")} placeholder={t("clin.plan.newTask")} required maxLength={160} value={draft.title} onChange={(e) => setTask({ ...task, [p.id]: { ...draft, title: e.target.value } })} />
                  <select aria-label={t("clin.plan.ownerLabel")} value={draft.owner_kind === "patient" ? "patient" : draft.owner} onChange={(e) => setTask({ ...task, [p.id]: e.target.value === "patient" ? { ...draft, owner_kind: "patient", owner: "" } : { ...draft, owner_kind: "staff", owner: e.target.value } })}>
                    <option value="patient">{t("clin.plan.thePatientOption")}</option>
                    {(data?.staff ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                  </select>
                  <input aria-label={t("clin.plan.dueLabel")} type="date" value={draft.due_on} onChange={(e) => setTask({ ...task, [p.id]: { ...draft, due_on: e.target.value } })} />
                  <button className="btn" type="submit" disabled={busy}>{t("clin.plan.addTask")}</button>
                </form>
              )}
              {(p.earlier ?? []).length > 0 && (
                <details><summary>{t("clin.plan.earlier", { n: p.earlier?.length ?? 0 })}</summary>
                  {p.earlier?.map((v) => <div key={v.version}><small>{t("clin.plan.versionN", { n: v.version })}</small><ul>{v.goals.map((g, i) => <li key={i}>{g}</li>)}</ul></div>)}
                </details>
              )}
            </Card>
          );
        })}
      </div>
    </>
  );
}
