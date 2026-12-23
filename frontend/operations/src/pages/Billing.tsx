import { useCallback, useEffect, useState } from "react";
import { billingAction, createInvoice, getBillingFees, getInvoice, getInvoices, getPatients, setFee, getPaymentAttempts, getPaymentsToCheck, getPaymentsToReconcile, checkPayment, type PaymentToCheck, type ListFilter, type PaymentAttempt } from "../api";
import { FilterBar } from "../FilterBar";
import { allRows, saveCsv } from "../listCsv";
import type { FeeRow, InvoiceRow, PatientRow } from "../types";
import { Card, Pill, type PillKind } from "../ui";
import { InvoiceLedger } from "./Ledger";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATUS: Record<InvoiceRow["status"], { textKey: MessageKey; kind: PillKind }> = {
  draft: { textKey: "ops.billing.statusDraft", kind: "info" }, issued: { textKey: "ops.billing.statusIssued", kind: "warn" },
  paid: { textKey: "ops.billing.statusPaid", kind: "ok" }, void: { textKey: "ops.billing.statusVoid", kind: "bad" },
};
const REASONS: [string, MessageKey][] = [
  ["error", "ops.billing.reasonError"], ["service_not_given", "ops.billing.reasonServiceNotGiven"],
  ["duplicate", "ops.billing.reasonDuplicate"], ["goodwill", "ops.billing.reasonGoodwill"], ["other", "ops.billing.reasonOther"],
];

const money = (minor: number, currency: string) =>
  new Intl.NumberFormat(undefined, { style: "currency", currency }).format(minor / 100);

// onChanged: a new price must reach the invoice form at once, not after a page reload.
function Fees({ canSet, onChanged }: { canSet: boolean; onChanged: () => Promise<void> }) {
  const [rows, setRows] = useState<FeeRow[] | null>(null);
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [currency, setCurrency] = useState("GBP");
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setRows((await getBillingFees()).fees); } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function save(ref: string) {
    setError("");
    const major = Number(amounts[ref]);
    if (!Number.isFinite(major) || major < 0) { setError(t("ops.billing.enterAmount")); return; }
    try { await setFee(ref, currency, Math.round(major * 100)); setAmounts({ ...amounts, [ref]: "" }); await load(); await onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
  }
  return (
    <Card title={t("ops.billing.pricesTitle")} sub={t("ops.billing.pricesSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {canSet && <label>{t("ops.billing.currencyLabel")}<input value={currency} maxLength={3} onChange={(e) => setCurrency(e.target.value.toUpperCase())} style={{ width: 80 }} /></label>}
      {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0 ? <div className="empty">{t("ops.billing.noServicesYet")}</div> : rows.map((r) => (
        <div key={r.service_ref} className="appt"><div className="info">
          <b>{r.name}</b>
          <small>{r.current ? t("ops.billing.priceFrom", { price: money(r.current.amount_minor, r.current.currency), date: r.current.effective_from }) : t("ops.billing.noPriceSet")}{r.upcoming ? t("ops.billing.changesToOn", { price: money(r.upcoming.amount_minor, r.upcoming.currency), date: r.upcoming.effective_from }) : ""}</small>
          {canSet && (
            <span className="form-row">
              <input aria-label={t("ops.billing.newPriceAria", { name: r.name })} inputMode="decimal" placeholder={t("ops.billing.pricePlaceholder")} value={amounts[r.service_ref] ?? ""} onChange={(e) => setAmounts({ ...amounts, [r.service_ref]: e.target.value })} style={{ width: 110 }} />
              <button className="btn ghost" disabled={!amounts[r.service_ref]} onClick={() => void save(r.service_ref)}>{t("ops.billing.setPrice")}</button>
            </span>
          )}
        </div></div>
      ))}
    </Card>
  );
}

function NewInvoice({ fees, onDone }: { fees: FeeRow[]; onDone: () => Promise<void> }) {
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [person, setPerson] = useState("");
  const [service, setService] = useState("");
  const [qty, setQty] = useState("1");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { getPatients().then(setPatients).catch(() => setPatients([])); }, []);
  const priced = fees.filter((f) => f.current);
  async function make(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try { await createInvoice(person, [{ service, quantity: Number(qty) }]); await onDone(); }
    catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.billing.newInvoiceTitle")} sub={t("ops.billing.newInvoiceSub")}>
      <form className="profile-form" onSubmit={(e) => void make(e)}>
        <label>{t("ops.lists.colPatient")}<select value={person} onChange={(e) => setPerson(e.target.value)} required>
          <option value="">{t("ops.family.choose")}</option>{patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name ?? p.id}</option>)}
        </select></label>
        <label>{t("ops.services.colService")}<select value={service} onChange={(e) => setService(e.target.value)} required>
          <option value="">{t("ops.family.choose")}</option>{priced.map((f) => <option key={f.service_ref} value={f.service_ref}>{f.name}</option>)}
        </select></label>
        <label>{t("ops.billing.quantity")}<input type="number" min={1} max={20} value={qty} onChange={(e) => setQty(e.target.value)} /></label>
        {error && <div className="error" role="alert">{error}</div>}
        <div><button className="btn" type="submit" disabled={busy || !person || !service}>{t("ops.billing.makeInvoice")}</button></div>
      </form>
    </Card>
  );
}

