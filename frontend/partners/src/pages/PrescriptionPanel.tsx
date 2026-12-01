import { useEffect, useState } from "react";
import { dispensePrescription, getIncomingPrescription } from "../api";
import type { DispenseEntry, Incoming, Prescription, SupplyStatus } from "../types";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const LEGAL: Record<Prescription["legal_kind"], MessageKey> = {
  eps: "clin.rx.eps", paper: "clin.rx.paper", private: "clin.rx.private",
};
const REASONS: { code: string; text: MessageKey }[] = [
  { code: "out_of_stock", text: "part.rx.rStock" },
  { code: "not_suitable", text: "part.rx.rNotSuitable" },
  { code: "not_collected", text: "part.rx.rNotCollected" },
  { code: "no_legal_prescription", text: "part.rx.rNoLegal" },
  { code: "patient_declined", text: "part.rx.rDeclined" },
  { code: "other", text: "part.rx.rOther" },
];
const STATUS: Record<SupplyStatus, MessageKey> = { supplied: "part.rx.inFull", part_supplied: "req.partSupplied", not_supplied: "req.notSupplied" };

const reasonText = (code: string) => { const found = REASONS.find((x) => x.code === code); return found ? t(found.text) : code; };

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
    }).catch((e: unknown) => setError(e instanceof Error ? e.message : t("req.couldNotLoadRx")));
  }, [r.id, readable]);
  if (!readable) return null;
  if (!rx) return error ? <div className="error" role="alert">{error}</div> : <small>{t("part.rx.loading")}</small>;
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
      setError(code === "VALIDATION_FAILED" ? t("part.rx.checkItems")
        : code === "CONFLICT_VERSION" ? t("part.rx.notNow")
        : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const done = r.state === "result_available" || r.state === "reviewed";
  return (
    <div role="region" aria-label={t("part.rx.region", { token: r.token })} style={{ border: "1px solid var(--line)", borderRadius: 8, padding: 10 }}>
      <small style={{ display: "block" }}>
        {t("part.rx.thisIsA")} <b>{t("part.rx.copy")}</b> {t("part.rx.toPrepare")} <b>{t(LEGAL[rx.legal_kind])}</b>, {t("part.rx.reference")} <b>{rx.legal_ref}</b>.
      </small>
      <table style={{ width: "100%", fontSize: 13, marginTop: 6 }}>
        <thead><tr><th align="left">{t("req.medicine")}</th><th align="left">{t("clin.rx.directions")}</th><th align="right">{t("clin.rx.quantity")}</th>{(r.state === "in_progress" || done) && <th align="left">{t("req.supplied")}</th>}</tr></thead>
        <tbody>
          {rx.items.map((it, i) => {
            const d = rx.dispense.find((x) => x.item === i);
            const l = lines[i];
            return (
              <tr key={i} style={{ verticalAlign: "top" }}>
                <td><b>{it.name}</b><br /><small>{it.dose} · {t("part.rx.code", { code: it.code })}</small></td>
                <td>{it.directions}{it.days ? <><br /><small>{t("req.forDays", { n: it.days })}</small></> : null}</td>
                <td align="right">{it.quantity} {it.unit}</td>
                {done && <td>{d ? <>{t(STATUS[d.status])}{d.status === "part_supplied" ? ` (${d.quantity})` : ""}{d.reason ? ` · ${reasonText(d.reason)}` : ""}{d.supplied_name ? <><br /><small>{t("part.rx.as", { name: d.supplied_name })}</small></> : null}</> : ""}</td>}
                {r.state === "in_progress" && !r.on_hold && l && (
                  <td>
                    <select aria-label={t("part.rx.whatSupplied", { name: it.name })} value={l.status} onChange={(e) => set(i, { status: e.target.value as SupplyStatus })}>
                      {(Object.keys(STATUS) as SupplyStatus[]).map((s) => <option key={s} value={s}>{t(STATUS[s])}</option>)}
                    </select>
                    {l.status === "part_supplied" && <input className="field" type="number" min={1} max={it.quantity - 1} aria-label={t("part.rx.amountOf", { name: it.name })} placeholder={t("part.rx.amount")} value={l.quantity} onChange={(e) => set(i, { quantity: e.target.value })} style={{ width: 120 }} />}
                    {l.status !== "supplied" && (
                      <select aria-label={t("part.rx.why", { name: it.name })} value={l.reason} onChange={(e) => set(i, { reason: e.target.value })}>
                        <option value="">{t("part.rx.whyShort")}</option>
                        {REASONS.map((x) => <option key={x.code} value={x.code}>{t(x.text)}</option>)}
                      </select>
                    )}
                    {l.status !== "not_supplied" && (
                      <label style={{ display: "block" }}><input type="checkbox" checked={l.other} onChange={(e) => set(i, { other: e.target.checked })} /> {t("part.rx.different")}</label>
                    )}
                    {l.other && l.status !== "not_supplied" && (
                      <>
                        <input className="field" aria-label={t("part.rx.codeOf", { name: it.name })} placeholder={t("clin.rx.codePh")} value={l.code} onChange={(e) => set(i, { code: e.target.value })} />
                        <input className="field" aria-label={t("part.rx.nameOf", { name: it.name })} placeholder={t("part.rx.productName")} value={l.name} onChange={(e) => set(i, { name: e.target.value })} />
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
          <input className="field" aria-label={t("part.rx.refFor", { token: r.token })} placeholder={t("part.rx.refPh")} value={ref} onChange={(e) => setRef(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
          <button className="btn" disabled={busy || ref.trim().length < 3} onClick={() => void report()}>{t("part.rx.report")}</button>
        </div>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}
