import { useCallback, useEffect, useState } from "react";
import { getLedger, getLedgerJournal, postLedgerHistory, type LedgerData, type LedgerEntry, type LedgerProblem } from "../api";
import { Card, Pill, Table } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const money = (minor: number, currency: string) =>
  new Intl.NumberFormat(undefined, { style: "currency", currency }).format(minor / 100);

const KIND: Record<string, MessageKey> = {
  issued: "ops.ledger.kindIssued", credit_note: "ops.ledger.kindCredit", cancelled: "ops.ledger.kindCancelled",
  paid: "ops.ledger.kindPaid", unmatched: "ops.ledger.kindUnmatched",
};

function problemText(p: LedgerProblem): string {
  const cur = p.currency ?? "GBP";
  switch (p.kind) {
    case "unbalanced": return t("ops.ledger.unbalanced");
    case "not_in_ledger": return t(p.count === 1 ? "ops.ledger.notInOne" : "ops.ledger.notInMany", { n: p.count ?? 0 });
    case "invoice_mismatch": return t("ops.ledger.mismatch", { number: p.number ?? "", bill: money(p.expected_minor ?? 0, cur), ledger: money(p.ledger_minor ?? 0, cur) });
    case "payment_not_posted": return t("ops.ledger.notPosted", { amount: money(p.amount_minor ?? 0, cur), number: p.number ?? "" });
    default: return t("ops.ledger.somethingOff");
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
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function bringIn() {
    setBusy(true); setNote(""); setError("");
    try {
      const done = await postLedgerHistory();
      setNote(t(done.entries_written === 1 ? "ops.ledger.addedOne" : "ops.ledger.addedMany", { n: done.entries_written }));
      await load();
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  const needsHistory = data?.checks.problems.some((p) => p.kind === "not_in_ledger") ?? false;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.ledger.title")}</h1>
        <p>{t("ops.ledger.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
      {data === null ? <div className="empty">{t("common.loading")}</div> : (
        <div className="grid">
          <Card title={t("ops.ledger.checks")} sub={t("ops.ledger.checksSub")}
            action={<Pill kind={data.checks.ok ? "ok" : "warn"}>{data.checks.ok ? t("ops.ledger.allAgree") : t("ops.ledger.toLookAt", { n: data.checks.problems.length })}</Pill>}>
            {data.checks.ok ? <div className="empty">{t("ops.ledger.agree")}</div> : (
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                {data.checks.problems.map((p, i) => <li key={i}>{problemText(p)}</li>)}
              </ul>
            )}
            {needsHistory && data.can_post_history && (
              <div className="form-row" style={{ marginTop: 8 }}>
                <button className="btn" disabled={busy} onClick={() => void bringIn()}>{t("ops.ledger.bringIn")}</button>
                <small>{t("ops.ledger.safeRepeat")}</small>
              </div>
            )}
          </Card>
          <Card title={t("ops.ledger.whoOwesN", { n: data.balances.length })}
            sub={t("ops.ledger.whoOwesSub")}>
            <Table label={t("ops.ledger.whoOwes")} headers={[t("ops.ledger.colPatient"), t("ops.ledger.colOwed"), t("ops.ledger.colUnmatched")]} empty={t("ops.ledger.nobodyOwes")}
              rows={data.balances.map((b) => [b.patient_name ?? b.person_ref, money(b.owed_minor, b.currency),
                b.unapplied_minor ? money(b.unapplied_minor, b.currency) : "-"])} />
          </Card>
          {data.trial_balance.currencies.map((c) => (
            <Card key={c.currency} title={t("ops.ledger.accounts", { currency: c.currency })} sub={t("ops.ledger.accountsSub")}
              action={<Pill kind={c.balanced ? "ok" : "bad"}>{c.balanced ? t("ops.ledger.balanced") : t("ops.ledger.notBalanced")}</Pill>}>
              <Table label={t("ops.ledger.accountsIn", { currency: c.currency })} headers={[t("ops.ledger.colAccount"), t("ops.ledger.colDebits"), t("ops.ledger.colCredits"), t("ops.ledger.colBalance")]} empty={t("ops.ledger.noEntries")}
                rows={[...c.accounts.map((a) => [a.name, money(a.debit_minor, c.currency), money(a.credit_minor, c.currency), money(a.balance_minor, c.currency)]),
                  [<b key="t">{t("ops.ledger.total")}</b>, <b key="d">{money(c.debit_minor, c.currency)}</b>, <b key="c">{money(c.credit_minor, c.currency)}</b>, ""]]} />
            </Card>
          ))}
          <Card title={t("ops.ledger.journal")} sub={t("ops.ledger.journalSub")}>
            {entries === null ? <div className="empty">{t("common.loading")}</div>
              : entries.length === 0 ? <div className="empty">{t("ops.ledger.noEntriesYet")}</div>
              : entries.map((e) => (
                <details key={e.public_id} className="appt" style={{ display: "block" }}>
                  <summary><b>{e.number}</b> {KIND[e.kind] ? t(KIND[e.kind]) : e.kind} · {new Date(e.posted_at).toLocaleString()}{e.by ? ` · ${e.by}` : ""}</summary>
                  <Table label={t("ops.ledger.linesOf", { number: e.number })} headers={[t("ops.ledger.colAccount"), t("ops.ledger.colDebit"), t("ops.ledger.colCredit")]} empty=""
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