function Row({ inv, canAdmin, onDone }: { inv: InvoiceRow; canAdmin: boolean; onDone: () => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<InvoiceRow | null>(null);
  const [ref, setRef] = useState("");
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("error");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function run(action: "issue" | "pay" | "void" | "credit") {
    setBusy(true); setError("");
    try {
      await billingAction(inv.public_id, action, action === "pay" ? { payment_ref: ref }
        : action === "void" ? { reason } : action === "credit" ? { amount_minor: Math.round(Number(amount) * 100), reason } : {});
      setRef(""); setAmount(""); setDetail(null); await onDone();
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  async function toggle() {
    setOpen(!open);
    if (!open && !detail) { try { setDetail(await getInvoice(inv.public_id)); } catch { /* shown below */ } }
  }
  const s = STATUS[inv.status];
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{inv.number} <Pill kind={s.kind}>{t(s.textKey)}</Pill> {inv.patient_name ?? ""}</b>
        <small>{money(inv.total_minor, inv.currency)}{inv.credited_minor > 0 ? t("ops.billing.creditedBalance", { credited: money(inv.credited_minor, inv.currency), balance: money(inv.balance_minor, inv.currency) }) : ""}{t("ops.billing.duePrefix", { due: inv.due_on ?? t("ops.billing.dueNa") })}{inv.payment_ref ? t("ops.billing.paymentRefDetail", { ref: inv.payment_ref }) : ""}</small>
        {(inv.insurer_minor ?? 0) > 0 && <small>{t("ops.billing.insurerCovers", { amount: money(inv.insurer_minor ?? 0, inv.currency) })}{inv.status === "issued" ? t("ops.billing.patientPays", { balance: money(inv.balance_minor, inv.currency) }) : ""}</small>}
        {(inv.insurer_back_minor ?? 0) > 0 && <small>{t("ops.billing.insurerBack", { amount: money(inv.insurer_back_minor ?? 0, inv.currency) })}</small>}
        {error && <small role="alert" style={{ color: "var(--bad)" }}>{error}</small>}
      </div>
      <div className="form-row">
        {inv.status === "draft" && <button className="btn" disabled={busy} onClick={() => void run("issue")}>{t("ops.billing.issue")}</button>}
        {inv.status === "issued" && (
          <>
            <input aria-label={t("ops.billing.paymentRefAria", { num: inv.number })} placeholder={t("ops.billing.paymentRefPlaceholder")} value={ref} maxLength={64} onChange={(e) => setRef(e.target.value)} />
            <button className="btn" disabled={busy || ref.length < 4} onClick={() => void run("pay")}>{t("ops.billing.markAsPaid")}</button>
          </>
        )}
        {canAdmin && inv.status !== "void" && (
          <select aria-label={t("ops.billing.reasonForAria", { num: inv.number })} value={reason} onChange={(e) => setReason(e.target.value)}>
            {REASONS.map(([v, key]) => <option key={v} value={v}>{t(key)}</option>)}
          </select>
        )}
        {canAdmin && inv.status !== "void" && inv.credited_minor === 0 && !inv.insurer_minor && !inv.insurer_back_minor && <button className="btn ghost" disabled={busy} onClick={() => void run("void")}>{t("ops.billing.cancelInvoice")}</button>}
        {canAdmin && (inv.status === "issued" || inv.status === "paid") && (
          <>
            <input aria-label={t("ops.billing.creditAmountAria", { num: inv.number })} inputMode="decimal" placeholder={t("ops.billing.creditPlaceholder")} value={amount} onChange={(e) => setAmount(e.target.value)} style={{ width: 130 }} />
            <button className="btn ghost" disabled={busy || !amount} onClick={() => void run("credit")}>{t("ops.billing.creditNote")}</button>
          </>
        )}
        <button className="btn ghost" aria-expanded={open} onClick={() => void toggle()}>{open ? t("ops.engine.hideHistory") : t("ops.engine.showHistory")}</button>
      </div>
      {open && detail && (
        <div className="info">
          <small>{detail.chain_ok ? t("ops.engine.historyChecksOut") : t("ops.billing.historyDoesNotCheckOut")}</small>
          {detail.lines.map((l, i) => <small key={i}>{t("ops.billing.lineItem", { qty: l.quantity, name: l.name, price: money(l.unit_minor, inv.currency) })}</small>)}
          {detail.credit_notes.map((c) => <small key={c.number}>{c.number}: {money(c.amount_minor, inv.currency)} ({c.reason})</small>)}
          {detail.history?.map((h) => <small key={h.seq}>{t("ops.billing.historyStep", { seq: h.seq, kind: h.kind, actor: h.actor, at: h.at.slice(0, 16).replace("T", " ") })}</small>)}
          <InvoiceLedger invoice={inv.public_id} />
        </div>
      )}
    </div>
  );
}

/** A clinic's fees and invoices. Records only: no money moves here and no card detail is held. */
const ATTEMPT: Record<PaymentAttempt["status"], { text: MessageKey; kind: "ok" | "bad" | "warn" }> = {
  succeeded: { text: "ops.pay.received", kind: "ok" }, failed: { text: "ops.pay.failed", kind: "bad" },
  pending: { text: "ops.pay.processing", kind: "warn" }, unknown: { text: "ops.pay.unknown", kind: "warn" },
};

/** Online payments with no final answer for a while: Finance asks the provider again. Asking uses
 *  the same key, so nothing is charged twice (DEV-737). */
function PaymentsToCheck() {
  const [rows, setRows] = useState<PaymentToCheck[] | null>(null);
  const [after, setAfter] = useState(15);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const load = useCallback(() => {
    getPaymentsToCheck().then((got) => { setRows(got.payments); setAfter(got.after_minutes); setError(""); })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : t("ops.pay.couldNotLoad")));
  }, []);
  useEffect(() => { load(); const timer = setInterval(load, 30_000); return () => clearInterval(timer); }, [load]);
  async function ask(p: PaymentToCheck) {
    setBusy(p.public_id); setError(""); setDone("");
    try {
      const got = (await checkPayment(p.public_id)).payment;
      setDone(t(got.status === "succeeded" ? "ops.pay.check.received" : got.status === "failed" ? "ops.pay.check.failed" : "ops.pay.check.stillOpen", { number: p.invoice_number }));
      load();
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }
  if (rows !== null && rows.length === 0 && !error && !done) return null;     // nothing to check: no card
  return (
    <Card title={t("ops.pay.check.title", { count: rows?.length ?? 0 })} sub={t("ops.pay.check.sub", { minutes: after })}>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.map((p) => (
        <div key={p.public_id} className="appt">
          <div className="info">
            <b>{p.invoice_number} <Pill kind="warn">{p.status === "unknown" ? t("ops.pay.unknown") : t("ops.pay.processing")}</Pill></b>
            <small>{(p.amount_minor / 100).toFixed(2)} {p.currency} · {t("ops.pay.check.waiting", { minutes: p.waiting_minutes })} · {t(p.attempts === 1 ? "ops.pay.askedOne" : "ops.pay.askedMany", { count: p.attempts })}</small>
          </div>
          <button className="btn ghost" disabled={busy !== ""} aria-label={t("ops.pay.check.askFor", { number: p.invoice_number })} onClick={() => void ask(p)}>{t("ops.pay.check.ask")}</button>
        </div>
      ))}
    </Card>
  );
}

