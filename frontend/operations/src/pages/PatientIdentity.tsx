import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getIdentity, recordIdentityCheck, withdrawIdentityCheck } from "../api";
import type { IdentityData } from "../consoleTypes";
import { Card, Pill } from "../ui";

const DOCUMENT: [string, MessageKey][] = [
  ["passport", "ops.identity.docPassport"], ["national_id", "ops.identity.docNationalId"],
  ["driving_licence", "ops.identity.docDriving"], ["other_document", "ops.identity.docOther"],
];
const WITHDRAW: [string, MessageKey][] = [
  ["mistake", "ops.identity.wMistake"], ["fraud_concern", "ops.identity.wFraud"],
  ["document_expired", "ops.identity.wExpired"], ["other", "ops.identity.wOther"],
];
const WHY: Record<string, MessageKey> = {
  withdrawn: "ops.identity.whyWithdrawn",
  check_failed: "ops.identity.whyFailed",
  expired: "ops.identity.whyExpired",
  details_changed: "ops.identity.whyChanged",
};
const when = (iso: string) => new Date(iso).toLocaleString();

/** Whether this patient's identity has been checked, by whom, and the history of checks. Verified is only
 *  ever set by staff recording a check against an official document: a patient cannot set it. */
export function PatientIdentity({ person, onChanged }: { person: string; onChanged: () => void }) {
  const [data, setData] = useState<IdentityData | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ evidence_type: "passport", outcome: "passed", valid_days: "" });
  const [reason, setReason] = useState("mistake");
  const [withdrawing, setWithdrawing] = useState(false);

  const load = useCallback(async () => {
    try { setData(await getIdentity(person)); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [person]);
  useEffect(() => { setData(null); void load(); }, [load]);

  async function run(work: () => Promise<unknown>, success: string) {
    setBusy(true); setError(""); setNote("");
    try { await work(); setNote(success); await load(); onChanged(); }
    catch (e) {
      setError(e instanceof Error && e.message.includes("temporarily")
        ? t("ops.identity.errTemp")
        : e instanceof Error && e.message.includes("Validation")
        ? t("ops.identity.errVal")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }

  const id = data?.identity;
  return (
    <Card title={t("ops.identity.title")} sub={t("ops.identity.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
      {id === undefined ? <div className="empty">{t("common.loading")}</div> : (
        <>
          <p>
            <Pill kind={id.status === "verified" ? "ok" : "warn"}>{id.status === "verified" ? t("ops.identity.verifiedPill") : t("ops.identity.notVerifiedPill")}</Pill>{" "}
            {id.status === "verified"
              ? t("ops.identity.checkedBy", { clinic: id.clinic || t("ops.identity.aClinic"), on: id.checked_on ?? "", until: id.valid_until ? t("ops.identity.validUntilSuffix", { until: id.valid_until }) : "" })
              : WHY[id.why_not ?? ""] ? t(WHY[id.why_not ?? ""]) : t("ops.identity.noCheckRecorded")}
          </p>
          {id.under_review && (
            <div className="notice" role="status">{t("ops.identity.underReviewNotice")}</div>
          )}
          <div className="form-row">
            <label>{t("ops.identity.document")}
              <select value={form.evidence_type} onChange={(e) => setForm({ ...form, evidence_type: e.target.value })} aria-label={t("ops.identity.documentAria")}>
                {DOCUMENT.map(([v, key]) => <option key={v} value={v}>{t(key)}</option>)}
              </select>
            </label>
            <label>{t("ops.identity.result")}
              <select value={form.outcome} onChange={(e) => setForm({ ...form, outcome: e.target.value })} aria-label={t("ops.identity.resultAria")}>
                <option value="passed">{t("ops.identity.passed")}</option><option value="failed">{t("ops.identity.failed")}</option>
              </select>
            </label>
            <label>{t("ops.identity.validForDays")}
              <input type="number" min={1} max={3650} placeholder={t("ops.identity.daysPlaceholder")} value={form.valid_days} aria-label={t("ops.identity.validDaysAria")}
                onChange={(e) => setForm({ ...form, valid_days: e.target.value })} style={{ maxWidth: 110 }} />
            </label>
            <button className="btn" disabled={busy || id.under_review}
              onClick={() => void run(() => recordIdentityCheck(person, {
                evidence_type: form.evidence_type, outcome: form.outcome,
                ...(form.valid_days ? { valid_days: Number(form.valid_days) } : {}),
              }), form.outcome === "passed" ? t("ops.identity.recordedPassed") : t("ops.identity.recordedFailed"))}>
              {t("ops.identity.recordBtn")}
            </button>
          </div>
          {id.status === "verified" && (
            <div className="form-row">
              {!withdrawing
                ? <button className="btn ghost" onClick={() => setWithdrawing(true)}>{t("ops.providers.withdrawCheck")}</button>
                : (
                  <>
                    <select value={reason} onChange={(e) => setReason(e.target.value)} aria-label={t("ops.identity.withdrawAria")}>
                      {WITHDRAW.map(([v, key]) => <option key={v} value={v}>{t(key)}</option>)}
                    </select>
                    <button className="btn" disabled={busy} onClick={() => { setWithdrawing(false); void run(() => withdrawIdentityCheck(person, reason), t("ops.identity.withdrawnMsg")); }}>{t("ops.identity.yesWithdraw")}</button>
                    <button className="btn ghost" onClick={() => setWithdrawing(false)}>{t("ops.services.cancel")}</button>
                  </>
                )}
            </div>
          )}
          {data?.history && data.history.length > 0 && (
            <div className="sub">
              <b>{t("ops.identity.historyTitle")}</b>
              <ul>{data.history.map((h) => {
                const docKey = DOCUMENT.find(([v]) => v === h.evidence_type)?.[1];
                const wKey = WITHDRAW.find(([v]) => v === h.withdraw_reason)?.[1];
                return (
                  <li key={h.id}>{t("ops.identity.historyLine", {
                    when: when(h.checked_at),
                    doc: docKey ? t(docKey) : h.evidence_type,
                    outcome: h.outcome === "passed" ? t("ops.identity.outcomePassed") : t("ops.identity.outcomeFailed"),
                    by: h.by,
                    clinic: h.clinic ? ` (${h.clinic})` : "",
                    withdrawn: h.withdrawn ? t("ops.identity.withdrawnSuffix", { reason: wKey ? t(wKey) : (h.withdraw_reason ?? "") }) : "",
                  })}</li>
                );
              })}</ul>
            </div>
          )}
        </>
      )}
    </Card>
  );
}
