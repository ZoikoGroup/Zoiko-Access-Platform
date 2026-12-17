import { useState } from "react";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { decideMatch, getMatches, mergeMatch, unmergeMatch } from "../api";
import type { MatchCase, MatchFactor, MatchesData, MatchState, MergeInfo } from "../consoleTypes";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill, type PillKind } from "../ui";
import { CrossMatches } from "./CrossMatches";

const STATE: Record<MatchState, { textKey: MessageKey; kind: PillKind }> = {
  possible_match: { textKey: "ops.matches.statePossible", kind: "warn" },
  matched_pending_auth: { textKey: "ops.matches.statePendingAuth", kind: "warn" },
  linked: { textKey: "ops.matches.stateLinked", kind: "info" },
  split_review: { textKey: "ops.matches.stateSplit", kind: "warn" },
  closed_not_same: { textKey: "ops.matches.stateClosedNotSame", kind: "ok" },
};

const FACTOR: Record<MatchFactor, MessageKey> = {
  same: "ops.matches.factorSame", close: "ops.matches.factorClose", transposed: "ops.matches.factorTransposed",
  differ: "ops.matches.factorDiffer", missing: "ops.matches.factorMissing",
};

const FLAG: Record<string, MessageKey> = {
  twin: "ops.matches.flagTwin",
  same_name_and_birth: "ops.matches.flagSameNameBirth",
  transposition: "ops.matches.flagTransposition",
  name_change: "ops.matches.flagNameChange",
  shared_phone: "ops.matches.flagSharedPhone",
};

const ACTION: Record<string, MessageKey> = {
  opened: "ops.matches.actOpened", request_recheck: "ops.matches.actRecheck",
  confirm_same: "ops.matches.actConfirmSame", mark_not_same: "ops.matches.actNotSame",
  split: "ops.matches.actSplit", merge: "ops.matches.actMerge", unmerge: "ops.matches.actUnmerge",
  reopened: "ops.matches.actReopened",
};

const NOTES: [string, MessageKey][] = [
  ["", "ops.matches.noteNone"], ["same_details", "ops.matches.noteSame"],
  ["different_people", "ops.matches.noteDiff"], ["twins", "ops.matches.noteTwins"],
  ["data_entry_error", "ops.matches.noteMistake"], ["other", "ops.matches.noteOther"],
];

function summary(lead: string, m: MergeInfo): string {
  const parts = [lead, t(m.moved === 1 ? "ops.matches.movedItemsOne" : "ops.matches.movedItemsMany", { count: m.moved })];
  if (m.left_behind > 0) parts.push(t("ops.matches.leftBehind", { count: m.left_behind }));
  if (m.not_moved > 0) parts.push(t(m.not_moved === 1 ? "ops.matches.notMovedOne" : "ops.matches.notMovedMany", { count: m.not_moved }));
  if (m.access_not_carried > 0) parts.push(t(m.access_not_carried === 1 ? "ops.matches.accessNotCarriedOne" : "ops.matches.accessNotCarriedMany", { count: m.access_not_carried }));
  return parts.join(" ");
}

const when = (iso: string) => formatWhen(iso);
const KINDS: Record<string, MessageKey> = {
  "scheduling.Booking": "ops.matches.kindBooking", "messaging.Thread": "ops.matches.kindMessages",
  "coverage.Coverage": "ops.matches.kindCoverage", "referral.Referral": "ops.matches.kindReferral",
  "waitlist.WaitEntry": "ops.matches.kindWaiting", "clinicalnote.ClinicalNote": "ops.matches.kindNotes",
  "clinicalref.ClinicalReference": "ops.matches.kindReferences",
  "medication.Prescription": "ops.matches.kindPrescriptions", "careplan.CarePlan": "ops.matches.kindCarePlans",
  "exchange.ExchangeRequest": "ops.matches.kindExchange", "claim.Claim": "ops.matches.kindClaims",
  "billing.Invoice": "ops.matches.kindBills",
};
const isOpen = (c: MatchCase) => c.state === "possible_match" || c.state === "matched_pending_auth" || c.state === "split_review";

