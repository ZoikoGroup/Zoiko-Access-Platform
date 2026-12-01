import { useState } from "react";
import { t } from "@shared/i18n";
import { decideRetention, decideRetentionBatch, getRetention, prepareRetentionBatch, proposeRetention, type RetentionBatch, type RetentionClass, type Staff } from "../api";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill } from "../ui";
import { NoStaff } from "./Appointments";

function days(n: number | null): string {
  if (n === null) return t("ops.retention.noLimit");
  return n % 365 === 0
    ? t(n === 365 ? "ops.retention.yearsOne" : "ops.retention.yearsMany", { count: n / 365 })
    : t("ops.retention.daysCount", { count: n });
}

/** One kind of data: the rule in force, any proposal waiting for a second administrator, and how
 * many records are past the period. Nothing is ever deleted by the product (DEV-213). */
function Kind({ c, canSet, batch, onDone }: { c: RetentionClass; canSet: boolean; batch?: RetentionBatch; onDone: () => void }) {
  const [period, setPeriod] = useState("");
  const [basis, setBasis] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); setPeriod(""); setBasis(""); onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  const n = period.trim() === "" ? null : Number(period);
  const periodOk = n === null || (Number.isInteger(n) && n >= 1 && n <= 36500);
  const basisOk = basis.trim().length >= 3 && basis.trim().length <= 300;
  return (
    <Card title={c.label} sub={t("ops.retention.ageFrom", { from: c.age_from })}>
      <p>
        {c.rule ? <>{t("ops.retention.keptFor")}<b>{days(c.rule.period_days)}</b> <small>({c.rule.basis})</small></>
          : <><Pill kind="warn">{t("ops.retention.noRule")}</Pill>{t("ops.retention.noRuleBody")}</>}
      </p>
      {c.suggested_days !== null && !c.rule && (
        <p><small>{t("ops.retention.suggested", { days: days(c.suggested_days) })}</small></p>
      )}
      {c.past_period !== null && (
        <p>{c.past_period === 0 ? t("ops.retention.nonePast")
          : <><b>{c.past_period}</b> {t(c.past_period === 1 ? "ops.retention.pastOne" : "ops.retention.pastMany")}{t("ops.retention.pastTail")}{c.can_anonymise
            ? t("ops.retention.canAnonymiseHint")
            : t("ops.retention.countedOnlyHint")}</>}</p>
      )}
      {batch && (
        <div className="form-row">
          <span>{t("ops.retention.batchPrefix")}<b>{batch.expected_count}</b>{t("ops.retention.batchMiddle", { records: t(batch.expected_count === 1 ? "ops.retention.recOne" : "ops.retention.recMany"), date: batch.cutoff.slice(0, 10) })}<Pill kind="warn">{t("ops.retention.waitingSecondAdmin")}</Pill></span>{" "}
          {canSet && <>
            <button className="btn" disabled={busy} onClick={() => void run(() => decideRetentionBatch(batch.public_id, "approve"))}>{t("ops.retention.approveAnonymise")}</button>{" "}
            <button className="btn ghost" disabled={busy} onClick={() => void run(() => decideRetentionBatch(batch.public_id, "withdraw"))}>{t("ops.services.withdraw")}</button>
          </>}
        </div>
      )}
      {canSet && !batch && c.can_anonymise && (c.past_period ?? 0) > 0 && (
        <div className="form-row">
          <button className="btn" disabled={busy} onClick={() => void run(() => prepareRetentionBatch(c.data_class))}>{t("ops.retention.prepareBatch")}</button>
        </div>
      )}
      {c.proposal && (
        <div className="form-row">
          <span>{t("ops.retention.proposedPrefix")}<b>{days(c.proposal.period_days)}</b> <small>({c.proposal.basis})</small> <Pill kind="warn">{t("ops.retention.waitingSecondAdmin")}</Pill></span>{" "}
          {canSet && <>
            <button className="btn" disabled={busy} onClick={() => void run(() => decideRetention(c.proposal!.public_id, "approve"))}>{t("ops.settings.approve")}</button>{" "}
            <button className="btn ghost" disabled={busy} onClick={() => void run(() => decideRetention(c.proposal!.public_id, "withdraw"))}>{t("ops.services.withdraw")}</button>
          </>}
        </div>
      )}
      {canSet && !c.proposal && (
        <div className="form-row">
          {c.suggested_days !== null && (
            <button className="btn ghost" type="button" onClick={() => { setPeriod(String(c.suggested_days)); if (!basis) setBasis(t("ops.retention.suggestedBasis")); }}>{t("ops.retention.useSuggestion")}</button>
          )}{" "}
          <label>{t("ops.retention.daysToKeep")}
            <input type="number" min={1} max={36500} value={period} onChange={(e) => setPeriod(e.target.value)} aria-label={t("ops.retention.daysToKeepAria", { label: c.label })} style={{ maxWidth: 120 }} />
          </label>{" "}
          <label>{t("ops.retention.basisLabel")}
            <input value={basis} maxLength={300} onChange={(e) => setBasis(e.target.value)} aria-label={t("ops.retention.basisAria", { label: c.label })} />
          </label>{" "}
          <button className="btn" disabled={busy || !periodOk || !basisOk} onClick={() => void run(() => proposeRetention(c.data_class, n, basis.trim()))}>{t("ops.retention.propose")}</button>
        </div>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </Card>
  );
}

export function Retention({ staff }: { staff: Staff | null }) {
  const [version, setVersion] = useState(0);
  const result = useLoad(getRetention, 60_000, version);
  if (!staff) return <NoStaff />;
  return (
    <Gate result={result}>
      {(r) => (
        <>
          <div className="hero"><div>
            <h1>{t("ops.nav.retention")}</h1>
            <p>{t("ops.retention.lead", { org: staff.organizationName, count: r.patients_on_hold, patientWord: t(r.patients_on_hold === 1 ? "ops.retention.patientOne" : "ops.retention.patientMany") })}</p>
            {!r.can_set && <p><small>{t("ops.retention.onlyAdmin")}</small></p>}
          </div></div>
          <div className="grid">
            {r.classes.map((c) => <Kind key={c.data_class} c={c} canSet={r.can_set} batch={r.batches.find((b) => b.data_class === c.data_class && b.status === "prepared")} onDone={() => setVersion((v) => v + 1)} />)}
          </div>
        </>
      )}
    </Gate>
  );
}
