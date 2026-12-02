import { t } from "@shared/i18n";
import type { ResultValue } from "../api";

/** One row as typed; numbers are sent as numbers, anything else as a short text (DEV-330). */
export interface ValueRow { name: string; value: string; unit: string; low: string; high: string; flag: string }

export const emptyRow = (): ValueRow => ({ name: "", value: "", unit: "", low: "", high: "", flag: "" });

const num = (s: string) => (s.trim() !== "" && !Number.isNaN(Number(s)) ? Number(s) : null);

/** The rows that have a name and a value, in the shape the server accepts. */
export function toValues(rows: ValueRow[]): ResultValue[] {
  return rows
    .filter((r) => r.name.trim() && r.value.trim())
    .map((r) => ({
      name: r.name.trim(),
      value: num(r.value) ?? r.value.trim(),
      ...(r.unit.trim() ? { unit: r.unit.trim() } : {}),
      ...(num(r.low) !== null ? { low: num(r.low) } : {}),
      ...(num(r.high) !== null ? { high: num(r.high) } : {}),
      ...(r.flag ? { flag: r.flag } : {}),
    }));
}

/** Measured values of a result: name, value, unit, normal range and flag. Up to 50 rows. */
export function ValuesEditor({ rows, onChange, label }: { rows: ValueRow[]; onChange: (rows: ValueRow[]) => void; label: string }) {
  const set = (i: number, key: keyof ValueRow, v: string) => onChange(rows.map((r, n) => (n === i ? { ...r, [key]: v } : r)));
  return (
    <div role="group" aria-label={label} style={{ flexBasis: "100%" }}>
      <b>{t("part.val.optional")}</b>
      <table style={{ width: "100%", fontSize: 13 }}>
        <thead><tr><th align="left">{t("req.test")}</th><th align="left">{t("req.value")}</th><th align="left">{t("req.unit")}</th><th align="left">{t("part.val.normalFrom")}</th><th align="left">{t("part.val.to")}</th><th align="left">{t("clin.res.flag")}</th><th /></tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td><input className="field" aria-label={t("part.val.testName", { n: i + 1 })} maxLength={80} value={r.name} onChange={(e) => set(i, "name", e.target.value)} /></td>
              <td><input className="field" aria-label={t("part.val.value", { n: i + 1 })} maxLength={40} value={r.value} onChange={(e) => set(i, "value", e.target.value)} style={{ width: 90 }} /></td>
              <td><input className="field" aria-label={t("part.val.unit", { n: i + 1 })} maxLength={20} value={r.unit} onChange={(e) => set(i, "unit", e.target.value)} style={{ width: 70 }} /></td>
              <td><input className="field" aria-label={t("part.val.from", { n: i + 1 })} value={r.low} onChange={(e) => set(i, "low", e.target.value)} style={{ width: 70 }} /></td>
              <td><input className="field" aria-label={t("part.val.toN", { n: i + 1 })} value={r.high} onChange={(e) => set(i, "high", e.target.value)} style={{ width: 70 }} /></td>
              <td>
                <select aria-label={t("part.val.flag", { n: i + 1 })} value={r.flag} onChange={(e) => set(i, "flag", e.target.value)}>
                  <option value="">-</option><option value="normal">{t("part.val.normal")}</option><option value="high">{t("part.val.high")}</option>
                  <option value="low">{t("part.val.low")}</option><option value="abnormal">{t("part.val.abnormal")}</option><option value="critical">{t("part.val.critical")}</option>
                </select>
              </td>
              <td><button className="btn ghost" aria-label={t("part.val.removeRow", { n: i + 1 })} onClick={() => onChange(rows.filter((_, n) => n !== i))}>×</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length < 50 && <button className="btn ghost" onClick={() => onChange([...rows, emptyRow()])}>{t("part.val.add")}</button>}
    </div>
  );
}
