import { useCallback, useEffect, useState } from "react";
import { getPartners, getPatients, getPrescriptions, prescriptionStep, recordPrescription, type PartnerChoice, type Prescription } from "../api";
import type { PatientRow } from "../types";
import { Card, Pill, type PillKind } from "../ui";

const DISPENSED: Record<string, { text: string; kind: PillKind }> = {
  dispensed: { text: "Dispensed", kind: "ok" },
  partly_dispensed: { text: "Partly dispensed", kind: "warn" },
  not_dispensed: { text: "Not dispensed", kind: "bad" },
};

/** Prescriptions you issued in your own system, sent to a pharmacy, and what it says it dispensed
 *  (DEV-385). Zoiko never prescribes, substitutes or dispenses. */
export function Medicines() {
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [person, setPerson] = useState("");
  const [rows, setRows] = useState<Prescription[] | null>(null);
  const [pharmacies, setPharmacies] = useState<PartnerChoice[]>([]);
  const [to, setTo] = useState<Record<string, string>>({});
  const [form, setForm] = useState({ medicine: "", code: "", dose: "", quantity: "", source_ref: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    getPatients().then(setPatients).catch(() => undefined);
    getPartners().then(setPharmacies).catch(() => undefined);
  }, []);
  const load = useCallback(async () => {
    if (!person) { setRows(null); return; }
    try { setRows(await getPrescriptions(person)); setError(""); } catch (e) { setError(e instanceof Error ? e.message : "Could not load"); }
  }, [person]);
  useEffect(() => { void load(); }, [load]);
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "POLICY_DENIED" ? "You can only do this for a patient you are treating."
        : code === "JURISDICTION_INACTIVE" ? "Sending to a pharmacy is not switched on in this country."
        : code === "VALIDATION_FAILED" ? "Check the medicine, dose (2 to 300 characters), quantity and your system's reference."
        : e instanceof Error ? e.message : "That did not work");
    } finally { setBusy(false); }
  }
  async function add(e: React.FormEvent) {
    e.preventDefault();
    await run(async () => { await recordPrescription(person, form); setForm({ medicine: "", code: "", dose: "", quantity: "", source_ref: "" }); });
  }
  const reconciled = (rows ?? []).filter((r) => r.fulfilment && r.fulfilment !== "dispensed");
  return (
    <>
      <div className="hero"><div>
        <h1>Medicines</h1>
        <p>Record a prescription you issued in your own clinical system and send it to a pharmacy. The pharmacy says itself whether it dispensed it; Zoiko never prescribes, substitutes or dispenses. The patient sees the medicine and where it went, never the dose text.</p>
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
          <Card title="Record a prescription">
            <form className="add-form" onSubmit={(e) => void add(e)}>
              <label>Medicine<input required maxLength={120} value={form.medicine} onChange={(e) => setForm({ ...form, medicine: e.target.value })} /></label>
              <label>Code (optional)<input maxLength={40} value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} /></label>
              <label>Dose<input required maxLength={300} value={form.dose} placeholder="As written on the prescription" onChange={(e) => setForm({ ...form, dose: e.target.value })} /></label>
              <label>Quantity<input required maxLength={40} value={form.quantity} onChange={(e) => setForm({ ...form, quantity: e.target.value })} /></label>
              <label>Reference in your system<input required maxLength={40} value={form.source_ref} onChange={(e) => setForm({ ...form, source_ref: e.target.value })} /></label>
              <div><button className="btn" type="submit" disabled={busy}>Record</button></div>
            </form>
          </Card>
        )}
        {person && rows && (
          <Card title={`Prescriptions (${rows.length})`} sub={reconciled.length ? `${reconciled.length} not fully dispensed: check with the patient.` : "What you recorded, side by side with what the pharmacy says it did."}>
            {rows.length === 0 ? <div className="empty">None recorded.</div> : rows.map((r) => (
              <div key={r.id} className="appt">
                <div className="info">
                  <b>{r.medicine} <small>({r.quantity})</small>{r.fulfilment && <> <Pill kind={DISPENSED[r.fulfilment]?.kind ?? "info"}>{DISPENSED[r.fulfilment]?.text ?? r.fulfilment}</Pill></>}</b>
                  <small>{r.dose} · your reference {r.source_ref} · by {r.prescriber_name || "a doctor"}</small>
                  <small>{r.state === "recorded" ? "Not sent yet." : r.state === "cancelled" ? "Cancelled before sending." : `Sent to ${r.pharmacy ?? "a pharmacy"}: ${r.pharmacy_state ?? "waiting"}.`}{r.pharmacy_note ? ` Pharmacy said: ${r.pharmacy_note}` : ""}</small>
                </div>
                {r.state === "recorded" && (
                  <div className="row">
                    <select aria-label={`Pharmacy for ${r.medicine}`} value={to[r.id] ?? ""} onChange={(e) => setTo({ ...to, [r.id]: e.target.value })}>
                      <option value="">Pharmacy…</option>
                      {pharmacies.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                    </select>
                    <button className="btn" disabled={busy || !to[r.id]} onClick={() => void run(() => prescriptionStep(r.id, "send", { partner: to[r.id] }))}>Send</button>
                    <button className="btn ghost" disabled={busy} onClick={() => void run(() => prescriptionStep(r.id, "cancel"))}>Cancel</button>
                  </div>
                )}
              </div>
            ))}
          </Card>
        )}
      </div>
    </>
  );
}
