import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { BookingHistory } from "@shared/BookingHistory";
import { CLINIC_REASONS, reasonText } from "@shared/cancelReasons";
import { askProvider, assignDoctor, cancelBooking, confirmBooking, getProviders, getBookingHistory, getBookingSystem, listBookings, listFreeTimes, markAttendance, rescheduleBooking, type Staff } from "../api";
import type { BookingRow, FreeTime } from "../types";
import { BookingStage } from "./BookingStage";
import { FollowUps } from "./FollowUps";
import { Card, Patient, Pill, Table, shortId, type PillKind } from "../ui";

const STATUS: Record<BookingRow["status"], { textKey: MessageKey; kind: PillKind }> = {
  requested: { textKey: "ops.appts.statusRequested", kind: "warn" },
  confirmed: { textKey: "ops.appts.statusConfirmed", kind: "ok" },
  cancelled: { textKey: "ops.appts.statusCancelled", kind: "bad" },
};

function when(local: string, zone: string): string {
  const [d, timePart = ""] = local.split("T");
  return `${d} ${timePart.slice(0, 5)} (${zone})`;
}

export function Appointments({ staff, windDown = false }: { staff: Staff | null; windDown?: boolean }) {
  const [rows, setRows] = useState<BookingRow[] | null>(null);
  const [filter, setFilter] = useState<"all" | BookingRow["status"]>("all");
  const [busy, setBusy] = useState("");
  const [asking, setAsking] = useState("");
  const [historyFor, setHistoryFor] = useState("");       // the appointment whose steps are shown
  const loadHistory = useCallback(() => getBookingHistory(historyFor), [historyFor]);
  const [why, setWhy] = useState("");                       // optional reason for cancelling
  const [bulk, setBulk] = useState<"" | "asking" | "working">("");   // "Confirm all waiting"
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [moving, setMoving] = useState<{ booking: BookingRow; times: FreeTime[] } | null>(null);

  const load = useCallback(async () => {
    if (!staff) return;
    try { setRows(await listBookings()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.appts.couldNotLoadBookings")); }
  }, [staff]);

  // DEV-217: with a partner booking system chosen, the partner confirms, not staff.
  // DEV-221: while that system is paused or stopped, staff may confirm by hand again.
  const [partner, setPartner] = useState("");
  const [partnerDown, setPartnerDown] = useState(false);
  const [offReason, setOffReason] = useState("");
  useEffect(() => {
    if (!staff) return;
    getBookingSystem().then((s) => {
      setPartner(s.system);
      setPartnerDown(Boolean(s.system) && !s.partner_decides);
      setOffReason(s.system && !s.partner_decides ? s.partner_off_reason ?? "" : "");
    }).catch(() => { setPartner(""); setPartnerDown(false); setOffReason(""); });
  }, [staff]);
  const handConfirm = !partner || partnerDown;

  // DEV-803: the clinic's doctors, so reception can choose or change a booking's doctor.
  const [doctors, setDoctors] = useState<{ id: string; name: string }[]>([]);
  useEffect(() => {
    if (!staff) return;
    getProviders().then((p) => setDoctors(p.providers.map((d) => ({ id: d.id, name: d.name }))))
      .catch(() => setDoctors([]));
  }, [staff]);

  useEffect(() => {
    setRows(null);
    void load();
    const timer = setInterval(() => void load(), 10_000);
    return () => clearInterval(timer);
  }, [load]);

  async function run(id: string, work: (id: string) => Promise<unknown>) {
    setBusy(id); setError(""); setWhy("");
    try { await work(id); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); setAsking(""); }
  }

  async function openMove(b: BookingRow) {
    setError("");
    try {
      const times = (await listFreeTimes(b.service.id)).filter((slot) => slot.starts_at !== b.starts_at);
      setMoving({ booking: b, times });
    } catch (e) { setError(e instanceof Error ? e.message : t("ops.appts.couldNotLoadFreeTimes")); }
  }

  async function moveTo(slot: FreeTime) {
    if (!moving) return;
    setBusy(moving.booking.id); setError("");
    try { await rescheduleBooking(moving.booking.id, slot.id); setMoving(null); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.appts.couldNotUseTime")); await openMove(moving.booking); }
    finally { setBusy(""); }
  }

  if (!staff) return <NoStaff />;
  // Waiting bookings whose time has not passed: the only ones "Confirm all" touches.
  const confirmable = (rows ?? []).filter((b) => b.status === "requested" && b.starts_at > new Date().toISOString());

  async function confirmAll() {
    setBulk("working"); setError(""); setNote("");
    let done = 0;
    let failed = 0;
    for (const b of confirmable) {
      try { await confirmBooking(b.id); done += 1; } catch { failed += 1; }
    }
    await load();
    setNote(failed === 0
      ? t(done === 1 ? "ops.appts.confirmedAllOkOne" : "ops.appts.confirmedAllOkMany", { done })
      : t("ops.appts.confirmedAllPartial", { done, failed }));
    setBulk("");
  }
  const shown = (rows ?? []).filter((b) => filter === "all" || b.status === filter);
  const waiting = (rows ?? []).filter((b) => b.status === "requested").length;

  return (
    <>
      {windDown && <div className="card" role="status"><p><Pill kind="warn">{t("ops.appts.windDownPill")}</Pill> {t("ops.appts.windDown")}</p></div>}
      <div className="hero">
        <div>
          <h1>{t("ops.nav.appointments")}</h1>
          <p>{t("ops.appts.lead", { org: staff.organizationName })}{waiting > 0 && <b>{t("ops.appts.waitingForConf", { count: waiting })}</b>}</p>
        </div>
        <span className="spacer" />
        {confirmable.length > 1 && bulk === "" && handConfirm && !windDown && (
          <button className="btn" onClick={() => setBulk("asking")}>{t("ops.appts.confirmAllBtn", { count: confirmable.length })}</button>
        )}
        {bulk === "asking" && (
          <span>
            {t("ops.appts.confirmAllAsk", { count: confirmable.length })}
            <button className="btn" onClick={() => void confirmAll()}>{t("ops.appts.yesConfirmAll")}</button>{" "}
            <button className="btn ghost" onClick={() => setBulk("")}>{t("ops.appts.no")}</button>
          </span>
        )}
        {bulk === "working" && <span>{t("ops.appts.confirming")}</span>}
        <label className="chip">{t("ops.appts.show")}
          <select value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)} aria-label={t("ops.appts.filterAria")}>
            <option value="all">{t("ops.appts.filterAll")}</option>
            <option value="requested">{t("ops.appts.filterRequested")}</option>
            <option value="confirmed">{t("ops.appts.filterConfirmed")}</option>
            <option value="cancelled">{t("ops.appts.filterCancelled")}</option>
          </select>
        </label>
      </div>
      {error && <div className="error">{error}</div>}
      {partnerDown && (
        <div className="notice" role="status">
          {offReason === "not_certified" ? t("ops.appts.partnerOffContract")
            : offReason === "market" ? t("ops.appts.partnerOffCountry")
            : t("ops.appts.partnerOffDown")} {t("ops.appts.partnerOffByHand")}
        </div>
      )}
      {note && <div className="notice" role="status" style={{ background: "var(--ok-bg)", color: "var(--ok)" }}>{note}</div>}
      {moving && (
        <div className="grid">
          <Card title={t("ops.appts.moveTitle", { service: moving.booking.service.name, patient: moving.booking.patient_name ?? shortId(moving.booking.person) })}
            sub={t("ops.appts.moveSub", { when: when(moving.booking.local_start, moving.booking.local_zone) })}>
            {moving.times.length === 0 ? <div className="empty">{t("ops.appts.noOtherFreeTimes")}</div> : (
              <div className="row" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {moving.times.map((slot) => (
                  <button key={slot.id} className="btn ghost" disabled={busy === moving.booking.id} onClick={() => void moveTo(slot)}>
                    {when(slot.local_start, slot.local_zone)}{slot.provider ? ` - ${slot.provider.name}` : ""}
                  </button>
                ))}
              </div>
            )}
            <div style={{ marginTop: 12 }}><button className="btn ghost" onClick={() => setMoving(null)}>{t("ops.appts.close")}</button></div>
          </Card>
        </div>
      )}
      <div className="grid">
        {staff && <FollowUps />}
        <Card title={t(shown.length === 1 ? "ops.appts.bookingCountOne" : "ops.appts.bookingCountMany", { count: shown.length })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : (
            <Table headers={[t("ops.appts.colWhen"), t("ops.services.colService"), t("ops.appts.colLocation"), t("ops.lists.colPatient"), t("ops.services.colStatus"), t("ops.services.colActions")]}
              empty={t("ops.appts.empty")}
              rows={shown.map((b) => [
                when(b.local_start, b.local_zone),
                <span key="svc">{b.service.name}{b.follow_up_note && <> <Pill kind="info">{t("appts.followUp")}</Pill></>}
                  <small style={{ display: "block" }}>{b.provider ? t("ops.appts.withDoctor", { name: b.provider.name || shortId(b.provider.id) })
                    : b.status !== "cancelled" ? <Pill kind="warn">{t("ops.appts.noDoctor")}</Pill> : null}</small></span>,
                b.location.name,
                <span key="p"><Patient name={b.patient_name} id={b.person} />
                  {b.interpreter && (  /* TC39, DEV-620: someone must book the interpreter */
                    <small style={{ display: "block" }}><Pill kind="warn">{b.interpreter.language
                      ? t("ops.appts.interpreterIn", { language: b.interpreter.language })
                      : t("ops.appts.interpreter")}</Pill></small>
                  )}</span>,
                b.attendance === "attended" ? <Pill key="s" kind="ok">{t("ops.appts.attended")}</Pill>
                  : b.attendance === "no_show" ? <Pill key="s" kind="bad">{t("ops.appts.noShow")}</Pill>
                  : b.late ? <Pill key="s" kind="bad">{t("ops.appts.late")}</Pill>
                  : b.pending_change === "cancel" ? (
                    <span key="s"><Pill kind="warn">{t("ops.appts.askedCancel")}</Pill>
                      <small style={{ display: "block" }}>{t("ops.appts.staysUntilCancel", { reason: b.cancel_reason ? t("ops.appts.reasonSuffix", { reason: reasonText(b.cancel_reason) }) : "" })}</small></span>)
                  : b.pending_change === "rebook" ? (
                    <span key="s"><Pill kind="warn">{t("ops.appts.askedRebook")}</Pill>
                      <small style={{ display: "block" }}>{t("ops.appts.staysUntilNew")}</small></span>)
                  : b.status === "requested" && b.rescheduled_from ? (
                    <span key="s"><Pill kind={STATUS[b.status].kind}>{t(STATUS[b.status].textKey)}</Pill>
                      <small style={{ display: "block" }}>{t("ops.appts.moveRequestHint")}</small></span>)
                  : <span key="s"><Pill kind={STATUS[b.status].kind}>{t(STATUS[b.status].textKey)}</Pill>{b.lifecycle && b.lifecycle.state !== "CONFIRMED" && b.lifecycle.state !== "REQUEST_SUBMITTED" && <small style={{ display: "block" }}>{b.lifecycle.label}</small>}{b.status === "cancelled" && b.cancel_reason && <small style={{ display: "block" }}>{reasonText(b.cancel_reason)}</small>}</span>,
                <span key="a">
                  <button className="btn ghost" onClick={() => setHistoryFor(historyFor === b.id ? "" : b.id)}>{historyFor === b.id ? t("ops.appts.hideHistory") : t("ops.appts.history")}</button>{" "}
                  {b.status === "confirmed" && b.starts_at <= new Date().toISOString() && (
                    <>
                      {b.attendance !== "attended" && (
                        <button className="btn" disabled={busy === b.id}
                          onClick={() => void run(b.id, (id) => markAttendance(id, "attended"))}>{t("ops.appts.attended")}</button>
                      )}{" "}
                      {b.attendance !== "no_show" && (
                        <button className="btn ghost" disabled={busy === b.id}
                          onClick={() => void run(b.id, (id) => markAttendance(id, "no_show"))}>{t("ops.appts.didNotCome")}</button>
                      )}{" "}
                    </>
                  )}
                  {b.status !== "cancelled" && !windDown && b.starts_at > new Date().toISOString() && doctors.length > 0 && (
                    <><select aria-label={t("ops.appts.chooseDoctorFor", { when: when(b.local_start, b.local_zone) })} disabled={busy === b.id}
                      value={b.provider?.id ?? ""} onChange={(ev) => { const id = ev.target.value; if (id) void run(b.id, (bid) => assignDoctor(bid, id)); }}>
                      <option value="">{t("ops.appts.chooseDoctor")}</option>
                      {doctors.map((d) => <option key={d.id} value={d.id}>{d.name || shortId(d.id)}</option>)}
                    </select>{" "}</>
                  )}
                  {b.status === "requested" && handConfirm && !windDown && (
                    <button className="btn" disabled={busy === b.id} onClick={() => void run(b.id, confirmBooking)}>{partner ? t("ops.appts.confirmByHand") : t("ops.appts.confirm")}</button>
                  )}
                  {b.status === "requested" && partner && !partnerDown && !windDown && (
                    <button className="btn" disabled={busy === b.id} title={t("ops.appts.askBookingSystemTitle")}
                      onClick={() => void run(b.id, askProvider)}>{t("ops.appts.askBookingSystem")}</button>
                  )}{" "}
                  {b.status !== "cancelled" && asking !== b.id && (
                    <>
                      {b.starts_at > new Date().toISOString() && !windDown && (
                        <><button className="btn ghost" onClick={() => void openMove(b)}>{t("ops.appts.move")}</button>{" "}</>
                      )}
                      {!b.attendance && (
                        <button className="btn ghost" onClick={() => setAsking(b.id)}>{b.pending_change === "cancel" ? t("ops.appts.confirmCancellation") : t("ops.services.cancel")}</button>
                      )}
                    </>
                  )}
                  {asking === b.id && (
                    <>
                      <select aria-label={t("ops.appts.whyCancelledAria")} value={why} onChange={(e) => setWhy(e.target.value)}>
                        <option value="">{t("ops.appts.whyOptional")}</option>
                        {Object.entries(CLINIC_REASONS).map(([code, text]) => <option key={code} value={code}>{text}</option>)}
                      </select>{" "}
                      <button className="btn" disabled={busy === b.id} onClick={() => void run(b.id, (id) => cancelBooking(id, why))}>{b.pending_change === "cancel" ? t("ops.appts.yesConfirmCancellation") : t("ops.appts.yesCancel")}</button>{" "}
                      <button className="btn ghost" onClick={() => setAsking("")}>{t("ops.appts.keep")}</button>
                    </>
                  )}
                </span>,
              ])} />
          )}
        </Card>
      </div>
      {historyFor && (
        <div className="grid">
          <Card title={t("ops.appts.whereItStands")}
            action={<button className="btn ghost" onClick={() => setHistoryFor("")}>{t("ops.appts.close")}</button>}>
            <BookingStage key={historyFor} id={historyFor} />
          </Card>
          <Card title={t("ops.appts.historyTitle")} sub={t("ops.appts.historySub")}>
            <BookingHistory key={historyFor} load={loadHistory} />
          </Card>
        </div>
      )}
    </>
  );
}

export function NoStaff() {
  return (
    <div className="grid">
      <Card title={t("ops.appts.noStaffTitle")}>
        <div className="empty">
          {t("ops.appts.noStaffBody")}
        </div>
      </Card>
    </div>
  );
}
