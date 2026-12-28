import { useCallback, useEffect, useState } from "react";
import type { MessageKey } from "@shared/locales/en";
import {
  applyHeldMoney, getInvoices, getLedger, getLedgerJournal, getPatients, postLedgerHistory, refundHeldMoney,
  type LedgerData, type LedgerEntry, type LedgerFilter, type LedgerProblem,
} from "../api";
import { cell, saveText } from "../reportCsv";
import type { InvoiceRow, PatientRow } from "../types";
import { Card, Pill, Table } from "../ui";
import { t, formatWhen } from "@shared/i18n";

const money = (minor: number, currency: string) =>
  new Intl.NumberFormat(undefined, { style: "currency", currency }).format(minor / 100);

const KINDS = ["issued", "credit_note", "cancelled", "paid", "unmatched", "applied", "refunded", "claim_approved", "claim_paid"] as const;
const kindText = (kind: string): string =>
  (KINDS as readonly string[]).includes(kind) ? t(`ops.ledger.kind.${kind as (typeof KINDS)[number]}` as MessageKey) : kind;

function problemText(p: LedgerProblem): string {
  const cur = p.currency ?? "GBP";
  switch (p.kind) {
    case "unbalanced": return t("ops.ledger.problem.unbalanced");
    case "not_in_ledger": return t("ops.ledger.problem.notInLedger", { count: p.count ?? 0 });
    case "invoice_mismatch":
      return t("ops.ledger.problem.mismatch", { number: p.number ?? "", expected: money(p.expected_minor ?? 0, cur), ledger: money(p.ledger_minor ?? 0, cur) });
    case "claims_not_in_ledger": return t("ops.ledger.problem.claimsNotInLedger", { count: p.count ?? 0 });
    case "claim_mismatch":
      return t("ops.ledger.problem.claimMismatch", { number: p.number ?? "", expected: money(p.expected_minor ?? 0, cur), ledger: money(p.ledger_minor ?? 0, cur) });
    case "payment_not_posted":
      return t("ops.ledger.problem.notPosted", { amount: money(p.amount_minor ?? 0, cur), number: p.number ?? "" });
    case "quarantined":
      return t(p.reason === "differs" ? "ops.ledger.problem.heldDiffers" : "ops.ledger.problem.heldUnknown",
        { number: p.number ?? "", currency: p.currency ?? "", bill: p.bill_currency ?? "" });
    default: return t("ops.ledger.problem.other");
  }
}

/** One entry's lines, as a small table. */
function EntryLines({ e }: { e: LedgerEntry }) {
  return (
    <Table label={t("ops.ledger.lines.of", { number: e.number })} empty=""
      headers={[t("ops.ledger.lines.account"), t("ops.ledger.lines.debit"), t("ops.ledger.lines.credit")]}
      rows={e.lines.map((l) => [l.name, l.debit_minor ? money(l.debit_minor, e.currency) : "", l.credit_minor ? money(l.credit_minor, e.currency) : ""])} />
  );
}

function EntrySummary({ e }: { e: LedgerEntry }) {
  return (
    <details className="appt" style={{ display: "block" }}>
      <summary>
        <b>{e.number}</b> {kindText(e.kind)}{e.invoice_number || e.claim_number ? ` · ${e.invoice_number || e.claim_number}` : ""} · {formatWhen(e.posted_at)}{e.by ? ` · ${e.by}` : ""}
      </summary>
      <EntryLines e={e} />
    </details>
  );
}

type Balance = LedgerData["balances"][number];

