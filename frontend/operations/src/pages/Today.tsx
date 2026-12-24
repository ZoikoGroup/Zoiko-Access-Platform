import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getCheckInCode, listBookings, listLocations, markAttendance, sayRunningLate, type CheckInCode } from "../api";
import type { BookingRow, LocationRow } from "../types";
import { Card, Patient, Pill, StatCard, Table, type PillKind } from "../ui";

/** Today's floor (DEV-895): every confirmed appointment today, who has come, who said they are
 running late, who is due and not marked, refreshed every 30 seconds. Reads the same bookings list as
 Appointments; it records only what the Appointments page already can (came / did not come) and a
 late call taken by phone. */

const REFRESH_MS = 30_000;
const LATE_CHOICES = [10, 20, 30, 45, 60];
const HOUR = 3_600_000;

type State = "attended" | "no_show" | "checked_in" | "late" | "due" | "upcoming";
const PILL: Record<State, PillKind> = { attended: "ok", no_show: "bad", checked_in: "warn", late: "warn", due: "warn", upcoming: "info" };
const STATE_TEXT: Record<State, MessageKey> = {
  attended: "ops.today.state.attended", no_show: "ops.today.state.no_show", checked_in: "ops.today.state.checked_in", late: "ops.today.state.late",
  due: "ops.today.state.due", upcoming: "ops.today.state.upcoming",
};

