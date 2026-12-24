import { useCallback, useEffect, useState } from "react";
import {
  ApiError, acceptHazard, assessHazard, getHazardControls, getHazards, getHazardTrace, hazardControlStep,
  proposeHazardControl, retireHazard, reviewHazard, type HazardControlRow, type HazardRow, type HazardTrace,
} from "../api";
import { Card, Pill } from "../ui";
import { EscalationProtocol } from "./EscalationProtocol";

import { t, translated } from "@shared/i18n";
const STATUS = translated({
  OPEN: { text: "messages.open", kind: "info" },
  VERIFIED: { text: "ops.identity.verifiedPill", kind: "ok" },
  REJECTED: { text: "plat.codeMaps.rejected", kind: "bad" },
  ACCEPTED: { text: "plat.hazards.riskAccepted", kind: "ok" },
  RETIRED: { text: "ops.ai.wRetired", kind: "warn" },
} as const);
const SCALE = ["1", "2", "3", "4", "5"];
const SEVERITY_WORDS = translated(["", "plat.hazards.sevNegligible", "plat.hazards.sevMinor", "plat.hazards.sevSerious", "plat.hazards.sevCritical", "plat.hazards.sevCatastrophic"]);
const PROBABILITY_WORDS = translated(["", "plat.hazards.probRare", "plat.hazards.probUnlikely", "plat.hazards.probPossible", "plat.hazards.probLikely", "plat.hazards.probFrequent"]);

function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "POLICY_DENIED" ? t("plat.hazards.youCannotDoThat")
    : code === "CONFLICT_VERSION" ? t("plat.hazards.thatHazardIsNot")
    : code === "VALIDATION_FAILED" ? t("plat.hazards.checkTheFormSeverity")
    : e instanceof Error ? e.message : t("common.didNotWork");
}

const KINDS = translated({
  preventive: "plat.hazards.stopsTheHarmHappening",
  detection: "plat.hazards.detectsTheFailure",
  fallback: "plat.hazards.aSafeFallback",
  monitoring: "plat.hazards.aSignalSomeoneWatches",
} as const);
const CONTROL_STATE = translated({
  proposed: { text: "plat.hazards.waitingForACheck", kind: "warn" },
  verified: { text: "ops.identity.verifiedPill", kind: "ok" },
  withdrawn: { text: "claims.withdrawn", kind: "info" },
} as const);
const TEST_STATE = translated({
  found: { text: "plat.hazards.testFound", kind: "ok" },
  missing: { text: "TEST MISSING", kind: "bad" },
  not_shipped: { text: "plat.hazards.testsNotInThis", kind: "info" },
} as const);

/** The risk controls of one hazard, each tied to the automated test that proves it (DEV-382). One
 *  safety officer proposes, a DIFFERENT one verifies; changing the controls of a signed-off hazard
 *  re-opens it. */
