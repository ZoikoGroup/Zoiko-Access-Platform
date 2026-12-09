import { useCallback, useEffect, useState } from "react";
import type { MessageKey } from "@shared/locales/en";
import { ApiError, acknowledgeIncident, addIncident, assessIncident, assignIncident, getIncidentLog, getIncidentTimeline, getOnCallStaff, recordFollowup, recordHandoff, resolveIncident, type IncidentRow, type IncidentsAtOnce, type OnCallPerson, type TimelineEntry } from "../api";
import { Card, Pill } from "../ui";
import { IncidentReportingPanel, ReportingLimitsCard } from "./IncidentReporting";

import { t, translated, formatWhen } from "@shared/i18n";
function today(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

// GHE-20's proposed internal scale. It does not replace the legal definition of a notifiable incident.
const SEVERITY = translated({
  sev0: { text: "SEV-0", kind: "bad", means: "plat.incidents.patientSafetyALarge" },
  sev1: { text: "SEV-1", kind: "bad", means: "plat.incidents.aMajorRegionalLoss" },
  sev2: { text: "SEV-2", kind: "warn", means: "plat.incidents.aPartialServiceDegradation" },
  sev3: { text: "SEV-3", kind: "info", means: "plat.incidents.aMinorOperationalIssue" },
  unknown: { text: "plat.incidents.notYetAssessed", kind: "warn", means: "plat.incidents.staysOpenUntilA" },
} as const);

const EMPTY_FORM = () => ({ title: "", severity: "sev2", happened_on: today(), details: "", safety_impact: false, security: false });

function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "CONFLICT_VERSION" ? t("plat.incidents.thatIncidentIsAlready")
    : code === "VALIDATION_FAILED" ? t("plat.incidents.checkTheFormTitle")
    : code === "POLICY_DENIED" ? t("plat.incidents.yourAccountMayNot")
    : e instanceof Error ? e.message : t("common.didNotWork");
}