/** The calendar date of an instant in the clinic's own time zone, as YYYY-MM-DD. */
const dayIn = (instant: Date, zone: string) => {
  try { return new Intl.DateTimeFormat("en-CA", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" }).format(instant); }
  catch { return instant.toISOString().slice(0, 10); }
};

function stateOf(b: BookingRow, now: number): State {
  if (b.attendance === "attended") return "attended";
  if (b.attendance === "no_show") return "no_show";
  if (b.checked_in_at) return "checked_in";              // DEV-901: here, waiting to be confirmed
  if (b.running_late) return "late";
  return Date.parse(b.starts_at) <= now ? "due" : "upcoming";
}

const hhmm = (local: string) => local.slice(11, 16);

function LateCall({ b, onDone }: { b: BookingRow; onDone: () => void }) {
  const [minutes, setMinutes] = useState(10);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(value: number) {
    setBusy(true); setError("");
    try { await sayRunningLate(b.id, value); onDone(); }
    catch { setError(t("ops.today.failed")); }
    finally { setBusy(false); }
  }
  if (b.running_late) {
    return <button className="btn ghost" disabled={busy} onClick={() => void save(0)}>{t("ops.today.clearLate")}</button>;
  }
  return (
    <span>
      <select aria-label={t("ops.today.lateLabel", { name: b.patient_name ?? "" })} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
        {LATE_CHOICES.map((m) => <option key={m} value={m}>{t("ops.today.minutes", { n: m })}</option>)}
      </select>{" "}
      <button className="btn ghost" disabled={busy} onClick={() => void save(minutes)}>{t("ops.today.recordLate")}</button>
      {error && <small role="alert" style={{ color: "var(--bad)", display: "block" }}>{error}</small>}
    </span>
  );
}

export function Today({ windDown = false }: { windDown?: boolean }) {
  const [rows, setRows] = useState<BookingRow[] | null>(null);
  const [error, setError] = useState("");
  const [updated, setUpdated] = useState<Date | null>(null);
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    try {
      const all = await listBookings();
      const now = new Date();
      setRows(all.filter((b) => b.status === "confirmed" && b.local_start.slice(0, 10) === dayIn(now, b.local_zone))
        .sort((a, b) => a.starts_at.localeCompare(b.starts_at)));
      setUpdated(now); setError("");
    } catch (e) { setError(e instanceof Error ? e.message : t("ops.today.couldNotLoad")); }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (document.visibilityState === "visible") void load(); }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  async function mark(id: string, outcome: "attended" | "no_show") {
    setBusy(id);
    try { await markAttendance(id, outcome); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.today.failed")); }
    finally { setBusy(""); }
  }

  const now = Date.now();
  const states = (rows ?? []).map((b) => stateOf(b, now));
  const count = (s: State) => states.filter((x) => x === s).length;

  return (
    <>
      <div className="grid stats">
        <StatCard icon="appointments" label={t("ops.today.total")} value={rows ? rows.length : "-"} />
        <StatCard icon="patients" label={t("ops.today.arrived")} value={rows ? count("attended") : "-"} />
        <StatCard icon="referrals" label={t("ops.today.checkedIn")} value={rows ? count("checked_in") : "-"} note={t("ops.today.checkedInNote")} />
        <StatCard icon="workflows" label={t("ops.today.runningLate")} value={rows ? count("late") : "-"} />
        <StatCard icon="shield" label={t("ops.today.due")} value={rows ? count("due") : "-"} note={t("ops.today.dueNote")} />
      </div>
      <Card title={t("ops.today.title")} sub={t("ops.today.sub")}
        action={<span className="today-updated" aria-live="polite">{updated ? t("ops.today.updated", { time: updated.toTimeString().slice(0, 5) }) : ""} <button className="btn ghost" onClick={() => void load()}>{t("ops.today.refresh")}</button></span>}>
        {error && <div className="error" role="alert">{error}</div>}
        {rows === null ? <div className="empty">{t("ops.today.loading")}</div> : (
          <Table label={t("ops.today.title")}
            headers={[t("ops.today.h.time"), t("ops.today.h.patient"), t("ops.today.h.service"), t("ops.today.h.doctor"), t("ops.today.h.state"), t("ops.today.h.actions")]}
            empty={t("ops.today.none")}
            rows={rows.map((b, i) => {
              const s = states[i];
              const started = Date.parse(b.starts_at) <= now;
              const lateWindow = !b.attendance && now >= Date.parse(b.starts_at) - 3 * HOUR && now <= Date.parse(b.starts_at) + HOUR;
              return [
                <b className="mono" key="t">{hhmm(b.local_start)}</b>,
                <span key="p"><Patient name={b.patient_name} id={b.person} />{b.interpreter && <> <Pill kind="info">{t("ops.today.interpreter")}</Pill></>}</span>,
                b.service.name,
                <span key="d">{b.provider?.name ?? t("ops.today.noDoctor")}{b.clinic_delay && !b.attendance && <small style={{ display: "block" }}><Pill kind="warn">{t("ops.today.doctorBehind", { n: b.clinic_delay.minutes })}</Pill></small>}</span>,
                <span key="s">
                  <Pill kind={PILL[s]}>{s === "late" && b.running_late ? t("ops.today.state.lateBy", { n: b.running_late.minutes }) : t(STATE_TEXT[s])}</Pill>
                  {s === "checked_in" && b.checked_in_at && <small style={{ display: "block", color: "var(--muted)" }}>{t("ops.today.checkedInAt", { time: new Date(b.checked_in_at).toTimeString().slice(0, 5) })}</small>}
                  {s === "late" && b.running_late && <small style={{ display: "block", color: "var(--muted)" }}>{t("ops.today.saidAt", { time: new Date(b.running_late.said_at).toTimeString().slice(0, 5) })}</small>}
                </span>,
                <span key="a" style={{ display: "inline-flex", flexWrap: "wrap", gap: 6 }}>
                  {!windDown && (started || b.checked_in_at) && !b.attendance && <>
                    <button className="btn" disabled={busy === b.id} onClick={() => void mark(b.id, "attended")}>{t("ops.today.markArrived")}</button>
                    <button className="btn ghost" disabled={busy === b.id} onClick={() => void mark(b.id, "no_show")}>{t("ops.today.markMissed")}</button>
                  </>}
                  {!windDown && lateWindow && <LateCall b={b} onDone={() => void load()} />}
                </span>,
              ];
            })} />
        )}
      </Card>
      {!windDown && <DeskCode />}
    </>
  );
}

/** The front-desk check-in QR (DEV-901): reception shows it on a screen at the desk. Patients scan
 it, sign in, and say "I'm here"; the row above then shows "Checked in" for reception to confirm. */
function DeskCode() {
  const [places, setPlaces] = useState<LocationRow[]>([]);
  const [place, setPlace] = useState("");
  const [code, setCode] = useState<CheckInCode | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    listLocations().then((all) => { setPlaces(all); if (all.length) setPlace(all[0].id); }).catch(() => setPlaces([]));
  }, []);
  async function show() {
    setError("");
    try { setCode(await getCheckInCode(place)); }
    catch { setError(t("ops.today.qrFailed")); }
  }
  if (places.length === 0) return null;
  return (
    <Card title={t("ops.today.qrTitle")} sub={t("ops.today.qrSub")}>
      <div className="row" style={{ gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <label>{t("ops.today.qrPlace")}{" "}
          <select value={place} onChange={(e) => { setPlace(e.target.value); setCode(null); }}>
            {places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <button className="btn" onClick={() => void show()}>{t("ops.today.qrShow")}</button>
      </div>
      {error && <div className="error" role="alert">{error}</div>}
      {code && (
        <figure className="desk-qr" style={{ textAlign: "center", margin: "16px 0 0" }}>
          <img src={`data:image/svg+xml;utf8,${encodeURIComponent(code.svg)}`} alt={t("ops.today.qrAlt", { place: code.name })} style={{ width: 280, height: 280 }} />
          <figcaption>
            <b style={{ display: "block", fontSize: 20 }}>{t("ops.today.qrScan")}</b>
            <small>{t("ops.today.qrDaily", { day: code.day })}</small>
          </figcaption>
        </figure>
      )}
    </Card>
  );
}
