import { useCallback, useEffect, useState } from "react";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { BookingHistory } from "@shared/BookingHistory";
import { CLOSED_DAYS, claimWork, getResultHandoffs, getWorkHistory, handOnResult, listWork, partnerTold, releaseWork, sendCancel, type Staff } from "../api";
import { ResultHandoffPanel } from "@shared/ResultHandoff";
import type { WorkItem } from "../types";
import type { PageId } from "../nav";
import { Card, Pill, Table } from "../ui";
import { NoStaff } from "./Appointments";
import { ContactTaskPanel } from "../ContactTaskPanel";

// A "contact this patient another way" task (TC39) is done here, in its own panel, so it has no page.
const WHERE: Partial<Record<WorkItem["kind"], { page: PageId; textKey: MessageKey }>> = {
  confirm_booking: { page: "appointments", textKey: "ops.dash.openAppointments" },
  decide_referral: { page: "referrals", textKey: "ops.work.openReferrals" },
  answer_message: { page: "messages", textKey: "ops.work.openMessages" },
  answer_data_request: { page: "rights", textKey: "ops.work.openDataRequests" },
  settle_partner_op: { page: "partner-systems", textKey: "ops.work.openPartnerSystems" },
  tell_cancelled: { page: "partner-systems", textKey: "ops.work.openPartnerSystems" },
};

// On a narrow screen the table scrolls; a button's words never break into letters.
const NOWRAP = { whiteSpace: "nowrap" } as const;

/** The work, and for "cancel it in the booking system" which appointment (never whose). */
function workName(item: WorkItem) {
  const a = item.appointment;
  if (!a) return item.label;
  return (
    <span>
      {item.label}<br />
      <small>{t("ops.work.cancelledAppointment", { service: a.service, when: a.when.replace("T", " ").slice(0, 16), zone: a.zone })}</small>
      {a.partner_ref && <><br /><small>{t("ops.work.systemRef", { ref: a.partner_ref })}</small></>}
      {a.cancel_state && <><br /><small>{t(a.cancel_state === "rejected" || a.cancel_state === "dead" ? "ops.work.cancelRefused" : "ops.work.cancelSent", { state: a.cancel_state })}</small></>}
    </span>
  );
}

/** "overdue by 3 h" / "due in 20 min": the time left against the clinic's response target. */
function dueText(item: WorkItem): string {
  const minutes = Math.round((new Date(item.due_at).getTime() - Date.now()) / 60_000);
  const span = Math.abs(minutes);
  const text = span < 60
    ? t("ops.work.spanMin", { n: Math.max(span, 1) })
    : span < 48 * 60
      ? t("ops.work.spanHours", { n: Math.round(span / 60) })
      : t("ops.work.spanDays", { n: Math.round(span / 1440) });
  return minutes < 0 ? t("ops.work.overdueBy", { span: text }) : t("ops.work.dueIn", { span: text });
}

/** The clinic's open work: what still has to be done, who has taken it, and what is overdue. The
 *  list opens and closes by itself as bookings, referrals and messages are handled. */
