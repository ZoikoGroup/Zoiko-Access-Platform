import { useState } from "react";
import { decideReferral, getAnswerInboxPage, getPatients, getReferralsPage, getServices, sendReferral, type ReferralPage } from "../api";
import type { Referral } from "../types";
import { Gate, useLoad, type Loaded } from "../useLoad";
import { Card, Patient, Pill, Table, shortId, type PillKind } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATE: Record<string, { text: MessageKey; kind: PillKind }> = {
  issued: { text: "clin.ref.issued", kind: "warn" },
  accepted: { text: "referrals.accepted", kind: "ok" },
  needs_info: { text: "clin.ref.needsInfo", kind: "info" },
  declined: { text: "referrals.declined", kind: "bad" },
};
const stateText = (s: string) => (STATE[s] ? t(STATE[s].text) : s);

function NewReferral({ onSent }: { onSent: () => void }) {
  const patients = useLoad(getPatients, 120_000);
  const services = useLoad(getServices, 120_000);
  const [patient, setPatient] = useState("");
  const [service, setService] = useState("");
  const [urgency, setUrgency] = useState("routine");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(""); setDone("");
    try {
      const made = await sendReferral({ patient, service, reason, urgency });
      setDone(t("clin.ref.sentTo", { service: made.referral.service.name, org: made.referral.organization.name }));
      setReason(""); setPatient(""); setService("");
      onSent();
    } catch (err) {
      const code = err instanceof Error && "code" in err ? (err as { code?: string }).code : "";
      setError(code === "CONFLICT_VERSION"
        ? t("clin.ref.alreadyOpen")
        : err instanceof Error ? err.message : t("clin.ref.couldNotSend"));
    } finally { setBusy(false); }
  }

  return (
    <Card title={t("clin.ref.referTitle")} sub={t("clin.ref.referSub")}>
      <form className="ref-form" onSubmit={(e) => void submit(e)}>
        <label>{t("clin.colPatient")}
          <select value={patient} onChange={(e) => setPatient(e.target.value)} required>
            <option value="">{t("clin.ref.chooseYourPatient")}</option>
            {(patients.data ?? []).map((p) => <option key={p.id} value={p.id}>{p.patient_name ?? shortId(p.id)}</option>)}
          </select>
        </label>
        <label>{t("clin.ref.sendTo")}
          <select value={service} onChange={(e) => setService(e.target.value)} required>
            <option value="">{t("clin.ref.chooseService")}</option>
            {(services.data ?? []).map((s) => <option key={s.id} value={s.id}>{s.name} - {s.organization.name}</option>)}
          </select>
        </label>
        <label>{t("clin.ref.howUrgent")}
          <select value={urgency} onChange={(e) => setUrgency(e.target.value)}>
            <option value="routine">{t("clin.rx.routine")}</option>
            <option value="urgent">{t("req.urgent")}</option>
          </select>
        </label>
        <label>{t("clin.ref.reasonFor")}
          <textarea value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} required
            placeholder={t("clin.ref.reasonPh")} />
        </label>
        {error && <div className="error" role="alert">{error}</div>}
        {done && <div className="success" role="status">{done}</div>}
        <div><button className="btn" type="submit" disabled={busy || !patient || !service || !reason.trim()}>
          {busy ? t("appts.sending") : t("clin.ref.send")}
        </button></div>
      </form>
    </Card>
  );
}

type Outcome = "accepted" | "needs_info" | "declined";