function Controls({ hazard, canDecide, version, onChanged }: {
  hazard: HazardRow; canDecide: boolean; version: number; onChanged: (message: string) => void;
}) {
  const [rows, setRows] = useState<HazardControlRow[] | null>(null);
  const [form, setForm] = useState({ kind: "preventive", description: "", implementation: "", test_ref: "" });
  const [text, setText] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setRows(await getHazardControls(hazard.id)); } catch (e) { setError(friendly(e)); }
  }, [hazard.id]);
  useEffect(() => { void load(); }, [load, version]);
  async function run(work: () => Promise<unknown>, message: string) {
    setBusy(true); setError("");
    try { await work(); await load(); onChanged(message); }
    catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }
  const signedOff = hazard.status === "VERIFIED" || hazard.status === "ACCEPTED";
  const reopens = signedOff ? t("plat.hazards.theHazardIsOpen") : "";
  return (
    <>
      <h3 style={{ fontSize: 14, margin: "14px 0 6px" }}>{t("plat.hazards.riskControlsAndTheir")}</h3>
      {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
        ? <p>{t("plat.hazards.noControlsYetThe")}</p>
        : rows.map((c) => (
          <div key={c.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
            <div className="info">
              <b>{c.control_no} · {KINDS[c.kind]} <Pill kind={CONTROL_STATE[c.state].kind}>{CONTROL_STATE[c.state].text}</Pill></b>
              <small>{c.description}</small>
              <small>{t("plat.hazards.where", { where: c.implementation })} · {t("plat.hazards.test")} <code>{c.test_ref}</code> <Pill kind={TEST_STATE[c.test].kind}>{TEST_STATE[c.test].text}</Pill>{" "}
                {c.ci === undefined ? null : c.ci === null ? <Pill kind="info">{t("plat.hazards.noCi")}</Pill> : <Pill kind={c.ci === "passed" ? "ok" : "bad"}>{t("plat.hazards.ci", { result: c.ci })}</Pill>}</small>
              <small>{t("plat.hazards.proposedBy", { by: c.proposed_by || "—" })}{c.verified_by ? t("plat.hazards.verifiedBy", { by: c.verified_by, build: c.verified_build || "?", note: c.evidence_note }) : ""}
                {c.state === "withdrawn" ? t("plat.hazards.withdrawnByWithdrawnBy", { withdrawn_by: c.withdrawn_by, withdrawn_reason: c.withdrawn_reason }) : ""}</small>
            </div>
            {canDecide && c.state !== "withdrawn" && (
              <div className="form-row">
                <input aria-label={t("plat.hazards.noteForControlNo", { control_no: c.control_no })} placeholder={c.state === "proposed" ? t("plat.hazards.whatYouCheckedTo") : t("plat.hazards.whyItIsWithdrawn")}
                  maxLength={300} value={text[c.id] ?? ""} onChange={(e) => setText({ ...text, [c.id]: e.target.value })} />
                {c.state === "proposed" && (
                  <button className="btn" disabled={busy || (text[c.id] ?? "").trim().length < 5}
                    onClick={() => void run(() => hazardControlStep(c.id, "verify", text[c.id] ?? ""), `${c.control_no} verified.`)}>Verify {c.control_no}</button>
                )}
                <button className="btn ghost" disabled={busy || (text[c.id] ?? "").trim().length < 3}
                  onClick={() => void run(() => hazardControlStep(c.id, "withdraw", text[c.id] ?? ""), `${c.control_no} withdrawn.${reopens}`)}>Withdraw {c.control_no}</button>
              </div>
            )}
          </div>
        ))}
      {canDecide && hazard.status !== "RETIRED" && (
        <div className="form-row" style={{ marginTop: 8 }}>
          <label>{t("clin.res.kind")} <select aria-label={t("plat.hazards.controlKind")} value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            {Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <input aria-label={t("plat.hazards.whatTheControlDoes")} placeholder={t("plat.hazards.whatTheControlDoes2")} maxLength={500}
            value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <input aria-label={t("plat.hazards.whereItLives")} placeholder={t("plat.hazards.whereItLivesCode")} maxLength={200}
            value={form.implementation} onChange={(e) => setForm({ ...form, implementation: e.target.value })} />
          <input aria-label={t("plat.hazards.theTestThatProves")} placeholder="tests/test_x.py::test_y" maxLength={200}
            value={form.test_ref} onChange={(e) => setForm({ ...form, test_ref: e.target.value })} />
          <button className="btn" disabled={busy || form.description.trim().length < 10 || form.implementation.trim().length < 3 || !form.test_ref.trim()}
            onClick={() => void run(async () => { await proposeHazardControl(hazard.id, form); setForm({ ...form, description: "", implementation: "", test_ref: "" }); },
              t("plat.hazards.controlProposedADifferent", { reopens }))}>{t("plat.hazards.proposeControl")}</button>
        </div>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </>
  );
}

/** Hazard -> control -> test: what is still missing across the register. */
function TraceSummary({ version }: { version: number }) {
  const [trace, setTrace] = useState<HazardTrace | null>(null);
  useEffect(() => { void getHazardTrace().then(setTrace).catch(() => setTrace(null)); }, [version]);
  if (!trace) return null;
  const g = trace.gaps;
  return (
    <Card title={t("plat.hazards.hazardControlTest")} sub={t("plat.hazards.everyHazardNeedsA")}>
      <p>
        <Pill kind={g.without_verified_control ? "warn" : "ok"}>{g.without_verified_control} without a verified control</Pill>{" "}
        <Pill kind={g.controls_waiting ? "warn" : "ok"}>{g.controls_waiting} controls waiting for a check</Pill>{" "}
        <Pill kind={g.tests_missing ? "bad" : "ok"}>{g.tests_missing} named tests missing</Pill>{" "}
        {g.accepted_without_verified_control > 0 && <Pill kind="bad">{g.accepted_without_verified_control} accepted before this rule, without a control</Pill>}
      </p>
    </Card>
  );
}

/** The hazard register (docs: safety.hazard). Writes only for safety officers; nobody reviews their own work. */
export function Hazards() {
  const [rows, setRows] = useState<HazardRow[] | null>(null);
  const [canDecide, setCanDecide] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [library, setLibrary] = useState<"product" | "ai">("product");
  const [open, setOpen] = useState("");
  const [form, setForm] = useState({ severity: "3", probability: "3", residual_risk: "medium", basis_method: "", hazardous_situation: "" });
  const [note, setNote] = useState("");
  const [version, setVersion] = useState(0);

  // A failed reload has its own message: a reload that finishes late (after "Control proposed",
  // say) must never wipe the refusal of a click made meanwhile (robot 12 caught this on CI).
  const [loadError, setLoadError] = useState("");
  const load = useCallback(async () => {
    try { const d = await getHazards(); setRows(d.hazards); setCanDecide(d.can_decide); setLoadError(""); }
    catch (e) { setLoadError(friendly(e)); setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function run(work: () => Promise<unknown>, success: string) {
    setBusy(true); setError(""); setDone("");
    try { await work(); setDone(success); setNote(""); await load(); setVersion((v) => v + 1); }
    catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }

  const shown = (rows ?? []).filter((h) => h.library === library);
  const chosen = (rows ?? []).find((h) => h.id === open);
  const count = (s: string) => (rows ?? []).filter((h) => h.library === library && h.status === s).length;

  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.hazards.hazards")}</h1>
        <p>{t("plat.hazards.waysTheProductCould")} <b>different</b> safety officer reviews it; only then can the remaining risk be accepted (never when it is high).
          {canDecide ? t("plat.hazards.youCanDecide") : t("plat.hazards.youCanReadOnly")} Never put patient details in a note.</p>
      </div></div>
      {(error || loadError) && <div className="error" role="alert">{error || loadError}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <TraceSummary version={version} />
      <div className="grid">
        <EscalationProtocol />
        <Card title={`${library === "product" ? t("plat.hazards.productHazardsH01To") : t("plat.hazards.aiHazardsHai01")}: ${shown.length}`}
          sub={`${count("OPEN")} open, ${count("VERIFIED")} verified, ${count("ACCEPTED")} accepted, ${count("REJECTED")} rejected, ${count("RETIRED")} retired`}>
          <div style={{ display: "flex", gap: 8, marginBottom: 10 }}>
            <button className={`btn ${library === "product" ? "" : "ghost"}`} aria-pressed={library === "product"} onClick={() => { setLibrary("product"); setOpen(""); }}>{t("plat.hazards.productHazards")}</button>
            <button className={`btn ${library === "ai" ? "" : "ghost"}`} aria-pressed={library === "ai"} onClick={() => { setLibrary("ai"); setOpen(""); }}>{t("plat.hazards.aiHazards")}</button>
          </div>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : shown.map((h) => (
            <div key={h.id} className="appt">
              <div className="info">
                <b>{h.ref_no} <Pill kind={STATUS[h.status].kind}>{STATUS[h.status].text}</Pill></b>
                <small>{h.title}</small>
                <small>{h.assessed
                  ? t("plat.hazards.assessment", { severity: h.severity, sevWord: SEVERITY_WORDS[h.severity], probability: h.probability, probWord: PROBABILITY_WORDS[h.probability], risk: h.residual_risk, by: h.assessed_by, reviewed: h.reviewer ? t("plat.hazards.reviewedBy", { reviewer: h.reviewer }) : "" })
                  : t("plat.hazards.notAssessedYet")}</small>
              </div>
              <button className="btn ghost" aria-label={t("plat.hazards.openRefNo", { ref_no: h.ref_no })} onClick={() => setOpen(open === h.id ? "" : h.id)}>{open === h.id ? t("notes.close") : t("messages.open")}</button>
            </div>
          ))}
        </Card>
        {chosen && (
          <Card title={`${chosen.ref_no}: ${chosen.title}`}>
            {chosen.basis_method && <p><b>{t("plat.hazards.howItWasJudged")}</b> {chosen.basis_method}</p>}
            {chosen.hazardous_situation && <p><b>{t("plat.hazards.theSituation")}</b> {chosen.hazardous_situation}</p>}
            {canDecide && chosen.status !== "RETIRED" && (
              <>
                <h3 style={{ fontSize: 14, margin: "12px 0 6px" }}>{t("plat.hazards.assessOrAssessAgain")}</h3>
                <div className="form-row">
                  <label>{t("plat.hazards.severity")} <select aria-label={t("plat.hazards.severity")} value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>{SCALE.map((n) => <option key={n} value={n}>{n} {SEVERITY_WORDS[Number(n)]}</option>)}</select></label>
                  <label>{t("plat.hazards.probability")} <select aria-label={t("plat.hazards.probability")} value={form.probability} onChange={(e) => setForm({ ...form, probability: e.target.value })}>{SCALE.map((n) => <option key={n} value={n}>{n} {PROBABILITY_WORDS[Number(n)]}</option>)}</select></label>
                  <label>{t("plat.hazards.remainingRisk")} <select aria-label={t("plat.hazards.remainingRisk")} value={form.residual_risk} onChange={(e) => setForm({ ...form, residual_risk: e.target.value })}>
                    <option value="low">low</option><option value="medium">medium</option><option value="high">high</option></select></label>
                  <input aria-label={t("plat.hazards.howYouJudgedIt")} placeholder={t("plat.hazards.howYouJudgedIt2")} maxLength={300} value={form.basis_method} onChange={(e) => setForm({ ...form, basis_method: e.target.value })} />
                  <input aria-label={t("plat.hazards.theHazardousSituation")} placeholder={t("plat.hazards.theSituationOptionalNo")} maxLength={500} value={form.hazardous_situation} onChange={(e) => setForm({ ...form, hazardous_situation: e.target.value })} />
                  <button className="btn" disabled={busy || form.basis_method.trim().length < 5}
                    onClick={() => void run(() => assessHazard(chosen.id, { severity: Number(form.severity), probability: Number(form.probability), residual_risk: form.residual_risk, basis_method: form.basis_method, hazardous_situation: form.hazardous_situation }), t("plat.hazards.assessmentSavedItNow"))}>{t("plat.hazards.saveAssessment")}</button>
                </div>
                <h3 style={{ fontSize: 14, margin: "14px 0 6px" }}>{t("plat.hazards.reviewAcceptOrRetire")}</h3>
                <div className="form-row">
                  <input aria-label={t("clin.note.note")} placeholder={t("plat.hazards.noteNeededToReject")} maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} />
                  {chosen.status === "OPEN" && chosen.assessed && (
                    <>
                      <button className="btn" disabled={busy} onClick={() => void run(() => reviewHazard(chosen.id, "verified", note), t("plat.hazards.verified"))}>{t("plat.hazards.verifyIndependentReview")}</button>
                      <button className="btn ghost" disabled={busy || !note.trim()} onClick={() => void run(() => reviewHazard(chosen.id, "rejected", note), t("plat.hazards.rejectedTheAssessorCan"))}>{t("plat.codeMaps.reject")}</button>
                    </>
                  )}
                  {chosen.status === "VERIFIED" && (
                    <button className="btn" disabled={busy} onClick={() => void run(() => acceptHazard(chosen.id, note), t("plat.hazards.remainingRiskAccepted"))}>{t("plat.hazards.acceptTheRemainingRisk")}</button>
                  )}
                  <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run(() => retireHazard(chosen.id, note), t("plat.hazards.retired"))}>{t("plat.hazards.retire")}</button>
                </div>
              </>
            )}
            <Controls hazard={chosen} canDecide={canDecide} version={version}
              onChanged={(message) => { setDone(message); setError(""); void load(); setVersion((v) => v + 1); }} />
          </Card>
        )}
      </div>
    </>
  );
}
