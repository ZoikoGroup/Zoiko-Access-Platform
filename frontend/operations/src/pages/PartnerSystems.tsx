import { useState } from "react";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import {
  getBookingSystem, getCircuits, getPartnerOperations, redriveOperation, resetCircuit,
  resolveOperation, setBookingSystem, type ConnectorCircuit, type PartnerOperation, type Staff,
} from "../api";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill, Table } from "../ui";
import { NoStaff } from "./Appointments";
import { checkedText, SettleByHand } from "../SettleByHand";

const STATE: Record<PartnerOperation["state"], { textKey: MessageKey; kind: "ok" | "warn" | "bad" | "info" }> = {
  pending: { textKey: "ops.psys.statePending", kind: "info" },
  sent: { textKey: "ops.psys.stateSent", kind: "info" },
  accepted: { textKey: "ops.psys.stateAccepted", kind: "info" },
  confirmed: { textKey: "ops.appts.statusConfirmed", kind: "ok" },
  rejected: { textKey: "ops.psys.stateRejected", kind: "bad" },
  unknown: { textKey: "ops.psys.stateUnknown", kind: "warn" },
  dead: { textKey: "ops.psys.stateDead", kind: "bad" },
  cancelled: { textKey: "ops.exc.cancelledState", kind: "info" },
  withdrawn: { textKey: "ops.psys.stateWithdrawn", kind: "info" },
};

function when(iso: string | null) {
  return iso ? formatWhen(iso) : "";
}

/** Which system confirms this clinic's bookings. Only the administrator changes it (DEV-217). */
function BookingSystemCard() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getBookingSystem, 60_000, version);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function choose(system: string) {
    setBusy(true); setError("");
    try { await setBookingSystem(system); setVersion((v) => v + 1); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Gate result={result}>
      {(s) => (
        <Card title={t("ops.psys.bookingSystemTitle")} sub={t("ops.psys.bookingSystemSub")}>
          {s.can_set ? (
            <label>{t("ops.psys.confirmedBy")}
              <select value={s.system} disabled={busy} onChange={(e) => void choose(e.target.value)} aria-label={t("ops.psys.bookingSystemTitle")}>
                {s.options.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
              </select>
            </label>
          ) : (
            <p>{s.options.find((o) => o.key === s.system)?.label ?? s.system} <small>{t("ops.psys.onlyAdminSuffix")}</small></p>
          )}
          {error && <div className="error" role="alert">{error}</div>}
        </Card>
      )}
    </Gate>
  );
}

const CIRCUIT: Record<ConnectorCircuit["state"], { textKey: MessageKey; kind: "ok" | "warn" | "bad" | "info" }> = {
  closed: { textKey: "ops.psys.circuitClosed", kind: "ok" },
  open: { textKey: "ops.psys.circuitOpen", kind: "warn" },
  trial: { textKey: "ops.psys.circuitTrial", kind: "info" },
  halted: { textKey: "ops.psys.circuitHalted", kind: "bad" },
};

/** Which partner systems are paused or stopped (DEV-221). Work waits; nothing is lost. */
function Circuits() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getCircuits, 30_000, version);
  const [error, setError] = useState("");
  async function reset(key: string) {
    setError("");
    try { await resetCircuit(key); setVersion((v) => v + 1); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
  }
  return (
    <Gate result={result}>
      {(r) => (
        <Card title={t("ops.psys.healthTitle")} sub={t("ops.psys.healthSub")}>
          <Table headers={[t("ops.psys.colSystem"), t("ops.psys.colState"), t("ops.psys.colFailures"), t("ops.psys.colLastCode"), t("ops.psys.colPausedUntil"), ""]} empty={t("ops.psys.allWorking")}
            rows={r.circuits.map((c) => [c.connector_key, <Pill key="s" kind={CIRCUIT[c.state].kind}>{t(CIRCUIT[c.state].textKey)}</Pill>,
              String(c.failures), c.last_code, when(c.open_until),
              r.can_act && c.state !== "closed" ? <button key="b" className="btn ghost" onClick={() => void reset(c.connector_key)}>{t("ops.services.startAgain")}</button> : ""])} />
          {error && <div className="error" role="alert">{error}</div>}
          {(r.backlog ?? []).length > 0 && <>
            <h3>{t("ops.psys.backlogTitle")}</h3>
            <p className="muted">{t("ops.psys.backlogSub")}</p>
            <Table headers={[t("ops.psys.colSystem"), t("ops.psys.colState"), t("ops.psys.colWaiting"), t("ops.psys.colWaitingSince")]} empty=""
              rows={(r.backlog ?? []).map((b) => {
                const state = r.circuits.find((c) => c.connector_key === b.connector_key)?.state ?? "closed";
                return [b.connector_key, <Pill key="s" kind={CIRCUIT[state].kind}>{t(CIRCUIT[state].textKey)}</Pill>, String(b.waiting), when(b.waiting_since)];
              })} />
          </>}
        </Card>
      )}
    </Gate>
  );
}

