import { useCallback, useEffect, useState } from "react";
import {
  ApiError, askPartnersForUpdate, createDefinition, definitionStep, getDirectory, listDefinitions, startWorkflow, withdrawSafetyPlan,
  workflowStep, writeSafetyPlan, type WorkflowDefinition,
} from "../api";
import type { Directory, WorkflowInstance } from "../types";
import { Card, Pill, type PillKind } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

export const STATE_TEXT: Record<string, MessageKey> = {
  requested: "ops.engine.stateRequested", validated: "ops.engine.stateValidated", accepted: "ops.engine.stateAccepted",
  in_progress: "ops.engine.stateInProgress", output_available: "ops.engine.stateOutputAvailable", clinical_reviewed: "ops.engine.stateClinicalReviewed",
  handoff_acknowledged: "ops.engine.stateHandoffAcknowledged", closed: "ops.engine.stateClosed", cancelled: "ops.engine.stateCancelled", blocked: "ops.engine.stateBlocked",
};
const stateText = (s: string) => (STATE_TEXT[s] ? t(STATE_TEXT[s]) : s);
/** The proof each move needs, as the server names it, and as a person would say it. */
const PROOF: Record<string, { kind: string; ask: MessageKey }> = {
  validated: { kind: "validation", ask: "ops.wf.askValidated" },
  accepted: { kind: "acceptance_attestation", ask: "ops.wf.askAccepted" },
  in_progress: { kind: "work_start", ask: "ops.wf.askInProgress" },
  output_available: { kind: "output_reference", ask: "ops.wf.askOutput" },
  clinical_reviewed: { kind: "review_attestation", ask: "ops.wf.askReviewed" },
  handoff_acknowledged: { kind: "handoff_acceptance", ask: "ops.wf.askHandoff" },
  closed: { kind: "closure_evidence", ask: "ops.wf.askClosed" },
  cancelled: { kind: "cancellation_authorization", ask: "ops.wf.askCancelled" },
  blocked: { kind: "block_reason", ask: "ops.wf.askBlocked" },
};
const REQUIRED = ["requested", "validated", "accepted", "in_progress", "output_available", "closed"];
const OPTIONAL = ["clinical_reviewed", "handoff_acknowledged"];
const ORDER = ["requested", "validated", "accepted", "in_progress", "output_available",
  "clinical_reviewed", "handoff_acknowledged", "closed"];
const STATUS: Record<string, { text: MessageKey; kind: PillKind }> = {
  draft: { text: "ops.wf.draft", kind: "warn" }, published: { text: "ops.wf.released", kind: "ok" }, retired: { text: "ops.wf.retired", kind: "info" },
};

const PLAN_STATUS: Record<WorkflowDefinition["safety_plan_status"], { text: MessageKey; kind: PillKind }> = {
  absent: { text: "ops.wf.planAbsent", kind: "warn" }, unapproved: { text: "ops.wf.planUnapproved", kind: "warn" },
  approved: { text: "ops.wf.planApproved", kind: "ok" },
};

/** GHE-16 TC32: a journey with clinical steps is released, started and moved on only with a
 *  written safety plan that a second administrator approved. */