/** A patient's money that matched no bill: use it for one of their open bills, or record that it was given back. */
function HeldMoney({ b, bills, canRefund, onDone }: {
  b: Balance; bills: InvoiceRow[]; canRefund: boolean; onDone: (note: string) => Promise<void>;
}) {
  const open = bills.filter((i) => i.person_ref === b.person_ref && i.status === "issued"
    && i.currency === b.currency && i.balance_minor > 0 && i.balance_minor <= b.unapplied_minor);
  const [bill, setBill] = useState("");
  const [amount, setAmount] = useState("");
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const who = b.patient_name ?? b.person_ref;
  const fail = (e: unknown) => setError(e instanceof Error ? e.message : t("common.didNotWork"));

  async function apply(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError("");
    try {
      const done = await applyHeldMoney(bill || open[0].public_id);
      await onDone(t("ops.ledger.held.applied", { number: done.invoice.number }));
    } catch (err) { fail(err); } finally { setBusy(false); }
  }
  async function giveBack(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError("");
    const minor = Math.round(Number(amount) * 100);
    try {
      await refundHeldMoney({ person: b.person_ref, currency: b.currency, amount_minor: minor, reference });
      await onDone(t("ops.ledger.held.refunded", { amount: money(minor, b.currency) }));
    } catch (err) { fail(err); } finally { setBusy(false); }
  }
  return (
    <div className="appt" style={{ display: "block" }}>
      <b>{t("ops.ledger.held.title", { name: who, amount: money(b.unapplied_minor, b.currency) })}</b>
      {error && <div className="error" role="alert">{error}</div>}
      {open.length === 0 ? <small style={{ display: "block", margin: "4px 0 8px" }}>{t("ops.ledger.held.noBill")}</small> : (
        <form className="form-row" onSubmit={(e) => void apply(e)}>
          <label>{t("ops.ledger.held.pick")}
            <select value={bill || open[0].public_id} onChange={(e) => setBill(e.target.value)}>
              {open.map((i) => <option key={i.public_id} value={i.public_id}>{i.number} · {money(i.balance_minor, i.currency)}</option>)}
            </select>
          </label>
          <button className="btn" type="submit" disabled={busy}>{t("ops.ledger.held.apply")}</button>
        </form>
      )}
      {canRefund && (
        <form className="form-row" onSubmit={(e) => void giveBack(e)} aria-label={t("ops.ledger.held.refundTitle")}>
          <label>{t("ops.ledger.held.amount")}
            <input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} required />
          </label>
          <label>{t("ops.ledger.held.reference")}
            <input value={reference} onChange={(e) => setReference(e.target.value)} minLength={4} maxLength={128} required />
          </label>
          <button className="btn ghost" type="submit" disabled={busy}>{t("ops.ledger.held.refund")}</button>
          <small>{t("ops.ledger.held.refundNote")}</small>
        </form>
      )}
    </div>
  );
}

/** What the ledger holds for ONE bill: shown inside the bill on the Billing page. */
export function InvoiceLedger({ invoice }: { invoice: string }) {
  const [entries, setEntries] = useState<LedgerEntry[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getLedgerJournal({ invoice, limit: 50 }).then((j) => setEntries(j.entries))
      .catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, [invoice]);
  return (
    <div className="info">
      <b>{t("ops.ledger.invoice.title")}</b>
      {error && <small role="alert" style={{ color: "var(--bad)" }}>{error}</small>}
      {entries === null && !error && <small>{t("common.loading")}</small>}
      {entries?.length === 0 && <small>{t("ops.ledger.invoice.none")}</small>}
      {entries?.map((e) => <EntrySummary key={e.public_id} e={e} />)}
    </div>
  );
}

/** The journal as rows a spreadsheet can use: bill numbers and patient references, never names. */
function ledgerCsv(entries: LedgerEntry[]): string {
  const rows: (string | number | null)[][] = [["Entry", "Posted at", "Kind", "Bill or claim", "Currency", "Account", "Patient reference", "Debit", "Credit", "By"]];
  for (const e of entries) {
    for (const l of e.lines) {
      rows.push([e.number, e.posted_at, e.kind, e.invoice_number || e.claim_number || "", e.currency, l.name, l.person_ref,
        l.debit_minor ? (l.debit_minor / 100).toFixed(2) : "", l.credit_minor ? (l.credit_minor / 100).toFixed(2) : "", e.by ?? ""]);
    }
  }
  return rows.map((r) => r.map(cell).join(",")).join("\r\n") + "\r\n";
}

interface Filters { person: string; kind: string; since: string; until: string }
const NO_FILTERS: Filters = { person: "", kind: "", since: "", until: "" };
const MAX_EXPORT_PAGES = 50;                    // 50 pages of 500 entries

