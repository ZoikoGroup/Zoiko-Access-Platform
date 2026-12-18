import { t } from "./i18n";
import type { MessageKey } from "./locales/en";

/** A visit's check-in (DEV-690): readings taken at the start of the visit and the main complaint,
 *  signed with the doctor's note. Every part is optional. */
export interface Vitals {
  temperature_c?: number; systolic?: number; diastolic?: number; pulse?: number;
  respiratory_rate?: number; spo2?: number; weight_kg?: number; complaint?: string;
}

/** The single readings in display order: key, label, unit. Blood pressure is shown as one row. */
export const VITAL_FIELDS: [keyof Vitals, MessageKey, string][] = [
  ["temperature_c", "vitals.temperature", "°C"],
  ["pulse", "vitals.pulse", "/min"],
  ["respiratory_rate", "vitals.breathing", "/min"],
  ["spo2", "vitals.oxygen", "%"],
  ["weight_kg", "vitals.weight", "kg"],
];

export function hasVitals(v?: Vitals | null): v is Vitals {
  return !!v && Object.values(v).some((x) => x !== undefined && x !== null && x !== "");
}

/** The check-in as read-only rows, for the doctor's signed note and the patient's record. */
export function VitalsList({ vitals }: { vitals?: Vitals | null }) {
  if (!hasVitals(vitals)) return null;
  const rows: [string, string][] = [];
  if (vitals.complaint) rows.push([t("vitals.complaint"), vitals.complaint]);
  if (vitals.temperature_c !== undefined) rows.push([t("vitals.temperature"), `${vitals.temperature_c} °C`]);
  if (vitals.systolic !== undefined && vitals.diastolic !== undefined)
    rows.push([t("vitals.bp"), `${vitals.systolic}/${vitals.diastolic} mmHg`]);
  for (const [key, label, unit] of VITAL_FIELDS.slice(1)) {
    const v = vitals[key];
    if (v !== undefined) rows.push([t(label), `${v} ${unit}`]);
  }
  return (
    <div role="region" aria-label={t("vitals.title")} style={{ marginTop: 8 }}>
      <b>{t("vitals.title")}</b>
      <table style={{ marginTop: 4, borderCollapse: "collapse" }}>
        <tbody>
          {rows.map(([label, value]) => (
            <tr key={label}>
              <th scope="row" style={{ textAlign: "left", fontWeight: 400, paddingRight: 16, verticalAlign: "top" }}>{label}</th>
              <td style={{ whiteSpace: "pre-wrap" }}>{value}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
