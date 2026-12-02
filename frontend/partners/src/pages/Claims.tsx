import { useState } from "react";
import { StepHistory } from "@shared/StepHistory";
import { claimCheck, claimStep, downloadClaimAttachmentIncoming, getClaimHistory, getClaimsPage } from "../api";
import type { Claim, ClaimCheck } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import { OlderButton, usePagedLoad } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { Gate, useLoad } from "../useLoad";

const STATE: Record<Claim["state"], { text: MessageKey; kind: "ok" | "warn" | "info" | "bad" }> = {
  submitted: { text: "part.claim.toDecide", kind: "warn" }, approved: { text: "part.claim.approvedToPay", kind: "info" },
  declined: { text: "referrals.declined", kind: "bad" }, paid: { text: "bills.paid", kind: "ok" }, withdrawn: { text: "part.claim.withdrawn", kind: "info" },
};
const REASONS: [string, MessageKey][] = [
  ["not_covered", "part.claim.rNotCovered"], ["member_not_found", "part.claim.rNoMember"], ["duplicate", "part.claim.rDuplicate"],
  ["missing_information", "part.claim.rMissing"], ["other", "part.claim.rOther"],
];
const CHECK: Record<string, MessageKey> = {
  covered: "part.claim.cCovered", no_member: "part.claim.cNoMember", member_ended: "part.claim.cEnded",
  outside_dates: "part.claim.cDates", plan_inactive: "part.claim.cPlan", not_covered: "part.claim.cNotCovered",
};
const money = (minor: number, currency: string) => `${(minor / 100).toFixed(2)} ${currency}`;

