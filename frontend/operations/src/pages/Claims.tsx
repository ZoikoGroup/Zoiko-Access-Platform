import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { Authorizations } from "./SafetyCards";
import { StepHistory } from "@shared/StepHistory";
import { deleteClaimAttachment, downloadClaimAttachmentSent, getPatients, listClaimPayers, listClaimsPage, sendClaim, uploadClaimAttachment, withdrawClaim, getClaimHistory } from "../api";
import type { Claim, ClaimState, PatientRow } from "../types";
import { Card, Pill, type PillKind } from "../ui";

const STATE: Record<ClaimState, { textKey: MessageKey; kind: PillKind }> = {
  submitted: { textKey: "ops.claims.stateSubmitted", kind: "info" }, approved: { textKey: "ops.claims.stateApproved", kind: "ok" },
  declined: { textKey: "ops.claims.stateDeclined", kind: "bad" }, paid: { textKey: "ops.claims.statePaid", kind: "ok" }, withdrawn: { textKey: "ops.claims.stateWithdrawn", kind: "info" },
};
const REASON: Record<string, MessageKey> = {
  not_covered: "ops.claims.reasonNotCovered", member_not_found: "ops.claims.reasonMemberNotFound",
  duplicate: "ops.claims.reasonDuplicate", missing_information: "ops.claims.reasonMissingInfo", other: "ops.claims.reasonOther",
};
const money = (minor: number, currency: string) => `${(minor / 100).toFixed(2)} ${currency}`;
const today = () => new Date().toISOString().slice(0, 10);