function SafetyPlan({ d, canWrite, busy, run }: {
  d: WorkflowDefinition; canWrite: boolean; busy: boolean;
  run: (work: () => Promise<unknown>, said: string) => Promise<boolean>;
}) {
  const [plan, setPlan] = useState(d.safety_plan);
  const [reason, setReason] = useState("");
  const status = PLAN_STATUS[d.safety_plan_status];
  const open = canWrite && d.status !== "retired";
  return (
    <div style={{ marginTop: 8 }}>
      <small>{t("ops.wf.safetyPlan")} <Pill kind={status.kind}>{t(status.text)}</Pill></small>
      {d.safety_plan && !open && <p style={{ whiteSpace: "pre-wrap" }}>{d.safety_plan}</p>}
      {open && (
        <div className="profile-form">
          <label>{t("ops.wf.planText")}
            <textarea value={plan} maxLength={2000} rows={3} onChange={(e) => setPlan(e.target.value)} />
          </label>
          <div className="row">
            <button className="btn ghost" disabled={busy || plan.trim().length < 20 || plan.trim() === d.safety_plan}
              onClick={() => void run(() => writeSafetyPlan(d.public_id, plan), t("ops.wf.planSaved"))}>{t("ops.wf.planSave")}</button>
            {d.safety_plan_status === "unapproved" && (
              <button className="btn" disabled={busy}
                onClick={() => void run(() => definitionStep(d.public_id, "approve-plan"), t("ops.wf.planIsApproved"))}>{t("ops.wf.planApprove")}</button>
            )}
          </div>
          {d.safety_plan_status === "approved" && (
            <div className="row">
              <input value={reason} maxLength={300} placeholder={t("ops.wf.planWithdrawWhy")} onChange={(e) => setReason(e.target.value)} />
              <button className="btn ghost" disabled={busy || reason.trim().length < 3}
                onClick={() => void run(() => withdrawSafetyPlan(d.public_id, reason), t("ops.wf.planIsWithdrawn"))}>{t("ops.wf.planWithdraw")}</button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function problem(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  const fields = e instanceof ApiError ? e.fields : [];
  return code === "POLICY_DENIED" && fields.includes("timer_policies") ? t("ops.wf.needsFallbacks")
    : code === "VALIDATION_FAILED" && fields.includes("reviewed_output") ? t("ops.wf.wrongOutput")
    : code === "POLICY_DENIED" ? t("ops.wf.notAllowed")
    : code === "CONFLICT_VERSION" ? t("ops.wf.notPossible")
    : code === "VALIDATION_FAILED" ? t("ops.wf.checkTyped")
    : code === "JURISDICTION_INACTIVE" ? t("ops.wf.countryRules")
    : e instanceof Error ? e.message : t("common.didNotWork");
}
const key = () => crypto.randomUUID();

/** People of this clinic who can be made accountable for work. */
export function usePeople(): { id: string; label: string }[] {
  const [people, setPeople] = useState<{ id: string; label: string }[]>([]);
  useEffect(() => {
    getDirectory().then((d: Directory) => setPeople(d.staff.filter((s) => s.status === "active")
      .map((s) => ({ id: s.id, label: s.name || s.login })))).catch(() => setPeople([]));
  }, []);
  return people;
}

function Who({ label, value, onChange, people }: {
  label: string; value: string; onChange: (v: string) => void; people: { id: string; label: string }[];
}) {
  return (
    <label>{label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t("ops.wf.choosePerson")}</option>
        {people.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
      </select>
    </label>
  );
}

type Action = "next" | "block" | "cancel" | "resume" | "health" | "owner";

/** What can be done with one running workflow. Each move asks for the proof the server needs. */
export function InstanceActions({ w, people, onDone }: {
  w: WorkflowInstance; people: { id: string; label: string }[]; onDone: () => Promise<void>;
}) {
  const [action, setAction] = useState<Action | "">("");
  const [ref, setRef] = useState("");
  const [note, setNote] = useState("");
  const [who, setWho] = useState("");
  const [health, setHealth] = useState("at_risk");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [told, setTold] = useState("");
  if (w.state === "closed" || w.state === "cancelled") return null;
  const blocked = w.state === "blocked";
  const next = blocked ? "" : w.path[w.path.indexOf(w.state) + 1] ?? "";
  const clearing = health === "clear" && (w.overlay === "exception" || w.overlay === "reconciling");
  const open = (a: Action) => { setAction(action === a ? "" : a); setRef(""); setNote(""); setWho(""); setError(""); };

  async function askPartner() {
    setBusy(true); setError(""); setTold("");
    try {
      const r = await askPartnersForUpdate(w.public_id);
      setTold(r.asked > 0 ? t("ops.wf.partnerAsked", { n: r.asked })
        : r.already_asked > 0 ? t("ops.wf.partnerAlreadyAsked") : t("ops.wf.partnerNone"));
    } catch (err) { setError(problem(err)); }
    finally { setBusy(false); }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const base = { expected_version: w.version };
    const proof = (kind: string) => [{ kind, ref }];
    try {
      // A clinical review names the result it is about, as the server recorded it (WF-T21).
      const reviewed = next === "clinical_reviewed" && w.output ? [{ kind: "output_reference", ...w.output }] : [];
      if (action === "next") await workflowStep(w.public_id, "advance", { ...base, to_state: next, evidence: [...proof(PROOF[next].kind), ...reviewed], idempotency_key: key() });
      if (action === "block") await workflowStep(w.public_id, "advance", { ...base, to_state: "blocked", evidence: proof(PROOF.blocked.kind), note, incident_owner: who, idempotency_key: key() });
      if (action === "cancel") await workflowStep(w.public_id, "advance", { ...base, to_state: "cancelled", evidence: proof(PROOF.cancelled.kind), note, idempotency_key: key() });
      if (action === "resume") await workflowStep(w.public_id, "resume", { ...base, evidence: proof("block_resolution"), note });
      if (action === "health") await workflowStep(w.public_id, "overlay", { ...base, overlay: health, note, ...(clearing ? { evidence: proof("exception_resolution") } : {}) });
      if (action === "owner") await workflowStep(w.public_id, "reassign", { ...base, owner: who });
      setAction(""); await onDone();
    } catch (err) { setError(problem(err)); await onDone(); }
    finally { setBusy(false); }
  }

  const needsRef = action === "next" || action === "block" || action === "cancel" || action === "resume" || (action === "health" && clearing);
  const needsNote = action === "block" || action === "cancel" || action === "resume" || action === "health";
  const ready = (!needsRef || ref.trim().length >= 4) && (!needsNote || note.trim().length >= 3)
    && (!(action === "block" || action === "owner") || who !== "");
  return (
    <div style={{ width: "100%" }}>
      <div className="row">
        {next && <button type="button" className="btn" aria-expanded={action === "next"} onClick={() => open("next")}>{t("ops.wf.moveTo", { state: stateText(next) })}</button>}
        {blocked && <button type="button" className="btn" aria-expanded={action === "resume"} onClick={() => open("resume")}>{t("ops.wf.lift")}</button>}
        {!blocked && <button type="button" className="btn ghost" aria-expanded={action === "block"} onClick={() => open("block")}>{t("ops.wf.block")}</button>}
        <button type="button" className="btn ghost" aria-expanded={action === "health"} onClick={() => open("health")}>{t("ops.wf.setHealth")}</button>
        <button type="button" className="btn ghost" aria-expanded={action === "owner"} onClick={() => open("owner")}>{t("ops.wf.changeOwner")}</button>
        <button type="button" className="btn ghost" disabled={busy} onClick={() => void askPartner()}>{t("ops.wf.askPartner")}</button>
        <button type="button" className="btn ghost" aria-expanded={action === "cancel"} onClick={() => open("cancel")}>{t("ops.wf.cancelIt")}</button>
      </div>
      {told && <div className="muted" role="status">{told}</div>}
      {action && (
        <form className="profile-form" style={{ marginTop: 12 }} onSubmit={(e) => void submit(e)}>
          {action === "health" && (
            <label>{t("ops.wf.health")}
              <select value={health} onChange={(e) => setHealth(e.target.value)}>
                <option value="clear">{t("ops.wf.clear")}</option><option value="at_risk">{t("ops.wf.atRisk")}</option>
                <option value="exception">{t("ops.wf.exception")}</option><option value="reconciling">{t("ops.wf.reconciling")}</option>
              </select>
            </label>
          )}
          {(action === "block" || action === "owner") && <Who label={action === "block" ? t("ops.wf.problemOwner") : t("ops.wf.nowAccountable")} value={who} onChange={setWho} people={people} />}
          {needsRef && (
            <label>{t(action === "next" ? PROOF[next].ask : action === "block" ? PROOF.blocked.ask : action === "cancel" ? PROOF.cancelled.ask : action === "resume" ? "ops.wf.askResumed" : "ops.wf.askResolved")}
              <input value={ref} maxLength={64} onChange={(e) => setRef(e.target.value.trim())} />
            </label>
          )}
          {action === "next" && next === "clinical_reviewed" && w.output && (
            <small>{t(w.output.version ? "ops.wf.reviewingVersion" : "ops.wf.reviewing", { ref: w.output.ref, version: w.output.version ?? "" })}</small>
          )}
          {needsNote && <label>{t("ops.wf.note")}<input value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} /></label>}
          <div className="row">
            <button className="btn" type="submit" disabled={busy || !ready}>{busy ? t("ops.wf.saving") : t("ops.wf.save")}</button>
            <button type="button" className="btn ghost" onClick={() => setAction("")}>{t("ops.wf.close")}</button>
          </div>
        </form>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}

/** Definitions (draft, release, new version, retire) and starting a workflow from a released one. */
export function WorkflowSetup({ people, onStarted }: { people: { id: string; label: string }[]; onStarted: () => Promise<void> }) {
  const [rows, setRows] = useState<WorkflowDefinition[] | null>(null);
  const [canWrite, setCanWrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [draft, setDraft] = useState({ key: "", journey: "", optional: [] as string[] });
  const [start, setStart] = useState({ definition: "", subject: "", owner: "", ref: "" });

  const load = useCallback(async () => {
    try { const got = await listDefinitions(); setRows(got.definitions); setCanWrite(got.can_write); }
    catch (e) { setError(problem(e)); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function run(work: () => Promise<unknown>, said: string) {
    setBusy(true); setError(""); setDone("");
    try { await work(); setDone(said); await load(); return true; }
    catch (e) { setError(problem(e)); return false; }
    finally { setBusy(false); }
  }
  const released = [...new Map((rows ?? []).filter((d) => d.status === "published").map((d) => [d.key, d])).values()];

  return (
    <>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <Card title={t("ops.wf.start")} sub={t("ops.wf.startSub")}>
        {released.length === 0 ? <div className="empty">{t("ops.wf.noReleased")}</div> : (
          <form className="profile-form" onSubmit={(e) => { e.preventDefault(); void run(async () => {
            await startWorkflow({ definition: start.definition, subject: start.subject, owner: start.owner,
              evidence: [{ kind: "request_origin", ref: start.ref }], purpose: "OPERATIONS", idempotency_key: key() });
            setStart({ definition: "", subject: "", owner: "", ref: "" }); await onStarted();
          }, t("ops.wf.started")); }}>
            <label>{t("ops.wf.definition")}
              <select value={start.definition} onChange={(e) => setStart({ ...start, definition: e.target.value })}>
                <option value="">{t("ops.wf.chooseDefinition")}</option>
                {released.map((d) => <option key={d.public_id} value={d.key}>{d.key} v{d.version}</option>)}
              </select>
            </label>
            <label>{t("ops.wf.subject")}
              <input value={start.subject} maxLength={40} onChange={(e) => setStart({ ...start, subject: e.target.value.trim() })} />
            </label>
            <Who label={t("ops.wf.accountable")} value={start.owner} onChange={(owner) => setStart({ ...start, owner })} people={people} />
            <label>{t("ops.wf.origin")}
              <input value={start.ref} maxLength={64} onChange={(e) => setStart({ ...start, ref: e.target.value.trim() })} />
            </label>
            <div><button className="btn" type="submit" disabled={busy || !start.definition || start.subject.length < 4 || !start.owner || start.ref.length < 4}>{t("ops.wf.startButton")}</button></div>
          </form>
        )}
      </Card>
      <Card title={t("ops.wf.definitions", { n: rows?.length ?? 0 })} sub={t("ops.wf.definitionsSub")}>
        {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0 ? <div className="empty">{t("ops.wf.noDefinition")}</div> : rows.map((d) => (
          <div key={d.public_id} className="appt">
            <div className="info">
              <b>{d.key} v{d.version} <Pill kind={STATUS[d.status]?.kind ?? "info"}>{STATUS[d.status] ? t(STATUS[d.status].text) : d.status}</Pill>{d.clinical && <> <Pill kind="info">{t("ops.wf.clinicalSteps")}</Pill></>}</b>
              <small>{d.path.map(stateText).join(" → ")}</small>
              {d.clinical && <SafetyPlan d={d} canWrite={canWrite} busy={busy} run={run} />}
            </div>
            {canWrite && (
              <div className="row">
                {d.status === "draft" && <button className="btn" disabled={busy} onClick={() => void run(() => definitionStep(d.public_id, "publish"), t("ops.wf.isReleased", { key: d.key, version: d.version }))}>{t("ops.wf.release")}</button>}
                {d.status === "published" && <button className="btn ghost" disabled={busy} onClick={() => void run(() => definitionStep(d.public_id, "version"), t("ops.wf.newDraftMade"))}>{t("ops.wf.newVersion")}</button>}
                {d.status === "published" && <button className="btn ghost" disabled={busy} onClick={() => void run(() => definitionStep(d.public_id, "retire"), t("ops.wf.isRetired", { key: d.key, version: d.version }))}>{t("ops.wf.retire")}</button>}
              </div>
            )}
          </div>
        ))}
        {canWrite ? (
          <form className="profile-form" style={{ marginTop: 16 }} onSubmit={(e) => { e.preventDefault(); void run(async () => {
            const path = ORDER.filter((s) => REQUIRED.includes(s) || draft.optional.includes(s));
            await createDefinition({ key: draft.key, journey: draft.journey, path, timer_policies: [] });
            setDraft({ key: "", journey: "", optional: [] });
          }, t("ops.wf.savedDraft")); }}>
            <label>{t("ops.wf.newName")}
              <input value={draft.key} maxLength={63} onChange={(e) => setDraft({ ...draft, key: e.target.value.toLowerCase().trim() })} />
            </label>
            <label>{t("ops.wf.journey")}
              <input value={draft.journey} maxLength={63} onChange={(e) => setDraft({ ...draft, journey: e.target.value.toLowerCase().trim() })} />
            </label>
            <fieldset><legend>{t("ops.wf.extraSteps")}</legend>
              {OPTIONAL.map((s) => (
                <label key={s} className="check"><input type="checkbox" checked={draft.optional.includes(s)}
                  onChange={(e) => setDraft({ ...draft, optional: e.target.checked ? [...draft.optional, s] : draft.optional.filter((x) => x !== s) })} /> {stateText(s)}</label>
              ))}
            </fieldset>
            <div><button className="btn" type="submit" disabled={busy || draft.key.length < 3 || draft.journey.length < 2}>{t("ops.wf.saveDraft")}</button></div>
          </form>
        ) : <small>{t("ops.wf.adminOnly")}</small>}
      </Card>
    </>
  );
}
