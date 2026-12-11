import { useState } from "react";
import { HeldResults } from "./SafetyCards";
import {
  getConnectorHistory, getExceptions, redriveOperation, resolveOperation,
} from "../api";
import type { ConnectorOp, ExceptionsData, OperationHistory, OperationState } from "../consoleTypes";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill, type PillKind } from "../ui";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATE: Record<OperationState, { word: MessageKey; kind: PillKind }> = {
  pending: { word: "ops.exc.pending", kind: "info" },
  sent: { word: "ops.exc.sent", kind: "info" },
  accepted: { word: "ops.exc.accepted", kind: "warn" },
  confirmed: { word: "ops.exc.confirmed", kind: "ok" },
  rejected: { word: "ops.exc.rejected", kind: "bad" },
  unknown: { word: "ops.exc.unknown", kind: "warn" },
  dead: { word: "ops.exc.dead", kind: "bad" },
  cancelled: { word: "ops.exc.cancelledState", kind: "info" },
  withdrawn: { word: "ops.exc.withdrawn", kind: "info" },
};

const EVENT: Record<string, MessageKey> = {
  requested: "ops.exc.evRequested", sent: "ops.exc.evSent", accepted: "ops.exc.evAccepted",
  confirmed: "ops.exc.confirmed", rejected: "ops.exc.rejected", unknown: "ops.exc.unknown", retry: "ops.exc.evRetry",
  dead: "ops.exc.evDead", redriven: "ops.exc.evRedriven", resolved: "ops.exc.evResolved",
  held: "ops.exc.evHeld", cancelled: "ops.exc.cancelledState",
  withdrawn: "ops.exc.withdrawn",
};
const DOUBT: Record<string, MessageKey> = {
  unknown: "ops.exc.fromUnknown", dead: "ops.exc.fromDead", held: "ops.exc.fromHeld",
};
const NOTE_MIN = 5;

/** T-63: a person's settlement keeps the doubt it came from and how it was checked. */
function settledLine(op: ConnectorOp): string {
  if (!op.settled_by_person) return "";
  const doubt = op.settled_from && DOUBT[op.settled_from] ? t(DOUBT[op.settled_from]) : "";
  return [doubt, op.resolution_note ? t("ops.exc.howChecked", { note: op.resolution_note }) : ""]
    .filter(Boolean).join(" ");
}
const times = (n: number) => t(n === 1 ? "ops.exc.timeOne" : "ops.exc.timeMany", { n });

const when = (iso: string | null) => (iso ? formatWhen(iso) : "");

/** Who stands behind a finished outcome. A person's settlement is never shown as the partner's word. */
function outcome(op: ConnectorOp): string {
  const byHand = op.last_code === "manual_resolution";
  if (op.state === "confirmed") return op.source_confirmed ? t("ops.exc.byPartner") : t("ops.exc.byPersonConfirmed");
  if (op.state === "rejected") {
    return byHand ? t("ops.exc.byPersonRefused") : `${t("ops.exc.refusedByPartner")}${op.last_code ? ` (${op.last_code})` : ""}`;
  }
  return t(STATE[op.state].word);
}

export function Exceptions() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getExceptions, 10_000, version);
  return <Gate result={result}>{(d) => <View data={d} onChanged={() => setVersion((v) => v + 1)} />}</Gate>;
}

