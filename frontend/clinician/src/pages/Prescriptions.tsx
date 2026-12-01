import { useEffect, useState } from "react";
import { getNominatedPharmacy, getPatients, getPrescription, sendPrescription, type NewPrescriptionItem } from "../api";
import type { PatientRow, Prescription } from "../types";
import { Card } from "../ui";

const MAX_ITEMS = 4;
const LEGAL: Record<string, string> = {
  eps: "NHS electronic prescription (EPS)", paper: "Signed paper prescription", private: "Private prescription",
};
const SUPPLY: Record<string, string> = { supplied: "Supplied", part_supplied: "Part supplied", not_supplied: "Not supplied" };
const WHY: Record<string, string> = {
  out_of_stock: "out of stock", not_suitable: "not suitable", not_collected: "not collected",
  no_legal_prescription: "legal prescription not received", patient_declined: "patient did not want it", other: "another reason",
};

interface ItemForm { code: string; name: string; dose: string; directions: string; quantity: string; unit: string; days: string }
const BLANK: ItemForm = { code: "", name: "", dose: "", directions: "", quantity: "", unit: "", days: "" };

function complete(i: ItemForm): boolean {
  return /^\d{6,18}$/.test(i.code) && i.name.trim().length > 0 && i.dose.trim().length > 0
    && i.directions.trim().length > 0 && Number(i.quantity) > 0 && i.unit.trim().length > 0;
}

/** A treating doctor sends a prescription COPY to the pharmacy the patient chose (DEV-405). The legal
 *  prescription is issued as usual (EPS, signed paper or private) and named here by its reference. */
