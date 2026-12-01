import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { addPatientCoverage, endPatientCoverage, listPatientCoverage } from "../api";
import type { CoverageRow } from "../types";
import { Card, Pill, Table } from "../ui";

/** A patient's insurance, for the front desk. The member number is shown only by its last four characters. */
export function PatientCoverage({ person }: { person: string }) {
  const [rows, setRows] = useState<CoverageRow[] | null>(null);
  const [shared, setShared] = useState(true);            // false: the patient has not chosen to share it
  const [insurer, setInsurer] = useState("");
  const [plan, setPlan] = useState("");
  const [member, setMember] = useState("");
  const [until, setUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { const got = await listPatientCoverage(person); setRows(got.coverage); setShared(got.shared); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.cov.couldNotLoad")); }
  }, [person]);

  useEffect(() => { setRows(null); void load(); }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await addPatientCoverage(person, { insurer, plan, member_id: member, valid_until: until });
      setInsurer(""); setPlan(""); setMember(""); setUntil("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("ops.pdetails.couldNotSave"));
    } finally { setBusy(false); }
  }

  async function end(id: string) {
    setBusy(true); setError("");
    try { await endPatientCoverage(id); await load(); }
    catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  return (
    <Card title={t("ops.cov.title")} sub={t("ops.cov.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows !== null && !shared && (
        <div className="notice" role="status">
          {t("ops.cov.hiddenNotice")}
        </div>
      )}
      {rows === null ? <div className="empty">{t("common.loading")}</div> : !shared ? null : (
        <Table headers={[t("ops.cov.colInsurer"), t("ops.cov.colPlan"), t("ops.cov.colMemberNo"), t("ops.cov.colUntil"), t("ops.services.colStatus"), ""]}
          empty={t("ops.cov.empty")}
          rows={rows.map((c) => [
            c.insurer, c.plan || "-", `…${c.member_last4}`, c.valid_until ?? t("ops.insurance.noEndDate"),
            <Pill key="s" kind={c.in_force ? "info" : "warn"}>{c.in_force ? t("ops.cov.datesCurrent") : t("ops.cov.expired")}</Pill>,
            <button key="r" className="btn ghost" disabled={busy} onClick={() => void end(c.id)}>{t("ops.services.remove")}</button>,
          ])} />
      )}
      <form className="form-row" onSubmit={(e) => void add(e)}>
        <input aria-label={t("ops.cov.colInsurer")} placeholder={t("ops.cov.colInsurer")} value={insurer} maxLength={80}
          onChange={(e) => setInsurer(e.target.value)} required />
        <input aria-label={t("ops.cov.colPlan")} placeholder={t("ops.cov.planOptional")} value={plan} maxLength={80}
          onChange={(e) => setPlan(e.target.value)} />
        <input aria-label={t("ops.cov.memberNumber")} placeholder={t("ops.cov.memberNumber")} value={member} maxLength={40}
          onChange={(e) => setMember(e.target.value)} required autoComplete="off" />
        <input aria-label={t("ops.insurance.colValidUntil")} type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
        <button className="btn" type="submit" disabled={busy || !insurer.trim() || !member.trim()}>{t("ops.cov.add")}</button>
      </form>
    </Card>
  );
}
