import { useEffect, useState } from "react";
import { getIncidentNotices, getOverview, getReportingLimits, markIncidentReported, sendIncidentNotice, setIncidentCountry, setReportingLimit, type IncidentNotice, type IncidentRow, type ReportingLimit } from "../api";
import { Card, Pill } from "../ui";
import { formatWhen, t } from "@shared/i18n";

const LEVELS = ["sev0", "sev1", "sev2", "sev3", "unknown"] as const;

function message(e: unknown): string {
  return e instanceof Error ? e.message : t("common.didNotWork");
}

/** GHE-06 AT37 (DEV-452): how long there is to report an incident to each country's regulator.
 *  Nothing is preset: the limits are the law's. Only a safety officer sets them. */
export function ReportingLimitsCard({ canSet }: { canSet: boolean }) {
  const [rows, setRows] = useState<ReportingLimit[] | null>(null);
  const [form, setForm] = useState({ country: "", severity: "sev1", hours: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => getReportingLimits().then(setRows).catch((e) => { setError(message(e)); setRows([]); });
  useEffect(() => { void load(); }, []);
  async function save(country: string, severity: string, hours: number) {
    setBusy(true); setError("");
    try { await setReportingLimit(country, severity, hours); await load(); setForm({ country: "", severity: "sev1", hours: "" }); }
    catch (e) { setError(message(e)); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("plat.irep.limitsTitle")} sub={t("plat.irep.limitsSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows === null ? <div className="empty">{t("common.loading")}</div>
        : rows.length === 0 ? <div className="empty">{t("plat.irep.noLimits")}</div> : (
        <ul>{rows.map((r) => (
          <li key={`${r.country}-${r.severity}`}>
            {t("plat.irep.limitRow", { country: r.country, severity: r.severity.toUpperCase(), hours: r.hours })}
            {canSet && <>{" "}<button className="btn ghost" disabled={busy} onClick={() => void save(r.country, r.severity, 0)}>{t("plat.irep.remove")}</button></>}
          </li>
        ))}</ul>
      )}
      {canSet && (
        <form className="form-row" onSubmit={(e) => { e.preventDefault(); void save(form.country.trim().toUpperCase(), form.severity, Number(form.hours)); }}>
          <input aria-label={t("plat.irep.country")} placeholder={t("plat.irep.countryPlaceholder")} maxLength={2} value={form.country}
            onChange={(e) => setForm({ ...form, country: e.target.value })} />
          <select aria-label={t("plat.hazards.severity")} value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
            {LEVELS.map((k) => <option key={k} value={k}>{k.toUpperCase()}</option>)}
          </select>
          <input aria-label={t("plat.irep.hours")} type="number" min={1} max={8784} placeholder={t("plat.irep.hours")} value={form.hours}
            onChange={(e) => setForm({ ...form, hours: e.target.value })} />
          <button className="btn" type="submit" disabled={busy || !/^[A-Za-z]{2}$/.test(form.country.trim()) || !(Number(form.hours) >= 1)}>{t("plat.irep.setLimit")}</button>
        </form>
      )}
    </Card>
  );
}

/** One incident's regulator report (AT37) and clinic notices (AT40). */
export function IncidentReportingPanel({ row, canWrite, canAssess, onChanged }: {
  row: IncidentRow; canWrite: boolean; canAssess: boolean; onChanged: () => Promise<void>;
}) {
  const [country, setCountry] = useState(row.country);
  const [number, setNumber] = useState("");
  const [notices, setNotices] = useState<IncidentNotice[] | null>(null);
  const [clinics, setClinics] = useState<{ id: string; name: string }[]>([]);
  const [draft, setDraft] = useState({ clinic: "", message: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const open = row.status === "open";
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await onChanged(); if (notices) setNotices(await getIncidentNotices(row.id)); }
    catch (e) { setError(message(e)); }
    finally { setBusy(false); }
  }
  async function showNotices() {
    if (notices) { setNotices(null); return; }
    try {
      setNotices(await getIncidentNotices(row.id));
      if (canWrite && clinics.length === 0) {
        const o = await getOverview();
        setClinics(o.tenants.filter((c) => c.type === "provider_org" && c.status === "active").map((c) => ({ id: c.id, name: c.name })));
      }
    } catch (e) { setError(message(e)); }
  }
  const waiting = notices?.filter((n) => !n.acknowledged_at).length ?? 0;
  return (
    <>
      <span className="sub">
        {row.country ? t("plat.irep.reportTo", { country: row.country }) : t("plat.irep.noCountry")}{" "}
        {row.reported_at ? <Pill kind="ok">{t("plat.irep.reported", { when: formatWhen(row.reported_at), number: row.report_number })}</Pill>
          : row.report_overdue ? <Pill kind="bad">{t("plat.irep.overdue")}</Pill>
          : row.report_due_at ? <Pill kind="warn">{t("plat.irep.dueBy", { when: formatWhen(row.report_due_at) })}</Pill>
          : row.country ? <Pill kind="info">{t("plat.irep.noLimitSet")}</Pill> : null}
      </span>
      {row.report_due_at && !row.reported_at && open && <span className="sub">{t("plat.irep.cannotCloseReport")}</span>}
      {canAssess && open && !row.reported_at && (
        <span className="form-row">
          <input aria-label={t("plat.irep.country")} placeholder={t("plat.irep.countryPlaceholder")} maxLength={2} value={country}
            onChange={(e) => setCountry(e.target.value.toUpperCase())} />
          <button className="btn ghost" disabled={busy || country === row.country || !/^([A-Z]{2})?$/.test(country)}
            onClick={() => void run(() => setIncidentCountry(row.id, country))}>{t("plat.irep.setCountry")}</button>
          {row.country && <>
            <input aria-label={t("plat.irep.reportNumber")} placeholder={t("plat.irep.reportNumber")} maxLength={120} value={number}
              onChange={(e) => setNumber(e.target.value)} />
            <button className="btn" disabled={busy || !number.trim()} onClick={() => void run(() => markIncidentReported(row.id, number))}>{t("plat.irep.markReported")}</button>
          </>}
        </span>
      )}
      <span><button className="btn ghost" onClick={() => void showNotices()}>{notices ? t("plat.irep.hideNotices") : t("plat.irep.clinicNotices")}</button></span>
      {notices && (
        <div className="sub">
          {notices.length === 0 ? <div>{t("plat.irep.noNotices")}</div> : (
            <ul>{notices.map((n) => (
              <li key={n.public_id}>{n.clinic}: {n.message}{" "}
                {n.acknowledged_at ? <Pill kind="ok">{t("plat.irep.acknowledged", { when: formatWhen(n.acknowledged_at) })}</Pill>
                  : <Pill kind="warn">{t("plat.irep.waitingAck")}</Pill>}
                {n.acknowledgment_note && ` (${n.acknowledgment_note})`}
              </li>
            ))}</ul>
          )}
          {waiting > 0 && open && <div>{t("plat.irep.cannotCloseNotices")}</div>}
          {canWrite && open && (
            <span className="form-row">
              <select aria-label={t("plat.irep.clinic")} value={draft.clinic} onChange={(e) => setDraft({ ...draft, clinic: e.target.value })}>
                <option value="">{t("plat.irep.clinic")}</option>
                {clinics.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
              <textarea aria-label={t("plat.irep.noticeMessage")} placeholder={t("plat.irep.noticePlaceholder")} rows={2} maxLength={1000}
                value={draft.message} onChange={(e) => setDraft({ ...draft, message: e.target.value })} />
              <button className="btn" disabled={busy || !draft.clinic || draft.message.trim().length < 10}
                onClick={() => void run(() => sendIncidentNotice(row.id, draft.clinic, draft.message)).then(() => setDraft({ clinic: "", message: "" }))}>{t("plat.irep.send")}</button>
            </span>
          )}
        </div>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </>
  );
}
