import { useEffect, useState } from "react";
import { ApiError, getIncomingPage, getOrderSystem, getRequestHistory, incomingStep, setOrderSystem, type OrderSystem } from "../api";
import { ValuesEditor, toValues, type ValueRow } from "./ResultValues";
import { ReportPdf } from "./ReportPdf";
import { StepHistory } from "@shared/StepHistory";
import type { Incoming, IncomingState } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import { OlderButton, usePagedLoad } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { Gate, useLoad } from "../useLoad";

const KIND: Record<string, MessageKey> = {
  lab_order: "clin.res.kindLab", pharmacy_request: "clin.res.kindPharmacy", homecare_referral: "clin.res.kindHomecare",
};
const STATE: Record<IncomingState, { text: MessageKey; kind: "ok" | "warn" | "info" | "bad" }> = {
  requested: { text: "part.req.new", kind: "warn" }, accepted: { text: "referrals.accepted", kind: "info" },
  declined: { text: "referrals.declined", kind: "bad" }, in_progress: { text: "req.inProgress", kind: "info" },
  result_available: { text: "part.req.delivered", kind: "ok" }, reviewed: { text: "part.req.deliveredReviewed", kind: "ok" },
  cancelled: { text: "part.req.cancelled", kind: "info" },
};

function Row({ r, onChanged }: { r: Incoming; onChanged: () => void }) {
  const [note, setNote] = useState("");
  const [result, setResult] = useState("");
  const [summary, setSummary] = useState("");
  const [flag, setFlag] = useState("normal");
  const [correcting, setCorrecting] = useState(false);
  const [rows, setRows] = useState<ValueRow[]>([]);
  const [correction, setCorrection] = useState("corrected");
  const [preliminary, setPreliminary] = useState(false);   // DEV-370
  const [orderRef, setOrderRef] = useState("");
  const [birth, setBirth] = useState("");
  const [fulfilment, setFulfilment] = useState("dispensed");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // What the partner may state to be checked against the request, for a first result or a correction.
  const checks = { ...(orderRef.trim() ? { order_ref: orderRef.trim() } : {}), ...(birth ? { patient_birth_date: birth } : {}) };
  const checkFields = (
    <>
      <label style={{ display: "flex", flexDirection: "column", gap: 4, flex: "1 1 220px", minWidth: 0 }}>{t("part.req.orderCheck")}<input className="field" value={orderRef} onChange={(e) => setOrderRef(e.target.value)} placeholder={r.token} /></label>
      <label style={{ display: "flex", flexDirection: "column", gap: 4, flex: "1 1 220px", minWidth: 0 }}>{t("part.req.birthCheck")}<input className="field" type="date" value={birth} onChange={(e) => setBirth(e.target.value)} /></label>
      <small style={{ flexBasis: "100%" }}>{t("part.req.mismatchHeld")}</small>
    </>
  );
  async function run(step: "accept" | "decline" | "start" | "deliver" | "correct" | "withdraw") {
    setBusy(true); setError("");
    try {
      await incomingStep(r.id, step, step === "decline" ? { note }
        : step === "deliver" ? { result_ref: result, ...(preliminary ? { preliminary: true } : {}), ...checks, ...(r.kind === "pharmacy_request" ? { fulfilment } : {}), ...(summary.trim() || toValues(rows).length ? { flag } : {}), ...(summary.trim() ? { summary } : {}), ...(toValues(rows).length ? { values: toValues(rows) } : {}) }
        : step === "withdraw" ? { note }
        : step === "correct" ? { result_ref: result, summary, flag, correction, values: toValues(rows), ...checks } : {});
      onChanged();
    } catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? (step === "decline" ? t("part.req.giveReason") : t("part.req.giveRef"))
        : code === "CONFLICT_VERSION" ? t("part.req.movedOn")
        : code === "POLICY_DENIED" ? t("part.req.notYourKind")
        : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const state = STATE[r.state];
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch", flexWrap: "nowrap" }}>
      <div className="info">
        <b>{r.label} <Pill kind={state.kind}>{t(state.text)}</Pill>{r.urgency === "urgent" && <> <Pill kind="warn">{t("clin.res.urgent")}</Pill></>}{r.on_hold && <> <Pill kind="warn">{t("part.req.onHold")}</Pill></>}</b>
        <small>{t("part.req.meta", { kind: KIND[r.kind] ? t(KIND[r.kind]) : r.kind, from: r.from, token: r.token, no: r.ref_no })}</small>
        {r.state === "declined" && r.decision_note && <small>{t("part.claim.yourReason", { reason: r.decision_note })}</small>}
        {r.result_ref && <small>{t("part.req.yourResultRef", { ref: r.result_ref })}{(r.result_version ?? 0) > 1 ? ` · ${t("part.req.version", { n: r.result_version ?? 0, what: r.result_correction ?? "" })}` : ""}</small>}
        {r.identity && <small>{t("part.req.patientShared")} <b>{r.identity.name}</b>{r.identity.birth_date ? `, ${t("part.req.born", { date: r.identity.birth_date })}` : ""}. {t("part.req.doNotKeep")}</small>}
        {!r.identity && r.consent !== "declined" && r.consent !== "withdrawn" && <small>{t("part.req.waitingAgree")}</small>}
        {(r.consent === "withdrawn" || r.consent === "declined") && <small>{t("part.req.didNotAgree")}</small>}
        {r.on_hold && <small>{t("part.req.onHoldText")}</small>}
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {r.state === "requested" && !r.on_hold && r.consent === "granted" && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button className="btn" disabled={busy} onClick={() => void run("accept")}>{t("clin.ref.accept")}</button>
          <input className="field" aria-label={t("part.claim.reasonFor", { no: r.token })} placeholder={t("part.req.reasonPh")} value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
          <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run("decline")}>{t("clin.ref.decline")}</button>
        </div>
      )}
      {r.state === "accepted" && !r.on_hold && r.consent === "granted" && <div><button className="btn" disabled={busy} onClick={() => void run("start")}>{t("part.req.start")}</button></div>}
      {r.state === "in_progress" && !r.on_hold && r.consent === "granted" && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <input className="field" aria-label={t("part.req.resultRefFor", { token: r.token })} placeholder={t("part.req.resultRefPh")} value={result} onChange={(e) => setResult(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
          <label style={{ flexBasis: "100%" }}>{t("part.req.summary")}
            <textarea className="field" rows={4} maxLength={2000} value={summary} onChange={(e) => setSummary(e.target.value)} style={{ width: "100%", boxSizing: "border-box" }} />
          </label>
          <label>{t("part.req.rating")}{" "}
            <select value={flag} onChange={(e) => setFlag(e.target.value)} aria-label={t("part.req.ratingFor", { token: r.token })}>
              <option value="normal">{t("part.val.normal")}</option><option value="abnormal">{t("part.val.abnormal")}</option><option value="critical">{t("part.val.critical")}</option>
            </select>
          </label>
          <ValuesEditor rows={rows} onChange={setRows} label={t("req.valuesFor", { label: r.token })} />
          <label><input type="checkbox" checked={preliminary} onChange={(e) => setPreliminary(e.target.checked)} /> {t("part.req.preliminary")}</label>
          {r.kind === "pharmacy_request" && (
            <label>{t("part.req.whatYouDid")}<select value={fulfilment} onChange={(e) => setFulfilment(e.target.value)} aria-label={t("part.req.dispensingFor", { token: r.token })}>
              <option value="dispensed">{t("part.req.dispensed")}</option><option value="partly_dispensed">{t("part.req.partlyDispensed")}</option><option value="not_dispensed">{t("part.req.notDispensed")}</option></select></label>
          )}
          {checkFields}
          <small style={{ flexBasis: "100%" }}>{t("part.req.onlyDoctor")}</small>
          <button className="btn" disabled={busy || result.trim().length < 3} onClick={() => void run("deliver")}>{t("part.req.markAvailable")}</button>
        </div>
      )}
      {(r.state === "result_available" || r.state === "reviewed") && <ReportPdf requestId={r.id} token={r.token} />}
      {r.last_held && r.last_held.status !== "released" && (
        <div className="notice" role="status">{r.last_held.status === "rejected" ? t("part.req.sentBack", { note: r.last_held.note }) : t("part.req.heldMismatch")}</div>
      )}
      {r.result_preliminary && <small>{t("part.req.sentPreliminary")}</small>}
      {(r.state === "result_available" || r.state === "reviewed") && !correcting && !r.withdrawn && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button className="btn ghost" onClick={() => { setCorrecting(true); setResult(r.result_ref); }}>{t("part.req.sendCorrection")}</button>
          <input className="field" aria-label={t("part.req.withdrawReasonFor", { token: r.token })} placeholder={t("part.req.withdrawReasonPh")} value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
          <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run("withdraw")}>{t("part.req.withdraw")}</button>
        </div>
      )}
      {r.withdrawn && <small>{t("part.req.youWithdrew")}</small>}
      {(r.state === "result_available" || r.state === "reviewed") && correcting && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }} role="region" aria-label={t("part.req.correctionFor", { token: r.token })}>
          <label style={{ display: "flex", flexDirection: "column", gap: 4, minWidth: 0, maxWidth: "100%" }}>{t("part.req.whatChanged")}
            <select value={correction} onChange={(e) => setCorrection(e.target.value)} aria-label={t("part.req.kindFor", { token: r.token })} style={{ maxWidth: "100%" }}>
              <option value="corrected">{t("part.req.corrected")}</option>
              <option value="amended">{t("part.req.amended")}</option>
              <option value="appended">{t("part.req.appended")}</option>
            </select>
          </label>
          <input className="field" aria-label={t("part.req.newRefFor", { token: r.token })} placeholder={t("part.req.newRefPh")} value={result} onChange={(e) => setResult(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
          <label style={{ flexBasis: "100%" }}>{t("part.req.newSummary")}
            <textarea className="field" rows={4} maxLength={2000} value={summary} onChange={(e) => setSummary(e.target.value)} style={{ width: "100%", boxSizing: "border-box" }} />
          </label>
          <label>{t("part.req.rating")}{" "}
            <select value={flag} onChange={(e) => setFlag(e.target.value)} aria-label={t("part.req.newRatingFor", { token: r.token })}>
              <option value="normal">{t("part.val.normal")}</option><option value="abnormal">{t("part.val.abnormal")}</option><option value="critical">{t("part.val.critical")}</option>
            </select>
          </label>
          <ValuesEditor rows={rows} onChange={setRows} label={t("part.req.newValuesFor", { token: r.token })} />
          {checkFields}
          <small style={{ flexBasis: "100%" }}>{t("part.req.reviewAgain")}</small>
          <button className="btn" disabled={busy || result.trim().length < 3} onClick={() => void run("correct")}>{t("part.req.sendTheCorrection")}</button>
          <button className="btn ghost" disabled={busy} onClick={() => setCorrecting(false)}>{t("appts.cancel")}</button>
        </div>
      )}
      <StepHistory label={r.ref_no} load={() => getRequestHistory(r.id)} />
    </div>
  );
}