/** The platform's hand-written incident log, on GHE-20's SEV-0 to SEV-3 scale (DEV-118). */
export function Incidents({ canWrite, canAssess = false }: { canWrite: boolean; canAssess?: boolean }) {
  const [rows, setRows] = useState<IncidentRow[] | null>(null);
  const [together, setTogether] = useState<IncidentsAtOnce | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM());
  const [closing, setClosing] = useState<{ id: string; note: string; notice: string } | null>(null);
  const [staff, setStaff] = useState<OnCallPerson[]>([]);
  const [assigning, setAssigning] = useState<{ id: string; owner: string; deputy: string } | null>(null);
  const [shown, setShown] = useState<{ id: string; entries: TimelineEntry[] } | null>(null);
  const [assessing, setAssessing] = useState<{ id: string; severity: string; note: string } | null>(null);
  const [handing, setHanding] = useState<{ id: string; note: string } | null>(null);
  const [following, setFollowing] = useState<{ id: string; note: string } | null>(null);

  const load = useCallback(async () => {
    try { const log = await getIncidentLog(); setRows(log.incidents); setTogether(log.at_once); setError(""); }
    catch (e) { setError(friendly(e)); setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { getOnCallStaff().then(setStaff).catch(() => setStaff([])); }, []);
  async function toggleTimeline(id: string) {
    if (shown?.id === id) { setShown(null); return; }
    try { setShown({ id, entries: await getIncidentTimeline(id) }); } catch (e) { setError(friendly(e)); }
  }

  async function run(work: () => Promise<unknown>, success: string, after?: () => void) {
    setBusy(true); setError(""); setDone("");
    try { await work(); setDone(success); after?.(); await load(); }
    catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }

  const open = rows?.filter((r) => r.status === "open").length ?? 0;
  return (
    <>
      <div className="hero">
        <div>
          <h1>{t("plat.incidents.incidents")}</h1>
          <p>{t("plat.incidents.aLogWrittenBy")}</p>
        </div>
      </div>
      <div className="grid">
        {canWrite && (
          <Card title={t("plat.incidents.recordAnIncident")} sub={t("plat.incidents.needsSupportRightsEach")}>
            <div className="notice">{t("plat.incidents.neverWritePatientNames")}</div>
            <form className="add-form" onSubmit={(e) => {
              e.preventDefault();
              void run(() => addIncident(form), t("plat.incidents.incidentRecorded"), () => setForm(EMPTY_FORM()));
            }}>
              <label>{t("plat.incidents.title")}<input value={form.title} maxLength={120} onChange={(e) => setForm({ ...form, title: e.target.value })} required />
              </label>
              <label>{t("plat.hazards.severity")}<select value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>
                  {(Object.keys(SEVERITY) as (keyof typeof SEVERITY)[]).map((k) => (
                    <option key={k} value={k}>{SEVERITY[k].text}: {SEVERITY[k].means}</option>
                  ))}
                </select>
              </label>
              <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input type="checkbox" checked={form.safety_impact} onChange={(e) => setForm({ ...form, safety_impact: e.target.checked })} />{t("plat.incidents.thisTouchesPatientSafety")}</label>
              <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input type="checkbox" checked={form.security} onChange={(e) => setForm({ ...form, security: e.target.checked })} />{t("plat.incidents.thisIsSecurity")}</label>
              <label>{t("plat.incidents.happenedOn")}<input type="date" value={form.happened_on} max={today()} onChange={(e) => setForm({ ...form, happened_on: e.target.value })} required />
              </label>
              <label>{t("plat.incidents.detailsOptional")}<textarea value={form.details} maxLength={2000} rows={4} onChange={(e) => setForm({ ...form, details: e.target.value })} />
              </label>
              {error && <div className="error" role="alert">{error}</div>}
              {done && <div className="success" role="status">{done}</div>}
              <div>
                <button className="btn" type="submit" disabled={busy || !form.title.trim() || !form.happened_on}>
                  {busy ? t("insurance.saving") : t("plat.incidents.addToTheLog")}
                </button>
              </div>
            </form>
          </Card>
        )}
        <ReportingLimitsCard canSet={canAssess} />
        <Card title={t(rows?.length === 1 ? "plat.incidents.countOne" : "plat.incidents.countMany", { count: rows?.length ?? 0, open })} sub={t("plat.incidents.openOnesFirstThen")}>
          {!canWrite && error && <div className="error" role="alert">{error}</div>}
          {together?.simultaneous && (
            <div className="notice" role="status">
              {t("plat.incidents.atOnce", { count: together.open })}{" "}
              {rows?.find((r) => r.id === together.first) && t("plat.incidents.workFirst", {
                title: rows.find((r) => r.id === together.first)!.title,
                reason: t(`plat.incidents.reason_${together.first_reason}` as MessageKey),
              })}
            </div>
          )}
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0 ? <div className="empty">{t("plat.incidents.nothingRecordedYet")}</div> : rows.map((r) => (
            <div key={r.id} className="appt">
              <div className="info">
                <b>
                  {r.title} <Pill kind={SEVERITY[r.severity].kind}>{SEVERITY[r.severity].text}</Pill>{" "}
                  <Pill kind={r.status === "open" ? "warn" : "ok"}>{r.status === "open" ? t("messages.open") : t("messages.closed")}</Pill>
                  {r.priority === 1 && <>{" "}<Pill kind="bad">{t("plat.incidents.reason_patient_safety")}</Pill></>}
                  {r.priority === 2 && <>{" "}<Pill kind="warn">{t("plat.incidents.reason_data_isolation")}</Pill></>}
                </b>
                <span className="sub">Happened {r.happened_on} - recorded by {r.recorded_by}</span>
                {r.details && <span className="sub" style={{ whiteSpace: "pre-wrap" }}>{r.details}</span>}
                {r.status === "resolved" && (
                  <span style={{ whiteSpace: "pre-wrap" }}>Closed {r.resolved_on} by {r.resolved_by}: {r.resolution}{r.restoration_notice && t("plat.incidents.restorationNoticeRestorationNotice", { restoration_notice: r.restoration_notice })}</span>
                )}
                {r.assessment_note && <span className="sub">Assessed by {r.assessed_by}: {r.assessment_note}</span>}
                <span className="sub">
                  {r.owner ? <>{t("plat.incidents.onCall", { owner: r.owner, deputy: r.deputy })}{" "}
                    {r.acknowledged_at ? <Pill kind="ok">{t("plat.incidents.ackPill")}</Pill> : r.escalated_at ? <Pill kind="bad">{t("plat.incidents.escalatedToTheDeputy")}</Pill> : <Pill kind="warn">{t("plat.incidents.notYetAcknowledged")}</Pill>}</>
                    : r.status === "open" ? t("plat.incidents.nobodyIsOnCall") : ""}
                  {" "}<button className="btn ghost" onClick={() => void toggleTimeline(r.id)}>{shown?.id === r.id ? t("plat.incidents.hideTimeline") : t("plat.incidents.timeline")}</button>
                </span>
                {shown?.id === r.id && (
                  <ol className="sub">{shown.entries.map((e, i) => <li key={i}>{formatWhen(e.at)}: {e.kind} by {e.by}{e.note && ` (${e.note})`}</li>)}</ol>
                )}
                {r.joint && <span className="sub"><Pill kind="bad">{t("plat.incidents.joint")}</Pill>{" "}{r.co_acknowledged_at ? t("plat.incidents.bothHaveIt", { who: r.co_acknowledged_by }) : t("plat.incidents.jointNote")}</span>}
                {r.status === "open" && r.joint && r.acknowledged_at && !r.co_acknowledged_at && (
                  <span><button className="btn" disabled={busy} onClick={() => void run(() => acknowledgeIncident(r.id), t("plat.incidents.acknowledged"))}>{t("plat.incidents.iHaveItToo")}</button></span>
                )}
                {r.status === "open" && r.owner && !r.acknowledged_at && (
                  <span><button className="btn" disabled={busy} onClick={() => void run(() => acknowledgeIncident(r.id), t("plat.incidents.acknowledged"))}>{t("plat.incidents.iHaveIt")}</button></span>
                )}
                {canWrite && r.status === "open" && (assigning?.id === r.id ? (
                  <span className="form-row">
                    <select aria-label={t("plat.incidents.ownerForTitle", { title: r.title })} value={assigning.owner} onChange={(e) => setAssigning({ ...assigning, owner: e.target.value })}>
                      <option value="">{t("plat.incidents.owner")}</option>{staff.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                    </select>
                    <select aria-label={t("plat.incidents.deputyForTitle", { title: r.title })} value={assigning.deputy} onChange={(e) => setAssigning({ ...assigning, deputy: e.target.value })}>
                      <option value="">{t("plat.incidents.deputy")}</option>{staff.filter((p) => p.id !== assigning.owner).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                    </select>
                    <button className="btn" disabled={busy || !assigning.owner || !assigning.deputy}
                      onClick={() => void run(() => assignIncident(r.id, assigning.owner, assigning.deputy), t("plat.incidents.onCallNamed"), () => setAssigning(null))}>{t("plat.incidents.nameThem")}</button>
                    <button className="btn ghost" onClick={() => setAssigning(null)}>{t("appts.cancel")}</button>
                  </span>
                ) : (
                  <span><button className="btn ghost" onClick={() => setAssigning({ id: r.id, owner: r.owner_ref, deputy: r.deputy_ref })}>{r.owner ? t("plat.incidents.changeWhoIsOn") : t("plat.incidents.nameWhoIsOn")}</button></span>
                ))}
                {r.partner_ref && <span className="sub"><Pill kind="warn">{t("plat.incidents.partner")}</Pill>{" "}{t("plat.incidents.partnerNote", { ref: r.partner_ref })}</span>}
                {r.safety_impact && <span className="sub"><Pill kind="bad">{t("plat.incidents.safetyImpact")}</Pill>{" "}{r.handoff_note ? t("plat.incidents.handOffRecordedBy", { handoff_by: r.handoff_by, handoff_note: r.handoff_note }) : t("plat.incidents.itCanBeClosed2")}</span>}
                {canAssess && r.status === "open" && r.safety_impact && !r.handoff_note && (handing?.id === r.id ? (
                  <span className="form-row">
                    <input aria-label={t("plat.incidents.handOffForTitle", { title: r.title })} placeholder={t("plat.incidents.whatCoversThisMeanwhile")} maxLength={300}
                      value={handing.note} onChange={(e) => setHanding({ id: r.id, note: e.target.value })} />
                    <button className="btn" disabled={busy || handing.note.trim().length < 3}
                      onClick={() => void run(() => recordHandoff(r.id, handing.note), t("plat.incidents.handOffRecorded"), () => setHanding(null))}>{t("plat.incidents.recordHandOff")}</button>
                    <button className="btn ghost" onClick={() => setHanding(null)}>{t("appts.cancel")}</button>
                  </span>
                ) : (
                  <span><button className="btn" onClick={() => setHanding({ id: r.id, note: "" })}>{t("plat.incidents.recordTheHandOff")}</button></span>
                ))}
                {r.followup_due_on && (r.followup_at ? (
                  <span className="sub">{t("plat.incidents.followupRecordedBy", { by: r.followup_by, note: r.followup_note })}</span>
                ) : (
                  <span className="sub">{r.followup_overdue && <><Pill kind="bad">{t("plat.incidents.followupLate")}</Pill>{" "}</>}{t("plat.incidents.followupDue", { date: r.followup_due_on })}</span>
                ))}
                {canAssess && r.followup_due_on && !r.followup_at && (following?.id === r.id ? (
                  <span>
                    <input aria-label={t("plat.incidents.followupForTitle", { title: r.title })} placeholder={t("plat.incidents.whatWasChecked")} maxLength={600}
                      value={following.note} onChange={(e) => setFollowing({ id: r.id, note: e.target.value })} />
                    <button className="btn" disabled={busy || following.note.trim().length < 10}
                      onClick={() => void run(() => recordFollowup(r.id, following.note), t("plat.incidents.followupRecorded"), () => setFollowing(null))}>{t("plat.incidents.recordFollowup")}</button>
                    <button className="btn ghost" onClick={() => setFollowing(null)}>{t("appts.cancel")}</button>
                  </span>
                ) : (
                  <span><button className="btn" onClick={() => setFollowing({ id: r.id, note: "" })}>{t("plat.incidents.recordFollowup")}</button></span>
                ))}
                <IncidentReportingPanel row={r} canWrite={canWrite} canAssess={canAssess} onChanged={load} />
                {r.status === "open" && r.severity === "unknown" && (
                  <span className="sub">{r.assessment_overdue && <><Pill kind="bad">{t("plat.incidents.assessmentLate")}</Pill>{" "}</>}{t("plat.incidents.itCanBeClosed")}</span>
                )}
                {canAssess && r.status === "open" && r.severity === "unknown" && (assessing?.id === r.id ? (
                  <span className="form-row">
                    <select aria-label={t("plat.incidents.levelForTitle", { title: r.title })} value={assessing.severity}
                      onChange={(e) => setAssessing({ ...assessing, severity: e.target.value })}>
                      {(["sev0", "sev1", "sev2", "sev3"] as const).map((k) => <option key={k} value={k}>{SEVERITY[k].text}: {SEVERITY[k].means}</option>)}
                    </select>
                    <input aria-label={t("plat.incidents.whatYouEvaluatedFor", { title: r.title })} placeholder={t("plat.incidents.whatDidYouEvaluate")} maxLength={300}
                      value={assessing.note} onChange={(e) => setAssessing({ ...assessing, note: e.target.value })} />
                    <button className="btn" disabled={busy || assessing.note.trim().length < 3}
                      onClick={() => void run(() => assessIncident(r.id, assessing.severity, assessing.note), t("plat.incidents.assessmentRecorded"), () => setAssessing(null))}>{t("plat.incidents.recordAssessment")}</button>
                    <button className="btn ghost" onClick={() => setAssessing(null)}>{t("appts.cancel")}</button>
                  </span>
                ) : (
                  <span><button className="btn" onClick={() => setAssessing({ id: r.id, severity: "sev2", note: "" })}>{t("plat.incidents.assessThisIncident")}</button></span>
                ))}
                {canWrite && r.status === "open" && r.severity !== "unknown" && !(r.safety_impact && !r.handoff_note) && (closing?.id === r.id ? (
                  <span className="form-row">
                    <textarea aria-label={t("plat.incidents.howItEnded")} placeholder={t("plat.incidents.howDidItEnd")} rows={2} maxLength={1000}
                      value={closing.note} onChange={(e) => setClosing({ ...closing, note: e.target.value })} />
                    {(r.severity === "sev0" || r.severity === "sev1") && (
                      <textarea aria-label={t("plat.incidents.restorationNotice")} placeholder={t("plat.incidents.whatWereCustomersAnd")} rows={2} maxLength={1000}
                        value={closing.notice} onChange={(e) => setClosing({ ...closing, notice: e.target.value })} />
                    )}
                    <button className="btn" disabled={busy || !closing.note.trim() || ((r.severity === "sev0" || r.severity === "sev1") && closing.notice.trim().length < 10)}
                      onClick={() => void run(() => resolveIncident(r.id, closing.note, closing.notice), t("plat.incidents.incidentClosed"), () => setClosing(null))}>{t("plat.incidents.closeIt")}</button>
                    <button className="btn ghost" onClick={() => setClosing(null)}>{t("appts.cancel")}</button>
                  </span>
                ) : (
                  <span><button className="btn ghost" onClick={() => setClosing({ id: r.id, note: "", notice: "" })}>{t("plat.incidents.closeThisIncident")}</button></span>
                ))}
              </div>
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
