import { useCallback, useEffect, useRef, useState } from "react";
import { decidePartnerDispute, downloadAttachment, getAttachments, getPartnerRequestsPage, getPartners, getPatients, getResultHandoffs, getResultSummary, getTrend, handOnResult, type Attachment, placeOrder, reviewPartnerResult, acceptFollowup, type PartnerChoice, type TrendPoint } from "../api";
import type { PartnerRequest, PatientRow, ResultSummary, ResultValue } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import { OlderButton, usePagedLoad } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { Gate, useLoad } from "../useLoad";
import { HandoffPill, ResultHandoffPanel } from "@shared/ResultHandoff";

const KIND: Record<string, MessageKey> = {
  lab_order: "clin.res.kindLab", pharmacy_request: "clin.res.kindPharmacy", homecare_referral: "clin.res.kindHomecare",
};
const STATE: Record<PartnerRequest["state"], { text: MessageKey; kind: "ok" | "warn" | "info" | "bad" }> = {
  requested: { text: "clin.res.requested", kind: "info" }, accepted: { text: "referrals.accepted", kind: "info" },
  declined: { text: "referrals.declined", kind: "bad" }, in_progress: { text: "req.inProgress", kind: "info" },
  result_available: { text: "clin.res.ready", kind: "warn" },
  reviewed: { text: "clin.res.reviewed", kind: "ok" }, cancelled: { text: "req.cancelled", kind: "info" },
};

