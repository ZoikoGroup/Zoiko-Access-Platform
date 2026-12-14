import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { listRightsCases, rightsStep } from "../api";
import type { RightsCase } from "../types";
import { Card, Patient, Pill, type PillKind } from "../ui";

const WORDS: Record<string, MessageKey> = {
  access: "ops.rights.wordAccess", correction: "ops.rights.wordCorrection",
  portability: "ops.rights.wordPortability", restriction: "ops.rights.wordRestriction",
  objection: "ops.rights.wordObjection", consent_withdrawal: "ops.rights.wordConsentWithdrawal", identity: "ops.rights.wordIdentity",
  erasure: "ops.rights.wordErasure",
};
const STATE: Record<RightsCase["state"], { textKey: MessageKey; kind: PillKind }> = {
  received: { textKey: "ops.rights.stateReceived", kind: "warn" }, in_progress: { textKey: "ops.rights.stateInProgress", kind: "info" },
  completed: { textKey: "ops.rights.stateCompleted", kind: "ok" }, declined: { textKey: "ops.rights.stateDeclined", kind: "bad" },
  withdrawn: { textKey: "ops.rights.stateWithdrawn", kind: "info" },
};

function Row({ c, canClose, onDone }: { c: RightsCase; canClose: boolean; onDone: () => Promise<void> }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const open = c.state === "received" || c.state === "in_progress";
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); setNote(""); await onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{c.ref} <Pill kind={STATE[c.state].kind}>{t(STATE[c.state].textKey)}</Pill> <Patient name={c.patient_name} id={c.patient} /></b>
        <small>{t("ops.rights.sentOn", { type: WORDS[c.type] ? t(WORDS[c.type]) : c.type, date: c.created_at.slice(0, 10) })}</small>
        {c.due_at && open && (
          <small>{t("ops.rights.answerBy", { date: c.due_at.slice(0, 10), overdue: Date.parse(c.due_at) < Date.now() ? t("ops.rights.overdueSuffix") : "", basis: c.due_basis ?? "" })}</small>
        )}
        {c.note && <small>{t("ops.rights.theirWords", { note: c.note })}</small>}
        <small>{c.identity_checked_at ? t("ops.rights.identityCheckedOn", { date: c.identity_checked_at.slice(0, 10) }) : t("ops.rights.identityNotChecked")}</small>
        {c.lawful_hold && <small><Pill kind="bad">{t("ops.rights.lawfulHold")}</Pill>{t("ops.rights.lawfulHoldDetail", { reason: c.hold_reason ?? "" })}</small>}
        {c.decision_note && <small>{t("ops.rights.toldPatient", { note: c.decision_note })}</small>}
        {error && <small style={{ color: "var(--bad)" }}>{error}</small>}
      </div>
      {open && (
        <div className="form-row">
          {c.state === "received" && <button className="btn ghost" disabled={busy} onClick={() => void run(() => rightsStep(c.id, "start"))}>{t("ops.rights.start")}</button>}
          {!c.identity_checked_at && <button className="btn ghost" disabled={busy} onClick={() => void run(() => rightsStep(c.id, "verify"))}>{t("ops.rights.checkedWho")}</button>}
          {canClose ? (
            <>
              <input aria-label={t("ops.rights.notePatientAria", { ref: c.ref })} placeholder={t("ops.rights.notePatientPlaceholder")} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
              <button className="btn" disabled={busy || !c.identity_checked_at || (c.lawful_hold && c.type === "erasure")}
                title={!c.identity_checked_at ? t("ops.rights.titleCheckFirst") : c.lawful_hold && c.type === "erasure" ? t("ops.rights.titleHoldStands") : ""}
                onClick={() => void run(() => rightsStep(c.id, "complete", note))}>{t("ops.rights.markDone")}</button>
              {c.lawful_hold
                ? <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run(() => rightsStep(c.id, "release", note))}>{t("ops.rights.liftHold")}</button>
                : <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run(() => rightsStep(c.id, "hold", note))}>{t("ops.rights.recordHold")}</button>}
              <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run(() => rightsStep(c.id, "decline", note))}>{t("ops.rights.decline")}</button>
            </>
          ) : <small>{t("ops.rights.onlyAdminClose")}</small>}
        </div>
      )}
    </div>
  );
}

/** Patients' formal requests about their own data. The clinic does the work; this tracks it. */
export function RightsRequests() {
  const [rows, setRows] = useState<RightsCase[] | null>(null);
  const [canClose, setCanClose] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { const d = await listRightsCases(); setRows(d.requests); setCanClose(d.can_close); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.family.couldNotLoad")); }
  }, []);
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);
  const waiting = (rows ?? []).filter((r) => r.state === "received" || r.state === "in_progress").length;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.rights")}</h1>
        <p>{t("ops.rights.lead")}{waiting > 0 ? t("ops.rights.waitingCount", { count: waiting }) : ""}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t((rows?.length ?? 0) === 1 ? "ops.rights.requestCountOne" : "ops.rights.requestCountMany", { count: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
            ? <div className="empty">{t("ops.rights.empty")}</div>
            : rows.map((c) => <Row key={c.id} c={c} canClose={canClose} onDone={load} />)}
        </Card>
      </div>
    </>
  );
}
