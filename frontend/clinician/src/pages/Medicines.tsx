import { useCallback, useEffect, useState } from "react";
import { getPartners, getPatients, getPrescriptions, prescriptionStep, recordPrescription, type PartnerChoice, type Prescription } from "../api";
import type { PatientRow } from "../types";
import { Card, Pill, type PillKind } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const DISPENSED: Record<string, { text: MessageKey; kind: PillKind }> = {
  dispensed: { text: "clin.meds.dispensed", kind: "ok" },
  partly_dispensed: { text: "clin.meds.partly", kind: "warn" },
  not_dispensed: { text: "clin.meds.notDispensed", kind: "bad" },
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
    try { setRows(await getPrescriptions(person)); setError(""); } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [person]);
  useEffect(() => { void load(); }, [load]);
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) {
      const { code, fields } = e as { code?: string; fields?: string[] };
      setError(code === "POLICY_DENIED" && fields?.includes("credentials") ? t("clin.meds.noRegistration")
        : code === "POLICY_DENIED" ? t("clin.meds.notTreating")
        : code === "JURISDICTION_INACTIVE" ? t("clin.meds.notOn")
        : code === "VALIDATION_FAILED" ? t("clin.meds.checkFields")
        : e instanceof Error ? e.message : t("common.didNotWork"));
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
        <h1>{t("clin.meds.title")}</h1>
        <p>{t("clin.meds.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("clin.meds.patient")}>
          <label>{t("clin.meds.patient")}
            <select value={person} onChange={(e) => setPerson(e.target.value)}>
              <option value="">{t("clin.meds.choose")}</option>
              {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
            </select>
          </label>
        </Card>
        {person && (
          <Card title={t("clin.meds.record")}>
            <form className="add-form" onSubmit={(e) => void add(e)}>
              <label>{t("clin.meds.medicine")}<input required maxLength={120} value={form.medicine} onChange={(e) => setForm({ ...form, medicine: e.target.value })} /></label>
              <label>{t("clin.meds.code")}<input maxLength={40} value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} /></label>
              <label>{t("clin.meds.dose")}<input required maxLength={300} value={form.dose} placeholder={t("clin.meds.dosePh")} onChange={(e) => setForm({ ...form, dose: e.target.value })} /></label>
              <label>{t("clin.meds.quantity")}<input required maxLength={40} value={form.quantity} onChange={(e) => setForm({ ...form, quantity: e.target.value })} /></label>
              <label>{t("clin.meds.reference")}<input required maxLength={40} value={form.source_ref} onChange={(e) => setForm({ ...form, source_ref: e.target.value })} /></label>
              <div><button className="btn" type="submit" disabled={busy}>{t("clin.meds.recordButton")}</button></div>
            </form>
          </Card>
        )}
        {person && rows && (
          <Card title={t("clin.meds.prescriptions", { n: rows.length })} sub={reconciled.length ? t("clin.meds.notFully", { n: reconciled.length }) : t("clin.meds.sideBySide")}>
            {rows.length === 0 ? <div className="empty">{t("clin.meds.none")}</div> : rows.map((r) => (
              <div key={r.id} className="appt">
                <div className="info">
                  <b>{r.medicine} <small>({r.quantity})</small>{r.fulfilment && <> <Pill kind={DISPENSED[r.fulfilment]?.kind ?? "info"}>{DISPENSED[r.fulfilment] ? t(DISPENSED[r.fulfilment].text) : r.fulfilment}</Pill></>}</b>
                  <small>{r.dose} · {t("clin.meds.yourRef", { ref: r.source_ref })} · {t("clin.meds.by", { who: r.prescriber_name || t("clin.meds.aDoctor") })}</small>
                  <small>{r.state === "recorded" ? t("clin.meds.notSent") : r.state === "cancelled" ? t("clin.meds.cancelledBefore") : t("clin.meds.sentTo", { pharmacy: r.pharmacy ?? t("clin.meds.aPharmacy"), state: r.pharmacy_state ?? t("clin.meds.waiting") })}{r.pharmacy_note ? ` ${t("clin.meds.pharmacySaid", { note: r.pharmacy_note })}` : ""}</small>
                </div>
                {r.state === "recorded" && (
                  <div className="row">
                    <select aria-label={t("clin.meds.pharmacyFor", { medicine: r.medicine })} value={to[r.id] ?? ""} onChange={(e) => setTo({ ...to, [r.id]: e.target.value })}>
                      <option value="">{t("clin.meds.pharmacyChoose")}</option>
                      {pharmacies.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                    </select>
                    <button className="btn" disabled={busy || !to[r.id]} onClick={() => void run(() => prescriptionStep(r.id, "send", { partner: to[r.id] }))}>{t("clin.meds.send")}</button>
                    <button className="btn ghost" disabled={busy} onClick={() => void run(() => prescriptionStep(r.id, "cancel"))}>{t("clin.meds.cancel")}</button>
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
