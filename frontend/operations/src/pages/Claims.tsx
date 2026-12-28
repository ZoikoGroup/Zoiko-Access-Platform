import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { OlderButton, mergeUnique } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { Authorizations } from "./SafetyCards";
import { StepHistory } from "@shared/StepHistory";
import { deleteClaimAttachment, downloadClaimAttachmentSent, getPatients, listClaimPayers, getInvoices, listClaimsPage, sendClaim, listPatientCoverage, uploadClaimAttachment, withdrawClaim, getClaimHistory, type ListFilter } from "../api";
import { FilterBar } from "../FilterBar";
import { allRows, saveCsv } from "../listCsv";
import type { Claim, ClaimState, CoverageRow, InvoiceRow, PatientRow } from "../types";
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
/** What of a bill no credit note and no claim has taken yet (the server checks this again). */
const coverable = (i: InvoiceRow) => i.total_minor - i.credited_minor - (i.insurer_minor ?? 0) - (i.insurer_back_minor ?? 0);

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
        {c.invoice_number && <small>{t("ops.claims.forBill", { number: c.invoice_number })}</small>}
        <small>{c.policy_checked ? t("ops.claims.policyChecked") : t("ops.claims.policyNotChecked")}</small>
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
                    <button className="btn ghost" style={{ marginInlineStart: 8 }} disabled={busy} onClick={() => void handleDeleteAttachment(a.id)}>{t("ops.services.remove")}</button>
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
  const [bill, setBill] = useState("");
  const [bills, setBills] = useState<InvoiceRow[]>([]);
  // The chosen patient's bills a claim can cover. Someone who may not see bills simply gets none.
  const [billsAsked, setBillsAsked] = useState(0);
  // DEV-749: the patient's policies on file; a claim made against one takes its member id.
  const [policies, setPolicies] = useState<CoverageRow[]>([]);
  const [cover, setCover] = useState("");
  useEffect(() => {
    let current = true;
    setCover(""); setPolicies([]);
    if (f.patient) {
      listPatientCoverage(f.patient)
        .then((r) => { if (current) { const live = r.coverage.filter((c) => c.status === "active"); setPolicies(live); } })
        .catch(() => undefined);
    }
    return () => { current = false; };
  }, [f.patient]);
  useEffect(() => {
    let current = true;
    setBill(""); setBills([]);
    if (f.patient) {
      getInvoices(undefined, { person: f.patient })
        .then((r) => { if (current) setBills(r.invoices.filter((i) => (i.status === "issued" || i.status === "paid") && coverable(i) > 0)); })
        .catch(() => undefined);
    }
    return () => { current = false; };
  }, [f.patient, billsAsked]);
  function chooseBill(id: string) {
    setBill(id);
    const found = bills.find((i) => i.public_id === id);
    if (found) setF((cur) => ({ ...cur, currency: found.currency, amount: (coverable(found) / 100).toFixed(2) }));
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const pence = Math.round(Number(f.amount) * 100);
    try {
      await sendClaim({ ...f, amount: pence, ...(bill ? { invoice: bill } : {}), ...(cover ? { coverage: cover, member_id: "" } : {}) });
      setF((cur) => ({ ...cur, label: "", amount: "", member_id: "" })); setBillsAsked((n) => n + 1); await onDone();
    } catch (err) {
      const code = (err as { code?: string }).code;
      const fields = (err as { fields?: string[] }).fields ?? [];
      const why = fields.find((x) => x === "coverage" || x.startsWith("coverage_"));
      setError(why ? t(POLICY_PROBLEM[why] ?? "ops.claims.policyProblem")
        : fields.includes("member_id") && cover ? t("ops.claims.policyMemberDiffers")
        : fields.includes("amount_over_bill") ? t("ops.claims.overBill")
        : code === "VALIDATION_FAILED" ? t("ops.claims.validationFailed")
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
      <label>{t("ops.claims.coversBill")}
        <select value={bill} onChange={(e) => chooseBill(e.target.value)}>
          <option value="">{t("ops.claims.noBill")}</option>
          {bills.map((i) => <option key={i.public_id} value={i.public_id}>{`${i.number} · ${money(coverable(i), i.currency)}${i.status === "paid" ? ` · ${t("ops.billing.statusPaid")}` : ""}`}</option>)}
        </select>
      </label>
      <label>{t("ops.claims.policyOnFile")}
        <select value={cover} onChange={(e) => setCover(e.target.value)}>
          <option value="">{policies.length ? t("ops.claims.noPolicyChosen") : t("ops.claims.noPolicyOnFile")}</option>
          {policies.map((p) => <option key={p.id} value={p.id}>{`${p.insurer}${p.plan ? ` · ${p.plan}` : ""} · ····${p.member_last4}`}</option>)}
        </select>
      </label>
      {cover
        ? <small>{t("ops.claims.memberFromPolicy")}</small>
        : <label>{t("ops.claims.memberId")}<input value={f.member_id} onChange={(e) => set("member_id", e.target.value)} required maxLength={40} /></label>}
      <label>{t("ops.claims.serviceKind")}<input value={f.category} onChange={(e) => set("category", e.target.value)} required maxLength={40} /></label>
      <label>{t("ops.claims.whatWasDone")}<input value={f.label} onChange={(e) => set("label", e.target.value)} required maxLength={80} /></label>
      <label>{t("ops.claims.amount")}<input type="number" min="0.01" step="0.01" value={f.amount} onChange={(e) => set("amount", e.target.value)} required /></label>
      <label>{t("ops.claims.currency")}<input value={f.currency} onChange={(e) => set("currency", e.target.value.toUpperCase())} required maxLength={3} /></label>
      <label>{t("ops.claims.serviceDate")}<input type="date" value={f.service_date} max={today()} onChange={(e) => set("service_date", e.target.value)} required /></label>
      <small>{t("ops.claims.privacyNote")}</small>
      {error && <div className="error" role="alert">{error}</div>}
      <div><button className="btn" type="submit" disabled={busy || !f.payer || !f.patient || (!cover && !f.member_id.trim()) || !f.label.trim() || !f.amount}>{busy ? t("ops.messages.sending") : t("ops.claims.sendClaim")}</button></div>
    </form>
  );
}

const POLICY_PROBLEM: Record<string, MessageKey> = {
  coverage: "ops.claims.policyMustSay", "coverage_payer": "ops.claims.policyOtherInsurer",
  "coverage_not_in_force": "ops.claims.policyNotInForce", "coverage_not_shared": "ops.claims.policyNotShared",
};

const claimKey = (c: Claim) => c.id;

export function Claims() {
  const [rows, setRows] = useState<Claim[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [moreError, setMoreError] = useState("");
  const [filter, setFilter] = useState<ListFilter>({});
  const [downloading, setDownloading] = useState(false);
  const [note, setNote] = useState("");
  const [payers, setPayers] = useState<{ id: string; name: string }[] | null>(null);
  const [patients, setPatients] = useState<PatientRow[] | null>(null);
  const [error, setError] = useState("");
  const searching = Object.values(filter).some(Boolean);
  const load = useCallback(async () => {
    try {
      const [r, p, pt] = await Promise.all([listClaimsPage(null, filter), listClaimPayers(), getPatients()]);
      setRows(r.claims); setNext(r.next_cursor ?? null); setPayers(p); setPatients(pt); setError(""); setMoreError("");
    } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [filter]);
  useEffect(() => { void load(); }, [load]);
  async function loadOlder() {
    if (!next || busy) return;
    setBusy(true); setMoreError("");
    try {
      const r = await listClaimsPage(next, filter);
      setRows((cur) => mergeUnique(cur ?? [], r.claims, claimKey)); setNext(r.next_cursor ?? null);
    } catch (e) { setMoreError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
    finally { setBusy(false); }
  }
  async function download() {
    setDownloading(true); setError(""); setNote("");
    try {
      const got = await allRows(async (cursor) => { const r = await listClaimsPage(cursor, filter); return { rows: r.claims, next: r.next_cursor }; });
      const amount = (minor: number | null | undefined) => (minor === null || minor === undefined ? "" : (minor / 100).toFixed(2));
      saveCsv("zoiko-claims",
        ["Claim", "State", "Payer", "Patient reference", "Covers bill", "What was done", "Service date", "Currency", "Claimed", "Paid", "Paid on", "Payment reference"],
        got.rows.map((c) => [c.claim_no, c.state, c.payer, c.patient, c.invoice_number ?? "", c.label, c.service_date, c.currency, amount(c.amount_minor), amount(c.amount_paid_minor), c.paid_on ?? "", c.payment_ref ?? ""]));
      if (got.cut) setNote(t("ops.find.cut", { count: got.rows.length }));
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setDownloading(false); }
  }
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
          <FilterBar label={t("ops.find.claimsLabel")} searchLabel={t("ops.find.claimWords")} searchMax={80} applied={filter}
            onSearch={(f) => { setNote(""); setRows(null); setFilter({ ...f }); }} onDownload={() => void download()} downloading={downloading}
            choices={[
              { key: "state", label: t("ops.find.status"), any: t("ops.find.allStatuses"), options: (Object.keys(STATE) as ClaimState[]).map((k) => ({ value: k, label: t(STATE[k].textKey) })) },
              { key: "payer", label: t("ops.find.payer"), any: t("ops.find.allPayers"), options: (payers ?? []).map((p) => ({ value: p.id, label: p.name })) },
              { key: "patient", label: t("ops.find.patient"), any: t("ops.find.allPatients"), options: (patients ?? []).map((p) => ({ value: p.id, label: p.patient_name || p.id })) },
            ]} />
          {note && <div className="notice" role="status">{note}</div>}
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
            ? <div className="empty">{searching ? t("ops.find.noClaim") : t("ops.claims.noClaimsYet")}</div>
            : rows.map((c) => <Row key={c.id} c={c} onDone={load} />)}
          <OlderButton hasMore={Boolean(next)} busy={busy} error={moreError} label={t("common.showOlderClaims")} onMore={loadOlder} />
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