export function Requests({ tasks = false }: { tasks?: boolean }) {
  const [n, setN] = useState(0);              // changing the key loads everything again
  return <RequestsInner key={n} tasks={tasks} onChanged={() => setN(n + 1)} />;
}

function RequestsInner({ tasks, onChanged }: { tasks: boolean; onChanged: () => void }) {
  const first = useLoad(() => getIncomingPage(), 30_000);
  const list = usePagedLoad(first, (c) => getIncomingPage(c), (p) => p.requests, (r) => r.id);
  return (
    <>
      <div className="hero"><div>
        <h1>{t(tasks ? "part.nav.tasks" : "part.nav.requests")}</h1>
        <p>{t(tasks ? "part.tasks.lead" : "part.req.lead")}</p>
      </div></div>
      <OrderSystemCard />
      <div className="grid">
        <Card title={t("part.req.requests")}>
          <Gate result={list.result}>
            {(rows) => (
              <>
                {rows.length === 0 ? <div className="empty">{t("part.req.none")}</div> : rows.map((r) => <Row key={r.id} r={r} onChanged={onChanged} />)}
                <OlderButton hasMore={list.hasMore} busy={list.busy} error={list.error} label={t("common.showOlderRequests")} onMore={list.more} />
              </>
            )}
          </Gate>
        </Card>
      </div>
    </>
  );
}


