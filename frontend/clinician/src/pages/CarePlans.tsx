import { useCallback, useEffect, useState } from "react";
import { addCareTask, changeGoals, createCarePlan, getCarePlans, getPatients, setCareTask, type CarePlan, type CarePlansData } from "../api";
import type { PatientRow } from "../types";
import { Card, Pill } from "../ui";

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
    try { setData(await getCarePlans(person)); setError(""); } catch (e) { setError(e instanceof Error ? e.message : "Could not load"); }
  }, [person]);
  useEffect(() => { void load(); }, [load]);
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) {
      const code = (e as { code?: string; fields?: string[] }).code;
      setError(code === "CONFLICT_VERSION" ? "Someone changed this plan meanwhile: it has been reloaded."
        : code === "POLICY_DENIED" ? "Only a doctor treating this patient may change the goals."
        : code === "VALIDATION_FAILED" ? "Check the form: a title (3 to 120 characters), one goal per line (3 to 300 characters each)."
        : e instanceof Error ? e.message : "That did not work");
      await load();
    } finally { setBusy(false); }
  }
  const lines = (text: string) => text.split("\n").map((l) => l.trim()).filter(Boolean);
  const blankTask = { title: "", owner_kind: "patient", owner: "", due_on: "" };
  return (
    <>
      <div className="hero"><div>
        <h1>Care plans</h1>
        <p>Goals for a patient's ongoing care and the tasks that get them there, each with an owner and a due date. Overdue tasks show on the clinic's Dashboard. The patient sees their plan as you wrote it and can tick off their own tasks.</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title="Patient">
          <label>Patient
            <select value={person} onChange={(e) => setPerson(e.target.value)}>
              <option value="">Choose…</option>
              {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
            </select>
          </label>
        </Card>
        {person && (
          <Card title="Start a care plan">
            <form className="add-form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await createCarePlan(person, newPlan.title, lines(newPlan.goals)); setNewPlan({ title: "", goals: "" }); }); }}>
              <label>Title<input required maxLength={120} value={newPlan.title} onChange={(e) => setNewPlan({ ...newPlan, title: e.target.value })} /></label>
              <label>Goals (one per line)<textarea className="field" rows={3} required value={newPlan.goals} onChange={(e) => setNewPlan({ ...newPlan, goals: e.target.value })} /></label>
              <div><button className="btn" type="submit" disabled={busy}>Start the plan</button></div>
            </form>
          </Card>
        )}
        {(data?.plans ?? []).map((p: CarePlan) => {
          const t = task[p.id] ?? blankTask;
          return (
            <Card key={p.id} title={<>{p.title} <Pill kind={p.status === "active" ? "ok" : "info"}>{p.status === "active" ? `version ${p.version}` : "closed"}</Pill></>}
              sub={`Last changed by ${p.changed_by_name || "a doctor"}.`}>
              {editing[p.id] === undefined ? (
                <>
                  <ul>{p.goals.map((g, i) => <li key={i}>{g}</li>)}</ul>
                  {p.status === "active" && <button className="btn ghost" onClick={() => setEditing({ ...editing, [p.id]: p.goals.join("\n") })}>Change the goals</button>}
                </>
              ) : (
                <div className="add-form">
                  <label>Goals (one per line)<textarea className="field" rows={4} value={editing[p.id]} onChange={(e) => setEditing({ ...editing, [p.id]: e.target.value })} /></label>
                  <div className="row">
                    <button className="btn" disabled={busy} onClick={() => void run(async () => { await changeGoals(p.id, lines(editing[p.id]), p.version); const next = { ...editing }; delete next[p.id]; setEditing(next); })}>Save as version {p.version + 1}</button>
                    <button className="btn ghost" onClick={() => { const next = { ...editing }; delete next[p.id]; setEditing(next); }}>Cancel</button>
                  </div>
                </div>
              )}
              <b>Tasks</b>
              {p.tasks.length === 0 ? <div className="empty">No tasks yet.</div> : p.tasks.map((k) => (
                <div key={k.id} className="appt">
                  <div className="info">
                    <b>{k.title} <Pill kind={k.status === "done" ? "ok" : k.overdue ? "bad" : k.status === "cancelled" ? "info" : "warn"}>{k.status === "open" ? (k.overdue ? "overdue" : "to do") : k.status === "done" ? "done" : "not needed"}</Pill></b>
                    <small>Owner: {k.owner_kind === "patient" ? "the patient" : k.owner_name || "clinic staff"}{k.due_on ? ` · due ${k.due_on}` : ""}</small>
                  </div>
                  {k.status === "open" && (
                    <div className="row">
                      <button className="btn ghost" disabled={busy} onClick={() => void run(() => setCareTask(k.id, "done"))}>Done</button>
                      <button className="btn ghost" disabled={busy} onClick={() => void run(() => setCareTask(k.id, "cancelled"))}>Not needed</button>
                    </div>
                  )}
                </div>
              ))}
              {p.status === "active" && (
                <form className="form-row" onSubmit={(e) => { e.preventDefault(); void run(async () => { await addCareTask(p.id, t); setTask({ ...task, [p.id]: blankTask }); }); }}>
                  <input aria-label="Task" placeholder="New task" required maxLength={160} value={t.title} onChange={(e) => setTask({ ...task, [p.id]: { ...t, title: e.target.value } })} />
                  <select aria-label="Owner" value={t.owner_kind === "patient" ? "patient" : t.owner} onChange={(e) => setTask({ ...task, [p.id]: e.target.value === "patient" ? { ...t, owner_kind: "patient", owner: "" } : { ...t, owner_kind: "staff", owner: e.target.value } })}>
                    <option value="patient">The patient</option>
                    {(data?.staff ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                  </select>
                  <input aria-label="Due" type="date" value={t.due_on} onChange={(e) => setTask({ ...task, [p.id]: { ...t, due_on: e.target.value } })} />
                  <button className="btn" type="submit" disabled={busy}>Add task</button>
                </form>
              )}
              {(p.earlier ?? []).length > 0 && (
                <details><summary>Earlier versions ({p.earlier?.length})</summary>
                  {p.earlier?.map((v) => <div key={v.version}><small>Version {v.version}:</small><ul>{v.goals.map((g, i) => <li key={i}>{g}</li>)}</ul></div>)}
                </details>
              )}
            </Card>
          );
        })}
      </div>
    </>
  );
}
