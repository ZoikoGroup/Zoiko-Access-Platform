import { useCallback, useEffect, useState } from "react";
import type { MessageKey } from "@shared/locales/en";
import { ApiError, acknowledgeIncident, addIncident, addShift, assessIncident, assignIncident, checkHandoff, endShift, flagSafety, getIncidentLog, getOverview, setAffected, getIncidentTimeline, getOnCallStaff, getRota, recordFollowup, recordHandoff, resolveIncident, type HandoffControl, type IncidentRow, type IncidentsAtOnce, type OnCallPerson, type OnCallRota, type TimelineEntry } from "../api";
import { Card, Pill } from "../ui";
import { IncidentReportingPanel, ReportingLimitsCard } from "./IncidentReporting";
import { Requalifications } from "./Requalifications";
import type { TenantRow } from "../types";

/** G-10 (DEV-889): which customers and partners a serious incident affects. When it closes, their
 *  administrators are emailed that the service is restored. */
function AffectedPicker({ row, tenants, onSave }: { row: IncidentRow; tenants: TenantRow[]; onSave: (affected: string[]) => void }) {
  const [everyone, setEveryone] = useState((row.affected ?? []).includes("*"));
  const [chosen, setChosen] = useState<string[]>((row.affected ?? []).filter((a) => a !== "*"));
  const others = tenants.filter((x) => x.type !== "platform");
  return (
    <span className="form-row" style={{ alignSelf: "stretch", flexWrap: "wrap" }}>
      <label><input type="checkbox" checked={everyone} onChange={(e) => setEveryone(e.target.checked)} /> {t("plat.incidents.affectsEveryone")}</label>
      {!everyone && others.map((x) => (
        <label key={x.id}><input type="checkbox" checked={chosen.includes(x.id)}
          onChange={(e) => setChosen((now) => e.target.checked ? [...now, x.id] : now.filter((v) => v !== x.id))} /> {x.name}</label>
      ))}
      <button className="btn ghost" disabled={!everyone && chosen.length === 0}
        onClick={() => onSave(everyone ? ["*"] : chosen)}>{t("plat.incidents.saveAffected")}</button>
    </span>
  );
}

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

const STEP = translated({
  recorded: "plat.incidents.stepRecorded", assigned: "plat.incidents.stepAssigned", acknowledged: "plat.incidents.stepAcknowledged",
  escalated: "plat.incidents.stepEscalated", escalated_all: "plat.incidents.stepEscalatedAll", assessed: "plat.incidents.stepAssessed",
  safety_flagged: "plat.incidents.stepSafetyFlagged", handoff: "plat.incidents.stepHandoff",
  handoff_checked: "plat.incidents.stepHandoffChecked", handoff_refused: "plat.incidents.stepHandoffRefused",
  handoff_replaced: "plat.incidents.stepHandoffReplaced",
  resolved: "plat.incidents.stepResolved",
} as const);

// One fact or control per line: the rows hold too much to run on.
const STACK = { display: "flex", flexDirection: "column", alignItems: "flex-start", gap: 8, minWidth: 0 } as const;