function Row({ c, onDone }: { c: Claim; onDone: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);

  async function withdraw() {
    setBusy(true); setError("");
    try { await withdrawClaim(c.id); await onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true); setError("");
    try {
      await uploadClaimAttachment(c.id, file);
      e.target.value = "";
      await onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("ops.claims.uploadFailed"));
    } finally {
      setUploading(false);
    }
  }

  async function handleDeleteAttachment(attId: string) {
    setBusy(true); setError("");
    try {
      await deleteClaimAttachment(c.id, attId);
      await onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("ops.claims.deleteFailed"));
    } finally {
      setBusy(false);
    }
  }

  const state = STATE[c.state];
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{c.label} <Pill kind={state.kind}>{t(state.textKey)}</Pill></b>
        <small>{t("ops.claims.metaLine", { payer: c.payer, patient: c.patient_name || c.patient, tail: c.member_tail, money: money(c.amount_minor, c.currency), date: c.service_date, claimNo: c.claim_no })}</small>
        {c.state === "declined" && c.decision_reason && <small>{t("ops.claims.reasonGiven", { reason: REASON[c.decision_reason] ? t(REASON[c.decision_reason]) : c.decision_reason })}</small>}
        {c.state === "paid" && c.payment_ref && <small>{t("ops.claims.paymentRef", {
          ref: c.payment_ref,
          paid: c.amount_paid_minor != null ? t("ops.claims.paidPart", { amount: (c.amount_paid_minor / 100).toFixed(2), currency: c.currency, less: c.amount_paid_minor < c.amount_minor ? t("ops.claims.lessThanClaimed") : "" }) : "",
          on: c.paid_on ? t("ops.claims.paidOn", { date: c.paid_on }) : "",
        })}</small>}
        {c.remittance_advice && <small><b>{t("ops.claims.remittanceAdvice")}</b> {c.remittance_advice}</small>}
        {c.attachments && c.attachments.length > 0 && (
          <div style={{ marginTop: 6 }}>
            <b>{t("ops.claims.supportingDocs", { count: c.attachments.length })}</b>
            <ul style={{ margin: "4px 0" }}>
              {c.attachments.map((a) => (
                <li key={a.id} style={{ margin: "2px 0" }}>
                  {a.scan === "clean" ? (
                    <button className="btn ghost" disabled={busy} onClick={() => void downloadClaimAttachmentSent(c.id, a).catch((e: unknown) => setError(e instanceof Error ? e.message : t("ops.claims.downloadFailed")))}>
                      {t("ops.claims.downloadFile", { name: a.filename })}
                    </button>
                  ) : (
                    <span>{a.filename} ({a.scan === "pending" ? t("ops.claims.scanPending") : t("ops.claims.scanBlocked")})</span>
                  )}
                  <small>{t("ops.claims.sizeKb", { kb: Math.ceil(a.size / 1024) })}</small>
                  {c.state === "submitted" && (
                    <button className="btn ghost" style={{ marginLeft: 8 }} disabled={busy} onClick={() => void handleDeleteAttachment(a.id)}>{t("ops.services.remove")}</button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 4 }}>
        {c.state === "submitted" && (
          <>
            {(c.attachments?.length ?? 0) < 3 && (
              <label className="btn ghost" style={{ cursor: busy || uploading ? "default" : "pointer" }}>
                {uploading ? t("ops.claims.uploading") : t("ops.claims.addSupportingDoc")}
                <input type="file" accept=".pdf,image/png,image/jpeg" disabled={busy || uploading} onChange={(e) => void handleUpload(e)} style={{ display: "none" }} />
              </label>
            )}
            <button className="btn ghost" disabled={busy || uploading} onClick={() => void withdraw()}>{t("ops.claims.withdrawClaim")}</button>
          </>
        )}
      </div>
      <StepHistory label={c.claim_no} load={() => getClaimHistory(c.id)} />
    </div>
  );
}

function Send({ payers, patients, onDone }: { payers: { id: string; name: string }[]; patients: PatientRow[]; onDone: () => Promise<void> }) {
  const [f, setF] = useState({ payer: payers[0]?.id ?? "", patient: patients[0]?.id ?? "", member_id: "", category: "general_physician", label: "", amount: "", currency: "GBP", service_date: today() });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = (k: string, v: string) => setF((cur) => ({ ...cur, [k]: v }));
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const pence = Math.round(Number(f.amount) * 100);
    try {
      await sendClaim({ ...f, amount: pence });
      setF((cur) => ({ ...cur, label: "", amount: "", member_id: "" })); await onDone();
    } catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? t("ops.claims.validationFailed")
        : code === "CONFLICT_VERSION" ? t("ops.claims.conflictOpen")
        : code === "POLICY_DENIED" || code === "SUBJECT_LINK_UNVERIFIED" ? t("ops.claims.cannotClaimPatient")
        : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  return (
    <form className="profile-form" onSubmit={(e) => void submit(e)}>
      <label>{t("ops.claims.payer")}
        <select value={f.payer} onChange={(e) => set("payer", e.target.value)}>
          {payers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>
      <label>{t("ops.lists.colPatient")}
        <select value={f.patient} onChange={(e) => set("patient", e.target.value)}>
          {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
        </select>
      </label>
      <label>{t("ops.claims.memberId")}<input value={f.member_id} onChange={(e) => set("member_id", e.target.value)} required maxLength={40} /></label>
      <label>{t("ops.claims.serviceKind")}<input value={f.category} onChange={(e) => set("category", e.target.value)} required maxLength={40} /></label>
      <label>{t("ops.claims.whatWasDone")}<input value={f.label} onChange={(e) => set("label", e.target.value)} required maxLength={80} /></label>
      <label>{t("ops.claims.amount")}<input type="number" min="0.01" step="0.01" value={f.amount} onChange={(e) => set("amount", e.target.value)} required /></label>
      <label>{t("ops.claims.currency")}<input value={f.currency} onChange={(e) => set("currency", e.target.value.toUpperCase())} required maxLength={3} /></label>
      <label>{t("ops.claims.serviceDate")}<input type="date" value={f.service_date} max={today()} onChange={(e) => set("service_date", e.target.value)} required /></label>
      <small>{t("ops.claims.privacyNote")}</small>
      {error && <div className="error" role="alert">{error}</div>}
      <div><button className="btn" type="submit" disabled={busy || !f.payer || !f.patient || !f.member_id.trim() || !f.label.trim() || !f.amount}>{busy ? t("ops.messages.sending") : t("ops.claims.sendClaim")}</button></div>
    </form>
  );
}

const getClaims = (p: { claims: Claim[] }) => p.claims;
const claimKey = (c: Claim) => c.id;

export function Claims() {
  const { rows, applyFirst, loadOlder, hasMore, busy, error: moreError } = usePagedList(listClaimsPage, getClaims, claimKey);
  const [payers, setPayers] = useState<{ id: string; name: string }[] | null>(null);
  const [patients, setPatients] = useState<PatientRow[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const [r, p, pt] = await Promise.all([listClaimsPage(), listClaimPayers(), getPatients()]);
      applyFirst(r); setPayers(p); setPatients(pt); setError("");
    } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [applyFirst]);
  useEffect(() => { void load(); }, [load]);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.claims")}</h1>
        <p>{t("ops.claims.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {payers && patients && <div className="grid"><Authorizations payers={payers} patients={patients} /></div>}
      <div className="grid">
        <Card title={t("ops.claims.yourClaimsTitle", { count: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
            ? <div className="empty">{t("ops.claims.noClaimsYet")}</div>
            : rows.map((c) => <Row key={c.id} c={c} onDone={load} />)}
          <OlderButton hasMore={hasMore} busy={busy} error={moreError} label={t("common.showOlderClaims")} onMore={loadOlder} />
        </Card>
        <Card title={t("ops.claims.sendAClaim")}>
          {payers === null || patients === null ? <div className="empty">{t("common.loading")}</div>
            : payers.length === 0 ? <div className="empty">{t("ops.claims.noPayer")}</div>
            : <Send payers={payers} patients={patients} onDone={load} />}
        </Card>
      </div>
    </>
  );
}