/** What patients have tried to pay online, and what the provider said. */
function Attempts() {
  const [rows, setRows] = useState<PaymentAttempt[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    getPaymentAttempts().then((got) => { setRows(got); setError(""); })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : t("ops.pay.couldNotLoad")));
  }, []);
  useEffect(() => { load(); const timer = setInterval(load, 30_000); return () => clearInterval(timer); }, [load]);
  return (
    <Card title={t("ops.pay.title", { count: rows?.length ?? 0 })} sub={t("ops.pay.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows === null ? <div className="empty">{error ? t("ops.pay.couldNotLoadShort") : t("common.loading")}</div>
        : rows.length === 0 ? <div className="empty">{t("ops.pay.none")}</div>
        : rows.map((p) => (
          <div key={p.public_id} className="appt">
            <div className="info">
              <b>{p.invoice_number} <Pill kind={ATTEMPT[p.status].kind}>{t(ATTEMPT[p.status].text)}</Pill>{p.provider === "pretend" && <> <Pill kind="info">{t("ops.pay.practice")}</Pill></>}</b>
              <small>{(p.amount_minor / 100).toFixed(2)} {p.currency} · {formatWhen(p.created_at)} · {t(p.attempts === 1 ? "ops.pay.askedOne" : "ops.pay.askedMany", { count: p.attempts })}{p.provider_ref ? t("ops.pay.reference", { ref: p.provider_ref }) : ""}</small>
            </div>
          </div>
        ))}
    </Card>
  );
}