function Row({ c, onChanged }: { c: Claim; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reason, setReason] = useState("not_covered");
  const [pay, setPay] = useState("");
  const [paidAmount, setPaidAmount] = useState("");   // in currency units; empty = the full amount
  const [paidOn, setPaidOn] = useState("");
  const [remittance, setRemittance] = useState("");
  const [approved, setApproved] = useState("");
  const [check, setCheck] = useState<ClaimCheck | null>(null);
  async function run(step: "approve" | "decline" | "pay") {
    setBusy(true); setError("");
    try { await claimStep(c.id, step, step === "decline" ? { reason } : step === "pay" ? {
      payment_ref: pay,
      ...(paidAmount.trim() ? { amount_paid_minor: Math.round(Number(paidAmount) * 100) } : {}),
      ...(paidOn ? { paid_on: paidOn } : {}),
      ...(remittance.trim() ? { remittance_advice: remittance.trim() } : {}),
    } : approved.trim() ? { approved_amount: Math.round(Number(approved) * 100) } : {}); onChanged(); }
    catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? (step === "pay" ? t("part.claim.giveRef") : t("part.claim.chooseReason"))
        : code === "CONFLICT_VERSION" ? t("part.claim.movedOn")
        : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  async function runCheck() {
    setBusy(true); setError("");
    try { setCheck(await claimCheck(c.id)); }
    catch (err) { setError(err instanceof Error ? err.message : t("part.claim.couldNotCheck")); }
    finally { setBusy(false); }
  }
  const state = STATE[c.state];
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{c.label} <Pill kind={state.kind}>{t(state.text)}</Pill></b>
        <small>{t("part.claim.meta", { from: c.from, member: c.member_id, category: c.category.replace(/_/g, " "), amount: money(c.amount_minor, c.currency), date: c.service_date, no: c.claim_no })}</small>
        {check && <small role="status">{t("part.claim.coverCheck")} <b>{CHECK[check.reason] ? t(CHECK[check.reason]) : check.reason}</b>{check.plan ? ` ${t("part.claim.plan", { plan: check.plan })}` : ""}.</small>}
        {c.state === "declined" && c.decision_reason && <small>{t("part.claim.yourReason", { reason: c.decision_reason.replace(/_/g, " ") })}</small>}
        {c.payment_ref && <small>{t("part.claim.yourPayRef", { ref: c.payment_ref })}{c.amount_paid_minor != null ? ` · ${t("part.claim.paidAmount", { amount: money(c.amount_paid_minor, c.currency) })}` : ""}{c.paid_on ? ` ${t("part.claim.on", { date: c.paid_on })}` : ""}</small>}
        {c.remittance_advice && <small><b>{t("part.claim.remittance")}</b> {c.remittance_advice}</small>}
        {c.attachments && c.attachments.length > 0 && (
          <div style={{ marginTop: 6 }}>
            <b>{t("part.claim.docs", { n: c.attachments.length })}</b>
            <ul style={{ margin: "4px 0" }}>
              {c.attachments.map((a) => (
                <li key={a.id} style={{ margin: "2px 0" }}>
                  {a.scan === "clean" ? (
                    <button className="btn ghost" disabled={busy} onClick={() => void downloadClaimAttachmentIncoming(c.id, a).catch((e: unknown) => setError(e instanceof Error ? e.message : t("clin.res.downloadFailed")))}>
                      {t("clin.res.download", { name: a.filename })}
                    </button>
                  ) : (
                    <span>{a.filename} ({a.scan === "pending" ? t("part.claim.scanWaiting") : t("part.claim.scanBlocked")})</span>
                  )}
                  <small> ({t("clin.res.kb", { n: Math.ceil(a.size / 1024) })})</small>
                </li>
              ))}
            </ul>
          </div>
        )}
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {c.state === "submitted" && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <button className="btn ghost" disabled={busy} onClick={() => void runCheck()}>{t("part.claim.checkCover")}</button>
          <input aria-label={t("part.claim.approveAmountFor", { no: c.claim_no })} placeholder={t("part.claim.approveAllPh", { amount: money(c.amount_minor, c.currency) })} inputMode="decimal" value={approved} onChange={(e) => setApproved(e.target.value)} style={{ maxWidth: 170 }} />
          <button className="btn" disabled={busy} onClick={() => void run("approve")}>{t("part.claim.approve")}</button>
          <select aria-label={t("part.claim.reasonFor", { no: c.claim_no })} value={reason} onChange={(e) => setReason(e.target.value)}>
            {REASONS.map(([v, l]) => <option key={v} value={v}>{t(l)}</option>)}
          </select>
          <button className="btn ghost" disabled={busy} onClick={() => void run("decline")}>{t("clin.ref.decline")}</button>
        </div>
      )}
      {c.state === "approved" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <input className="field" aria-label={t("part.claim.payRefFor", { no: c.claim_no })} placeholder={t("part.claim.payRefPh")} value={pay} onChange={(e) => setPay(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
            <input className="field" aria-label={t("part.claim.amountFor", { no: c.claim_no })} inputMode="decimal" placeholder={t("part.claim.amountPh", { currency: c.currency })} value={paidAmount} onChange={(e) => setPaidAmount(e.target.value)} style={{ width: 170 }} />
            <input className="field" type="date" aria-label={t("part.claim.dateFor", { no: c.claim_no })} value={paidOn} onChange={(e) => setPaidOn(e.target.value)} />
            <button className="btn" disabled={busy || pay.trim().length < 3} onClick={() => void run("pay")}>{t("part.claim.markPaid")}</button>
          </div>
          <input className="field" aria-label={t("part.claim.remittanceFor", { no: c.claim_no })} placeholder={t("part.claim.remittancePh")} value={remittance} onChange={(e) => setRemittance(e.target.value)} maxLength={500} style={{ width: "100%" }} />
        </div>
      )}
      <StepHistory label={c.claim_no} load={() => getClaimHistory(c.id)} />
    </div>
  );
}

export function Claims() {
  const [n, setN] = useState(0);              // changing the key loads everything again
  return <ClaimsInner key={n} onChanged={() => setN(n + 1)} />;
}

function ClaimsInner({ onChanged }: { onChanged: () => void }) {
  const first = useLoad(() => getClaimsPage(), 30_000);
  const list = usePagedLoad(first, (c) => getClaimsPage(c), (p) => p.claims, (c) => c.id);
  const waiting = (list.result.data ?? []).filter((c) => c.state === "submitted").length;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.nav.claims")}</h1>
        <p>{t("part.claim.lead")} {waiting > 0 ? t("part.claim.waiting", { n: waiting }) : ""}</p>
      </div></div>
      <div className="grid">
        <Card title={t("part.claim.toYou")}>
          <Gate result={list.result}>
            {(rows) => (
              <>
                {rows.length === 0 ? <div className="empty">{t("part.claim.none")}</div> : rows.map((c) => <Row key={c.id} c={c} onChanged={onChanged} />)}
                <OlderButton hasMore={list.hasMore} busy={list.busy} error={list.error} label={t("common.showOlderClaims")} onMore={list.more} />
              </>
            )}
          </Gate>
        </Card>
      </div>
    </>
  );
}