export function Matches() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getMatches, 15_000, version);
  return (
    <>
      <Gate result={result}>{(d) => <View data={d} onChanged={() => setVersion((v) => v + 1)} />}</Gate>
      <div className="grid"><CrossMatches /></div>
    </>
  );
}

function View({ data, onChanged }: { data: MatchesData; onChanged: () => void }) {
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const open = data.cases.filter(isOpen);
  const settled = data.cases.filter((c) => !isOpen(c));

  async function run(id: string, action: string, reason: string, success: string) {
    setBusy(id); setError(""); setNote("");
    try { await decideMatch(id, action, reason); setNote(success); onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }

  async function combine(id: string, primary: string) {
    setBusy(id); setError(""); setNote("");
    try { const done = await mergeMatch(id, primary); setNote(summary(t("ops.matches.mergedLead"), done.merge)); onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }

  async function undo(id: string) {
    setBusy(id); setError(""); setNote("");
    try { await unmergeMatch(id); setNote(t("ops.matches.unmergedDone")); onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }

  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.matches")}</h1>
        <p>{t("ops.matches.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
      {!data.can_decide && <div className="notice" role="status">{t("ops.matches.readOnly")}</div>}
      <div className="grid">
        <Card title={t("ops.matches.needsDecisionTitle", { count: open.length })} sub={t("ops.matches.needsDecisionSub")}>
          {open.length === 0 ? <div className="empty">{t("ops.matches.noPending")}</div>
            : open.map((c) => <Case key={c.public_id} c={c} canDecide={data.can_decide} canAuthorize={data.can_authorize !== false} busy={busy === c.public_id} run={run} combine={combine} undo={undo} />)}
        </Card>
        <Card title={t("ops.matches.settledTitle", { count: settled.length })} sub={t("ops.matches.settledSub")}>
          {settled.length === 0 ? <div className="empty">{t("ops.matches.noSettled")}</div>
            : settled.map((c) => <Case key={c.public_id} c={c} canDecide={data.can_decide} canAuthorize={data.can_authorize !== false} busy={busy === c.public_id} run={run} combine={combine} undo={undo} />)}
        </Card>
      </div>
    </>
  );
}

function Case({ c, canDecide, canAuthorize, busy, run, combine, undo }: {
  c: MatchCase; canDecide: boolean; canAuthorize: boolean; busy: boolean;
  run: (id: string, action: string, reason: string, success: string) => Promise<void>;
  combine: (id: string, primary: string) => Promise<void>;
  undo: (id: string) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [asking, setAsking] = useState<"" | "same" | "not_same" | "split" | "merge" | "undo">("");
  const [survivor, setSurvivor] = useState("");
  const [history, setHistory] = useState(false);
  const merged = c.merge !== null && c.merge.state === "merged";
  const s = merged ? { textKey: "ops.matches.mergedPill" as MessageKey, kind: "ok" as PillKind } : STATE[c.state];
  const label = t("ops.matches.caseLabel", { ref: c.ref_no });
  const pending = c.state === "matched_pending_auth";
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{c.ref_no} <Pill kind={s.kind}>{t(s.textKey)}</Pill>{" "}
          <Pill kind={c.confidence === "high" ? "bad" : "info"}>{c.confidence === "high" ? t("ops.matches.highSim") : t("ops.matches.medSim")}</Pill>
          {c.critical && <>{" "}<Pill kind="bad">{t("ops.matches.criticalPill")}</Pill></>}</b>
        <small>{t("ops.matches.openedAt", { at: when(c.created_at) })}{c.recheck_requested && t("ops.matches.recheckAsked")}</small>
        {merged && c.merge && <small>{summary(t("ops.matches.mergedShort"), c.merge)}</small>}
        {c.repair?.checked_at && <small>{t("ops.matches.repairCheckedBy", { who: c.repair.checked_by, at: when(c.repair.checked_at) })}</small>}
      </div>
      {c.repair && !c.repair.checked_at && (
        <div className="notice" role="status">
          {t("ops.matches.repairLead", { ref: c.repair.kept })}
          <ul>{Object.entries(c.repair.added).map(([kind, count]) => (
            <li key={kind}>{t("ops.matches.repairLine", { kind: t(KINDS[kind] ?? "ops.matches.kindOther"), count })}</li>
          ))}</ul>
          {canDecide && (
            <button className="btn" disabled={busy} onClick={() => void run(c.public_id, "records_checked", "", t("ops.matches.repairSaved"))}>
              {t("ops.matches.repairDone")}<span className="sr-only">{t("ops.matches.srParen", { label })}</span></button>
          )}
        </div>
      )}
      <div className="table-wrap">
        <table>
          <caption className="sr-only">{t("ops.matches.compareCaption", { label })}</caption>
          <thead><tr><th>{t("ops.matches.colDetail")}</th><th>{t("ops.matches.colCompare")}</th></tr></thead>
          <tbody>
            <tr><td>{t("ops.matches.detailName")}</td><td>{t(FACTOR[c.factors.name])}</td></tr>
            <tr><td>{t("ops.matches.detailBirthDate")}</td><td>{t(FACTOR[c.factors.birth_date])}</td></tr>
            <tr><td>{t("ops.matches.detailPhone")}</td><td>{t(FACTOR[c.factors.phone])}</td></tr>
          </tbody>
        </table>
      </div>
      <div className="sub">
        {c.people.map((p, i) => (
          <div key={p.id}>{t("ops.matches.recordLine", {
            letter: i === 0 ? "A" : "B",
            initials: p.initials || t("ops.matches.noName"),
            year: p.birth_year || t("ops.family.unknown"),
            phone: p.phone_end ? t("ops.matches.phoneEnds", { end: p.phone_end }) : "",
            clinic: p.at_this_clinic ? "" : t("ops.matches.otherClinic"),
          })}</div>
        ))}
        {c.flags.length > 0 && <ul>{c.flags.map((f) => <li key={f}>{FLAG[f] ? t(FLAG[f]) : f}</li>)}</ul>}
      </div>
      {pending && (
        <div className="notice" role="status">
          {c.you_agreed_first
            ? t("ops.matches.youAgreedFirst")
            : t("ops.matches.otherAgreedFirst", { who: c.first_reviewer || t("ops.matches.aColleague") })}
          {!c.you_agreed_first && !canAuthorize && <> {t("ops.matches.needsAuthorizer")}</>}
        </div>
      )}
      {canDecide && (isOpen(c) || c.state === "linked") && (
        <div className="form-row">
          {asking === "" ? (
            <>
              {isOpen(c) && !c.recheck_requested && (
                <button className="btn ghost" disabled={busy} onClick={() => void run(c.public_id, "request_recheck", "", t("ops.matches.recheckAskedMsg"))}>
                  {t("ops.matches.askRecheck")}<span className="sr-only">{t("ops.matches.srOf", { label })}</span></button>
              )}
              {isOpen(c) && !(pending && (c.you_agreed_first || !canAuthorize)) && (
                <button className="btn" disabled={busy} onClick={() => setAsking("same")}>{t("ops.matches.samePerson")}<span className="sr-only">{t("ops.matches.srParen", { label })}</span></button>
              )}
              {isOpen(c) && (
                <button className="btn" disabled={busy} onClick={() => setAsking("not_same")}>{t("ops.matches.differentPeople")}<span className="sr-only">{t("ops.matches.srParen", { label })}</span></button>
              )}
              {c.state === "linked" && !merged && (
                <button className="btn" disabled={busy} onClick={() => { setSurvivor(""); setAsking("merge"); }}>{t("ops.matches.mergeTwo")}<span className="sr-only">{t("ops.matches.srParen", { label })}</span></button>
              )}
              {merged && (
                <button className="btn ghost" disabled={busy} onClick={() => setAsking("undo")}>{t("ops.matches.undoMerge")}<span className="sr-only">{t("ops.matches.srParen", { label })}</span></button>
              )}
              {c.state === "linked" && !merged && (
                <button className="btn ghost" disabled={busy} onClick={() => setAsking("split")}>{t("ops.matches.sendLinkBack")}<span className="sr-only">{t("ops.matches.srParen", { label })}</span></button>
              )}
            </>
          ) : (
            <div className="notice" role="group" aria-label={t("ops.matches.confirmAria", { label })}>
              {asking === "same" && (c.critical && !pending
                ? t("ops.matches.promptSameCritical")
                : t("ops.matches.promptSame"))}
              {asking === "not_same" && t("ops.matches.promptNotSame")}
              {asking === "split" && t("ops.matches.promptSplit")}
              {asking === "merge" && t("ops.matches.promptMerge")}
              {asking === "undo" && t("ops.matches.promptUndo")}
              {asking === "merge" && (
                <div className="form-row">
                  <select aria-label={t("ops.matches.whichSurvivesAria")} value={survivor} onChange={(e) => setSurvivor(e.target.value)}>
                    <option value="">{t("ops.matches.olderSurvives")}</option>
                    {c.people.map((p, i) => <option key={p.id} value={p.id}>{t("ops.matches.recordSurvives", { letter: i === 0 ? "A" : "B", initials: p.initials || t("ops.matches.noName"), year: p.birth_year || t("ops.family.unknown") })}</option>)}
                  </select>
                  <button className="btn" disabled={busy} onClick={() => { setAsking(""); void combine(c.public_id, survivor); }}>{t("ops.matches.yesMerge")}</button>
                  <button className="btn ghost" onClick={() => setAsking("")}>{t("ops.services.cancel")}</button>
                </div>
              )}
              {asking === "undo" && (
                <div className="form-row">
                  <button className="btn" disabled={busy} onClick={() => { setAsking(""); void undo(c.public_id); }}>{t("ops.matches.yesUndo")}</button>
                  <button className="btn ghost" onClick={() => setAsking("")}>{t("ops.services.cancel")}</button>
                </div>
              )}
              {asking !== "merge" && asking !== "undo" && <div className="form-row">
                <select aria-label={t("ops.services.reasonLabel")} value={reason} onChange={(e) => setReason(e.target.value)}>
                  {NOTES.map(([v, key]) => <option key={v} value={v}>{t(key)}</option>)}
                </select>
                <button className="btn" disabled={busy} onClick={() => {
                  const action = asking === "same" ? "confirm_same" : asking === "not_same" ? "mark_not_same" : "split";
                  setAsking("");
                  void run(c.public_id, action, reason, t("ops.matches.decisionRecorded"));
                }}>{t("ops.matches.yesRecord")}</button>
                <button className="btn ghost" onClick={() => setAsking("")}>{t("ops.services.cancel")}</button>
              </div>}
            </div>
          )}
        </div>
      )}
      <div className="form-row">
        <button className="btn ghost" aria-expanded={history} onClick={() => setHistory((h) => !h)}>
          {history ? t("ops.appts.hideHistory") : t("ops.matches.showHistory")}<span className="sr-only">{t("ops.matches.srOf", { label })}</span></button>
      </div>
      {history && (
        <div className="sub">
          <b>{c.chain_ok ? t("ops.matches.historyOk") : t("ops.matches.historyBad")}</b>
          <ol>{c.history.map((h) => {
            const noteMatch = NOTES.find(([v]) => v === h.note)?.[1];
            return (
              <li key={h.seq}>{t("ops.matches.historyItem", {
                when: when(h.occurred_at),
                action: ACTION[h.action] ? t(ACTION[h.action]) : h.action,
                by: h.by,
                note: h.note ? ` (${noteMatch ? t(noteMatch) : h.note})` : "",
              })}</li>
            );
          })}</ol>
        </div>
      )}
    </div>
  );
}