export function WorkQueue({ staff, onGo }: { staff: Staff | null; onGo: (page: PageId) => void }) {
  const [filter, setFilter] = useState<"" | "mine" | "unassigned" | "closed">("");
  const [data, setData] = useState<{ me: string; items: WorkItem[] } | null>(null);
  const [busy, setBusy] = useState("");
  const [historyFor, setHistoryFor] = useState("");            // the item whose steps are shown
  const loadHistory = useCallback(() => getWorkHistory(historyFor), [historyFor]);
  const [contactFor, setContactFor] = useState("");            // the contact task being recorded
  const [followUpFor, setFollowUpFor] = useState("");          // a result follow-up to hand on (DEV-615)
  const loadFollowUp = useCallback(() => getResultHandoffs(followUpFor), [followUpFor]);
  const offerFollowUp = useCallback((b: { to: string; fallback: string; note: string }) => handOnResult(followUpFor, b), [followUpFor]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!staff) return;
    try { setData(await listWork(filter)); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.work.couldNotLoad")); }
  }, [staff, filter]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);

  async function act(id: string, run: (id: string) => Promise<unknown>) {
    setBusy(id); setError("");
    try { await run(id); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.work.actFailed")); await load(); }
    finally { setBusy(""); }
  }

  if (!staff) return <NoStaff />;
  const items = data?.items ?? [];
  const closedView = filter === "closed";
  const late = closedView ? 0 : items.filter((i) => i.overdue).length;
  return (
    <>
      <div className="hero">
        <div>
          <h1>{t("ops.nav.workflows")}</h1>
          <p>{closedView ? t("ops.work.closedLead", { org: staff.organizationName }) : t("ops.work.openLead", { org: staff.organizationName })} {late > 0 && <b>{t("ops.work.overdueCount", { count: late })}</b>}</p>
        </div>
        <span className="spacer" />
        <label className="chip">{t("ops.appts.show")}
          <select value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)} aria-label={t("ops.work.filterAria")}>
            <option value="">{t("ops.work.everything")}</option>
            <option value="mine">{t("ops.work.takenByMe")}</option>
            <option value="unassigned">{t("ops.work.notTakenYet")}</option>
            <option value="closed">{t("ops.work.closedLastDays", { days: CLOSED_DAYS })}</option>
          </select>
        </label>
      </div>
      {error && <div className="error">{error}</div>}
      <div className="grid">
        <Card
          title={closedView
            ? t(items.length === 1 ? "ops.work.closedTitleOne" : "ops.work.closedTitleMany", { count: items.length, days: CLOSED_DAYS })
            : t(items.length === 1 ? "ops.work.openTitleOne" : "ops.work.openTitleMany", { count: items.length })}
          sub={closedView ? t("ops.work.closedSub") : t("ops.work.openSub")}>
          {data === null ? <div className="empty">{t("common.loading")}</div> : closedView ? (
            <Table headers={[t("ops.work.colWork"), t("ops.work.colClosed"), t("ops.work.colResult"), t("ops.services.colActions")]} empty={t("ops.work.closedEmpty", { days: CLOSED_DAYS })}
              rows={items.map((i) => [
                i.label,
                i.closed_at ? formatWhen(i.closed_at) : "",
                <Pill key="r" kind={i.status === "done" ? "ok" : "info"}>{i.status === "done" ? t("ops.work.done") : t("ops.work.noLongerNeeded")}</Pill>,
                <span key="a">
                  <button className="btn ghost" onClick={() => setHistoryFor(historyFor === i.id ? "" : i.id)}>{historyFor === i.id ? t("ops.appts.hideHistory") : t("ops.appts.history")}</button>
                </span>,
              ])} />
          ) : (
            <Table headers={[t("ops.work.colWork"), t("ops.work.colDue"), t("ops.work.colTakenBy"), t("ops.services.colActions")]} empty={t("ops.work.openEmpty")}
              rows={items.map((i) => [
                <span key="w">{workName(i)}</span>,
                i.overdue ? <Pill key="d" kind="bad">{dueText(i)}</Pill> : dueText(i),
                i.assigned_to ? (i.assigned_to === data.me ? <Pill key="m" kind="info">{t("ops.work.youPill")}</Pill> : i.assigned_to_name || t("ops.work.aColleague")) : <Pill key="u" kind="warn">{t("ops.work.notTaken")}</Pill>,
                <span key="a">
                  {i.assigned_to === "" && <button className="btn" style={NOWRAP} disabled={busy === i.id} onClick={() => void act(i.id, claimWork)}>{t("ops.work.takeIt")}</button>}
                  {i.assigned_to === data.me && <button className="btn ghost" style={NOWRAP} disabled={busy === i.id} onClick={() => void act(i.id, releaseWork)}>{t("ops.work.giveBack")}</button>}{" "}
                  {i.kind === "tell_cancelled" && !i.appointment?.cancel_state && <><button className="btn" style={NOWRAP} disabled={busy === i.id} onClick={() => void act(i.id, sendCancel)}>{t("ops.work.sendCancel")}</button>{" "}</>}
                  {i.kind === "tell_cancelled" && <><button className="btn" style={NOWRAP} disabled={busy === i.id} onClick={() => void act(i.id, partnerTold)}>{t("ops.work.haveTold")}</button>{" "}</>}
                  {i.kind === "follow_up_result" && <><button className="btn" style={NOWRAP} onClick={() => setFollowUpFor(followUpFor === i.subject ? "" : i.subject)}>{followUpFor === i.subject ? t("ops.work.hideFindSomeone") : t("ops.work.findSomeone")}</button>{" "}</>}
                  {i.kind === "contact_patient"
                    ? <button className="btn" style={NOWRAP} onClick={() => setContactFor(contactFor === i.subject ? "" : i.subject)}>{t("ops.work.recordContact")}</button>
                    : WHERE[i.kind] && <button className="btn ghost" style={NOWRAP} onClick={() => onGo(WHERE[i.kind]!.page)}>{t(WHERE[i.kind]!.textKey)}</button>}{" "}
                  <button className="btn ghost" style={NOWRAP} onClick={() => setHistoryFor(historyFor === i.id ? "" : i.id)}>{historyFor === i.id ? t("ops.appts.hideHistory") : t("ops.appts.history")}</button>
                </span>,
              ])} />
          )}
        </Card>
      </div>
      {followUpFor && (
        <div className="grid">
          <Card title={t("sh.rh.title")} action={<button className="btn ghost" onClick={() => setFollowUpFor("")}>{t("ops.appts.close")}</button>}>
            <ResultHandoffPanel key={followUpFor} load={loadFollowUp} offer={offerFollowUp} onDone={() => void load()} />
          </Card>
        </div>
      )}
      {contactFor && (
        <div className="grid">
          <ContactTaskPanel key={contactFor} id={contactFor} onClose={() => setContactFor("")} onDone={() => void load()} />
        </div>
      )}
      {historyFor && (
        <div className="grid">
          <Card title={t("ops.work.historyTitle")} sub={t("ops.work.historySub")}
            action={<button className="btn ghost" onClick={() => setHistoryFor("")}>{t("ops.appts.close")}</button>}>
            <BookingHistory key={historyFor} load={loadHistory} noun={t("ops.work.nounItem")} />
          </Card>
        </div>
      )}
    </>
  );
}
