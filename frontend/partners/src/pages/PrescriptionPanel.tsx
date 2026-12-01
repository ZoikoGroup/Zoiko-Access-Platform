import { useEffect, useState } from "react";
import { dispensePrescription, getIncomingPrescription } from "../api";
import type { DispenseEntry, Incoming, Prescription, SupplyStatus } from "../types";

const LEGAL: Record<Prescription["legal_kind"], string> = {
  eps: "NHS electronic prescription (EPS)", paper: "Signed paper prescription", private: "Private prescription",
};
const REASONS: { code: string; text: string }[] = [
  { code: "out_of_stock", text: "Out of stock" },
  { code: "not_suitable", text: "Not suitable for the patient" },
  { code: "not_collected", text: "Not collected" },
  { code: "no_legal_prescription", text: "Legal prescription not received" },
  { code: "patient_declined", text: "Patient did not want it" },
  { code: "other", text: "Another reason" },
];
const STATUS: Record<SupplyStatus, string> = { supplied: "Supplied in full", part_supplied: "Part supplied", not_supplied: "Not supplied" };

interface Line { status: SupplyStatus; quantity: string; reason: string; other: boolean; code: string; name: string }

/** A prescription copy for a pharmacy (DEV-405): what to prepare, the legal prescription to match it
 *  to, and the report of what was supplied, item by item. */
export function PrescriptionPanel({ r, onChanged }: { r: Incoming; onChanged: () => void }) {
  const [rx, setRx] = useState<Prescription | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [ref, setRef] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const readable = r.consent === "granted";
  useEffect(() => {
    if (!readable) return;
    getIncomingPrescription(r.id).then((p) => {
      setRx(p);
      setLines(p.items.map(() => ({ status: "supplied", quantity: "", reason: "", other: false, code: "", name: "" })));
    }).catch((e: unknown) => setError(e instanceof Error ? e.message : "Could not load the prescription"));
  }, [r.id, readable]);
  if (!readable) return null;
  if (!rx) return error ? <div className="error" role="alert">{error}</div> : <small>Loading the prescription…</small>;
  const set = (i: number, patch: Partial<Line>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  async function report() {
    if (!rx) return;
    const items: DispenseEntry[] = lines.map((l, i) => ({
      item: i, status: l.status,
      ...(l.status === "part_supplied" ? { quantity: Number(l.quantity) } : {}),
      ...(l.status !== "supplied" ? { reason: l.reason } : {}),
      ...(l.other && l.status !== "not_supplied" ? { supplied_code: l.code.trim(), supplied_name: l.name.trim() } : {}),
    }));
    setBusy(true); setError("");
    try { await dispensePrescription(r.id, ref.trim(), items); onChanged(); }
    catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? "Check each item: a part supply needs the amount supplied (less than prescribed), anything not fully supplied needs a reason, and a different product needs its SNOMED CT / dm+d code and name. Give your own reference (3 to 40 letters, digits or . _ : -)."
        : code === "CONFLICT_VERSION" ? "That is not possible now: start work first, or the request has moved on."
        : err instanceof Error ? err.message : "That did not work");
    } finally { setBusy(false); }
  }
  const done = r.state === "result_available" || r.state === "reviewed";
  return (
    <div role="region" aria-label={`Prescription ${r.token}`} style={{ border: "1px solid var(--line)", borderRadius: 8, padding: 10 }}>
      <small style={{ display: "block" }}>
        This is a <b>copy</b> to prepare from. Dispense only against the legal prescription: <b>{LEGAL[rx.legal_kind]}</b>, reference <b>{rx.legal_ref}</b>.
      </small>
      <table style={{ width: "100%", fontSize: 13, marginTop: 6 }}>
        <thead><tr><th align="left">Medicine</th><th align="left">Directions</th><th align="right">Quantity</th>{(r.state === "in_progress" || done) && <th align="left">Supplied</th>}</tr></thead>
        <tbody>
          {rx.items.map((it, i) => {
            const d = rx.dispense.find((x) => x.item === i);
            const l = lines[i];
            return (
              <tr key={i} style={{ verticalAlign: "top" }}>
                <td><b>{it.name}</b><br /><small>{it.dose} · code {it.code}</small></td>
                <td>{it.directions}{it.days ? <><br /><small>for {it.days} days</small></> : null}</td>
                <td align="right">{it.quantity} {it.unit}</td>
                {done && <td>{d ? <>{STATUS[d.status]}{d.status === "part_supplied" ? ` (${d.quantity})` : ""}{d.reason ? ` · ${REASONS.find((x) => x.code === d.reason)?.text ?? d.reason}` : ""}{d.supplied_name ? <><br /><small>as {d.supplied_name}</small></> : null}</> : ""}</td>}
                {r.state === "in_progress" && !r.on_hold && l && (
                  <td>
                    <select aria-label={`What was supplied of ${it.name}`} value={l.status} onChange={(e) => set(i, { status: e.target.value as SupplyStatus })}>
                      {(Object.keys(STATUS) as SupplyStatus[]).map((s) => <option key={s} value={s}>{STATUS[s]}</option>)}
                    </select>
                    {l.status === "part_supplied" && <input className="field" type="number" min={1} max={it.quantity - 1} aria-label={`Amount supplied of ${it.name}`} placeholder="Amount supplied" value={l.quantity} onChange={(e) => set(i, { quantity: e.target.value })} style={{ width: 120 }} />}
                    {l.status !== "supplied" && (
                      <select aria-label={`Why ${it.name} was not fully supplied`} value={l.reason} onChange={(e) => set(i, { reason: e.target.value })}>
                        <option value="">Why?</option>
                        {REASONS.map((x) => <option key={x.code} value={x.code}>{x.text}</option>)}
                      </select>
                    )}
                    {l.status !== "not_supplied" && (
                      <label style={{ display: "block" }}><input type="checkbox" checked={l.other} onChange={(e) => set(i, { other: e.target.checked })} /> A different product was supplied</label>
                    )}
                    {l.other && l.status !== "not_supplied" && (
                      <>
                        <input className="field" aria-label={`Code of the product supplied for ${it.name}`} placeholder="SNOMED CT / dm+d code" value={l.code} onChange={(e) => set(i, { code: e.target.value })} />
                        <input className="field" aria-label={`Name of the product supplied for ${it.name}`} placeholder="Product name" value={l.name} onChange={(e) => set(i, { name: e.target.value })} />
                      </>
                    )}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      {r.state === "in_progress" && !r.on_hold && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
          <input className="field" aria-label={`Your dispensing reference for ${r.token}`} placeholder="Your dispensing reference" value={ref} onChange={(e) => setRef(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
          <button className="btn" disabled={busy || ref.trim().length < 3} onClick={() => void report()}>Report what was supplied</button>
        </div>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}