/** Payments the provider has left unclear for a day: finance settles each with the provider. Shown
 *  only when there is one. */
function ToSettle() {
  const [rows, setRows] = useState<PaymentAttempt[]>([]);
  const [hours, setHours] = useState(24);
  useEffect(() => {
    getPaymentsToReconcile().then((got) => { setRows(got.payments); setHours(got.after_hours); })
      .catch(() => setRows([]));
  }, []);
  if (rows.length === 0) return null;
  return (
    <Card title={t("ops.pay.settleTitle", { count: rows.length })} sub={t("ops.pay.settleSub", { hours })}>
      {rows.map((p) => (
        <div key={p.public_id} className="appt">
          <div className="info">
            <b>{p.invoice_number} <Pill kind="warn">{t(ATTEMPT[p.status].text)}</Pill></b>
            <small>{(p.amount_minor / 100).toFixed(2)} {p.currency} · {formatWhen(p.created_at)}{p.provider_ref ? t("ops.pay.reference", { ref: p.provider_ref }) : ""}</small>
          </div>
        </div>
      ))}
    </Card>
  );
}

export function Billing() {
  const [fees, setFees] = useState<FeeRow[]>([]);
  const [canSet, setCanSet] = useState(false);
  const [invoices, setInvoices] = useState<InvoiceRow[] | null>(null);
  const [canAdmin, setCanAdmin] = useState(false);
  const [more, setMore] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState<ListFilter>({});
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [downloading, setDownloading] = useState(false);
  const [note, setNote] = useState("");
  const searching = Object.values(filter).some(Boolean);
  useEffect(() => { getPatients().then(setPatients).catch(() => setPatients([])); }, []);
  async function download() {
    setDownloading(true); setError(""); setNote("");
    try {
      const got = await allRows(async (cursor) => { const i = await getInvoices(cursor, filter); return { rows: i.invoices, next: i.next_cursor }; });
      const amount = (minor: number) => (minor / 100).toFixed(2);
      saveCsv("zoiko-bills",
        ["Bill", "Made on", "Status", "Patient reference", "Currency", "Total", "Credited", "Balance", "Due on", "Paid on", "Payment reference"],
        got.rows.map((i) => [i.number, (i.created_at ?? "").slice(0, 10), i.status, i.person_ref, i.currency, amount(i.total_minor), amount(i.credited_minor), amount(i.insurer_minor ?? 0), amount(i.balance_minor), i.due_on ?? "", (i.paid_at ?? "").slice(0, 10), i.payment_ref]));
      if (got.cut) setNote(t("ops.find.cut", { count: got.rows.length }));
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setDownloading(false); }
  }
  async function older() {
    if (!more) return;
    try { const i = await getInvoices(more, filter); setInvoices([...(invoices ?? []), ...i.invoices]); setMore(i.next_cursor ?? null); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.billing.couldNotLoadOlder")); }
  }
  const load = useCallback(async () => {
    try {
      const f = await getBillingFees(); setFees(f.fees); setCanSet(f.can_set);
      const i = await getInvoices(undefined, filter); setInvoices(i.invoices); setCanAdmin(i.can_admin); setMore(i.next_cursor ?? null); setError("");
    } catch (e) { setError(e instanceof Error ? e.message : t("ops.billing.couldNotLoad")); }
  }, [filter]);
  useEffect(() => { void load(); }, [load]);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.pay.billing")}</h1>
        <p>{t("ops.pay.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Fees canSet={canSet} onChanged={load} />
        <NewInvoice fees={fees} onDone={load} />
        <Card title={t("ops.billing.invoicesTitle", { count: invoices?.length ?? 0, shown: more ? t("ops.billing.shownSuffix") : "" })}>
          <FilterBar label={t("ops.find.billsLabel")} searchLabel={t("ops.find.billNumber")} searchMax={20} applied={filter}
            onSearch={(f) => { setNote(""); setInvoices(null); setFilter({ ...f }); }} onDownload={() => void download()} downloading={downloading}
            choices={[
              { key: "status", label: t("ops.find.status"), any: t("ops.find.allStatuses"), options: (Object.keys(STATUS) as (keyof typeof STATUS)[]).map((k) => ({ value: k, label: t(STATUS[k].textKey) })) },
              { key: "person", label: t("ops.find.patient"), any: t("ops.find.allPatients"), options: patients.map((p) => ({ value: p.id, label: p.patient_name ?? p.id })) },
            ]} />
          {note && <div className="notice" role="status">{note}</div>}
          {invoices === null ? <div className="empty">{t("common.loading")}</div> : invoices.length === 0
            ? <div className="empty">{searching ? t("ops.find.noBill") : t("ops.billing.noInvoiceYet")}</div> : invoices.map((i) => <Row key={i.public_id} inv={i} canAdmin={canAdmin} onDone={load} />)}
          {more && <div style={{ marginTop: 8 }}><button className="btn ghost" onClick={() => void older()}>{t("ops.billing.showOlderInvoices")}</button></div>}
        </Card>
        <PaymentsToCheck />
        <ToSettle />
        <Attempts />
      </div>
    </>
  );
}