function Row({ r, onChanged }: { r: PartnerRequest; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState<ResultSummary | null>(null);
  async function open() {
    setBusy(true); setError("");
    try { setSummary(await getResultSummary(r.id)); }
    catch (err) { setError(err instanceof Error ? err.message : t("clin.res.couldNotOpen")); }
    finally { setBusy(false); }
  }
  const [error, setError] = useState("");
  const [handing, setHanding] = useState(false);
  const [message, setMessage] = useState("");           // DEV-811: plain words for the patient
  const loadHandoffs = useCallback(() => getResultHandoffs(r.id), [r.id]);
  const offerHandoff = useCallback((b: { to: string; fallback: string; note: string }) => handOnResult(r.id, b), [r.id]);
  async function review() {
    setBusy(true); setError("");
    // The version on screen: the one the doctor opened, else the one the list shows (DEV-373).
    try { await reviewPartnerResult(r.id, summary?.version ?? Math.max(r.result_version ?? 1, 1), message); onChanged(); }
    catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "POLICY_DENIED" ? t("clin.res.onlyTreating")
        : code === "CONFLICT_VERSION" ? t("clin.res.cannotReview")
        : code === "VALIDATION_FAILED" ? t("clin.res.messageBad")
        : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  async function takeOn() {
    setBusy(true); setError("");
    try { await acceptFollowup(r.id); onChanged(); }
    catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "POLICY_DENIED" ? t("clin.res.onlyTreating") : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  // DEV-900: in the partner's list but not yet accepted ("delivered" is not "accepted").
  const state = r.state === "requested" && r.received_at
    ? { text: "clin.res.received" as const, kind: "info" as const } : STATE[r.state];
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{r.label} <Pill kind={state.kind}>{t(state.text)}</Pill>{r.urgency === "urgent" && <> <Pill kind="warn">{t("clin.res.urgent")}</Pill></>}{r.result_flag === "critical" && <> <Pill kind="bad">{t("clin.res.critical")}</Pill></>}{r.critical_overdue && <> <Pill kind="bad">{t("clin.res.criticalOverdue")}</Pill></>}{r.result_flag === "abnormal" && <> <Pill kind="warn">{t("clin.res.abnormal")}</Pill></>}{r.result_flag === "unrated" && <> <Pill kind="warn">{t("clin.res.unrated")}</Pill></>}{r.result_flag === "unreadable" && <> <Pill kind="bad">{t("clin.res.unreadable")}</Pill></>}{(r.result_version ?? 0) > 1 && <> <Pill kind="warn">{t("clin.res.version", { what: r.result_correction ?? t("clin.res.corrected"), n: r.result_version ?? 0 })}</Pill></>}{r.result_preliminary && <> <Pill kind="warn">{t("clin.res.preliminary")}</Pill></>}</b>
        {r.critical_reminded_at && r.state === "result_available" && <small role="status">{t("clin.res.reminded", { when: new Date(r.critical_reminded_at).toLocaleString() })}</small>}
        {r.withdrawn && r.withdrawn_reason && <small>{t("clin.res.withdrawnReason", { reason: r.withdrawn_reason })}</small>}
        <small>{t("clin.res.meta", { kind: KIND[r.kind] ? t(KIND[r.kind]) : r.kind, partner: r.partner, patient: r.patient_name || r.patient, token: r.token })}</small>
        {r.result_ref && <small>{t("clin.res.partnerHolds", { ref: r.result_ref })}</small>}
        {r.state === "declined" && r.decision_note && <small>{t("clin.res.reasonGiven", { note: r.decision_note })}</small>}
        {r.state === "reviewed" && r.handoff && <small><HandoffPill h={r.handoff} /></small>}
        {summary && (
          <div role="region" aria-label={t("clin.res.summary")}>
            <b>{t("clin.res.labSummary", { flag: flagWords(summary.flag) })}{(summary.version ?? 0) > 1 ? t("clin.res.versionOf", { n: summary.version ?? 0, what: summary.correction ?? "" }) : ""}:</b>
            {summary.summary && <pre style={{ whiteSpace: "pre-wrap", margin: "4px 0 0", fontFamily: "inherit" }}>{summary.summary}</pre>}
            <Values values={summary.values} requestId={r.id} />
            {summary.patient_message && summary.patient_message_version === summary.version && (
              <div style={{ marginTop: 6 }}><b>{t("clin.res.yourMessage")}</b>
                <pre style={{ whiteSpace: "pre-wrap", margin: "2px 0 0", fontFamily: "inherit" }}>{summary.patient_message}</pre></div>
            )}
            <ReportFiles requestId={r.id} />
            {(summary.earlier ?? []).map((v) => (
              <details key={v.version} style={{ marginTop: 6 }}>
                <summary>{t("clin.res.earlier", { n: v.version, flag: flagWords(v.flag) })}{v.preliminary ? t("clin.res.earlierPrelim") : ""}{t("clin.res.replaced", { date: v.replaced_at.slice(0, 10) })}{v.reviewed ? t("clin.res.hadBeenReviewed") : ""}</summary>
                <pre style={{ whiteSpace: "pre-wrap", margin: "4px 0 0", fontFamily: "inherit" }}>{v.summary}</pre>
                <Values values={v.values} />
              </details>
            ))}
          </div>
        )}
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {(r.has_summary || r.has_values) && !summary && (r.state === "result_available" || r.state === "reviewed") && (
        <div><button className="btn ghost" disabled={busy} onClick={() => void open()}>{t("clin.res.readSummary")}</button>
          <small style={{ display: "block", marginTop: 4 }}>{t("clin.res.openingRecorded")}</small></div>
      )}
      {r.identity_check_open && (
        <div className="notice" role="status">
          <b>{t("clin.res.holdDuplicate")}</b> {t("clin.res.holdDuplicateText")}
        </div>
      )}
      {r.dispute === "open" && <DisputeDecision r={r} onChanged={onChanged} />}
      {r.dispute === "not_theirs" && (
        <div className="error" role="status">
          <b>{t("clin.res.notTheirs")}</b> {r.dispute_decision_note} {t("clin.res.notTheirsText")}
        </div>
      )}
      {r.state === "result_available" && r.result_preliminary && (
        <div className="notice" role="status">
          {t("clin.res.prelimBefore")} <b>{t("clin.res.prelimWord")}</b>{t("clin.res.prelimAfter")}
        </div>
      )}
      {r.withdrawn && (
        <div className="notice" role="status">
          {t("clin.res.withdrewBefore")} <b>{t("clin.res.withdrewWord")}</b> {t("clin.res.withdrewAfter")}
        </div>
      )}
      {r.state === "reviewed" && !r.withdrawn && !r.needs_rereview && r.dispute !== "open" && r.dispute !== "not_theirs" && (
        r.followup_accepted
          ? <small role="status">{t("clin.res.followupBy", { name: r.followup_by_name ?? "" })}</small>
          : (
            <div>
              <button className="btn ghost" disabled={busy} onClick={() => void takeOn()}>{t("clin.res.takeFollowup")}</button>
              <small style={{ display: "block", marginTop: 4 }}>{t("clin.res.followupNote")}</small>
            </div>
          )
      )}
      {r.state === "result_available" && !r.result_preliminary && !r.withdrawn && (
        <div>
          <label style={{ display: "block", marginBottom: 6 }}>{t("clin.res.messageLabel")}
            <textarea className="field" rows={3} maxLength={500} placeholder={t("clin.res.messagePh")} value={message}
              onChange={(e) => setMessage(e.target.value)} style={{ width: "100%" }} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void review()}>{t("clin.res.reviewedResult")}</button>
          <small style={{ display: "block", marginTop: 4 }}>{t("clin.res.reviewNote")}</small>
        </div>
      )}
      {r.state === "reviewed" && !r.withdrawn && (
        <div>
          <button className="btn ghost" onClick={() => setHanding(!handing)}>{handing ? t("clin.res.hideHandOn") : t("clin.res.handOn")}</button>
          {handing && <ResultHandoffPanel load={loadHandoffs} offer={offerHandoff} onDone={onChanged} />}
        </div>
      )}
    </div>
  );
}

const DISPUTE_REASON: Record<string, MessageKey> = {
  not_me: "clin.res.dispNotMe",
  wrong_test: "clin.res.dispWrongTest",
  wrong_values: "clin.res.dispWrongValues",
};

/** The patient disputes the result (DEV-385): the treating doctor decides whose it is. */
function DisputeDecision({ r, onChanged }: { r: PartnerRequest; onChanged: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function decide(outcome: "confirmed" | "not_theirs") {
    setBusy(true); setError("");
    try { await decidePartnerDispute(r.id, outcome, note); onChanged(); }
    catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? t("clin.res.sayFound")
        : code === "POLICY_DENIED" ? t("clin.res.onlyDoctorDecides") : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  return (
    <div className="notice" role="status">
      <b>{t("clin.res.holdPatient", { what: DISPUTE_REASON[r.dispute_reason ?? ""] ? t(DISPUTE_REASON[r.dispute_reason ?? ""]) : t("clin.res.dispGeneric") })}</b> {t("clin.res.checkOrder")}
      <div className="form-row" style={{ marginTop: 8 }}>
        <input aria-label={t("clin.res.whatFound")} placeholder={t("clin.res.whatFoundPh")} maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} />
        <button className="btn" disabled={busy} onClick={() => void decide("confirmed")}>{t("clin.res.release")}</button>
        <button className="btn ghost" disabled={busy || note.trim().length < 5} onClick={() => void decide("not_theirs")}>{t("clin.res.notTheirsButton")}</button>
      </div>
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}

function NewOrder({ onSent }: { onSent: (message: string) => void }) {
  const [partners, setPartners] = useState<PartnerChoice[]>([]);
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [f, setF] = useState({ patient: "", partner: "", kind: "lab_order", label: "", urgency: "routine", order_code: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    getPartners().then(setPartners).catch(() => setPartners([]));
    getPatients().then(setPatients).catch(() => setPatients([]));
  }, []);
  const set = (k: string, v: string) => setF((cur) => ({ ...cur, [k]: v }));
  // The same key and order number are used again until this exact order is known to be sent, so
  // pressing send again after a lost connection cannot place it twice (DEV-622).
  const attempt = useRef<{ form: string; key: string; token: string } | null>(null);
  async function send() {
    setBusy(true); setError("");
    const form = JSON.stringify(f);
    if (attempt.current?.form !== form) {
      const token = `DR-${new Date().toISOString().slice(2, 10).replace(/-/g, "")}-${Math.random().toString(36).slice(2, 6).toUpperCase()}`;
      attempt.current = { form, token, key: crypto.randomUUID() };
    }
    try {
      await placeOrder({ ...f, token: attempt.current.token }, attempt.current.key);
      attempt.current = null;
      onSent(t("clin.res.orderSent"));
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  const ready = f.patient && f.partner && f.label.trim().length >= 3;
  return (
    <Card title={t("clin.res.placeOrder")}>
      <div className="ref-form">
        <label>{t("clin.colPatient")}{" "}
          <select aria-label={t("clin.res.orderPatient")} value={f.patient} onChange={(e) => set("patient", e.target.value)}>
            <option value="">{t("clin.rx.choosePatient")}</option>
            {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
          </select>
        </label>
        <label>{t("clin.ref.sendTo")}{" "}
          <select aria-label={t("clin.res.orderService")} value={f.partner} onChange={(e) => set("partner", e.target.value)}>
            <option value="">{t("clin.ref.chooseService")}</option>
            {partners.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label>{t("clin.res.kind")}{" "}
          <select value={f.kind} onChange={(e) => set("kind", e.target.value)}>
            <option value="lab_order">{t("clin.res.kindLab")}</option>
            <option value="pharmacy_request">{t("clin.res.kindPharmacy")}</option>
            <option value="homecare_referral">{t("clin.res.kindHomecare")}</option>
          </select>
        </label>
        <label>{t("clin.res.whatAsked")} <input className="field" value={f.label} maxLength={80} onChange={(e) => set("label", e.target.value)} placeholder={t("clin.res.whatAskedPh")} /></label>
        <label>{t("clin.res.snomed")} <input className="field" value={f.order_code} maxLength={18} onChange={(e) => set("order_code", e.target.value.trim())} placeholder={t("clin.res.snomedPh")} /></label>
        <small>{t("clin.res.codeNote")}</small>
        <label>{t("clin.rx.urgency")}{" "}
          <select value={f.urgency} onChange={(e) => set("urgency", e.target.value)}>
            <option value="routine">{t("clin.rx.routine")}</option><option value="urgent">{t("req.urgent")}</option>
          </select>
        </label>
        <small>{t("clin.res.writeOnly")}</small>
        {error && <div className="error" role="alert">{error}</div>}
        <div><button className="btn" disabled={busy || !ready} onClick={() => void send()}>{t("clin.res.sendOrder")}</button></div>
      </div>
    </Card>
  );
}

export function PartnerResults() {
  const [n, setN] = useState(0);              // changing the key loads everything again
  const [notice, setNotice] = useState("");   // kept here so it survives the reload
  return <PartnerResultsInner key={n} notice={notice} onChanged={() => setN(n + 1)}
    onOrdered={(message) => { setNotice(message); setN(n + 1); }} />;
}

function PartnerResultsInner({ onChanged, onOrdered, notice }: { onChanged: () => void; onOrdered: (message: string) => void; notice: string }) {
  const first = useLoad(() => getPartnerRequestsPage(), 30_000);
  const list = usePagedLoad(first, (c) => getPartnerRequestsPage(c), (p) => p.requests, (r) => r.id);
  const waiting = (list.result.data ?? []).filter((r) => r.state === "result_available").length;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("clin.nav.results")}</h1>
        <p>{t("clin.res.lead")} {waiting > 0 ? t("clin.res.readyCount", { n: waiting }) : ""}</p>
      </div></div>
      <div className="grid">
        {notice && <div className="notice" role="status">{notice}</div>}
        <NewOrder onSent={onOrdered} />
        <Card title={t("clin.res.requestsTitle")}>
          <Gate result={list.result}>
            {(rows) => (
              <>
                {rows.length === 0 ? <div className="empty">{t("clin.res.none")}</div> : rows.map((r) => <Row key={r.id} r={r} onChanged={onChanged} />)}
                <OlderButton hasMore={list.hasMore} busy={list.busy} error={list.error} label={t("common.showOlderRequests")} onMore={list.more} />
              </>
            )}
          </Gate>
        </Card>
      </div>
    </>
  );
}


/** "unrated": the lab said nothing about it, which is not the same as normal. */
const flagWords = (flag: string) => flag === "unrated" ? t("clin.res.unrated") : flag === "unreadable" ? t("clin.res.unreadable") : flag;

const FLAG_KIND: Record<string, "ok" | "warn" | "bad"> = { normal: "ok", high: "warn", low: "warn", abnormal: "warn", critical: "bad", unreadable: "bad" };

/** The lab's measured values (DEV-330): value, unit, normal range and flag. With `requestId`, a test's
 * name opens that value across the patient's results (DEV-339). */
function Values({ values, requestId }: { values?: ResultValue[]; requestId?: string }) {
  const [shown, setShown] = useState<{ key: string; name: string; points: TrendPoint[] } | null>(null);
  const [error, setError] = useState("");
  async function open(v: ResultValue) {
    if (!requestId) return;
    const key = v.code || v.name;
    setError("");
    try { setShown({ key, name: v.name, points: await getTrend(requestId, key) }); }
    catch (e) { setError(e instanceof Error ? e.message : t("req.couldNotLoadTrend")); }
  }
  if (!values || values.length === 0) return null;
  return (
    <>
      <table aria-label={t("clin.res.measured")} style={{ width: "100%", fontSize: 13, marginTop: 6 }}>
        <thead><tr><th align="left">{t("req.test")}</th><th align="right">{t("req.value")}</th><th align="left">{t("req.unit")}</th><th align="left">{t("clin.res.normalRange")}</th><th align="left">{t("clin.res.flag")}</th></tr></thead>
        <tbody>
          {values.map((v, i) => (
            <tr key={i}>
              <td>{requestId ? <button className="btn ghost" style={{ padding: "0 4px" }} title={t("clin.res.showOverTime")} onClick={() => void open(v)}>{v.name}</button> : v.name}</td>
              <td align="right"><b>{String(v.value)}</b>{v.sent_unit != null && <><br /><small>{t("clin.res.sentAs", { value: String(v.sent_value ?? ""), unit: v.sent_unit })}</small></>}</td>
              <td>{v.unit ?? ""}</td>
              <td>{v.low != null || v.high != null ? t("req.range", { low: v.low ?? "", high: v.high ?? "" }) : ""}</td>
              <td>{v.flag ? <Pill kind={FLAG_KIND[v.flag] ?? "warn"}>{v.flag === "unreadable" ? t("clin.res.unreadable") : v.flag}</Pill> : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {error && <div className="error" role="alert">{error}</div>}
      {shown && (
        <div role="region" aria-label={t("req.overTime", { name: shown.name })} style={{ marginTop: 6 }}>
          <b>{t(shown.points.length === 1 ? "req.overTimeOne" : "req.overTimeMany", { name: shown.name, n: shown.points.length })}</b>
          <Sparkline points={shown.points} />
          <table style={{ width: "100%", fontSize: 13 }}>
            <tbody>
              {shown.points.map((p) => (
                <tr key={p.request}>
                  <td>{p.at?.slice(0, 10)}</td><td align="right"><b>{String(p.value)}</b> {p.unit}</td>
                  <td>{p.flag && <Pill kind={FLAG_KIND[p.flag] ?? "warn"}>{p.flag}</Pill>}</td>
                  <td><small>{p.reviewed ? t("clin.res.pReviewed") : t("clin.res.pNotReviewed")}{p.version > 1 ? t("clin.res.pVersion", { n: p.version }) : ""}</small></td>
                </tr>
              ))}
            </tbody>
          </table>
          <button className="btn ghost" onClick={() => setShown(null)}>{t("clin.msg.hide")}</button>
        </div>
      )}
    </>
  );
}

/** A small line of the numeric points, with the normal range shaded when the lab gave one. */
function Sparkline({ points }: { points: TrendPoint[] }) {
  const nums = points.filter((p) => typeof p.value === "number") as (TrendPoint & { value: number })[];
  if (nums.length < 2) return null;
  const w = 240, h = 60, pad = 4;
  const low = nums[nums.length - 1].low, high = nums[nums.length - 1].high;
  const all = [...nums.map((p) => p.value), ...(low != null ? [low] : []), ...(high != null ? [high] : [])];
  const min = Math.min(...all), max = Math.max(...all), span = max - min || 1;
  const x = (i: number) => pad + (i * (w - 2 * pad)) / (nums.length - 1);
  const y = (v: number) => h - pad - ((v - min) * (h - 2 * pad)) / span;
  return (
    <svg width={w} height={h} role="img" aria-label={t("req.trendLine")} style={{ display: "block", margin: "4px 0" }}>
      {low != null && high != null && <rect x={pad} width={w - 2 * pad} y={y(high)} height={Math.max(1, y(low) - y(high))} fill="currentColor" opacity={0.08} />}
      <polyline fill="none" stroke="currentColor" strokeWidth={2} points={nums.map((p, i) => `${x(i)},${y(p.value)}`).join(" ")} />
      {nums.map((p, i) => <circle key={p.request} cx={x(i)} cy={y(p.value)} r={3} fill="currentColor" />)}
    </svg>
  );
}


/** The lab's PDF reports on this result (DEV-345): download once the virus check has passed. */
function ReportFiles({ requestId }: { requestId: string }) {
  const [files, setFiles] = useState<Attachment[]>([]);
  const [error, setError] = useState("");
  useEffect(() => { getAttachments(requestId).then(setFiles).catch(() => setFiles([])); }, [requestId]);
  if (files.length === 0) return null;
  return (
    <div role="region" aria-label={t("clin.res.files")} style={{ marginTop: 6 }}>
      <b>{t("clin.res.files")}</b>
      {files.map((f) => (
        <div key={f.id}>
          {f.scan === "clean"
            ? <button className="btn ghost" onClick={() => void downloadAttachment(requestId, f).catch((e: unknown) => setError(e instanceof Error ? e.message : t("clin.res.downloadFailed")))}>{t("clin.res.download", { name: f.filename })}</button>
            : <small>{f.filename}: {f.scan === "pending" ? t("clin.res.scanPending") : t("clin.res.scanVirus")}</small>}
          <small> ({t("clin.res.kb", { n: Math.ceil(f.size / 1024) })}{f.result_version > 1 ? t("clin.res.withVersion", { n: f.result_version }) : ""}). {t("clin.res.openingRecorded")}</small>
        </div>
      ))}
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}
