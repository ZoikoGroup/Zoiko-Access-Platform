import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getMoney, getStatement, type AgeGroup, type MoneyOverview, type Statement, type StatementCurrency } from "../api";
import { cell, saveText } from "../reportCsv";
import { Card, StatCard, Table } from "../ui";

const money = (minor: number, currency: string) =>
  new Intl.NumberFormat(undefined, { style: "currency", currency }).format(minor / 100);
const word = (key: string) => t(key as MessageKey);
const thisMonth = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`; };

/** One line of a statement: what it is and how much (already signed). */
type Line = { section: string; label: string; minor: number; strong?: boolean };

/** The statement of one currency as lines, used by the screen and the downloaded file alike. */
function statementLines(c: StatementCurrency): Line[] {
  const balance = (key: "patients" | "insurers" | "held"): Line[] => {
    const section = word(`ops.money.section.${key}`);
    const part = c[key];
    return [
      { section, label: t("ops.money.opening"), minor: part.opening_minor, strong: true },
      ...part.changes.map((x) => ({
        section, minor: x.amount_minor,
        // for patients, an approved claim means an insurer took that much off what they owe
        label: key === "patients" && x.kind === "claim_approved" ? t("ops.money.covered") : word(`ops.ledger.kind.${x.kind}`),
      })),
      { section, label: t("ops.money.closing"), minor: part.closing_minor, strong: true },
    ];
  };
  const received = word("ops.money.section.received");
  const income = word("ops.money.section.income");
  return [
    ...balance("patients"), ...balance("insurers"), ...balance("held"),
    { section: received, label: t("ops.money.received.desk"), minor: c.received.desk },
    { section: received, label: t("ops.money.received.online"), minor: c.received.online },
    { section: received, label: t("ops.money.received.insurers"), minor: c.received.insurers },
    { section: received, label: t("ops.money.received.givenBack"), minor: -c.received.given_back },
    { section: received, label: t("ops.money.total"), minor: c.received.total, strong: true },
    { section: income, label: t("ops.money.income.billed"), minor: c.income.billed },
    { section: income, label: t("ops.money.income.reduced"), minor: c.income.reduced },
    { section: income, label: t("ops.money.income.claims"), minor: c.income.claims },
    { section: income, label: t("ops.money.total"), minor: c.income.total, strong: true },
  ];
}

function statementCsv(s: Statement): string {
  const rows: (string | number | null)[][] = [["Month", "From", "To", "Currency", "Part", "Line", "Amount"]];
  for (const c of s.currencies) {
    for (const l of statementLines(c)) rows.push([s.month, s.from, s.to, c.currency, l.section, l.label, (l.minor / 100).toFixed(2)]);
  }
  return rows.map((r) => r.map(cell).join(",")).join("\r\n") + "\r\n";
}

function Ages({ title, sub, empty, groups, words }: { title: string; sub: string; empty: string; groups: AgeGroup[]; words: "billAge" | "claimAge" }) {
  return (
    <Card title={title} sub={sub}>
      {groups.length === 0 ? <div className="empty">{empty}</div> : groups.map((g) => (
        <Table key={g.currency} label={`${title} ${g.currency}`} empty={empty}
          headers={[t("ops.money.waiting"), t("ops.money.howMany"), t("ops.money.amount")]}
          rows={g.ages.map((a) => [word(`ops.money.${words}.${a.age}`), a.count, money(a.amount_minor, g.currency)])} />
      ))}
    </Card>
  );
}

function StatementCard() {
  const [month, setMonth] = useState(thisMonth);
  const [data, setData] = useState<Statement | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    if (!month) return;
    setData(null); setError("");
    getStatement(month).then((s) => { if (current) setData(s); })
      .catch((e: unknown) => { if (current) setError(e instanceof Error ? e.message : t("common.couldNotLoad")); });
    return () => { current = false; };
  }, [month]);
  return (
    <Card title={t("ops.money.statement.title")} sub={t("ops.money.statement.sub")}>
      <div className="form-row">
        <label>{t("ops.money.statement.month")}
          <input type="month" value={month} max={thisMonth()} onChange={(e) => setMonth(e.target.value)} />
        </label>
        <button className="btn ghost" disabled={!data || data.currencies.length === 0}
          onClick={() => data && saveText(`zoiko-statement-${data.month}.csv`, statementCsv(data))}>{t("ops.money.statement.download")}</button>
      </div>
      {error && <div className="error" role="alert">{error}</div>}
      {data === null ? (!error && <div className="empty">{t("common.loading")}</div>)
        : data.currencies.length === 0 ? <div className="empty">{t("ops.money.statement.nothing")}</div>
        : data.currencies.map((c) => {
          const lines = statementLines(c);
          return (
            <div key={c.currency}>
              {[...new Set(lines.map((l) => l.section))].map((section) => (
                <div key={section} style={{ marginTop: 12 }}>
                  <h3 style={{ margin: "0 0 6px", fontSize: 14 }}>{section} ({c.currency})</h3>
                  <Table label={`${section} ${c.currency}`} empty="" headers={[t("ops.money.line"), t("ops.money.amount")]}
                    rows={lines.filter((l) => l.section === section).map((l) => [
                      l.strong ? <b>{l.label}</b> : l.label,
                      l.strong ? <b>{money(l.minor, c.currency)}</b> : money(l.minor, c.currency),
                    ])} />
                </div>
              ))}
            </div>
          );
        })}
    </Card>
  );
}

/** Where the clinic's money stands, what has waited too long, and a statement for any month (DEV-579). */
export function Money({ onGo }: { onGo: (page: "ledger") => void }) {
  const [data, setData] = useState<MoneyOverview | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setData(await getMoney()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.money")}</h1>
        <p>{t("ops.money.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {data === null ? (!error && <div className="empty">{t("common.loading")}</div>) : (
        <>
          {data.checks_to_look_at > 0 && (
            <Card title={t("ops.money.checksTitle")} sub={t("ops.money.checks", { count: data.checks_to_look_at })}>
              <button className="btn ghost" onClick={() => onGo("ledger")}>{t("ops.money.openLedger")}</button>
            </Card>
          )}
          {data.totals.length === 0 && <div className="empty">{t("ops.money.nothing")}</div>}
          {data.totals.map((c) => (
            <div className="grid stats" key={c.currency} style={{ marginBottom: 12 }}>
              <StatCard icon="billing" label={t("ops.money.patientsOwe", { currency: c.currency })} value={money(c.patients_owe_minor, c.currency)}
                note={c.to_give_back_minor ? t("ops.money.toGiveBack", { amount: money(c.to_give_back_minor, c.currency) }) : undefined} />
              <StatCard icon="shield" label={t("ops.money.insurersOwe", { currency: c.currency })} value={money(c.insurers_owe_minor, c.currency)} />
              <StatCard icon="reports" label={t("ops.money.receivedMonth", { currency: c.currency })} value={money(c.received_month_minor, c.currency)} />
              <StatCard icon="workflows" label={t("ops.money.held", { currency: c.currency })} value={money(c.held_minor, c.currency)} note={c.held_minor ? t("ops.money.heldNote") : undefined} />
            </div>
          ))}
          <div className="grid">
            <Ages title={t("ops.money.bills.title")} sub={t("ops.money.bills.sub")} empty={t("ops.money.bills.empty")} groups={data.bill_ages} words="billAge" />
            {data.late_bills.length > 0 && (
              <Card title={t("ops.money.late.title", { count: data.late_bills_total })} sub={t("ops.money.longest")}>
                <Table label={t("ops.money.late.title", { count: data.late_bills_total })} empty=""
                  headers={[t("ops.money.bill"), t("ops.ledger.owed.patient"), t("ops.money.daysLate"), t("ops.money.amount")]}
                  rows={data.late_bills.map((b) => [b.number, b.patient_name ?? b.person_ref, b.days, money(b.amount_minor, b.currency)])} />
              </Card>
            )}
            <Ages title={t("ops.money.claims.title")} sub={t("ops.money.claims.sub")} empty={t("ops.money.claims.empty")} groups={data.claim_ages} words="claimAge" />
            {data.waiting_claims.length > 0 && (
              <Card title={t("ops.money.waitingClaims.title", { count: data.waiting_claims_total })} sub={t("ops.money.longest")}>
                <Table label={t("ops.money.waitingClaims.title", { count: data.waiting_claims_total })} empty=""
                  headers={[t("ops.ledger.insurers.claim"), t("ops.ledger.insurers.insurer"), t("ops.ledger.owed.patient"), t("ops.money.daysWaiting"), t("ops.money.amount")]}
                  rows={data.waiting_claims.map((c) => [c.claim_no, c.payer, c.patient_name ?? c.person_ref, c.days, money(c.amount_minor, c.currency)])} />
              </Card>
            )}
            <StatementCard />
          </div>
        </>
      )}
    </>
  );
}
