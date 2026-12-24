import { useState } from "react";
import { getServiceNotices, getSchedule, sayRunningBehind } from "../api";
import { ServiceNotices } from "@shared/ServiceNotices";
import type { Appointment } from "../types";
import { Gate, useLoad } from "../useLoad";
import { Card, Patient, Pill } from "../ui";
import { t } from "@shared/i18n";

function parts(local: string): Date {
  const [d, time = "00:00:00"] = local.split("T");
  const [y, m, day] = d.split("-").map(Number);
  const [h, min] = time.split(":").map(Number);
  return new Date(y, m - 1, day, h, min);
}
const dayLabel = (local: string) =>
  parts(local).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
const timeLabel = (local: string) =>
  parts(local).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

/** DEV-816: what the doctor needs to start the visit's note from the schedule. */
export interface NoteStart { person: string; day: string; followsUp?: string }

export function Schedule({ onWriteNote }: { onWriteNote?: (s: NoteStart) => void }) {
  const result = useLoad(getSchedule);
  return (
    <Gate result={result}>
      {(rows) => {
        const now = new Date().toISOString();
        const upcoming = rows.filter((a) => a.ends_at > now);
        const past = rows.filter((a) => a.ends_at <= now).reverse();
        const byDay = new Map<string, Appointment[]>();
        for (const a of upcoming) byDay.set(a.local_start.slice(0, 10), [...(byDay.get(a.local_start.slice(0, 10)) ?? []), a]);
        return (
          <>
            <div className="hero"><div>
              <h1>{t("clin.nav.schedule")}</h1>
              <p>{t("clin.scheduleLead")}</p>
            </div></div>
            <ServiceNotices load={getServiceNotices} />
            <RunningBehind today={upcoming.filter((a) => a.local_start.slice(0, 10) === localToday(a.local_zone) && !a.attendance)} />
            <div className="grid">
              <Card title={t("appts.upcoming", { n: upcoming.length })}>
                {upcoming.length === 0 ? <div className="empty">{t("clin.nothingBooked")}</div> : [...byDay.entries()].map(([day, list]) => (
                  <div key={day}>
                    <div className="slot-day">{dayLabel(list[0].local_start)}</div>
                    {list.map((a) => <Row key={a.id} a={a} onWriteNote={onWriteNote} />)}
                  </div>
                ))}
              </Card>
              <Card title={t("clin.earlier", { n: past.length })}>
                {past.length === 0 ? <div className="empty">{t("dashboard.nothingYet")}</div> : past.map((a) => <Row key={a.id} a={a} onWriteNote={onWriteNote} />)}
              </Card>
            </div>
          </>
        );
      }}
    </Gate>
  );
}

const BEHIND_CHOICES = [10, 20, 30, 45, 60, 90];

/** Today's date where the appointment is, as YYYY-MM-DD. */
function localToday(zone: string): string {
  try { return new Intl.DateTimeFormat("en-CA", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()); }
  catch { return new Date().toISOString().slice(0, 10); }
}

/** DEV-902: "I'm running behind": tells today's waiting patients and reception. Times are kept. */
function RunningBehind({ today }: { today: Appointment[] }) {
  const shown = today.reduce((m, a) => Math.max(m, a.clinic_delay?.minutes ?? 0), 0);
  const [said, setSaid] = useState<number | null>(null);   // what the doctor just said, until the next reload
  const [minutes, setMinutes] = useState(20);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const current = said ?? shown;
  if (today.length === 0 && !current) return null;
  async function send(value: number) {
    setBusy(true); setError(""); setMessage("");
    try {
      const done = await sayRunningBehind(value);
      setSaid(value);
      setMessage(t("clin.behind.told", { count: done.changed }));
    } catch { setError(t("clin.behind.failed")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("clin.behind.title")}>
      <p style={{ marginTop: 0 }}>{t("clin.behind.lead")}</p>
      {current > 0 && <div className="notice" role="status">{t("clin.behind.now", { n: current })}</div>}
      {today.length === 0 ? <div className="empty">{t("clin.behind.none")}</div> : (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
          <label htmlFor="behind-minutes">{t("clin.behind.label")}</label>
          <select id="behind-minutes" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
            {BEHIND_CHOICES.map((m) => <option key={m} value={m}>{t("clin.behind.minutes", { n: m })}</option>)}
          </select>
          <button className="btn" disabled={busy} onClick={() => void send(minutes)}>{t("clin.behind.tell")}</button>
          {current > 0 && <button className="btn ghost" disabled={busy} onClick={() => void send(0)}>{t("clin.behind.onTime")}</button>}
        </div>
      )}
      {message && <small role="status" style={{ display: "block", marginTop: 6 }}>{message}</small>}
      {error && <small role="alert" style={{ display: "block", marginTop: 6, color: "var(--bad)" }}>{error}</small>}
    </Card>
  );
}

function Row({ a, onWriteNote }: { a: Appointment; onWriteNote?: (s: NoteStart) => void }) {
  const day = a.local_start.slice(0, 10);
  // A note is written on or after the visit day, never for a visit the patient missed.
  const canWrite = !!onWriteNote && a.attendance !== "no_show" && day <= new Date().toISOString().slice(0, 10);
  return (
    <div className="appt">
      <div className="date"><b style={{ fontSize: 16 }}>{timeLabel(a.local_start)}</b><small>{a.local_zone.split("/").pop()}</small></div>
      <div className="info">
        <b>{a.service.name}</b>
        {a.follow_up_note && <small>{a.follow_up_of ? t("clin.sched.followUpOf", { date: a.follow_up_of }) : t("appts.followUp")}</small>}
        <small>{a.organization.name}, {a.location.name} - {a.service.mode === "video" ? t("appts.video") : t("appts.inPerson")}</small>
        <small>{t("clin.colPatient")} <Patient name={a.patient_name} id={a.person} /></small>
      </div>
      {a.attendance === "attended" ? <Pill kind="ok">{t("appts.attended")}</Pill>
        : a.attendance === "no_show" ? <Pill kind="bad">{t("clin.didNotAttend")}</Pill>
        : <Pill kind="info">{t("appts.statusConfirmed")}</Pill>}
      {a.clinic_delay && !a.attendance && <Pill kind="warn">{t("clin.behind.pill", { n: a.clinic_delay.minutes })}</Pill>}
      {canWrite && (
        <button className="btn ghost" onClick={() => onWriteNote?.({ person: a.person, day, followsUp: a.follow_up_note ?? undefined })}>
          {t("clin.sched.writeNote")}
        </button>
      )}
    </div>
  );
}