function Answer({ id, onDone }: { id: string; onDone: () => void }) {
  const [choice, setChoice] = useState<Outcome | "">("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function send(outcome: Outcome) {
    setBusy(true); setError("");
    try { await decideReferral(id, outcome, reason); onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  if (!choice) {
    return (
      <span>
        <button className="btn" disabled={busy} onClick={() => void send("accepted")}>{t("clin.ref.accept")}</button>{" "}
        <button className="btn ghost" onClick={() => setChoice("needs_info")}>{t("clin.ref.askMore")}</button>{" "}
        <button className="btn ghost" onClick={() => setChoice("declined")}>{t("clin.ref.decline")}</button>
        {error && <small style={{ color: "var(--bad)", display: "block" }}>{error}</small>}
      </span>
    );
  }
  return (
    <span>
      <input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} aria-label={t("clin.ref.reason")}
        placeholder={choice === "declined" ? t("clin.ref.whyNot") : t("clin.ref.whatNeed")} />{" "}
      <button className="btn" disabled={busy || !reason.trim()} onClick={() => void send(choice)}>
        {choice === "declined" ? t("clin.ref.decline") : t("clin.ref.sendQuestion")}
      </button>{" "}
      <button className="btn ghost" onClick={() => setChoice("")}>{t("common.back")}</button>
      {error && <small style={{ color: "var(--bad)", display: "block" }}>{error}</small>}
    </span>
  );
}

/** The newest page, refreshed by `useLoad`, plus older pages the doctor asked for (DEV-337). */
function useOlder(load: (cursor?: string | null) => Promise<ReferralPage>) {
  const first = useLoad(() => load(), 15_000);
  const [older, setOlder] = useState<Referral[]>([]);
  const [cursor, setCursor] = useState<string | null | undefined>(undefined);
  const [error, setError] = useState("");
  const next = cursor === undefined ? first.data?.next_cursor : cursor;
  async function more() {
    if (!next) return;
    try { const p = await load(next); setOlder([...older, ...p.referrals]); setCursor(p.next_cursor ?? null); }
    catch (e) { setError(e instanceof Error ? e.message : t("clin.ref.couldNotLoadOlder")); }
  }
  const merge = (rows: Referral[]) => {
    const seen = new Set(rows.map((r) => r.id));
    return [...rows, ...older.filter((r) => !seen.has(r.id))];
  };
  const result: Loaded<Referral[]> = { ...first, data: first.data ? merge(first.data.referrals) : null };
  return { result, more, hasMore: Boolean(next), error };
}

function OlderButton({ list }: { list: { more: () => Promise<void>; hasMore: boolean; error: string } }) {
  return (
    <>
      {list.hasMore && <div style={{ marginTop: 8 }}><button className="btn ghost" onClick={() => void list.more()}>{t("clin.ref.showOlder")}</button></div>}
      {list.error && <div className="error" role="alert">{list.error}</div>}
    </>
  );
}

function AnswerList({ onAnswered }: { onAnswered: () => void }) {
  const list = useOlder(getAnswerInboxPage);
  return (
    <Gate result={list.result}>
      {(rows) => (
        <Card title={t("clin.ref.toAnswer", { n: rows.length })}
          sub={t("clin.ref.toAnswerSub")}>
          <Table headers={[t("clin.colPatient"), t("clin.ref.colFor"), t("clin.ref.colFrom"), t("clin.rx.urgency"), t("clin.ref.reason"), t("clin.ref.colStatus"), t("clin.ref.colAnswer")]}
            empty={t("clin.ref.noneWaiting")}
            rows={rows.map((r) => [
              <Patient key="p" name={r.patient_name} id={r.patient} />,
              `${r.service.name} - ${r.organization.name}`,
              r.responsible?.name || "",
              <Pill key="u" kind={r.urgency === "urgent" ? "bad" : "info"}>{r.urgency}</Pill>,
              r.reason,
              <span key="s"><Pill kind={STATE[r.state]?.kind ?? "info"}>{stateText(r.state)}</Pill>
                {r.escalated && <small style={{ display: "block", color: "var(--bad)" }}>{t("clin.ref.over24")}</small>}</span>,
              r.state === "accepted" || r.state === "declined"
                ? <span key="a">{r.decision_reason}</span>
                : <Answer key="a" id={r.id} onDone={onAnswered} />,
            ])} />
          <OlderButton list={list} />
        </Card>
      )}
    </Gate>
  );
}

function SentList() {
  const list = useOlder(getReferralsPage);
  return (
    <Gate result={list.result}>
      {(rows) => (
        <Card title={t("clin.ref.yours", { n: rows.length })}>
          <Table headers={[t("clin.colPatient"), t("clin.ref.colSentTo"), t("clin.rx.urgency"), t("clin.ref.colStatus"), t("clin.ref.colNote"), t("clin.ref.colSent")]}
            empty={t("clin.ref.noneSent")}
            rows={rows.map((r) => [
              <Patient key="p" name={r.patient_name} id={r.patient} />,
              `${r.service.name} - ${r.organization.name}`,
              <Pill key="u" kind={r.urgency === "urgent" ? "bad" : "info"}>{r.urgency}</Pill>,
              <Pill key="s" kind={STATE[r.state]?.kind ?? "info"}>{stateText(r.state)}</Pill>,
              r.decision_reason || "",
              r.created_at.slice(0, 10),
            ])} />
          <OlderButton list={list} />
        </Card>
      )}
    </Gate>
  );
}

export function Referrals() {
  const [version, setVersion] = useState(0);        // a new number reloads the list below
  return (
    <>
      <div className="hero"><div>
        <h1>{t("clin.nav.referrals")}</h1>
        <p>{t("clin.ref.lead")}</p>
      </div></div>
      <div className="grid">
        <AnswerList key={`a${version}`} onAnswered={() => setVersion((v) => v + 1)} />
        <NewReferral onSent={() => setVersion((v) => v + 1)} />
        <SentList key={version} />
      </div>
    </>
  );
}
