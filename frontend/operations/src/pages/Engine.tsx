import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { addStandardJourney, downloadClosureExport, getWorkflowHistory, listEscalations, listWorkflowDefinitions, listWorkflows, recordEscalation } from "../api";
import type { Escalation, TimerPolicy, WorkflowDefinitions, WorkflowHistory, WorkflowInstance } from "../types";
import { Card, Pill, type PillKind } from "../ui";
import { InstanceActions, usePeople } from "./WorkflowControls";

const STATE_TEXT: Record<string, MessageKey> = {
  requested: "ops.engine.stateRequested", validated: "ops.engine.stateValidated", accepted: "ops.engine.stateAccepted",
  in_progress: "ops.engine.stateInProgress", output_available: "ops.engine.stateOutputAvailable", clinical_reviewed: "ops.engine.stateClinicalReviewed",
  handoff_acknowledged: "ops.engine.stateHandoffAcknowledged", closed: "ops.engine.stateClosed", cancelled: "ops.engine.stateCancelled", blocked: "ops.engine.stateBlocked",
};
/** Escalations no deadline caused: why the journey was handed to a person. */
const HANDED: Record<string, MessageKey> = { market_off: "ops.engine.marketOff", retired: "ops.engine.retired", owner_left: "ops.engine.ownerLeft" };
const OVERLAY: Record<string, { textKey: MessageKey; kind: PillKind }> = {
  clear: { textKey: "ops.engine.overlayClear", kind: "ok" }, at_risk: { textKey: "ops.engine.overlayAtRisk", kind: "warn" },
  exception: { textKey: "ops.engine.overlayException", kind: "bad" }, reconciling: { textKey: "ops.engine.overlayReconciling", kind: "info" },
};

function Timeline({ id }: { id: string }) {
  const [data, setData] = useState<WorkflowHistory | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getWorkflowHistory(id).then(setData).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, [id]);
  if (error) return <small role="alert" style={{ color: "var(--bad)" }}>{error}</small>;
  if (!data) return <small>{t("common.loading")}</small>;
  return (
    <div className="info">
      <small>{data.chain_ok ? t("ops.engine.historyChecksOut") : t("ops.engine.historyBroken", { seq: data.bad_seq ?? 0 })}</small>
      {data.steps.map((s) => (
        <small key={s.seq}>
          {s.seq}. {s.kind === "transition"
            ? `${STATE_TEXT[s.from_state] ? t(STATE_TEXT[s.from_state]) : t("ops.engine.startState")} → ${STATE_TEXT[s.to_state] ? t(STATE_TEXT[s.to_state]) : s.to_state}`
            : s.kind === "overlay" ? t("ops.engine.healthSetTo", { health: OVERLAY[s.overlay] ? t(OVERLAY[s.overlay].textKey) : s.overlay })
            : s.kind === "timer" ? t("ops.engine.timerRanOut") : t("ops.engine.newOwner")}
          {t("ops.engine.byWhoAt", { who: s.actor_name, at: s.occurred_at.slice(0, 16).replace("T", " ") })}
          {s.evidence.length > 0 && t("ops.engine.evidenceSuffix", { evidence: s.evidence.map((e) => e.kind).join(", ") })}
          {s.note && s.kind !== "owner" ? ` “${s.note}”` : ""}
        </small>
      ))}
    </div>
  );
}

function InstanceRow({ w, people, onDone }: { w: WorkflowInstance; people: { id: string; label: string }[]; onDone: () => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [exportError, setExportError] = useState("");
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{w.definition} v{w.definition_version} <Pill kind="info">{STATE_TEXT[w.state] ? t(STATE_TEXT[w.state]) : w.state}</Pill> <Pill kind={OVERLAY[w.overlay].kind}>{t(OVERLAY[w.overlay].textKey)}</Pill></b>
        <small>{t("ops.engine.referencePrefix", { ref: w.subject_ref, owner: w.owner_name || t("ops.engine.ownerUnknown"), inactive: w.owner_inactive ? t("ops.engine.ownerInactive") : "" })}{w.open_escalations > 0 ? t(w.open_escalations === 1 ? "ops.engine.escalationsWaitingOne" : "ops.engine.escalationsWaitingMany", { count: w.open_escalations }) : ""}{w.timers.length > 0 ? t("ops.engine.nextTimer", { at: w.timers[0].due_at.slice(0, 16).replace("T", " ") }) : ""}</small>
      </div>
      <InstanceActions w={w} people={people} onDone={onDone} />
      <div className="row">
        <button className="btn ghost" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? t("ops.engine.hideHistory") : t("ops.engine.showHistory")}</button>
        {w.state === "closed" && (
          <button className="btn ghost" title={t("ops.engine.closureExportHint")}
            onClick={() => { setExportError(""); downloadClosureExport(w.public_id).catch((e) => setExportError(e instanceof Error ? e.message : t("common.didNotWork"))); }}>
            {t("ops.engine.closureExport")}</button>
        )}
      </div>
      {exportError && <small role="alert" style={{ color: "var(--bad)" }}>{exportError}</small>}
      {open && <Timeline id={w.public_id} />}
    </div>
  );
}

