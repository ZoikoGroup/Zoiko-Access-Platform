import { useCallback, useEffect, useState } from "react";
import { getLedger, getLedgerJournal, postLedgerHistory, type LedgerData, type LedgerEntry, type LedgerProblem } from "../api";
import { Card, Pill, Table } from "../ui";

const money = (minor: number, currency: string) =>
  new Intl.NumberFormat(undefined, { style: "currency", currency }).format(minor / 100);

const KIND: Record<string, string> = {
  issued: "Bill issued", credit_note: "Credit note", cancelled: "Bill cancelled",
  paid: "Payment", unmatched: "Payment not matched to a bill",
};

function problemText(p: LedgerProblem): string {
  const cur = p.currency ?? "GBP";
  switch (p.kind) {
    case "unbalanced": return "Debits and credits do not agree. Tell Zoiko support: the ledger must always balance.";
    case "not_in_ledger": return `${p.count} bill${p.count === 1 ? " was" : "s were"} issued before the ledger was switched on. Bring them in below.`;
    case "invoice_mismatch": return `Bill ${p.number}: the bill says ${money(p.expected_minor ?? 0, cur)} is owed, the ledger says ${money(p.ledger_minor ?? 0, cur)}.`;
    case "payment_not_posted": return `A payment of ${money(p.amount_minor ?? 0, cur)} for bill ${p.number} succeeded but is not in the ledger.`;
    default: return "Something does not agree.";
  }
}

/** The double-entry ledger behind the clinic's bills (DEV-572): checks, who owes what, accounts and the journal. */
export function Ledger() {
  const [data, setData] = useState<LedgerData | null>(null);
  const [entries, setEntries] = useState<LedgerEntry[] | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try { setData(await getLedger()); setEntries(await getLedgerJournal()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not load"); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function bringIn() {
    setBusy(true); setNote(""); setError("");
    try {
      const done = await postLedgerHistory();
      setNote(`${done.entries_written} entr${done.entries_written === 1 ? "y was" : "ies were"} added from earlier bills.`);
      await load();
    } catch (e) { setError(e instanceof Error ? e.message : "That did not work"); }
    finally { setBusy(false); }
  }

  const needsHistory = data?.checks.problems.some((p) => p.kind === "not_in_ledger") ?? false;
  return (
    <>
      <div className="hero"><div>
        <h1>Ledger</h1>
        <p>Every change to money on your bills, written twice: once where it came from and once where it went, so the two
          sides always add up. Entries are never changed or removed; a correction is a new entry.</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
      {data === null ? <div className="empty">Loading…</div> : (
        <div className="grid">
          <Card title="Checks" sub="The ledger compared with the bills and the payments."
            action={<Pill kind={data.checks.ok ? "ok" : "warn"}>{data.checks.ok ? "All agree" : `${data.checks.problems.length} to look at`}</Pill>}>
            {data.checks.ok ? <div className="empty">The ledger, the bills and the payments agree.</div> : (
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                {data.checks.problems.map((p, i) => <li key={i}>{problemText(p)}</li>)}
              </ul>
            )}
            {needsHistory && data.can_post_history && (
              <div className="form-row" style={{ marginTop: 8 }}>
                <button className="btn" disabled={busy} onClick={() => void bringIn()}>Bring earlier bills into the ledger</button>
                <small>Uses what each bill records; safe to repeat.</small>
              </div>
            )}
          </Card>
          <Card title={`Who owes what (${data.balances.length})`}
            sub="On bills, per patient. A negative amount is money the clinic owes back. Payments not matched to a bill are held for the clinic to apply or refund.">
            <Table label="Who owes what" headers={["Patient", "Owed on bills", "Not matched to a bill"]} empty="Nobody owes anything."
              rows={data.balances.map((b) => [b.patient_name ?? b.person_ref, money(b.owed_minor, b.currency),
                b.unapplied_minor ? money(b.unapplied_minor, b.currency) : "-"])} />
          </Card>
          {data.trial_balance.currencies.map((c) => (
            <Card key={c.currency} title={`Accounts (${c.currency})`} sub="Each account's debits and credits. In double entry the two totals are always equal."
              action={<Pill kind={c.balanced ? "ok" : "bad"}>{c.balanced ? "Balanced" : "Not balanced"}</Pill>}>
              <Table label={`Accounts in ${c.currency}`} headers={["Account", "Debits", "Credits", "Balance"]} empty="No entries yet."
                rows={[...c.accounts.map((a) => [a.name, money(a.debit_minor, c.currency), money(a.credit_minor, c.currency), money(a.balance_minor, c.currency)]),
                  [<b key="t">Total</b>, <b key="d">{money(c.debit_minor, c.currency)}</b>, <b key="c">{money(c.credit_minor, c.currency)}</b>, ""]]} />
            </Card>
          ))}
          <Card title="Journal" sub="The newest entries first, with each line.">
            {entries === null ? <div className="empty">Loading…</div>
              : entries.length === 0 ? <div className="empty">No entries yet. They appear when a bill is issued.</div>
              : entries.map((e) => (
                <details key={e.public_id} className="appt" style={{ display: "block" }}>
                  <summary><b>{e.number}</b> {KIND[e.kind] ?? e.kind} · {new Date(e.posted_at).toLocaleString()}{e.by ? ` · ${e.by}` : ""}</summary>
                  <Table label={`Lines of ${e.number}`} headers={["Account", "Debit", "Credit"]} empty=""
                    rows={e.lines.map((l) => [l.name, l.debit_minor ? money(l.debit_minor, e.currency) : "",
                      l.credit_minor ? money(l.credit_minor, e.currency) : ""])} />
                </details>
              ))}
          </Card>
        </div>
      )}
    </>
  );
}
