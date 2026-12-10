import { useCallback, useEffect, useState } from "react";
import { t, formatWhen } from "@shared/i18n";
import { addCriticalProtocol, addDutyShift, endCriticalProtocol, endDutyShift, getCriticalCover, type CriticalCover } from "../api";
import { Card, Pill } from "../ui";

const EMPTY_SHIFT = { doctor: "", until: "" };
const EMPTY_PROTOCOL = { partner: "", agreement: "", review_on: "" };

/** Who is on duty for critical results and what was agreed with each partner (DEV-593). Shown to
 *  the administrator only: anybody else is refused, and the card stays away. */
export function CriticalCoverCard() {
  const [data, setData] = useState<CriticalCover | null>(null);
  const [shift, setShift] = useState(EMPTY_SHIFT);
  const [protocol, setProtocol] = useState(EMPTY_PROTOCOL);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => { setData(await getCriticalCover().catch(() => null)); }, []);
  useEffect(() => { void load(); }, [load]);
  async function run(work: () => Promise<unknown>, after?: () => void) {
    setBusy(true); setError("");
    try { await work(); after?.(); await load(); }
    catch (e) {
      const fields = (e as { fields?: string[] }).fields ?? [];
      setError(fields.includes("duty_rota") ? t("ops.cover.nobodyOnDuty") : (e as { code?: string }).code === "VALIDATION_FAILED" ? t("ops.cover.check") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  if (!data) return null;
  return (
    <Card title={t("ops.cover.title")} sub={t("ops.cover.sub")}>
      <p><Pill kind={data.covered_now ? "ok" : "warn"}>{data.covered_now ? t("ops.cover.covered") : t("ops.cover.notCovered")}</Pill></p>
      {error && <div className="error" role="alert">{error}</div>}
      {data.shifts.map((s) => (
        <div key={s.id} className="appt"><div className="info">
          <b>{s.doctor}</b>
          <small>{t("ops.cover.fromUntil", { from: formatWhen(s.starts_at), until: formatWhen(s.ends_at) })}</small>
        </div>
          <button className="btn ghost" disabled={busy} onClick={() => void run(() => endDutyShift(s.id))}>{t("ops.cover.endShift")}</button>
        </div>
      ))}
      <form className="profile-form" onSubmit={(e) => {
        e.preventDefault();
        void run(() => addDutyShift({ doctor: shift.doctor, ends_at: new Date(shift.until).toISOString() }), () => setShift(EMPTY_SHIFT));
      }}>
        <label>{t("ops.cover.doctor")}
          <select value={shift.doctor} onChange={(e) => setShift({ ...shift, doctor: e.target.value })}>
            <option value="">{t("ops.cover.choose")}</option>
            {data.doctors.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
        </label>
        <label>{t("ops.cover.until")}<input type="datetime-local" value={shift.until} onChange={(e) => setShift({ ...shift, until: e.target.value })} /></label>
        <div><button className="btn" type="submit" disabled={busy || !shift.doctor || !shift.until}>{t("ops.cover.addShift")}</button></div>
      </form>
      <h3 style={{ marginTop: 24 }}>{t("ops.cover.procedures")}</h3>
      {data.protocols.length === 0 && <div className="empty">{t("ops.cover.noProcedures")}</div>}
      {data.protocols.map((p) => (
        <div key={p.id} className="appt"><div className="info">
          <b>{p.partner_name} {!p.in_force && <Pill kind="bad">{t("ops.cover.lapsed")}</Pill>}</b>
          <small>{p.agreement}</small>
          <small>{t("ops.cover.reviewBy", { date: p.review_on })}</small>
        </div>
          <button className="btn ghost" disabled={busy} onClick={() => void run(() => endCriticalProtocol(p.id))}>{t("ops.cover.endProcedure")}</button>
        </div>
      ))}
      <form className="profile-form" onSubmit={(e) => {
        e.preventDefault();
        void run(() => addCriticalProtocol(protocol), () => setProtocol(EMPTY_PROTOCOL));
      }}>
        <label>{t("ops.cover.partner")}
          <select value={protocol.partner} onChange={(e) => setProtocol({ ...protocol, partner: e.target.value })}>
            <option value="">{t("ops.cover.choose")}</option>
            {data.partners.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label>{t("ops.cover.agreement")}<textarea rows={2} maxLength={300} value={protocol.agreement} onChange={(e) => setProtocol({ ...protocol, agreement: e.target.value })} /></label>
        <label>{t("ops.cover.review")}<input type="date" value={protocol.review_on} onChange={(e) => setProtocol({ ...protocol, review_on: e.target.value })} /></label>
        <div><button className="btn" type="submit" disabled={busy || !protocol.partner || protocol.agreement.trim().length < 10 || !protocol.review_on}>{t("ops.cover.addProcedure")}</button></div>
      </form>
    </Card>
  );
}
