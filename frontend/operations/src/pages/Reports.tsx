import { useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getReports, type Staff } from "../api";
import type { Count, Reports as ReportsData, Timing } from "../types";
import { Gate, useLoad } from "../useLoad";
import { Card, Donut, Pill, StatCard, Table } from "../ui";
import { NoStaff } from "./Appointments";
import { reasonText } from "@shared/cancelReasons";
import { reportCsv, saveText } from "../reportCsv";

/** Hours as people say them: minutes under an hour, hours under two days, then days. */
function hoursText(h: number | null): string {
  if (h === null) return "-";
  if (h < 1) return t("ops.work.spanMin", { n: Math.max(1, Math.round(h * 60)) });
  if (h < 48) return t("ops.work.spanHours", { n: h });
  return t("ops.work.spanDays", { n: Math.round(h / 24) });
}

/** A count as shown: small numbers are not shown (DEV-389, GHE-10 small-cell protection). */
const show = (n: Count | undefined, k: number) => (n === null || n === undefined ? t("ops.reports.fewerThan", { k }) : n);
const num = (n: Count | undefined) => (typeof n === "number" ? n : 0);
const percent = (share: number | null | undefined) =>
  share === null || share === undefined ? "-" : `${Math.round(share * 100)}%`;

const timingNote = (timing: Timing | null, what: string, k: number) =>
  !timing ? t("ops.reports.notShown") : timing.count === null ? t("ops.reports.fewerThanWhat", { k, what })
    : timing.count === 0 ? t("ops.reports.noneYetWhat", { what }) : t("ops.reports.averageFrom", { avg: hoursText(timing.average), count: timing.count, what });

/** Bookings made per day, as plain SVG bars (no chart library). A day with a small count is drawn
 *  as a faint stub: its number is not shown. */
function Bars({ days }: { days: { date: string; count: Count }[] }) {
  const top = Math.max(1, ...days.map((d) => num(d.count)));
  const width = 100 / Math.max(1, days.length);
  return (
    <svg viewBox="0 0 100 40" preserveAspectRatio="none" width="100%" height="140" role="img"
      aria-label={t("ops.reports.barsAria", { top })}>
      {days.map((d, i) => {
        const h = (num(d.count) / top) * 36;
        return (
          <rect key={d.date} x={i * width + width * 0.15} y={38 - h} width={width * 0.7} height={Math.max(h, d.count ? 0.8 : 0.3)}
            fill="var(--brand)" opacity={d.count ? 1 : 0.25}>
            <title>{`${d.date}: ${d.count === null ? t("ops.reports.aFewNotShown") : d.count}`}</title>
          </rect>
        );
      })}
    </svg>
  );
}

/** A part of the report whose measure is not approved yet (DEV-389). */
function Withheld({ title }: { title: string }) {
  return <Card title={title}><div className="empty">{t("ops.reports.withheldEmpty")}</div></Card>;
}

