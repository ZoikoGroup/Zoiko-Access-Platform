import { useCallback, useEffect, useState } from "react";
import { BookingHistory } from "@shared/BookingHistory";
import { PATIENT_REASONS } from "@shared/cancelReasons";
import { ApiError, cancelBooking, keepBooking, sayRunningLate, downloadCalendar, getBookingHistory, getSlots, leaveWaitlist, rescheduleBooking, type Booking, type Slot, type WaitEntry } from "../api";
import { dateBlock, dayKey, dayLabel, timeLabel } from "../format";
import { Card, Pill, VerifiedMark, type PillKind } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATUS: Record<Booking["status"], { text: MessageKey; kind: PillKind }> = {
  requested: { text: "appts.statusRequested", kind: "warn" },
  confirmed: { text: "appts.statusConfirmed", kind: "ok" },
  cancelled: { text: "appts.statusCancelled", kind: "bad" },
};

// "I'm running late" (DEV-895): offered from three hours before a confirmed appointment until an
// hour after it, while the clinic has not recorded whether the patient came. The server checks too.
const LATE_CHOICES = [10, 20, 30, 45, 60];
const HOUR = 3_600_000;

function RunningLate({ b, onChanged }: { b: Booking; onChanged: () => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [minutes, setMinutes] = useState(10);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const start = Date.parse(b.starts_at);
  const now = Date.now();
  if (b.status !== "confirmed" || b.attendance || now < start - 3 * HOUR || now > start + HOUR) return null;

  async function send(value: number) {
    setBusy(true); setError("");
    try { await sayRunningLate(b.id, value); setOpen(false); await onChanged(); }
    catch { setError(t("appts.late.failed")); }
    finally { setBusy(false); }
  }

  return (
    <div className="running-late" style={{ flexBasis: "100%" }}>
      {b.running_late ? (
        <div className="notice" role="status" style={{ marginTop: 8 }}>
          {t("appts.late.told", { n: b.running_late.minutes })}{" "}
          <button className="btn ghost" disabled={busy} onClick={() => setOpen(!open)}>{t("appts.late.change")}</button>{" "}
          <button className="btn ghost" disabled={busy} onClick={() => void send(0)}>{t("appts.late.onTime")}</button>
        </div>
      ) : !open && (
        <button className="btn ghost" onClick={() => setOpen(true)}>{t("appts.late.button")}</button>
      )}
      {open && (
        <span>
          <label htmlFor={`late-${b.id}`}>{t("appts.late.about")}</label>{" "}
          <select id={`late-${b.id}`} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
            {LATE_CHOICES.map((m) => <option key={m} value={m}>{t("appts.late.minutes", { n: m })}</option>)}
          </select>{" "}
          <button className="btn" disabled={busy} onClick={() => void send(minutes)}>{busy ? t("appts.sending") : t("appts.late.tell")}</button>{" "}
          <button className="btn ghost" onClick={() => setOpen(false)}>{t("appts.late.never")}</button>
          <small style={{ display: "block" }}>{t("appts.late.note")}</small>
        </span>
      )}
      {error && <small role="alert" style={{ color: "var(--bad)", display: "block" }}>{error}</small>}
    </div>
  );
}

function Row({ b, onChanged, earlierStays, onBookAgain, windDown = false }: {
  b: Booking; onChanged: () => Promise<void>; earlierStays: boolean; onBookAgain?: (serviceId: string) => void;
  windDown?: boolean;
}) {
  const [asking, setAsking] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const loadHistory = useCallback(() => getBookingHistory(b.id), [b.id]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [why, setWhy] = useState("");                              // optional reason for cancelling
  const [moving, setMoving] = useState<Slot[] | null>(null);       // free times, once "Change time" is clicked
  const block = dateBlock(b.local_start);
  const shown: { text: MessageKey; kind: PillKind } = b.attendance === "attended" ? { text: "appts.attended", kind: "ok" }
    : b.attendance === "no_show" ? { text: "appts.missed", kind: "bad" }
    : b.pending_change === "cancel" ? { text: "appts.cancelAsked", kind: "warn" }
    : b.pending_change === "rebook" ? { text: "appts.newTimeAsked", kind: "warn" }
    : b.held ? { text: "appts.held", kind: "warn" }                  // DEV-900
    : STATUS[b.status];
  const upcoming = b.status !== "cancelled" && b.starts_at > new Date().toISOString();
  const waiting = b.pending_change !== null;                      // the clinic has a change to answer

  async function cancel() {
    setBusy(true); setError("");
    try { await cancelBooking(b.id, why); await onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("appts.couldNotCancel")); }
    finally { setBusy(false); setAsking(false); }
  }

  async function openTimes() {
    setError("");
    try { setMoving((await getSlots(b.service.id)).filter((s) => s.starts_at !== b.starts_at)); }
    catch (e) { setError(e instanceof Error ? e.message : t("appts.couldNotLoadTimes")); }
  }

  async function moveTo(slot: Slot) {
    setBusy(true); setError("");
    try { await rescheduleBooking(b.id, slot.id); setMoving(null); await onChanged(); }
    catch (e) {
      setError(e instanceof ApiError && e.status === 409
        ? t("appts.timeTaken")
        : e instanceof Error ? e.message : t("appts.couldNotMove"));
      if (e instanceof ApiError && e.status === 409) await openTimes();
    } finally { setBusy(false); }
  }

  const byDay = new Map<string, Slot[]>();
  for (const s of moving ?? []) byDay.set(dayKey(s.local_start), [...(byDay.get(dayKey(s.local_start)) ?? []), s]);

  return (
    <div className="appt">
      <div className="date"><small>{block.month}</small><b>{block.day}</b><small>{block.weekday}</small></div>
      <div className="info">
        <b>{b.service.name}</b>{b.follow_up_note && <> <Pill kind="info">{t("appts.followUp")}</Pill></>}
        <small>{b.organization.name}, {b.location.name}{b.location.address ? ` - ${b.location.address}` : ""}</small>
        <small>{timeLabel(b.local_start)} ({b.local_zone}) - {b.service.mode === "video" ? t("appts.video") : t("appts.inPerson")}{b.provider ? t("appts.withProvider", { name: b.provider.name }) : ""}{b.provider && <VerifiedMark on={b.provider.verified} />}</small>
        {b.rescheduled_from && (b.status === "requested" && earlierStays
          ? <small>{t("appts.movedAsked")}</small>
          : <small>{t("appts.movedFrom")}</small>)}
        {b.held && <small>{t("appts.heldWhy")}</small>}
        {b.clinic_delay && !b.attendance && b.status === "confirmed" && <div className="notice" role="status">{t("appts.doctorBehind", { n: b.clinic_delay.minutes })}</div>}
        {b.checked_in_at && !b.attendance && b.status === "confirmed" && <small>{t("pat.checkin.checkedAt", { time: new Date(b.checked_in_at).toTimeString().slice(0, 5) })}</small>}
        {b.pending_change === "cancel" && <small>{t("appts.cancelStays")}</small>}
        {b.pending_change === "rebook" && <small>{t("appts.rebookStays")}</small>}
        {error && <small style={{ color: "var(--bad)" }}>{error}</small>}
      </div>
      <Pill kind={shown.kind}>{t(shown.text)}</Pill>
      <button className="btn ghost" onClick={() => setShowHistory(!showHistory)}>{showHistory ? t("appts.hideHistory") : t("appts.history")}</button>
      {upcoming && !asking && !moving && (
        <button className="btn ghost" onClick={() => void downloadCalendar(b.id).catch(() => setError(t("appts.couldNotCalendar")))}>{t("appts.addToCalendar")}</button>
      )}
      {upcoming && !windDown && !waiting && !asking && !moving && <button className="btn ghost" onClick={() => void openTimes()}>{t("appts.changeTime")}</button>}
      {upcoming && !waiting && !asking && <button className="btn ghost" onClick={() => setAsking(true)}>{b.status === "requested" ? t("appts.cancel") : t("appts.askToCancel")}</button>}
      {upcoming && b.pending_change === "cancel" && (
        <button className="btn ghost" disabled={busy} onClick={() => {
          setBusy(true); setError("");
          keepBooking(b.id).then(() => onChanged()).catch(() => setError(t("appts.couldNotKeep")))
            .finally(() => setBusy(false));
        }}>{t("appts.keepThis")}</button>
      )}
      {upcoming && !waiting && asking && (
        <span>
          {b.status === "confirmed" && <small style={{ display: "block" }}>{t("appts.mustConfirmCancel")}</small>}
          <select aria-label={t("appts.whyCancelling")} value={why} onChange={(e) => setWhy(e.target.value)}>
            <option value="">{t("appts.whyOptional")}</option>
            {Object.entries(PATIENT_REASONS).map(([code, text]) => <option key={code} value={code}>{text}</option>)}
          </select>{" "}
          <button className="btn" disabled={busy} onClick={() => void cancel()}>{busy ? t("appts.sending") : b.status === "confirmed" ? t("appts.yesAskCancel") : t("appts.yesCancel")}</button>{" "}
          <button className="btn ghost" onClick={() => setAsking(false)}>{t("appts.keepIt")}</button>
        </span>
      )}
      {!upcoming && !windDown && onBookAgain && <button className="btn ghost" onClick={() => onBookAgain(b.service.id)}>{t("appts.bookAgain")}</button>}
      <RunningLate b={b} onChanged={onChanged} />
      {showHistory && <div style={{ flexBasis: "100%" }}><BookingHistory load={loadHistory} /></div>}
      {moving && (
        <div style={{ flexBasis: "100%" }}>
          <b>{t("appts.pickNewTime")}</b> <small>{t("appts.pickNewTimeNote")}</small>
          {moving.length === 0 ? <div className="empty">{t("appts.noOtherTimes")}</div> : (
            [...byDay.entries()].map(([day, list]) => (
              <div key={day}>
                <div className="slot-day">{dayLabel(list[0].local_start)} ({list[0].local_zone})</div>
                <div className="slots">
                  {list.map((s) => (
                    <button key={s.id} className="slot" disabled={busy} onClick={() => void moveTo(s)}>
                      {timeLabel(s.local_start)}{s.provider ? <small style={{ display: "block", fontWeight: 400 }}>{s.provider.name} <VerifiedMark on={s.provider.verified} /></small> : null}
                    </button>
                  ))}
                </div>
              </div>
            ))
          )}
          <button className="btn ghost" onClick={() => setMoving(null)}>{t("appts.keepCurrentTime")}</button>
        </div>
      )}
    </div>
  );
}

function WaitRow({ w, onChanged, onBookAgain }: { w: WaitEntry; onChanged: () => Promise<void>; onBookAgain?: (serviceId: string) => void }) {
  const [busy, setBusy] = useState(false);
  async function leave() {
    setBusy(true);
    try { await leaveWaitlist(w.id); await onChanged(); } finally { setBusy(false); }
  }
  return (
    <div className="appt">
      <div className="info">
        <b>{w.service.name}</b>
        <small>{t("appts.onListSince", { org: w.organization.name, date: w.joined_at.slice(0, 10) })}</small>
        <small>{w.state === "offered"
          ? t("appts.timeOpened")
          : t("appts.willTellYou")}</small>
      </div>
      <Pill kind={w.state === "offered" ? "ok" : "warn"}>{w.state === "offered" ? t("appts.timeOpen") : t("appts.waiting")}</Pill>
      {w.state === "offered" && onBookAgain && <button className="btn" onClick={() => onBookAgain(w.service.id)}>{t("appts.bookThisNow")}</button>}
      <button className="btn ghost" disabled={busy} onClick={() => void leave()}>{t("appts.leaveList")}</button>
    </div>
  );
}

export function Appointments({ bookings, waiting, onChanged, onBookAgain, windDown = false, focus = "", note = "" }: {
  bookings: Booking[]; waiting: WaitEntry[]; onChanged: () => Promise<void>; onBookAgain?: (serviceId: string) => void;
  windDown?: boolean;
  focus?: string;          // the appointment a message's link opened (DEV-898)
  note?: string;           // why a link could not open one
}) {
  const shown = focus && bookings.some((b) => b.id === focus);
  useEffect(() => {
    if (shown) document.getElementById(`appt-${focus}`)?.scrollIntoView?.({ block: "center" });
  }, [shown, focus]);
  const mark = (b: Booking, row: JSX.Element) => b.id === focus
    ? <div key={b.id} id={`appt-${b.id}`} className="appt-focus" aria-label={t("pat.applink.this")}><Pill kind="info">{t("pat.applink.this")}</Pill>{row}</div>
    : row;
  const now = new Date().toISOString();
  // True while the earlier appointment this one would replace is still standing.
  const stays = (b: Booking) => !!b.rescheduled_from && bookings.some((x) => x.id === b.rescheduled_from && x.status !== "cancelled");
  const upcoming = bookings.filter((b) => b.status !== "cancelled" && b.starts_at > now);
  const other = bookings.filter((b) => !upcoming.includes(b)).reverse();
  return (
    <>
      <div className="hero"><div><h1>{t("appts.title")}</h1><p>{t("appts.lead")}</p></div></div>
      {windDown && <div className="notice" role="status">{t("appts.windDown")}</div>}
      {note && <div className="notice" role="status">{note}</div>}
      <div className="grid">
        <Card title={t("appts.upcoming", { n: upcoming.length })}>
          {upcoming.length === 0 ? <div className="empty">{t("appts.nothingUpcoming")}</div> : upcoming.map((b) => mark(b, <Row key={b.id} b={b} onChanged={onChanged} earlierStays={stays(b)} windDown={windDown} />))}
        </Card>
        {waiting.length > 0 && (
          <Card title={t("appts.waitingList", { n: waiting.length })} sub={t("appts.waitingListSub")}>
            {waiting.map((w) => <WaitRow key={w.id} w={w} onChanged={onChanged} onBookAgain={onBookAgain} />)}
          </Card>
        )}
        <Card title={t("appts.past", { n: other.length })}>
          {other.length === 0 ? <div className="empty">{t("common.nothingYet")}</div> : other.map((b) => mark(b, <Row key={b.id} b={b} onChanged={onChanged} earlierStays={stays(b)} onBookAgain={onBookAgain} windDown={windDown} />))}
        </Card>
      </div>
    </>
  );
}
