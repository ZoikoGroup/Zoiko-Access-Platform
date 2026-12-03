import { useCallback, useEffect, useState } from "react";
import { ApiError, addPatientCoverage, checkCover, endPatientCoverage, getCoverChecks, listPatientCoverage, type CoverCheck } from "../api";
import type { CoverageRow } from "../types";
import { Card, Pill, Table } from "../ui";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const ANSWER: Record<CoverCheck["result"], { text: MessageKey; kind: "ok" | "bad" | "warn" }> = {
  eligible: { text: "ops.cov.covered", kind: "ok" },
  not_eligible: { text: "ops.cov.notCovered", kind: "bad" },
  unknown: { text: "ops.cov.unconfirmed", kind: "warn" },
};

/** Ask the insurer about one policy, and show what it last said. Only for a patient who shares. */
function Cover({ policy }: { policy: CoverageRow }) {
  const [latest, setLatest] = useState<CoverCheck | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    getCoverChecks(policy.id).then((all) => { if (live) setLatest(all[0] ?? null); }).catch(() => undefined);
    return () => { live = false; };
  }, [policy.id]);
  async function ask() {
    setBusy(true); setError("");
    try { setLatest(await checkCover(policy.id)); }
    catch (e) {
      const code = e instanceof ApiError ? e.code : "";
      setError(code === "RATE_LIMITED" ? t("ops.cov.tooOften")
        : code === "POLICY_DENIED" ? t("ops.cov.cannotCheck")
        : e instanceof Error ? e.message : t("ops.cov.couldNotCheck"));
    } finally { setBusy(false); }
  }
  return (
    <div>
      <button type="button" className="btn ghost" disabled={busy} onClick={() => void ask()} aria-label={t("ops.cov.checkWith", { insurer: policy.insurer })}>
        {busy ? t("ops.cov.asking") : t("ops.cov.check")}
      </button>
      {latest && (
        <small style={{ display: "block" }} role="status">
          <Pill kind={ANSWER[latest.result].kind}>{t(ANSWER[latest.result].text)}</Pill> {latest.reason_text}{latest.answered_by === "payer_plans" && <small>{latest.plan ? t("ops.cov.fromPlansPlan", { plan: latest.plan }) : t("ops.cov.fromPlans")}</small>}
          {" "}{t(latest.fresh ? "ops.cov.checked" : "ops.cov.checkedOld", { when: formatWhen(latest.checked_at) })} {latest.disclaimer}
        </small>
      )}
      {error && <small className="error" role="alert">{error}</small>}
    </div>
  );
}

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
        <Table headers={[t("ops.cov.colInsurer"), t("ops.cov.colPlan"), t("ops.cov.colMember"), t("ops.cov.colUntil"), t("ops.cov.colStatus"), t("ops.cov.colCover"), ""]}
          empty={t("ops.cov.none")}
          rows={rows.map((c) => [
            c.insurer, c.plan || "-", `…${c.member_last4}`, c.valid_until ?? t("ops.cov.noEnd"),
            <Pill key="s" kind={c.in_force ? "info" : "warn"}>{c.in_force ? t("ops.cov.current") : t("ops.cov.expired")}</Pill>,
            c.in_force ? <Cover key="c" policy={c} /> : "-",
            <button key="r" className="btn ghost" disabled={busy} onClick={() => void end(c.id)}>{t("ops.cov.remove")}</button>,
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