const EMPTY_SHIFT = { owner: "", deputy: "", from: "", until: "" };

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
  const [handing, setHanding] = useState<{ id: string; note: string; evidence: string; control: string } | null>(null);
  const [controls, setControls] = useState<HandoffControl[]>([]);
  const [tenants, setTenants] = useState<TenantRow[]>([]);
  const [picking, setPicking] = useState("");
  const [checking, setChecking] = useState<{ id: string; note: string } | null>(null);
  const [rota, setRota] = useState<OnCallRota | null>(null);
  const [shift, setShift] = useState(EMPTY_SHIFT);
  const [following, setFollowing] = useState<{ id: string; note: string } | null>(null);

  const load = useCallback(async () => {
    try { const log = await getIncidentLog(); setRows(log.incidents); setTogether(log.at_once); setControls(log.controls ?? []); setError(""); }
    catch (e) { setError(friendly(e)); setRows([]); }
    try { setRota(await getRota()); } catch { setRota(null); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { getOnCallStaff().then(setStaff).catch(() => setStaff([])); }, []);
  useEffect(() => { getOverview().then((o) => setTenants(o.tenants)).catch(() => setTenants([])); }, []);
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
      {rota && (
        <Card title={t("plat.incidents.onCallRota")} sub={t("plat.incidents.rotaExplains")}>
          {!rota.covered_now && <div className="error" role="status">{t("plat.incidents.nobodyOnCallNow")}</div>}
          {rota.shifts.map((s) => (
            <div key={s.id} className="appt">
              <div className="info" style={STACK}>
                <b>{t("plat.incidents.onCall", { owner: s.owner, deputy: s.deputy })}</b>
                <span className="sub">{t("plat.incidents.shiftFromUntil", { from: formatWhen(s.starts_at), until: formatWhen(s.ends_at) })}</span>
                {canWrite && <span><button className="btn ghost" disabled={busy} onClick={() => void run(() => endShift(s.id), t("plat.incidents.shiftEnded"))}>{t("plat.incidents.endShift")}</button></span>}
              </div>
            </div>
          ))}
          {canWrite && (
            <form className="form-row" onSubmit={(e) => {
              e.preventDefault();
              const iso = (v: string) => (v ? new Date(v).toISOString() : "");
              void run(() => addShift({ owner: shift.owner, deputy: shift.deputy, starts_at: iso(shift.from), ends_at: iso(shift.until) }),
                t("plat.incidents.shiftAdded"), () => setShift(EMPTY_SHIFT));
            }}>
              <label>{t("plat.incidents.shiftOwner")}<select value={shift.owner} onChange={(e) => setShift({ ...shift, owner: e.target.value })}>
                  <option value="">{t("plat.incidents.owner")}</option>{staff.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </label>
              <label>{t("plat.incidents.shiftDeputy")}<select value={shift.deputy} onChange={(e) => setShift({ ...shift, deputy: e.target.value })}>
                  <option value="">{t("plat.incidents.deputy")}</option>{staff.filter((p) => p.id !== shift.owner).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </label>
              <label>{t("plat.incidents.shiftFrom")}<input type="datetime-local" value={shift.from} onChange={(e) => setShift({ ...shift, from: e.target.value })} />
              </label>
              <label>{t("plat.incidents.shiftUntil")}<input type="datetime-local" value={shift.until} onChange={(e) => setShift({ ...shift, until: e.target.value })} required />
              </label>
              <button className="btn" type="submit" disabled={busy || !shift.owner || !shift.deputy || !shift.until}>{t("plat.incidents.addShift")}</button>
            </form>
          )}
        </Card>
      )}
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
              <div className="info" style={STACK}>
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
                  {r.status === "open" && r.all_paged_at && !r.acknowledged_at && <><Pill kind="bad">{t("plat.incidents.raisedToEveryone")}</Pill>{" "}</>}
                  {r.owner ? <>{r.deputy ? t("plat.incidents.onCall", { owner: r.owner, deputy: r.deputy }) : t("plat.incidents.onCallNoDeputy", { owner: r.owner })}{" "}
                    {r.acknowledged_at ? <Pill kind="ok">{t("plat.incidents.ackPill")}</Pill> : r.escalated_at ? <Pill kind="bad">{t("plat.incidents.escalatedToTheDeputy")}</Pill> : <Pill kind="warn">{t("plat.incidents.notYetAcknowledged")}</Pill>}</>
                    : r.status === "open" ? t("plat.incidents.nobodyIsOnCall") : ""}
                  {" "}<button className="btn ghost" onClick={() => void toggleTimeline(r.id)}>{shown?.id === r.id ? t("plat.incidents.hideTimeline") : t("plat.incidents.timeline")}</button>
                </span>
                {shown?.id === r.id && (
                  <ol className="sub">{shown.entries.map((e, i) => <li key={i}>{t("plat.incidents.timelineLine", { when: formatWhen(e.at), step: STEP[e.kind as keyof typeof STEP] ?? e.kind, who: e.by })}{e.note && ` (${e.note})`}</li>)}</ol>
                )}
                {r.joint && <span className="sub"><Pill kind="bad">{t("plat.incidents.joint")}</Pill>{" "}{r.co_acknowledged_at ? t("plat.incidents.bothHaveIt", { who: r.co_acknowledged_by }) : t("plat.incidents.jointNote")}</span>}
                {r.status === "open" && r.joint && r.acknowledged_at && !r.co_acknowledged_at && (
                  <span><button className="btn" disabled={busy} onClick={() => void run(() => acknowledgeIncident(r.id), t("plat.incidents.acknowledged"))}>{t("plat.incidents.iHaveItToo")}</button></span>
                )}
                {r.status === "open" && r.owner && !r.acknowledged_at && (
                  <span><button className="btn" disabled={busy} onClick={() => void run(() => acknowledgeIncident(r.id), t("plat.incidents.acknowledged"))}>{t("plat.incidents.iHaveIt")}</button></span>
                )}
                {canWrite && r.status === "open" && (assigning?.id === r.id ? (
                  <span className="form-row" style={{ alignSelf: "stretch" }}>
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
                {r.handoff_evidence && <span className="sub">{t("plat.incidents.evidenceIs", { evidence: r.handoff_evidence })}</span>}
                {r.handoff_control && <span className="sub">{t("plat.incidents.restsOnControl", { control: controls.find((c) => c.id === r.handoff_control)?.control_no ?? t("plat.incidents.controlNoLongerVerified") })}</span>}
                {r.handoff_checked_by && <span className="sub">{t("plat.incidents.checkedBy", { who: r.handoff_checked_by })}</span>}
                {r.status === "open" && !r.safety_impact && (canWrite || canAssess) && (
                  <span><button className="btn ghost" disabled={busy} onClick={() => void run(() => flagSafety(r.id), t("plat.incidents.markedSafety"))}>{t("plat.incidents.markSafety")}</button></span>
                )}
                {r.status === "open" && r.handoff_note && !r.handoff_checked_at && (!(canWrite || canAssess) || r.handoff_by_ref === rota?.me
                  ? <span className="sub">{t("plat.incidents.waitingForSecondPerson")}</span>
                  : checking?.id === r.id ? (
                    <span className="form-row" style={{ alignSelf: "stretch" }}>
                      <input aria-label={t("plat.incidents.checkForTitle", { title: r.title })} placeholder={t("plat.incidents.whatDidYouFind")} maxLength={300}
                        value={checking.note} onChange={(e) => setChecking({ id: r.id, note: e.target.value })} />
                      <button className="btn" disabled={busy || checking.note.trim().length < 3}
                        onClick={() => void run(() => checkHandoff(r.id, true, checking.note), t("plat.incidents.handOffChecked"), () => setChecking(null))}>{t("plat.incidents.itIsInPlace")}</button>
                      <button className="btn ghost" disabled={busy || checking.note.trim().length < 3}
                        onClick={() => void run(() => checkHandoff(r.id, false, checking.note), t("plat.incidents.handOffRefused"), () => setChecking(null))}>{t("plat.incidents.itIsNotInPlace")}</button>
                      <button className="btn ghost" onClick={() => setChecking(null)}>{t("appts.cancel")}</button>
                    </span>
                  ) : (
                    <span><button className="btn" onClick={() => setChecking({ id: r.id, note: "" })}>{t("plat.incidents.checkTheHandOff")}</button></span>
                  ))}
                {canAssess && r.status === "open" && r.safety_impact && (!r.handoff_note || !controls.some((c) => c.id === r.handoff_control)) && (handing?.id === r.id ? (
                  <span className="form-row" style={{ alignSelf: "stretch" }}>
                    <input aria-label={t("plat.incidents.handOffForTitle", { title: r.title })} placeholder={t("plat.incidents.whatCoversThisMeanwhile")} maxLength={300}
                      value={handing.note} onChange={(e) => setHanding({ ...handing, note: e.target.value })} />
                    <input aria-label={t("plat.incidents.evidenceForTitle", { title: r.title })} placeholder={t("plat.incidents.whatShowsIt")} maxLength={300}
                      value={handing.evidence} onChange={(e) => setHanding({ ...handing, evidence: e.target.value })} />
                    <select aria-label={t("plat.incidents.controlForTitle", { title: r.title })} value={handing.control}
                      onChange={(e) => setHanding({ ...handing, control: e.target.value })}>
                      <option value="">{controls.length ? t("plat.incidents.chooseControl") : t("plat.incidents.noVerifiedControl")}</option>
                      {controls.map((c) => <option key={c.id} value={c.id}>{c.control_no} · {c.hazard_title}: {c.description}</option>)}
                    </select>
                    <button className="btn" disabled={busy || handing.note.trim().length < 3 || handing.evidence.trim().length < 3 || !handing.control}
                      onClick={() => void run(() => recordHandoff(r.id, handing.note, handing.evidence, handing.control), t("plat.incidents.handOffRecorded"), () => setHanding(null))}>{t("plat.incidents.recordHandOff")}</button>
                    <button className="btn ghost" onClick={() => setHanding(null)}>{t("appts.cancel")}</button>
                  </span>
                ) : (
                  <span><button className="btn" onClick={() => setHanding({ id: r.id, note: "", evidence: "", control: "" })}>{t("plat.incidents.recordTheHandOff")}</button></span>
                ))}
                {(r.severity === "sev0" || r.severity === "sev1") && (
                  <span className="sub">
                    {(r.affected ?? []).length === 0 ? <Pill kind="warn">{t("plat.incidents.affectedNotSet")}</Pill>
                      : (r.affected ?? []).includes("*") ? t("plat.incidents.affectsAll")
                        : t("plat.incidents.affectsSome", { n: (r.affected ?? []).length })}
                    {r.restoration_sent_at && ` ${t("plat.incidents.restorationSent", { orgs: r.restoration_organizations ?? 0, addresses: r.restoration_addresses ?? 0 })}`}
                  </span>
                )}
                {(canWrite || canAssess) && r.status === "open" && (r.severity === "sev0" || r.severity === "sev1") && (picking === r.id ? (
                  <AffectedPicker row={r} tenants={tenants} onSave={(affected) => void run(() => setAffected(r.id, affected), t("plat.incidents.affectedSaved"), () => setPicking(""))} />
                ) : (
                  <span><button className="btn ghost" onClick={() => setPicking(r.id)}>{t("plat.incidents.chooseAffected")}</button></span>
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
                  <span className="form-row" style={{ alignSelf: "stretch" }}>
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
                {canWrite && r.status === "open" && r.severity !== "unknown" && !(r.safety_impact && !r.handoff_checked_at) && (closing?.id === r.id ? (
                  <span className="form-row" style={{ alignSelf: "stretch" }}>
                    <textarea aria-label={t("plat.incidents.howItEnded")} placeholder={t("plat.incidents.howDidItEnd")} rows={2} maxLength={1000}
                      value={closing.note} onChange={(e) => setClosing({ ...closing, note: e.target.value })} />
                    {(r.severity === "sev0" || r.severity === "sev1") && (
                      <textarea aria-label={t("plat.incidents.restorationNotice")} placeholder={t("plat.incidents.whatWereCustomersAnd")} rows={2} maxLength={1000}
                        value={closing.notice} onChange={(e) => setClosing({ ...closing, notice: e.target.value })} />
                    )}
                    {(r.severity === "sev0" || r.severity === "sev1") && (
                      <small>{t("plat.incidents.closingSendsNotice")}</small>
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
      <Requalifications canAssess={canAssess} incidents={rows ?? []} />
    </>
  );
}