function View({ data, onChanged }: { data: ExceptionsData; onChanged: () => void }) {
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");

  async function run(key: string, work: () => Promise<unknown>, success: string) {
    setBusy(key); setError(""); setNote("");
    try { await work(); setNote(success); onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }

  const { attention, waiting, recent } = data.connector;
  const nothing = attention.length === 0;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.exc.title")}</h1>
        <p>{t("ops.exc.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
      {!data.can_act && <div className="notice" role="status">{t("ops.exc.lookOnly")}</div>}
      <div className="grid"><HeldResults /></div>
      <div className="grid">
        <Card title={t("ops.exc.needsPerson", { n: attention.length })}
          sub={t("ops.exc.needsPersonSub")}>
          {nothing && <div className="empty">{t("ops.exc.nothingNeeds")}</div>}
          {attention.map((op) => (
            <AttentionRow key={op.public_id} op={op} canAct={data.can_act} busy={busy === op.public_id}
              onRedrive={() => void run(op.public_id, () => redriveOperation(op.public_id), t("ops.exc.putBack"))}
              onSettle={(o, how) => void run(op.public_id, () => resolveOperation(op.public_id, o, how),
                o === "confirmed" ? t("ops.exc.recordedConfirmed") : t("ops.exc.recordedRefused"))} />
          ))}
        </Card>
        <Card title={t("ops.exc.inFlight", { n: waiting.length })} sub={t("ops.exc.inFlightSub")}>
          {waiting.length === 0 ? <div className="empty">{t("ops.exc.nothingWaiting")}</div> : waiting.map((op) => (
            <div key={op.public_id} className="appt">
              <div className="info">
                <b>{op.operation_type} <small>{t("ops.exc.for", { ref: op.subject_ref })}</small></b>
                <small>{t("ops.exc.tried", { attempts: times(op.attempts), polls: times(op.polls) })}</small>
              </div>
              <Pill kind={STATE[op.state].kind}>{t(STATE[op.state].word)}</Pill>
            </div>
          ))}
        </Card>
        <Card title={t("ops.exc.recent")} sub={t("ops.exc.recentSub")}>
          {recent.length === 0 ? <div className="empty">{t("ops.exc.nothingFinished")}</div> : recent.map((op) => (
            <div key={op.public_id} className="appt">
              <div className="info">
                <b>{op.operation_type} <small>{t("ops.exc.for", { ref: op.subject_ref })}</small></b>
                <small>{when(op.finished_at)}</small>
                {op.settled_by_person && <small>{settledLine(op)}</small>}
              </div>
              <Pill kind={STATE[op.state].kind}>{outcome(op)}</Pill>
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}

function AttentionRow({ op, canAct, busy, onRedrive, onSettle }: {
  op: ConnectorOp; canAct: boolean; busy: boolean; onRedrive: () => void; onSettle: (o: "confirmed" | "rejected", how: string) => void;
}) {
  const [showHistory, setShowHistory] = useState(false);
  const [settling, setSettling] = useState(false);
  const [how, setHow] = useState("");
  const ready = how.trim().length >= NOTE_MIN;
  const label = `${op.operation_type} ${t("ops.exc.for", { ref: op.subject_ref })}`;
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{op.operation_type} <small>{t("ops.exc.for", { ref: op.subject_ref })}</small></b>
        <small>
          {op.held
            ? t("ops.exc.heldBody")
            : op.state === "unknown"
              ? t("ops.exc.unknownBody")
              : t("ops.exc.deadBody")}
          {" "}{t("ops.exc.tried", { attempts: times(op.attempts), polls: times(op.polls) })}
          {op.last_error && ` ${t("ops.exc.lastProblem", { error: op.last_error })}`}
        </small>
        <span><Pill kind={STATE[op.state].kind}>{t(STATE[op.state].word)}</Pill>{op.held && <> <Pill kind="warn">{t("ops.exc.heldPill")}</Pill></>}</span>
      </div>
      <div className="form-row">
        <button className="btn ghost" aria-expanded={showHistory} onClick={() => setShowHistory((s) => !s)}>
          {showHistory ? t("ops.exc.hideHistory") : t("ops.exc.showHistory")}<span className="sr-only"> {t("ops.exc.of", { label })}</span>
        </button>
        {canAct && op.state === "dead" && (
          <button className="btn" disabled={busy} onClick={onRedrive}>{t("ops.exc.tryAgain")}<span className="sr-only"> {label}</span></button>
        )}
        {canAct && !settling && (
          <button className="btn ghost" disabled={busy} onClick={() => setSettling(true)}>{t("ops.exc.settle")}<span className="sr-only"> {label}</span></button>
        )}
      </div>
      {settling && (
        <div className="notice" role="group" aria-label={t("ops.exc.settleLabel", { label })}>
          {t("ops.exc.settleWarning")}
          <label className="field">
            <span>{t("ops.exc.howLabel")}</span>
            <input value={how} maxLength={200} onChange={(e) => setHow(e.target.value)}
              placeholder={t("ops.exc.howPlaceholder")} />
            <small>{t("ops.exc.howHint")}</small>
          </label>
          <div className="form-row">
            <button className="btn" disabled={busy || !ready} onClick={() => { setSettling(false); onSettle("confirmed", how.trim()); setHow(""); }}>{t("ops.exc.recordConfirmed")}</button>
            <button className="btn" disabled={busy || !ready} onClick={() => { setSettling(false); onSettle("rejected", how.trim()); setHow(""); }}>{t("ops.exc.recordRefused")}</button>
            <button className="btn ghost" onClick={() => setSettling(false)}>{t("ops.exc.cancel")}</button>
          </div>
        </div>
      )}
      {showHistory && <History id={op.public_id} />}
    </div>
  );
}

function History({ id }: { id: string }) {
  const result = useLoad<OperationHistory>(() => getConnectorHistory(id), 60_000);
  return (
    <Gate result={result}>{(h) => (
      <div className="sub">
        <b>{h.chain_ok ? t("ops.exc.chainOk") : t("ops.exc.chainBad", { step: h.bad_seq ?? "" })}</b>
        <ol>
          {h.events.map((e) => (
            <li key={e.seq}>{when(e.occurred_at)}: {EVENT[e.event_type] ? t(EVENT[e.event_type]) : e.event_type}{e.code ? ` (${e.code})` : ""} {t("ops.exc.by", { who: e.by })}</li>
          ))}
        </ol>
      </div>
    )}</Gate>
  );
}