function Actions({ op, onDone, onSettle }: { op: PartnerOperation; onDone: () => void; onSettle: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <span>
      {op.state === "dead" && op.last_code !== "connector_suspended" && op.last_code !== "market_off" && <button className="btn" disabled={busy} onClick={() => void run(() => redriveOperation(op.public_id))}>{t("ops.integ.tryAgain")}</button>}{" "}
      <button className="btn ghost" disabled={busy} onClick={onSettle}>{t("ops.exc.settle")}</button>
      {error && <span className="error" role="alert"> {error}</span>}
    </span>
  );
}

/** The settle form sits under the table, where it has the full width on a small screen. */
function Settle({ op, onClose, onDone }: { op: PartnerOperation; onClose: () => void; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function settle(outcome: "confirmed" | "rejected", how: string, reference: string) {
    setBusy(true); setError("");
    try { await resolveOperation(op.public_id, outcome, how, reference); onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); setBusy(false); }
  }
  return (
    <>
      <SettleByHand label={`${op.operation_type} ${op.subject_ref}`} busy={busy} onCancel={onClose}
        onSettle={(o, how, reference) => void settle(o, how, reference)} />
      {error && <div className="error" role="alert">{error}</div>}
    </>
  );
}

export function PartnerSystems({ staff }: { staff: Staff | null }) {
  const [version, setVersion] = useState(0);
  const result = useLoad(getPartnerOperations, 30_000, version);
  const [settling, setSettling] = useState("");
  if (!staff) return <NoStaff />;
  const row = (op: PartnerOperation, act: boolean) => [
    op.operation_type, <Pill key="s" kind={op.settled ? "warn" : STATE[op.state].kind}>{op.settled ? t(op.state === "confirmed" ? "ops.psys.doneByHand" : "ops.psys.refusedByHand") : t(STATE[op.state].textKey)}</Pill>,
    `${t("ops.psys.triesCount", { attempts: op.attempts })}${op.polls ? t("ops.psys.askedTimes", { polls: op.polls }) : ""}`, op.settled ? checkedText(op.settled) : op.last_code === "connector_suspended" ? t("ops.psys.suspendedByZoiko") : op.last_code === "market_off" ? t("ops.psys.marketOff") : op.last_code === "connector_changed" ? t("ops.psys.changed") : op.last_code || op.last_error || "",
    when(op.created_at), act ? <Actions key="a" op={op} onDone={() => setVersion((v) => v + 1)} onSettle={() => setSettling(op.public_id)} /> : "",
  ];
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.partnerSystems")}</h1>
        <p>{t("ops.psys.lead", { org: staff.organizationName })}</p>
      </div></div>
      <div className="grid">
        <BookingSystemCard />
        <Circuits />
        <Gate result={result}>
          {(r) => (
            <>
              <Card title={t("ops.engine.needsPersonTitle", { count: r.attention.length })} sub={t("ops.psys.needsPersonSub")}>
                <Table headers={[t("ops.psys.colWhat"), t("ops.psys.colState"), t("ops.psys.colTries"), t("ops.psys.colLastCode"), t("ops.psys.colAsked"), ""]} empty={t("ops.psys.nothingNeedsPerson")}
                  rows={r.attention.map((op) => row(op, r.can_act))} />
                {r.attention.filter((op) => op.public_id === settling).map((op) => (
                  <Settle key={op.public_id} op={op} onClose={() => setSettling("")}
                    onDone={() => { setSettling(""); setVersion((v) => v + 1); }} />
                ))}
              </Card>
              <Card title={t("ops.psys.waitingPartnerTitle", { count: r.waiting.length })}>
                <Table headers={[t("ops.psys.colWhat"), t("ops.psys.colState"), t("ops.psys.colTries"), t("ops.psys.colLastCode"), t("ops.psys.colAsked"), ""]} empty={t("ops.psys.nothingWaiting")}
                  rows={r.waiting.map((op) => row(op, false))} />
              </Card>
              <Card title={t("ops.psys.recentAnswersTitle")}>
                <Table headers={[t("ops.psys.colWhat"), t("ops.psys.colState"), t("ops.psys.colTries"), t("ops.psys.colLastCode"), t("ops.psys.colAsked"), ""]} empty={t("ops.psys.noAnswersYet")}
                  rows={r.recent.map((op) => row(op, false))} />
              </Card>
            </>
          )}
        </Gate>
      </div>
    </>
  );
}