function View({ r, days, onDays }: { r: ReportsData; days: number; onDays: (n: number) => void }) {
  const k = r.small_cell_k ?? 5;
  const b = r.bookings;
  const att = b.attendance;
  const held = att ? num(att.attended) + num(att.no_show) : 0;
  const exact = att !== null && att.attended !== null && att.no_show !== null;
  const rate = exact && held > 0 ? `${Math.round((num(att?.attended) / held) * 100)}%` : "-";
  const referrals = r.referrals;
  const messages = r.messages;
  return (
    <>
      <div className="hero">
        <div>
          <h1>{t("ops.nav.reports")}</h1>
          <p>{t("ops.reports.lead", { from: r.from, to: r.to, k, clock: clockNote(r.zone, r.zone_source) })}</p>
        </div>
        <span className="spacer" />
        <button className="btn ghost" onClick={() => saveText(`zoiko-report-${r.from}-to-${r.to}.csv`, reportCsv(r))}>{t("ops.reports.downloadCsv")}</button>
        <label className="chip">{t("ops.reports.period")}
          <select value={days} onChange={(e) => onDays(Number(e.target.value))} aria-label={t("ops.reports.periodAria")}>
            <option value={7}>{t("ops.reports.last7")}</option>
            <option value={30}>{t("ops.reports.last30")}</option>
            <option value={90}>{t("ops.reports.last90")}</option>
          </select>
        </label>
      </div>

      <div className="grid stats">
        <StatCard icon="appointments" label={t("ops.rep2.bookings")} value={show(b.total, k)} note={t("ops.rep2.inPeriod")} />
        <StatCard icon="check" label={t("ops.rep2.attendance")} value={rate} note={!att ? t("ops.reports.notShown") : !exact ? t("ops.rep2.fewerVisits", { k }) : held ? t("ops.rep2.ofVisits", { attended: String(att.attended), held }) : t("ops.rep2.noVisits")} />
        <StatCard icon="referrals" label={t("ops.rep2.referrals")} value={referrals ? show(referrals.received, k) : "-"} note={referrals ? t("ops.rep2.refNote", { accepted: show(referrals.accepted, k), declined: show(referrals.declined, k) }) : t("ops.reports.notShown")} />
        <StatCard icon="messages" label={t("ops.rep2.conversations")} value={messages ? show(messages.started, k) : "-"} note={messages ? t("ops.rep2.waitingClinic", { n: show(messages.waiting_for_clinic, k) }) : t("ops.reports.notShown")} />
        <StatCard icon="bolt" label={t("ops.rep2.toConfirm")} value={hoursText(b.hours_to_confirm?.median ?? null)}
          note={t("ops.rep2.middle", { note: timingNote(b.hours_to_confirm, t("ops.rep2.confirmations"), k) })} />
        <StatCard icon="bolt" label={t("ops.rep2.toReply")} value={hoursText(messages?.hours_to_first_reply?.median ?? null)}
          note={t("ops.rep2.middle", { note: timingNote(messages?.hours_to_first_reply ?? null, t("ops.rep2.replies"), k) })} />
        {r.bookings.utilisation && (
          <StatCard icon="appointments" label={t("ops.rep2.taken")} value={percent(r.bookings.utilisation.rate)}
            note={r.bookings.utilisation.offered ? t("ops.rep2.takenNote", { taken: r.bookings.utilisation.taken, offered: r.bookings.utilisation.offered }) : t("ops.rep2.noOpen")} />
        )}
        {r.bookings.cancel_rate !== undefined && (
          <StatCard icon="appointments" label={t("ops.rep2.cancelled")} value={percent(r.bookings.cancel_rate)}
            note={t("ops.rep2.cancelNote", { total: String(r.bookings.total), missed: percent(r.bookings.no_show_rate) })} />
        )}
        {r.bookings.lead_time_days && (
          <StatCard icon="bolt" label={t("ops.rep2.ahead")} value={r.bookings.lead_time_days.median === null ? "-" : t("ops.rep2.days", { n: r.bookings.lead_time_days.median })}
            note={r.bookings.lead_time_days.count ? t("ops.rep2.aheadNote", { n: r.bookings.lead_time_days.count }) : t("ops.rep2.noBookings")} />
        )}
      </div>

      <div className="grid cols-2">
        {b.per_day ? <Card title={t("ops.reports.bookingsPerDay")} sub={t("ops.reports.bookingsPerDaySub", { zone: r.zone })}><Bars days={b.per_day} /></Card> : <Withheld title={t("ops.reports.bookingsPerDay")} />}
        {b.status ? (
          <Card title={t("ops.reports.whereBookingsStand")} sub={Object.values(b.status).some((x) => x === null) ? t("ops.reports.somePartsHidden", { k }) : undefined}>
            <Donut centerLabel={t("ops.reports.bookingsCenter")} slices={[
              { label: t("ops.appts.statusConfirmed"), value: num(b.status.confirmed), color: "#138a4d" },
              { label: t("ops.reports.waitingLabel"), value: num(b.status.requested), color: "#d99a00" },
              { label: t("ops.appts.statusCancelled"), value: num(b.status.cancelled), color: "#b3261e" },
            ]} />
          </Card>
        ) : <Withheld title={t("ops.reports.whereBookingsStand")} />}
      </div>

      <div className="grid cols-2">
        {att ? (
          <Card title={t("ops.reports.pastConfirmedTitle")} sub={exact ? t("ops.reports.pastConfirmedSub") : t("ops.reports.somePartsHidden", { k })}>
            <Donut centerLabel={t("ops.reports.visitsCenter")} slices={[
              { label: t("ops.appts.attended"), value: num(att.attended), color: "#138a4d" },
              { label: t("ops.appts.noShow"), value: num(att.no_show), color: "#b3261e" },
              { label: t("ops.reports.notRecordedYet"), value: num(att.not_recorded), color: "#8a94a6" },
            ]} />
          </Card>
        ) : <Withheld title={t("ops.reports.pastConfirmedTitle")} />}
        {b.cancel_reasons ? (
          <Card title={t("ops.reports.whyCancelledTitle")} sub={t("ops.reports.whyCancelledSub")}>
            <Table headers={[t("ops.services.reasonLabel"), t("ops.reports.colBookings")]} empty={t("ops.reports.noCancellations")}
              rows={Object.entries(b.cancel_reasons).sort((x, y) => num(y[1]) - num(x[1]))
                .map(([code, n]) => [code === "none" ? t("ops.reports.noReasonGiven") : reasonText(code), show(n, k)])} />
          </Card>
        ) : <Withheld title={t("ops.reports.whyCancelledTitle")} />}
        {b.by_doctor ? (
          <Card title={t("ops.reports.missedByDoctorTitle")} sub={t("ops.reports.missedByDoctorSub", { k })}>
            <Table headers={[t("ops.services.colDoctor"), t("ops.appts.attended"), t("ops.appts.noShow"), t("ops.reports.colNotRecorded"), t("ops.reports.colMissed")]}
              empty={t("ops.reports.noPastConfirmed")}
              rows={b.by_doctor.map((d) => [
                d.name, show(d.attended, k), show(d.no_show, k), show(d.not_recorded, k),
                d.no_show_rate === null ? "-" : `${Math.round(d.no_show_rate * 100)}%`])} />
          </Card>
        ) : <Withheld title={t("ops.reports.missedByDoctorTitle")} />}
        {b.by_weekday ? (
          <Card title={t("ops.reports.busiestDaysTitle")} sub={t("ops.reports.busiestDaysSub")}>
            <Table headers={[t("ops.reports.colDay"), t("ops.nav.appointments")]} empty=""
              rows={WEEKDAY_KEYS.map((key, i) => [t(key), show(b.by_weekday?.[i] ?? 0, k)])} />
          </Card>
        ) : <Withheld title={t("ops.reports.busiestDaysTitle")} />}
        {r.forecast && (
          <Card title={t("ops.reports.next7DaysTitle")} sub={t("ops.reports.next7DaysSub")}>
            {!r.forecast.enough_history ? (
              <div className="empty">{t("ops.reports.notEnoughHistory")}</div>
            ) : null}
            <Table headers={[t("ops.reports.colDay"), t("ops.reports.colBookedSoFar"), t("ops.reports.colFreeTimesLeft"), t("ops.reports.colUsualWeekday"), ""]} empty=""
              rows={r.forecast.days.map((d) => [
                `${t(WEEKDAY_KEYS[d.weekday])} ${d.date}`,
                d.booked,
                d.open === 0 ? <Pill key="o" kind="warn">{t("ops.reports.noneLeft")}</Pill> : d.open,
                d.usual === null ? "-" : d.usual,
                d.usual !== null && d.booked > d.usual * 1.25 && d.booked >= 3 ? <Pill key="b" kind="warn">{t("ops.reports.busierThanUsual")}</Pill> : "",
              ])} />
            <small>{t("ops.reports.forecastFootnote")}</small>
          </Card>
        )}
        {r.forecast === null && <Withheld title={t("ops.reports.next7DaysTitle")} />}
        {b.busiest_services ? (
          <Card title={t("ops.reports.busiestServicesTitle")}>
            <Table headers={[t("ops.services.colService"), t("ops.reports.colBookings")]} empty={t("ops.reports.noBookingsPeriod")}
              rows={b.busiest_services.map((x) => [x.name, show(x.count, k)])} />
          </Card>
        ) : <Withheld title={t("ops.reports.busiestServicesTitle")} />}
      </div>

      <div className="grid cols-2">
        {r.waiting_list ? (
          <Card title={t("ops.reports.waitingListsTitle")}>
            <Table headers={["", t("ops.reports.colPeople")]} empty=""
              rows={[[t("ops.reports.joinedPeriod"), show(r.waiting_list.joined, k)], [t("ops.reports.bookedSince"), show(r.waiting_list.booked, k)],
                [t("ops.reports.leftList"), show(r.waiting_list.left, k)], [t("ops.reports.waitingRightNow"), show(r.waiting_list.waiting_now, k)]]} />
          </Card>
        ) : <Withheld title={t("ops.reports.waitingListsTitle")} />}
        <Card title={t("ops.reports.referralsAndMessages")}>
          <Table headers={["", t("ops.reports.colNumber")]} empty=""
            rows={[[t("ops.reports.referralsStillDecide"), referrals ? show(referrals.issued, k) : t("ops.reports.notShown")],
              [t("ops.reports.referralsWaitingInfo"), referrals ? show(referrals.needs_info, k) : t("ops.reports.notShown")],
              [t("ops.reports.conversationsStarted"), messages ? show(messages.started, k) : t("ops.reports.notShown")],
              [t("ops.reports.ofThoseClosed"), messages ? show(messages.closed, k) : t("ops.reports.notShown")]]} />
        </Card>
      </div>

      {r.measures && (
        <Card title={t("ops.reports.howCountedTitle")} sub={t("ops.reports.howCountedSub", { k, evidence: r.evidence ?? "" })}>
          <Table headers={[t("ops.reports.colMeasure"), t("ops.reports.colCounts"), t("ops.reports.colOutOf"), t("ops.reports.colLeavesOut"), ""]} empty=""
            rows={r.measures.map((m) => [m.title, m.counts, m.out_of, m.leaves_out,
              m.approved ? <Pill key="a" kind="ok">{t("ops.reports.approved")}</Pill> : <Pill key="n" kind="warn">{t("ops.reports.notApproved")}</Pill>])} />
        </Card>
      )}
    </>
  );
}

const WEEKDAY_KEYS: MessageKey[] = [
  "ops.reports.monday", "ops.reports.tuesday", "ops.reports.wednesday", "ops.reports.thursday",
  "ops.reports.friday", "ops.reports.saturday", "ops.reports.sunday",
];

function clockNote(zone: string, source: string): string {
  if (source === "places") return t("ops.reports.clockPlaces", { zone });
  return source === "mixed" ? t("ops.reports.clockMixed") : t("ops.reports.clockNone");
}

export function Reports({ staff }: { staff: Staff | null }) {
  const [days, setDays] = useState(30);
  const result = useLoad(() => getReports(days), 60_000, days);
  if (!staff) return <NoStaff />;
  return <Gate result={result}>{(r) => <View r={r} days={days} onDays={setDays} />}</Gate>;
}
