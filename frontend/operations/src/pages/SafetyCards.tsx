import { useCallback, useEffect, useState } from "react";
import {
  answerAuthorization, decideHeld, getAuthorizations, getEmergencyUses, getHeldResults, requestAuthorization, resolveUrgent, reviewEmergency,
  type Authorization, type ClosedHeld, type EmergencyUse, type HeldResult,
} from "../api";
import type { PatientRow } from "../types";
import { Card, Pill } from "../ui";
import { t, formatClock, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const REASON: Record<string, MessageKey> = { order_mismatch: "ops.safety.orderMismatch", patient_mismatch: "ops.safety.patientMismatch", older_version: "ops.safety.olderVersion" };
const CLOSED_WHY: Record<ClosedHeld["why"], MessageKey> = { delivered: "ops.safety.closedDelivered", withdrawn: "ops.safety.closedWithdrawn", cancelled: "ops.safety.closedCancelled" };

function useRun(load: () => Promise<void>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) {
      const code = (e as { code?: string }).code;
      if (code === "CONFLICT_VERSION") await load().catch(() => undefined);   // it moved on: show what is there now
      setError(code === "POLICY_DENIED" ? t("ops.safety.differentPerson") : code === "VALIDATION_FAILED" ? t("ops.safety.giveReason") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  return { busy, error, run };
}

/** Results a partner sent that did not match their request (DEV-377): held until two people release
 *  them, or sent back. They reach no doctor and no patient meanwhile. */
export function HeldResults() {
  const [rows, setRows] = useState<HeldResult[] | null>(null);
  const [closed, setClosed] = useState<ClosedHeld[]>([]);
  const [note, setNote] = useState<Record<string, string>>({});
  const load = useCallback(async () => {
    const found = await getHeldResults().catch(() => ({ held: [] as HeldResult[], closed: [] as ClosedHeld[] }));
    setRows(found.held); setClosed(found.closed ?? []);
  }, []);
  const { busy, error, run } = useRun(load);
  useEffect(() => { void load(); }, [load]);
  if (!rows || (rows.length === 0 && closed.length === 0 && !error)) return null;
  return (
    <Card title={t("ops.safety.held", { n: rows.length })} sub={t("ops.safety.heldSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows.map((h) => (
        <div key={h.id} className="appt">
          <div className="info">
            <b>{t("ops.safety.fromPartner", { label: h.label, partner: h.partner })} <Pill kind="warn">{h.status === "proposed" ? t("ops.safety.proposed") : t("ops.safety.heldPill")}</Pill></b>
            <small>{t("ops.safety.orderLine", { token: h.token, ref: h.ref_no, reason: REASON[h.reason] ? t(REASON[h.reason]) : h.reason })}</small>
            {h.is_correction && <small>{t("ops.safety.heldCorrection")}</small>}
            {!!h.replaces && <small>{t("ops.safety.heldReplaces", { n: h.replaces })}</small>}
          </div>
          <div className="row">
            {h.status === "held" && <button className="btn ghost" disabled={busy} onClick={() => void run(() => decideHeld(h.id, "propose"))}>{t("ops.safety.propose")}</button>}
            {h.status === "proposed" && <button className="btn" disabled={busy} onClick={() => void run(() => decideHeld(h.id, "confirm"))}>{t("ops.safety.confirm")}</button>}
            <input aria-label={t("ops.safety.sendBackReasonFor", { ref: h.ref_no })} placeholder={t("ops.safety.sendBackReason")} maxLength={200} value={note[h.id] ?? ""} onChange={(e) => setNote({ ...note, [h.id]: e.target.value })} />
            <button className="btn ghost" disabled={busy || (note[h.id] ?? "").trim().length < 3} onClick={() => void run(() => decideHeld(h.id, "reject", note[h.id]))}>{t("ops.safety.sendBack")}</button>
          </div>
        </div>
      ))}
      {closed.length > 0 && (
        <div role="region" aria-label={t("ops.safety.closedTitle")}>
          <h3 style={{ margin: "12px 0 4px", fontSize: 14 }}>{t("ops.safety.closedTitle")}</h3>
          {closed.map((c) => (
            <div key={c.id} className="appt">
              <div className="info">
                <b>{t("ops.safety.fromPartner", { label: c.label, partner: c.partner })}</b>
                <small>{t("ops.safety.closedLine", { token: c.token, ref: c.ref_no, when: formatWhen(c.closed_at) })}</small>
                <small>{CLOSED_WHY[c.why] ? t(CLOSED_WHY[c.why]) : c.why}</small>
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

/** Critical results whose doctor no channel reached (DEV-381): a person must reach them another way. */
export function UrgentUnreached({ items, contact, onDone }: { items: { id: string; doctor: string; created_at: string }[]; contact: { contact: string; stale: boolean } | null; onDone: () => void }) {
  const [note, setNote] = useState<Record<string, string>>({});
  const { busy, error, run } = useRun(async () => onDone());
  if (items.length === 0 && !contact?.stale) return null;
  return (
    <Card title={t("ops.safety.urgent")} sub={t("ops.safety.urgentSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {contact?.stale && <div className="notice" role="status">{contact.contact ? t("ops.safety.contactStale", { contact: contact.contact }) : t("ops.safety.contactNotSet")}</div>}
      {items.map((u) => (
        <div key={u.id} className="appt">
          <div className="info">
            <b><Pill kind="bad">{t("ops.safety.notDelivered")}</Pill> {t("ops.safety.criticalFor", { doctor: u.doctor })}</b>
            <small>{t("ops.safety.since", { when: formatWhen(u.created_at) })}{contact?.contact ? ` ${t("ops.safety.urgentContact", { contact: contact.contact })}` : ""}</small>
          </div>
          <div className="row">
            <input aria-label={t("ops.safety.howReached")} placeholder={t("ops.safety.howReachedPh")} maxLength={200} value={note[u.id] ?? ""} onChange={(e) => setNote({ ...note, [u.id]: e.target.value })} />
            <button className="btn" disabled={busy || (note[u.id] ?? "").trim().length < 3} onClick={() => void run(() => resolveUrgent(u.id, note[u.id]))}>{t("ops.safety.reached")}</button>
          </div>
        </div>
      ))}
    </Card>
  );
}

/** Every use of emergency access, for the clinic's administrator to review (DEV-379). */
export function EmergencyReviews() {
  const [rows, setRows] = useState<EmergencyUse[] | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const load = useCallback(async () => { setRows(await getEmergencyUses().catch(() => null)); }, []);
  const { busy, error, run } = useRun(load);
  useEffect(() => { void load(); }, [load]);
  if (rows === null) return null;
  return (
    <Card title={t("ops.safety.emergency", { n: rows.length })} sub={t("ops.safety.emergencySub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows.length === 0 ? <div className="empty">{t("ops.safety.nothingToReview")}</div> : rows.map((u) => (
        <div key={u.id} className="appt">
          <div className="info">
            <b>{u.doctor_name} {u.active && <Pill kind="warn">{t("ops.safety.stillOpen")}</Pill>}</b>
            <small>{u.reason_text}: “{u.note}”. {t("ops.safety.fromUntil", { from: formatWhen(u.started_at), until: formatClock(u.expires_at) })}</small>
          </div>
          <div className="row">
            <button className="btn ghost" disabled={busy} onClick={() => void run(() => reviewEmergency(u.id, "appropriate", note[u.id] ?? ""))}>{t("ops.safety.appropriate")}</button>
            <input aria-label={t("ops.safety.reviewNote")} placeholder={t("ops.safety.reviewNotePh")} maxLength={300} value={note[u.id] ?? ""} onChange={(e) => setNote({ ...note, [u.id]: e.target.value })} />
            <button className="btn ghost" disabled={busy || (note[u.id] ?? "").trim().length < 3} onClick={() => void run(() => reviewEmergency(u.id, "not_appropriate", note[u.id]))}>{t("ops.safety.notAppropriate")}</button>
          </div>
        </div>
      ))}
    </Card>
  );
}

const AUTH_STATE: Record<string, MessageKey> = { requested: "ops.safety.authRequested", info_needed: "ops.safety.authInfo", approved: "ops.safety.authApproved", declined: "ops.safety.authDeclined", expired: "ops.safety.authExpired" };

/** Prior authorization: ask a payer to approve a service before it happens (DEV-384). */
export function Authorizations({ payers, patients }: { payers: { id: string; name: string }[]; patients: PatientRow[] }) {
  const [rows, setRows] = useState<Authorization[] | null>(null);
  const [f, setF] = useState({ payer: payers[0]?.id ?? "", patient: patients[0]?.id ?? "", member_id: "", category: "general_physician", label: "" });
  const load = useCallback(async () => { setRows(await getAuthorizations().catch(() => [])); }, []);
  const { busy, error, run } = useRun(load);
  useEffect(() => { void load(); }, [load]);
  return (
    <Card title={t("ops.safety.auths", { n: rows?.length ?? 0 })} sub={t("ops.safety.authsSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      <form className="add-form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await requestAuthorization(f); setF({ ...f, label: "", member_id: "" }); }); }}>
        <label>{t("ops.safety.insurer")}<select value={f.payer} onChange={(e) => setF({ ...f, payer: e.target.value })}>{payers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label>{t("ops.safety.whichPatient")}<select value={f.patient} onChange={(e) => setF({ ...f, patient: e.target.value })}>{patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}</select></label>
        <label>{t("ops.safety.membership")}<input required maxLength={40} value={f.member_id} onChange={(e) => setF({ ...f, member_id: e.target.value })} /></label>
        <label>{t("ops.safety.serviceType")}<input required maxLength={40} value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} /></label>
        <label>{t("ops.safety.serviceToApprove")}<input required maxLength={80} value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} /></label>
        <div><button className="btn" type="submit" disabled={busy}>{t("ops.safety.ask")}</button></div>
      </form>
      {(rows ?? []).map((a) => (
        <div key={a.id} className="appt">
          <div className="info">
            <b>{a.label} <Pill kind={a.state === "approved" ? "ok" : a.state === "declined" || a.state === "expired" ? "bad" : "warn"}>{AUTH_STATE[a.state] ? t(AUTH_STATE[a.state]) : a.state}</Pill></b>
            <small>{a.payer} · {t("ops.safety.member", { member: a.member })} · {a.auth_no}{a.payer_ref ? ` · ${t("ops.safety.payerRef", { ref: a.payer_ref })}` : ""}{a.valid_until ? ` · ${t("ops.safety.validUntil", { date: a.valid_until })}` : ""}{a.reason ? ` · ${t("ops.safety.reason", { reason: a.reason.replace(/_/g, " ") })}` : ""}{a.info_needed ? ` · ${t("ops.safety.needs", { what: a.info_needed.replace(/_/g, " ") })}` : ""}</small>
          </div>
          {a.state === "info_needed" && <button className="btn ghost" disabled={busy} onClick={() => void run(() => answerAuthorization(a.id))}>{t("ops.safety.weSent")}</button>}
        </div>
      ))}
    </Card>
  );
}
