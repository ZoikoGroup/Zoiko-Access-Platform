import { useEffect, useState } from "react";
import { getForecast, type ForecastData } from "../api";
import { Card, Pill, Table } from "../ui";

const week = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** The next four weeks, the missed-visit rate and the waiting list (DEV-375). Counts only. */
export function Forecast() {
  const [data, setData] = useState<ForecastData | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getForecast().then(setData).catch((e) => setError(e instanceof Error ? e.message : "Could not load"));
  }, []);
  if (error) return <div className="grid"><Card title="Looking ahead"><div className="error" role="alert">{error}</div></Card></div>;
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
      <Card title="The next four weeks" sub={`Already booked, and what to expect: the ${data.method}, never less than what is booked. Not a prediction about any patient.`}>
        <Table headers={["Week of", "Booked so far", "Expect about"]} empty="No weeks."
          rows={data.ahead.map((w) => [week(w.week), String(w.booked), String(w.expected)])} />
      </Card>
      <Card title="Missed visits" sub="Of the appointments whose attendance was recorded, the share marked as missed.">
        <p>{rate === null ? "No attendance recorded in the last four weeks." : <>Last four weeks: <b>{rate}%</b> missed.</>}</p>
        <Table headers={["Week of", "Recorded", "Missed"]} empty="No weeks."
          rows={data.missed.map((w) => [week(w.week), String(w.recorded), w.rate === null ? "-" : `${w.missed} (${w.rate}%)`])} />
      </Card>
      <Card title="Waiting list" sub="People who joined, and who left it (booked or gave up), each week.">
        <p><b>{data.waitlist.waiting_now}</b> waiting now. Last four weeks: {joined} joined, {out} left{" "}
          <Pill kind={joined > out ? "warn" : "ok"}>{joined > out ? "growing" : joined < out ? "shrinking" : "steady"}</Pill></p>
        <Table headers={["Week of", "Joined", "Booked", "Gave up"]} empty="No weeks."
          rows={data.waitlist.weeks.map((w) => [week(w.week), String(w.joined), String(w.booked), String(w.left)])} />
      </Card>
    </div>
  );
}
