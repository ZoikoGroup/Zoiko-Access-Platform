import { useEffect, useState } from "react";
import { getForecast, type ForecastData } from "../api";
import { Card, Pill, Table } from "../ui";
import { t } from "@shared/i18n";

const week = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** The next four weeks, the missed-visit rate and the waiting list (DEV-375). Counts only. */
export function Forecast() {
  const [data, setData] = useState<ForecastData | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getForecast().then(setData).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);
  if (error) return <div className="grid"><Card title={t("ops.forecast.lookingAhead")}><div className="error" role="alert">{error}</div></Card></div>;
  if (!data) return null;
  const recent = data.missed.slice(-4);
  const rate = (() => {
    const recorded = recent.reduce((n, w) => n + w.recorded, 0);
    return recorded ? Math.round((100 * recent.reduce((n, w) => n + w.missed, 0)) / recorded) : null;
  })();
  const flow = data.waitlist.weeks.slice(-4);
  const joined = flow.reduce((n, w) => n + w.joined, 0);
  const out = flow.reduce((n, w) => n + w.booked + w.left, 0);
  return (
    <div className="grid cols-3">
      <Card title={t("ops.forecast.nextFour")} sub={t("ops.forecast.nextFourSub", { method: data.method })}>
        <Table headers={[t("ops.forecast.weekOf"), t("ops.forecast.bookedSoFar"), t("ops.forecast.expectAbout")]} empty={t("ops.forecast.noWeeks")}
          rows={data.ahead.map((w) => [week(w.week), String(w.booked), String(w.expected)])} />
      </Card>
      <Card title={t("ops.forecast.missed")} sub={t("ops.forecast.missedSub")}>
        <p>{rate === null ? t("ops.forecast.noAttendance") : <>{t("ops.forecast.lastFour")} <b>{rate}%</b> {t("ops.forecast.missedWord")}</>}</p>
        <Table headers={[t("ops.forecast.weekOf"), t("ops.forecast.recorded"), t("ops.forecast.missedCol")]} empty={t("ops.forecast.noWeeks")}
          rows={data.missed.map((w) => [week(w.week), String(w.recorded), w.rate === null ? "-" : `${w.missed} (${w.rate}%)`])} />
      </Card>
      <Card title={t("ops.forecast.waitlist")} sub={t("ops.forecast.waitlistSub")}>
        <p><b>{data.waitlist.waiting_now}</b> {t("ops.forecast.waitingNow", { joined, left: out })}{" "}
          <Pill kind={joined > out ? "warn" : "ok"}>{joined > out ? t("ops.forecast.growing") : joined < out ? t("ops.forecast.shrinking") : t("ops.forecast.steady")}</Pill></p>
        <Table headers={[t("ops.forecast.weekOf"), t("ops.forecast.joined"), t("ops.forecast.booked"), t("ops.forecast.gaveUp")]} empty={t("ops.forecast.noWeeks")}
          rows={data.waitlist.weeks.map((w) => [week(w.week), String(w.joined), String(w.booked), String(w.left)])} />
      </Card>
    </div>
  );
}
