import { t } from "./i18n";

/** The doctor's follow-up on a note (DEV-736): come back in `in_days` days, around `due_date`,
 *  optionally for one of the clinic's services (`service`, left out once nobody can book it). */
export interface FollowUp {
  in_days?: number; due_date?: string; service?: string; service_name?: string; reason?: string;
  /** DEV-746: the visit already booked for this follow-up, if any; then no second booking. */
  booked?: { id: string; status: string; local_start: string } | null;
}

export function hasFollowUp(f?: FollowUp | null): f is FollowUp & { in_days: number } {
  return !!f && typeof f.in_days === "number";
}

/** The follow-up as read-only text. `onBook` adds a button that opens booking for the service. */
export function FollowUpBox({ followUp, onBook }: { followUp?: FollowUp | null; onBook?: (serviceId: string, from?: string) => void }) {
  if (!hasFollowUp(followUp)) return null;
  const f = followUp;
  return (
    <div role="region" aria-label={t("followUp.title")} className="notice" style={{ marginTop: 8 }}>
      <b>{t("followUp.title")}</b>
      <div>{f.due_date ? t("followUp.around", { date: f.due_date, n: f.in_days }) : t("followUp.inDays", { n: f.in_days })}</div>
      {f.service_name && <div>{t("followUp.for", { service: f.service_name })}</div>}
      {f.reason && <div style={{ whiteSpace: "pre-wrap" }}>{t("followUp.why", { why: f.reason })}</div>}
      {f.booked && (
        <div><b>{t(f.booked.status === "requested" ? "followUp.bookedAsked" : "followUp.booked", { date: f.booked.local_start.slice(0, 10), time: f.booked.local_start.slice(11, 16) })}</b></div>
      )}
      {onBook && f.service && !f.booked && (
        <button className="btn" style={{ marginTop: 6 }} onClick={() => onBook(f.service as string, f.due_date)}>{t("followUp.book")}</button>
      )}
    </div>
  );
}
