import { useEffect, useState } from "react";
import { getNominatedPharmacy, getPatients, getPrescription, sendPrescription, type NewPrescriptionItem } from "../api";
import type { PatientRow, Prescription } from "../types";
import { Card } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const MAX_ITEMS = 4;
const LEGAL: Record<string, MessageKey> = {
  eps: "clin.rx.eps", paper: "clin.rx.paper", private: "clin.rx.private",
};
const SUPPLY: Record<string, MessageKey> = { supplied: "req.supplied", part_supplied: "req.partSupplied", not_supplied: "req.notSupplied" };
const WHY: Record<string, MessageKey> = {
  out_of_stock: "req.whyStock", not_suitable: "req.whyNotSuitable", not_collected: "req.whyNotCollected",
  no_legal_prescription: "clin.rx.whyNoLegal", patient_declined: "clin.rx.whyDeclined", other: "req.whyOther",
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
        ? t("clin.rx.sentTo", { pharmacy })
        : t("clin.rx.saved"));
    } catch (e) {
      const err = e as { code?: string; fields?: string[] };
      setError(err.fields?.includes("controlled_drug")
        ? t("clin.rx.controlled")
        : err.code === "VALIDATION_FAILED" ? t("clin.rx.checkItems")
        : err.code === "POLICY_DENIED" ? t("clin.rx.onlyTreating")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const ready = patient && items.every(complete) && legalRef.trim().length >= 4;
  return (
    <Card title={t("clin.rx.title")}>
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <label>{t("clin.colPatient")}{" "}
          <select aria-label={t("clin.rx.patient")} value={patient} onChange={(e) => setPatient(e.target.value)}>
            <option value="">{t("clin.rx.choosePatient")}</option>
            {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
          </select>
        </label>
        {patient && pharmacy !== undefined && (
          <small>{pharmacy ? <>{t("clin.rx.goesTo")} <b>{pharmacy}</b>.</> : t("clin.rx.noPharmacy")}</small>
        )}
        {items.map((it, i) => (
          <fieldset key={i} style={{ border: "1px solid var(--line)", borderRadius: 8, padding: 8 }}>
            <legend>{t("clin.rx.item", { n: i + 1 })}</legend>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: 6 }}>
              <input className="field" aria-label={t("clin.rx.itemCode", { n: i + 1 })} placeholder={t("clin.rx.codePh")} value={it.code} maxLength={18} onChange={(e) => set(i, "code", e.target.value.trim())} />
              <input className="field" aria-label={t("clin.rx.itemMedicine", { n: i + 1 })} placeholder={t("clin.rx.medicinePh")} value={it.name} maxLength={120} onChange={(e) => set(i, "name", e.target.value)} />
              <input className="field" aria-label={t("clin.rx.itemDose", { n: i + 1 })} placeholder={t("clin.rx.dosePh")} value={it.dose} maxLength={80} onChange={(e) => set(i, "dose", e.target.value)} />
              <input className="field" aria-label={t("clin.rx.itemDirections", { n: i + 1 })} placeholder={t("clin.rx.directions")} value={it.directions} maxLength={200} onChange={(e) => set(i, "directions", e.target.value)} />
              <input className="field" type="number" min={1} aria-label={t("clin.rx.itemQuantity", { n: i + 1 })} placeholder={t("clin.rx.quantity")} value={it.quantity} onChange={(e) => set(i, "quantity", e.target.value)} />
              <input className="field" aria-label={t("clin.rx.itemUnit", { n: i + 1 })} placeholder={t("clin.rx.unitPh")} value={it.unit} maxLength={20} onChange={(e) => set(i, "unit", e.target.value)} />
              <input className="field" type="number" min={1} max={365} aria-label={t("clin.rx.itemDays", { n: i + 1 })} placeholder={t("clin.rx.daysPh")} value={it.days} onChange={(e) => set(i, "days", e.target.value)} />
            </div>
            {items.length > 1 && <button className="btn ghost" onClick={() => setItems(items.filter((_, j) => j !== i))}>{t("clin.rx.removeItem")}</button>}
          </fieldset>
        ))}
        {items.length < MAX_ITEMS && <div><button className="btn ghost" onClick={() => setItems([...items, { ...BLANK }])}>{t("clin.rx.addItem")}</button></div>}
        <label>{t("clin.rx.legal")}{" "}
          <select aria-label={t("clin.rx.legalKind")} value={legalKind} onChange={(e) => setLegalKind(e.target.value)}>
            {Object.entries(LEGAL).map(([k, v]) => <option key={k} value={k}>{t(v)}</option>)}
          </select>
        </label>
        <label>{t("clin.rx.itsRef")} <input className="field" aria-label={t("clin.rx.legalRef")} value={legalRef} maxLength={40} onChange={(e) => setLegalRef(e.target.value)} placeholder={t("clin.rx.legalRefPh")} /></label>
        <label>{t("clin.rx.urgency")}{" "}
          <select value={urgency} onChange={(e) => setUrgency(e.target.value)}>
            <option value="routine">{t("clin.rx.routine")}</option><option value="urgent">{t("req.urgent")}</option>
          </select>
        </label>
        <small>{t("clin.rx.note")}</small>
        {error && <div className="error" role="alert">{error}</div>}
        <div><button className="btn" disabled={busy || !ready} onClick={() => void send()}>{t("clin.rx.send")}</button></div>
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
          getPrescription(requestId).then(setRx).catch((e: unknown) => setError(e instanceof Error ? e.message : t("clin.rx.couldNotOpen"))).finally(() => setBusy(false));
        }}>{t("clin.rx.read")}</button>
        {error && <div className="error" role="alert">{error}</div>}
      </div>
    );
  }
  return (
    <div role="region" aria-label={t("req.prescription")}>
      <small>{t("clin.rx.kindRef", { kind: LEGAL[rx.legal_kind] ? t(LEGAL[rx.legal_kind]) : rx.legal_kind, ref: rx.legal_ref })}</small>
      <table style={{ width: "100%", fontSize: 13, marginTop: 4 }}>
        <thead><tr><th align="left">{t("req.medicine")}</th><th align="left">{t("clin.rx.directions")}</th><th align="right">{t("clin.rx.quantity")}</th><th align="left">{t("req.kindPharmacy")}</th></tr></thead>
        <tbody>
          {rx.items.map((it, i) => {
            const d = rx.dispense.find((x) => x.item === i);
            return (
              <tr key={i}>
                <td><b>{it.name}</b><br /><small>{it.dose} · {it.code}</small></td>
                <td>{it.directions}{it.days ? t("clin.rx.daysParen", { n: it.days }) : ""}</td>
                <td align="right">{it.quantity} {it.unit}</td>
                <td>{d ? <>{SUPPLY[d.status] ? t(SUPPLY[d.status]) : d.status}{d.status === "part_supplied" ? ` (${d.quantity})` : ""}{d.reason ? `: ${WHY[d.reason] ? t(WHY[d.reason]) : d.reason}` : ""}{d.supplied_name ? <><br /><small>{t("clin.rx.as", { name: d.supplied_name, code: d.supplied_code })}</small></> : null}</> : <small>{t("clin.rx.notReported")}</small>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