/** Which system this partner receives coded orders in (DEV-323). Only systems Zoiko has put live. */
export function OrderSystemCard() {
  const [data, setData] = useState<OrderSystem | null>(null);
  const [error, setError] = useState("");
  // A role that may not see the partner's settings (a home-care partner, R09) gets no card at all,
  // rather than a refusal on the first screen it opens.
  const [hidden, setHidden] = useState(false);
  const load = () => getOrderSystem().then(setData).catch((e: unknown) => {
    if (e instanceof ApiError && e.code === "POLICY_DENIED") setHidden(true);
    else setError(e instanceof Error ? e.message : t("common.couldNotLoad"));
  });
  useEffect(() => { void load(); }, []);
  async function choose(system: string) {
    setError("");
    try { setData(await setOrderSystem(system)); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
  }
  if (hidden) return null;
  return (
    <div className="card" style={{ marginBottom: 12 }}>
      <label>{t("part.req.receiveIn")}{" "}
        <select aria-label={t("part.req.orderSystem")} value={data?.system ?? ""} onChange={(e) => void choose(e.target.value)}>
          <option value="">{t("part.req.appOnly")}</option>
          {(data?.choices ?? []).map((c) => <option key={c.key} value={c.key}>{c.key}{c.simulated ? ` ${t("part.req.pretend")}` : ""}</option>)}
        </select>
      </label>
      <small style={{ display: "block" }}>{t("part.req.orderNote")}</small>
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}
