import { getServiceNotices, getSchedule } from "../api";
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

/** DEV-744: what the doctor needs to start the visit's note from the schedule. */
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
      {canWrite && (
        <button className="btn ghost" onClick={() => onWriteNote?.({ person: a.person, day, followsUp: a.follow_up_note ?? undefined })}>
          {t("clin.sched.writeNote")}
        </button>
      )}
    </div>
  );
}