function EscalationRow({ e, onDone }: { e: Escalation; onDone: () => Promise<void> }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(reached: boolean) {
    setBusy(true); setError("");
    try { await recordEscalation(e.public_id, reached, note); setNote(""); await onDone(); }
    catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{t("ops.engine.escalationTitle", { id: e.public_id.slice(0, 8) })}</b>
        {e.reason && HANDED[e.reason] && <small style={{ display: "block", overflowWrap: "anywhere" }}><b>{t(HANDED[e.reason], { ref: e.subject ?? "" })}</b></small>}
        <small>{t("ops.engine.escalationSub", { at: e.created_at.slice(0, 16).replace("T", " "), attempts: e.attempts })}</small>
        <small>{e.alerted_at ? t("ops.engine.alerted", { at: e.alerted_at.slice(0, 16).replace("T", " ") }) : t("ops.engine.notAlerted")}</small>
        {e.raised_at && <small>{t("ops.engine.raised", { at: e.raised_at.slice(0, 16).replace("T", " ") })}</small>}
        {error && <small role="alert" style={{ color: "var(--bad)" }}>{error}</small>}
      </div>
      <div className="form-row">
        <input aria-label={t("ops.engine.whatHappenedAria", { id: e.public_id.slice(0, 8) })} placeholder={t("ops.engine.whoSpokePlaceholder")} value={note} maxLength={300} onChange={(ev) => setNote(ev.target.value)} />
        <button className="btn" disabled={busy || note.trim().length < 3} onClick={() => void run(true)}>{t("ops.engine.tookOwnership")}</button>
        <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run(false)}>{t("ops.engine.couldNotReach")}</button>
      </div>
    </div>
  );
}

const SETTING_TEXT: Record<string, MessageKey> = {
  response_target: "ops.engine.settingResponseTarget",
  offer_window: "ops.engine.settingOfferWindow",
};

function timerText(policy: TimerPolicy) {
  const when = "after_minutes" in policy
    ? t("ops.engine.afterMinutes", { minutes: policy.after_minutes })
    : `${policy.times > 1 ? t("ops.engine.timesPrefix", { times: policy.times }) : ""}${SETTING_TEXT[policy.after_setting] ? t(SETTING_TEXT[policy.after_setting]) : policy.after_setting}`;
  return t("ops.engine.escalateAfter", { state: STATE_TEXT[policy.state] ? t(STATE_TEXT[policy.state]) : policy.state, when });
}

/** The referral and waiting-list journeys (DEV-394). Deadlines follow the clinic's own settings, so
 *  changing the response target or offer window changes them for new steps. */
function StandardJourneys() {
  const [data, setData] = useState<WorkflowDefinitions | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setData(await listWorkflowDefinitions()); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.engine.couldNotLoadJourneys")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function add(template: string) {
    setBusy(template); setError("");
    try { await addStandardJourney(template); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }
  if (!data) return null;
  return (
    <Card title={t("ops.engine.standardJourneysTitle")} sub={t("ops.engine.standardJourneysSub")}>
      {error && <small role="alert" style={{ color: "var(--bad)" }}>{error}</small>}
      {data.templates.map((tpl) => {
        const have = data.definitions.find((d) => d.key === tpl.key && d.status === "published");
        return (
          <div key={tpl.template} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
            <div className="info">
              <b>{tpl.label} {have && <Pill kind="ok">{t("ops.engine.inUseVersion", { version: have.version })}</Pill>}</b>
              {tpl.timer_policies.map((p, i) => <small key={i}>{timerText(p)}</small>)}
            </div>
            {!have && data.can_write && (
              <div className="form-row">
                <button className="btn" disabled={busy !== ""} onClick={() => void add(tpl.template)}>
                  {busy === tpl.template ? t("ops.engine.adding") : t("ops.engine.addAndPublish")}
                </button>
              </div>
            )}
          </div>
        );
      })}
      {!data.can_write && <small>{t("ops.engine.onlyAdminJourney")}</small>}
    </Card>
  );
}

/** The workflow engine: what needs a person, everything running, and each one's history. */
export function Engine() {
  const [needs, setNeeds] = useState<WorkflowInstance[] | null>(null);
  const [all, setAll] = useState<WorkflowInstance[]>([]);
  const [escs, setEscs] = useState<Escalation[]>([]);
  const [error, setError] = useState("");
  const people = usePeople();
  const load = useCallback(async () => {
    try {
      setNeeds(await listWorkflows(true)); setAll(await listWorkflows(false)); setEscs(await listEscalations());
      setError("");
    } catch (e) { setError(e instanceof Error ? e.message : t("ops.engine.couldNotLoadWorkflows")); }
  }, []);
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.engine")}</h1>
        <p>{t("ops.engine.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("ops.engine.needsPersonTitle", { count: needs?.length ?? 0 })} sub={t("ops.engine.needsPersonSub")}>
          {escs.map((e) => <EscalationRow key={e.public_id} e={e} onDone={load} />)}
          {needs === null ? <div className="empty">{t("common.loading")}</div> : needs.length === 0 && escs.length === 0
            ? <div className="empty">{t("ops.engine.nothingNeedsAttention")}</div> : needs.map((w) => <InstanceRow key={w.public_id} w={w} people={people} onDone={load} />)}
        </Card>
        <Card title={t("ops.engine.everythingTitle", { count: all.length })}>
          {all.length === 0 ? <div className="empty">{t("ops.engine.noWorkflowStarted")}</div> : all.map((w) => <InstanceRow key={w.public_id} w={w} people={people} onDone={load} />)}
        </Card>
        <StandardJourneys />
      </div>
    </>
  );
}
