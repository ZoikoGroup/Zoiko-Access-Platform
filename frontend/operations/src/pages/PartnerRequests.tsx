import { useCallback, useEffect, useRef, useState } from "react";
import { t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { StepHistory } from "@shared/StepHistory";
import { cancelExchangeRequest, getExchangeHistory, getExchangePartners, getPatients, listExchangeRequestsPage, partnerConnection, sendExchangeRequest, type ExchangePartner } from "../api";
import type { ExchangeRequest, ExchangeState, PatientRow } from "../types";
import { Card, Pill, type PillKind } from "../ui";

const KIND: Record<string, MessageKey> = {
  lab_order: "ops.pr.kindLab", pharmacy_request: "ops.pr.kindPharmacy", homecare_referral: "ops.pr.kindHomecare",
};
const STATE: Record<ExchangeState, { textKey: MessageKey; kind: PillKind }> = {
  requested: { textKey: "ops.pr.stateRequested", kind: "info" }, accepted: { textKey: "ops.engine.stateAccepted", kind: "info" },
  declined: { textKey: "ops.referrals.stateDeclined", kind: "bad" }, in_progress: { textKey: "ops.engine.stateInProgress", kind: "info" },
  result_available: { textKey: "ops.pr.stateResultAvailable", kind: "warn" },
  reviewed: { textKey: "ops.pr.reviewedByDoctor", kind: "ok" }, cancelled: { textKey: "ops.appts.statusCancelled", kind: "info" },
};

function Send({ partners, patients, onDone }: { partners: { id: string; name: string }[]; patients: PatientRow[]; onDone: () => Promise<void> }) {
  const [partner, setPartner] = useState(partners[0]?.id ?? "");
  const [kind, setKind] = useState("lab_order");
  const [patient, setPatient] = useState(patients[0]?.id ?? "");
  const [label, setLabel] = useState("");
  const [token, setToken] = useState("");
  const [urgency, setUrgency] = useState("routine");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // The same key is used again until this exact request is known to be sent (DEV-622).
  const attempt = useRef<{ form: string; key: string } | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const order = { partner, kind, label, token, urgency, patient };
    const form = JSON.stringify(order);
    if (attempt.current?.form !== form) attempt.current = { form, key: crypto.randomUUID() };
    try {
      await sendExchangeRequest(order, attempt.current.key);
      attempt.current = null;
      setLabel(""); setToken("");
      await onDone();
    } catch (err) {
      setError((err as { code?: string }).code === "VALIDATION_FAILED"
        ? t("ops.pr.validationErr")
        : err instanceof Error ? err.message : t("ops.pr.couldNotSend"));
    } finally { setBusy(false); }
  }
  if (partners.length === 0) return <div className="empty">{t("ops.pr.noPartners")}</div>;
  return (
    <form className="profile-form" onSubmit={(e) => void submit(e)}>
      <label>{t("ops.pr.partner")}<select value={partner} onChange={(e) => setPartner(e.target.value)}>{partners.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <label>{t("ops.pr.kindOfRequest")}<select value={kind} onChange={(e) => setKind(e.target.value)}>{Object.entries(KIND).map(([k, key]) => <option key={k} value={k}>{t(key)}</option>)}</select></label>
      <label>{t("ops.pr.patientLabel")}
        <select value={patient} onChange={(e) => setPatient(e.target.value)}>
          {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
        </select>
      </label>
      <label>{t("ops.pr.orderNumber")}<input value={token} onChange={(e) => setToken(e.target.value)} required maxLength={40} /></label>
      <label>{t("ops.pr.whatAsked")}<input value={label} onChange={(e) => setLabel(e.target.value)} required maxLength={80} placeholder={t("ops.pr.whatAskedPlaceholder")} /></label>
      <label>{t("ops.pr.howUrgent")}<select value={urgency} onChange={(e) => setUrgency(e.target.value)}><option value="routine">{t("ops.pr.urgencyRoutine")}</option><option value="urgent">{t("ops.pr.urgencyUrgent")}</option></select></label>
      <small>{t("ops.pr.travelNote")}</small>
      {error && <div className="error" role="alert">{error}</div>}
      <div><button className="btn" type="submit" disabled={busy || !patient || !token.trim() || !label.trim()}>{busy ? t("ops.messages.sending") : t("ops.pr.sendRequestBtn")}</button></div>
    </form>
  );
}

function Row({ r, onDone }: { r: ExchangeRequest; onDone: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // DEV-900: in the partner's list but not yet accepted ("delivered" is not "accepted").
  const state = r.state === "requested" && r.received_at
    ? { textKey: "ops.pr.stateReceived" as const, kind: "info" as const } : STATE[r.state];
  async function cancel() {
    setBusy(true); setError("");
    try { await cancelExchangeRequest(r.id); await onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{r.label} <Pill kind={state.kind}>{t(state.textKey)}</Pill>{r.urgency === "urgent" && <> <Pill kind="warn">{t("ops.pr.urgentPill")}</Pill></>}{r.critical_overdue && <> <Pill kind="bad">{t("ops.pr.criticalOverduePill")}</Pill></>}{r.on_hold && <> <Pill kind="warn">{t("ops.pr.onHoldPill")}</Pill></>}{r.consent === "pending" && r.state === "requested" && <> <Pill kind="info">{t("ops.pr.consentPendingPill")}</Pill></>}{r.consent === "declined" && <> <Pill kind="bad">{t("ops.pr.consentDeclinedPill")}</Pill></>}{r.consent === "withdrawn" && <> <Pill kind="bad">{t("ops.pr.consentWithdrawnPill")}</Pill></>}</b>
        <small>{t("ops.pr.metaLine", { kind: KIND[r.kind] ? t(KIND[r.kind]) : r.kind, partner: r.partner, token: r.token, patient: r.patient_name || r.patient, refNo: r.ref_no })}</small>
        {r.state === "declined" && r.decision_note && <small>{t("ops.claims.reasonGiven", { reason: r.decision_note })}</small>}
        {r.state === "result_available" && <small>{t("ops.pr.resultRefNote", { ref: r.result_ref ?? "" })}</small>}
        {r.on_hold && (r.state === "requested" || r.state === "accepted" || r.state === "in_progress") && <small>{t("ops.pr.onHoldLead")}{r.hold_escalated ? t("ops.pr.holdEscalated") : r.hold_mine ? t("ops.pr.holdMine") : r.hold_owner_name ? t("ops.pr.holdOwner", { owner: r.hold_owner_name }) : ""}</small>}
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      <div className="row">
        {(r.state === "requested" || r.state === "accepted" || r.state === "in_progress") && (
          <button className="btn ghost" disabled={busy} onClick={() => void cancel()}>{t("ops.pr.cancelRequestBtn")}</button>
        )}
        <StepHistory label={r.ref_no} load={() => getExchangeHistory(r.id)} />
      </div>
    </div>
  );
}

const getRequests = (p: { requests: ExchangeRequest[] }) => p.requests;
const requestKey = (r: ExchangeRequest) => r.id;

export function PartnerRequests() {
  const { rows, applyFirst, loadOlder, hasMore, busy, error: moreError } = usePagedList(listExchangeRequestsPage, getRequests, requestKey);
  const [partners, setPartners] = useState<ExchangePartner[] | null>(null);
  const [canDisconnect, setCanDisconnect] = useState(false);
  const [patients, setPatients] = useState<PatientRow[] | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [r, p, pt] = await Promise.all([listExchangeRequestsPage(), getExchangePartners(), getPatients()]);
      applyFirst(r); setPartners(p.partners); setCanDisconnect(p.can_disconnect); setPatients(pt); setError("");
    } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [applyFirst]);
  useEffect(() => { void load(); }, [load]);

  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.exchange")}</h1>
        <p>{t("ops.pr.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("ops.pr.yourRequestsTitle", { count: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
            ? <div className="empty">{t("ops.pr.nothingSent")}</div>
            : rows.map((r) => <Row key={r.id} r={r} onDone={load} />)}
          <OlderButton hasMore={hasMore} busy={busy} error={moreError} label={t("common.showOlderRequests")} onMore={loadOlder} />
        </Card>
        <Card title={t("ops.pr.sendARequest")}>
          {partners === null || patients === null ? <div className="empty">{t("common.loading")}</div>
            : <Send partners={partners.filter((p) => !p.disconnected)} patients={patients} onDone={load} />}
        </Card>
        {partners !== null && partners.length > 0 && (
          <Card title={t("ops.pr.connectionsTitle")} sub={t("ops.pr.connectionsSub")}>
            {partners.map((p) => <Connection key={p.id} p={p} canAct={canDisconnect} onDone={load} />)}
          </Card>
        )}
      </div>
    </>
  );
}

/** T-39 (DEV-857): stop, or start again, working with one partner. Open requests go on hold for their sender. */
function Connection({ p, canAct, onDone }: { p: ExchangePartner; canAct: boolean; onDone: () => Promise<void> }) {
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  async function go(step: "disconnect" | "reconnect") {
    setBusy(true); setError(""); setNote("");
    try {
      const done = (await partnerConnection(p.id, step, reason.trim())).connection;
      setNote(step === "disconnect"
        ? t("ops.pr.disconnectedNote", { n: done.held ?? 0 })
        : t("ops.pr.reconnectedNote", { n: done.released ?? 0 }));
      setAsking(false); setReason("");
      await onDone();
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{p.name} {p.disconnected
          ? <Pill kind="bad">{t("ops.pr.disconnectedPill")}</Pill>
          : <Pill kind="ok">{t("ops.pr.connectedPill")}</Pill>}</b>
        {note && <small role="status">{note}</small>}
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {canAct && (p.disconnected
        ? <div className="row"><button className="btn ghost" disabled={busy} onClick={() => void go("reconnect")}>{t("ops.pr.reconnect")}</button></div>
        : asking
          ? <div className="notice" role="group" aria-label={t("ops.pr.disconnectLabel", { name: p.name })}>
              {t("ops.pr.disconnectWarning")}
              <label className="field">
                <span>{t("ops.pr.disconnectReason")}</span>
                <input value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} />
              </label>
              <div className="form-row">
                <button className="btn" disabled={busy || reason.trim().length < 5} onClick={() => void go("disconnect")}>{t("ops.pr.disconnect")}</button>
                <button className="btn ghost" onClick={() => setAsking(false)}>{t("ops.exc.cancel")}</button>
              </div>
            </div>
          : <div className="row"><button className="btn ghost" onClick={() => setAsking(true)}>{t("ops.pr.disconnect")}</button></div>)}
    </div>
  );
}