/** The double-entry ledger behind the clinic's bills (DEV-572): checks, who owes what, accounts and the journal. */
export function Ledger() {
  const [data, setData] = useState<LedgerData | null>(null);
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [bills, setBills] = useState<InvoiceRow[]>([]);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [entries, setEntries] = useState<LedgerEntry[] | null>(null);
  const [more, setMore] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState("");

  const asQuery = (f: Filters): LedgerFilter => ({ person: f.person, kind: f.kind, since: f.since, until: f.until });
  const fail = (e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad"));

  const loadSummary = useCallback(async () => {
    try { setData(await getLedger()); setError(""); } catch (e) { fail(e); }
  }, []);
  const loadJournal = useCallback(async () => {
    try {
      const j = await getLedgerJournal(asQuery(filters));
      setEntries(j.entries); setMore(j.next_before); setError("");
    } catch (e) { fail(e); }
  }, [filters]);
  const loadBills = useCallback(async () => {
    try { setBills((await getInvoices()).invoices); } catch { setBills([]); }
  }, []);
  useEffect(() => { void loadSummary(); getPatients().then(setPatients).catch(() => setPatients([])); void loadBills(); }, [loadSummary, loadBills]);
  useEffect(() => { void loadJournal(); }, [loadJournal]);

  async function bringIn() {
    setBusy("history"); setNote(""); setError("");
    try {
      const done = await postLedgerHistory();
      await loadSummary(); await loadJournal();           // the checks first, then the good news
      setNote(t("ops.ledger.bringInDone", { count: done.entries_written }));
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }
  async function afterHeld(message: string) {
    await loadSummary(); await loadJournal(); await loadBills();
    setNote(message); setError("");
  }
  async function older() {
    if (!more) return;
    setBusy("older");
    try {
      const j = await getLedgerJournal({ ...asQuery(filters), before: more });
      setEntries([...(entries ?? []), ...j.entries]); setMore(j.next_before);
    } catch (e) { fail(e); }
    finally { setBusy(""); }
  }
  async function download() {
    setBusy("csv"); setError("");
    try {
      const all: LedgerEntry[] = [];
      let before: string | null = null;
      for (let i = 0; i < MAX_EXPORT_PAGES; i++) {
        const j: { entries: LedgerEntry[]; next_before: string | null } =
          await getLedgerJournal({ ...asQuery(filters), limit: 500, ...(before ? { before } : {}) });
        all.push(...j.entries);
        before = j.next_before;
        if (!before) break;
      }
      saveText(`zoiko-ledger-${new Date().toISOString().slice(0, 10)}.csv`, ledgerCsv(all));
    } catch (e) { fail(e); }
    finally { setBusy(""); }
  }

  const needsHistory = data?.checks.problems.some((p) => p.kind === "not_in_ledger" || p.kind === "claims_not_in_ledger") ?? false;
  const filtered = filters.person !== "" || filters.kind !== "" || filters.since !== "" || filters.until !== "";
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.ledger.title")}</h1>
        <p>{t("ops.ledger.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
      {data === null ? <div className="empty">{t("common.loading")}</div> : (
        <div className="grid">
          <Card title={t("ops.ledger.checks.title")} sub={t("ops.ledger.checks.sub")}
            action={<Pill kind={data.checks.ok ? "ok" : "warn"}>{data.checks.ok ? t("ops.ledger.checks.allAgree") : t("ops.ledger.checks.toLookAt", { count: data.checks.problems.length })}</Pill>}>
            {data.checks.ok ? <div className="empty">{t("ops.ledger.checks.agreeText")}</div> : (
              <ul style={{ margin: 0, paddingInlineStart: 18 }}>
                {data.checks.problems.map((p, i) => <li key={i}>{problemText(p)}</li>)}
              </ul>
            )}
            {needsHistory && data.can_post_history && (
              <div className="form-row" style={{ marginTop: 8 }}>
                <button className="btn" disabled={busy !== ""} onClick={() => void bringIn()}>{t("ops.ledger.bringIn")}</button>
                <small>{t("ops.ledger.bringInNote")}</small>
              </div>
            )}
          </Card>
          <Card title={t("ops.ledger.owed.title", { count: data.balances.length })} sub={t("ops.ledger.owed.sub")}>
            <Table label={t("ops.ledger.owed.patient")} empty={t("ops.ledger.owed.empty")}
              headers={[t("ops.ledger.owed.patient"), t("ops.ledger.owed.owed"), t("ops.ledger.owed.unmatched")]}
              rows={data.balances.map((b) => [b.patient_name ?? b.person_ref, money(b.owed_minor, b.currency), b.unapplied_minor ? money(b.unapplied_minor, b.currency) : "-"])} />
            {data.balances.filter((b) => b.unapplied_minor > 0).map((b) => (
              <HeldMoney key={`${b.person_ref}-${b.currency}`} b={b} bills={bills} canRefund={data.can_post_history} onDone={afterHeld} />
            ))}
          </Card>
          <Card title={t("ops.ledger.insurers.title", { count: data.insurers.length })} sub={t("ops.ledger.insurers.sub")}>
            <Table label={t("ops.ledger.insurers.claim")} empty={t("ops.ledger.insurers.empty")}
              headers={[t("ops.ledger.insurers.claim"), t("ops.ledger.insurers.insurer"), t("ops.ledger.owed.patient"), t("ops.ledger.insurers.approved"), t("ops.ledger.insurers.stillOwed")]}
              rows={data.insurers.map((c) => [c.claim_no, c.payer, c.patient_name ?? c.person_ref, new Date(c.approved_at).toLocaleDateString(), money(c.owed_minor, c.currency)])} />
          </Card>
          {data.trial_balance.currencies.map((c) => (
            <Card key={c.currency} title={t("ops.ledger.accounts.title", { currency: c.currency })} sub={t("ops.ledger.accounts.sub")}
              action={<Pill kind={c.balanced ? "ok" : "bad"}>{c.balanced ? t("ops.ledger.accounts.balanced") : t("ops.ledger.accounts.notBalanced")}</Pill>}>
              <Table label={t("ops.ledger.accounts.title", { currency: c.currency })} empty={t("ops.ledger.accounts.empty")}
                headers={[t("ops.ledger.accounts.account"), t("ops.ledger.accounts.debits"), t("ops.ledger.accounts.credits"), t("ops.ledger.accounts.balance")]}
                rows={[...c.accounts.map((a) => [a.name, money(a.debit_minor, c.currency), money(a.credit_minor, c.currency), money(a.balance_minor, c.currency)]),
                  [<b key="t">{t("ops.ledger.accounts.total")}</b>, <b key="d">{money(c.debit_minor, c.currency)}</b>, <b key="c">{money(c.credit_minor, c.currency)}</b>, ""]]} />
            </Card>
          ))}
          <Card title={t("ops.ledger.journal.title")} sub={t("ops.ledger.journal.sub")}>
            <div className="form-row" role="group" aria-label={t("ops.ledger.journal.title")}>
              <label>{t("ops.ledger.filter.patient")}
                <select value={filters.person} onChange={(e) => setFilters({ ...filters, person: e.target.value })}>
                  <option value="">{t("ops.ledger.filter.allPatients")}</option>
                  {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name ?? p.id}</option>)}
                </select>
              </label>
              <label>{t("ops.ledger.filter.kind")}
                <select value={filters.kind} onChange={(e) => setFilters({ ...filters, kind: e.target.value })}>
                  <option value="">{t("ops.ledger.filter.allKinds")}</option>
                  {KINDS.map((k) => <option key={k} value={k}>{kindText(k)}</option>)}
                </select>
              </label>
              <label>{t("ops.ledger.filter.from")}
                <input type="date" value={filters.since} max={filters.until || undefined} onChange={(e) => setFilters({ ...filters, since: e.target.value })} />
              </label>
              <label>{t("ops.ledger.filter.to")}
                <input type="date" value={filters.until} min={filters.since || undefined} onChange={(e) => setFilters({ ...filters, until: e.target.value })} />
              </label>
              {filtered && <button className="btn ghost" onClick={() => setFilters(NO_FILTERS)}>{t("ops.ledger.filter.clear")}</button>}
              <button className="btn ghost" disabled={busy !== ""} onClick={() => void download()}>
                {busy === "csv" ? t("ops.ledger.journal.csvWorking") : t("ops.ledger.journal.csv")}
              </button>
            </div>
            <small>{t("ops.ledger.journal.csvNote")}</small>
            {entries === null ? <div className="empty">{t("common.loading")}</div>
              : entries.length === 0 ? <div className="empty">{filtered ? t("ops.ledger.journal.noMatch") : t("ops.ledger.journal.empty")}</div>
              : entries.map((e) => <EntrySummary key={e.public_id} e={e} />)}
            {more && (
              <div className="form-row" style={{ marginTop: 8 }}>
                <button className="btn ghost" disabled={busy !== ""} onClick={() => void older()}>{t("ops.ledger.journal.older")}</button>
              </div>
            )}
          </Card>
        </div>
      )}
    </>
  );
}