export function NewPrescription({ onSent }: { onSent: (message: string) => void }) {
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [patient, setPatient] = useState("");
  const [pharmacy, setPharmacy] = useState<string | null | undefined>(undefined);
  const [items, setItems] = useState<ItemForm[]>([{ ...BLANK }]);
  const [legalKind, setLegalKind] = useState("eps");
  const [legalRef, setLegalRef] = useState("");
  const [urgency, setUrgency] = useState("routine");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { getPatients().then(setPatients).catch(() => setPatients([])); }, []);
  useEffect(() => {
    setPharmacy(undefined);
    if (patient) getNominatedPharmacy(patient).then((n) => setPharmacy(n?.name ?? null)).catch(() => setPharmacy(null));
  }, [patient]);
  const set = (i: number, k: keyof ItemForm, v: string) => setItems(items.map((it, j) => (j === i ? { ...it, [k]: v } : it)));
  async function send() {
    setBusy(true); setError("");
    const body: NewPrescriptionItem[] = items.map((i) => ({
      code: i.code, name: i.name.trim(), dose: i.dose.trim(), directions: i.directions.trim(),
      quantity: Number(i.quantity), unit: i.unit.trim(), ...(i.days ? { days: Number(i.days) } : {}),
    }));
    try {
      await sendPrescription({ patient, items: body, legal_kind: legalKind, legal_ref: legalRef.trim(), urgency });
      onSent(pharmacy
        ? `Prescription copy sent to ${pharmacy}. The patient has been asked to agree to share their name with the pharmacy.`
        : "Prescription copy saved. The patient has no pharmacy yet and has been asked to choose one and agree.");
    } catch (e) {
      const err = e as { code?: string; fields?: string[] };
      setError(err.fields?.includes("controlled_drug")
        ? "Controlled drugs (Schedules 2 and 3) cannot be sent through Zoiko. Issue that prescription the usual way."
        : err.code === "VALIDATION_FAILED" ? "Check each item (a SNOMED CT / dm+d code, name, dose, directions, quantity and unit) and the legal prescription reference."
        : err.code === "POLICY_DENIED" ? "Only a doctor treating this patient can send a prescription."
        : e instanceof Error ? e.message : "That did not work");
    } finally { setBusy(false); }
  }
  const ready = patient && items.every(complete) && legalRef.trim().length >= 4;
  return (
    <Card title="Send a prescription to the patient's pharmacy">
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <label>Patient{" "}
          <select aria-label="Prescription patient" value={patient} onChange={(e) => setPatient(e.target.value)}>
            <option value="">Choose a patient</option>
            {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
          </select>
        </label>
        {patient && pharmacy !== undefined && (
          <small>{pharmacy ? <>Goes to the patient's pharmacy: <b>{pharmacy}</b>.</> : "The patient has not chosen a pharmacy yet: they will be asked to choose one."}</small>
        )}
        {items.map((it, i) => (
          <fieldset key={i} style={{ border: "1px solid var(--line)", borderRadius: 8, padding: 8 }}>
            <legend>Item {i + 1}</legend>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: 6 }}>
              <input className="field" aria-label={`Item ${i + 1} code`} placeholder="SNOMED CT / dm+d code" value={it.code} maxLength={18} onChange={(e) => set(i, "code", e.target.value.trim())} />
              <input className="field" aria-label={`Item ${i + 1} medicine`} placeholder="Medicine, e.g. Amoxicillin 500mg capsules" value={it.name} maxLength={120} onChange={(e) => set(i, "name", e.target.value)} />
              <input className="field" aria-label={`Item ${i + 1} dose`} placeholder="Dose, e.g. 500 mg" value={it.dose} maxLength={80} onChange={(e) => set(i, "dose", e.target.value)} />
              <input className="field" aria-label={`Item ${i + 1} directions`} placeholder="Directions" value={it.directions} maxLength={200} onChange={(e) => set(i, "directions", e.target.value)} />
              <input className="field" type="number" min={1} aria-label={`Item ${i + 1} quantity`} placeholder="Quantity" value={it.quantity} onChange={(e) => set(i, "quantity", e.target.value)} />
              <input className="field" aria-label={`Item ${i + 1} unit`} placeholder="Unit, e.g. capsule" value={it.unit} maxLength={20} onChange={(e) => set(i, "unit", e.target.value)} />
              <input className="field" type="number" min={1} max={365} aria-label={`Item ${i + 1} days`} placeholder="Days (optional)" value={it.days} onChange={(e) => set(i, "days", e.target.value)} />
            </div>
            {items.length > 1 && <button className="btn ghost" onClick={() => setItems(items.filter((_, j) => j !== i))}>Remove item</button>}
          </fieldset>
        ))}
        {items.length < MAX_ITEMS && <div><button className="btn ghost" onClick={() => setItems([...items, { ...BLANK }])}>Add another item</button></div>}
        <label>Legal prescription{" "}
          <select aria-label="Legal prescription kind" value={legalKind} onChange={(e) => setLegalKind(e.target.value)}>
            {Object.entries(LEGAL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label>Its reference <input className="field" aria-label="Legal prescription reference" value={legalRef} maxLength={40} onChange={(e) => setLegalRef(e.target.value)} placeholder="For example the EPS prescription ID" /></label>
        <label>Urgency{" "}
          <select value={urgency} onChange={(e) => setUrgency(e.target.value)}>
            <option value="routine">Routine</option><option value="urgent">Urgent</option>
          </select>
        </label>
        <small>This is a copy for the pharmacy to prepare from; issue the legal prescription as usual. Controlled drugs in Schedules 2 and 3 cannot be sent. Do not put the patient's name or NHS number in any field.</small>
        {error && <div className="error" role="alert">{error}</div>}
        <div><button className="btn" disabled={busy || !ready} onClick={() => void send()}>Send prescription</button></div>
      </div>
    </Card>
  );
}

/** The prescription and, once the pharmacy reported, what it supplied for each item. Opening it is recorded. */
export function PrescriptionDetails({ requestId }: { requestId: string }) {
  const [rx, setRx] = useState<Prescription | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!rx) {
    return (
      <div>
        <button className="btn ghost" disabled={busy} onClick={() => {
          setBusy(true); setError("");
          getPrescription(requestId).then(setRx).catch((e: unknown) => setError(e instanceof Error ? e.message : "Could not open it")).finally(() => setBusy(false));
        }}>Read the prescription{" "}and what was supplied</button>
        {error && <div className="error" role="alert">{error}</div>}
      </div>
    );
  }
  return (
    <div role="region" aria-label="Prescription">
      <small>{LEGAL[rx.legal_kind]}, reference {rx.legal_ref}</small>
      <table style={{ width: "100%", fontSize: 13, marginTop: 4 }}>
        <thead><tr><th align="left">Medicine</th><th align="left">Directions</th><th align="right">Quantity</th><th align="left">Pharmacy</th></tr></thead>
        <tbody>
          {rx.items.map((it, i) => {
            const d = rx.dispense.find((x) => x.item === i);
            return (
              <tr key={i}>
                <td><b>{it.name}</b><br /><small>{it.dose} · {it.code}</small></td>
                <td>{it.directions}{it.days ? ` (${it.days} days)` : ""}</td>
                <td align="right">{it.quantity} {it.unit}</td>
                <td>{d ? <>{SUPPLY[d.status]}{d.status === "part_supplied" ? ` (${d.quantity})` : ""}{d.reason ? `: ${WHY[d.reason] ?? d.reason}` : ""}{d.supplied_name ? <><br /><small>as {d.supplied_name} ({d.supplied_code})</small></> : null}</> : <small>not reported yet</small>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
