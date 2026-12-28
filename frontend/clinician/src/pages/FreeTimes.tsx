import { useCallback, useEffect, useState } from "react";
import { addOwnTimes, getOwnTimes, withdrawOwnTime, type OwnTime, type OwnTimes } from "../api";
import { Card } from "../ui";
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

function tomorrow(): string {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** The sentence for a refusal: which field was wrong, in the doctor's words (DEV-736). */
export function timesProblem(err: unknown): string {
  const e = err as { code?: string; fields?: string[] };
  const field = e.fields?.[0];
  if (e.code === "POLICY_DENIED") return t("clin.times.err.denied");
  if (e.code === "CONFLICT_VERSION") return t("clin.times.err.conflict");
  if (field === "service") return t("clin.times.err.service");
  if (field === "location") return t("clin.times.err.location");
  if (field === "first_local") return t("clin.times.err.date");
  if (field === "count" || field === "days") return t("clin.times.err.count");
  return t("clin.times.err.generic");
}

/** A doctor adds and takes off their own free times. A time with a booking leaves this list and
 *  shows under My schedule. */
export function FreeTimes() {
  const [data, setData] = useState<OwnTimes | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ service: "", location: "", day: tomorrow(), time: "09:00", count: "4", days: "1", weekdays: false });

  const load = useCallback(async () => {
    try { setData(await getOwnTimes()); } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const service = data?.services.find((s) => s.id === form.service);
  const places = (data?.locations ?? []).filter((p) => !service || p.organization === service.organization);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(""); setDone("");
    try {
      const made = await addOwnTimes({
        service: form.service, location: form.location, first_local: `${form.day}T${form.time}:00`,
        count: Number(form.count), days: Number(form.days), weekdays_only: form.weekdays,
      });
      setDone(t(made.created === 1 ? "clin.times.addedOne" : "clin.times.addedMany", { count: made.created }));
      await load();
    } catch (err) { setError(timesProblem(err)); }
    finally { setBusy(false); }
  }

  async function take(slot: OwnTime) {
    setBusy(true); setError(""); setDone("");
    try { await withdrawOwnTime(slot.id); setDone(t("clin.times.withdrawn")); await load(); }
    catch (err) { setError(timesProblem(err)); }
    finally { setBusy(false); }
  }

  const byDay = new Map<string, OwnTime[]>();
  for (const s of data?.times ?? []) byDay.set(s.local_start.slice(0, 10), [...(byDay.get(s.local_start.slice(0, 10)) ?? []), s]);

  return (
    <>
      <div className="hero"><div>
        <h1>{t("clin.times.title")}</h1>
        <p>{t("clin.times.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <div className="grid">
        <Card title={t("clin.times.addTitle")}>
          {data !== null && data.services.length === 0 ? <div className="empty">{t("clin.times.noServices")}</div> : (
            <form className="add-form" onSubmit={(e) => void add(e)}>
              <label>{t("clin.times.service")}
                <select value={form.service} required onChange={(e) => setForm({ ...form, service: e.target.value, location: "" })}>
                  <option value="">{t("clin.times.chooseOne")}</option>
                  {(data?.services ?? []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
              </label>
              <label>{t("clin.times.place")}
                <select value={form.location} required onChange={(e) => setForm({ ...form, location: e.target.value })}>
                  <option value="">{t("clin.times.chooseOne")}</option>
                  {places.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
              </label>
              <label>{t("clin.times.firstDay")}<input type="date" value={form.day} required onChange={(e) => setForm({ ...form, day: e.target.value })} /></label>
              <label>{t("clin.times.startAt")}<input type="time" value={form.time} required onChange={(e) => setForm({ ...form, time: e.target.value })} /></label>
              <label>{t("clin.times.perDay")}<input type="number" min={1} max={50} value={form.count} required onChange={(e) => setForm({ ...form, count: e.target.value })} /></label>
              <label>{t("clin.times.days")}<input type="number" min={1} max={30} value={form.days} required onChange={(e) => setForm({ ...form, days: e.target.value })} /></label>
              <label><input type="checkbox" checked={form.weekdays} onChange={(e) => setForm({ ...form, weekdays: e.target.checked })} /> {t("clin.times.weekdays")}</label>
              <div><button className="btn" type="submit" disabled={busy || !form.service || !form.location}>{busy ? t("clin.times.adding") : t("clin.times.add")}</button></div>
            </form>
          )}
        </Card>
        <Card title={t("clin.times.listTitle", { n: data?.times.length ?? 0 })}>
          {data === null ? <div className="empty">{t("common.loading")}</div> : data.times.length === 0 ? <div className="empty">{t("clin.times.none")}</div> : [...byDay.entries()].map(([day, list]) => (
            <div key={day}>
              <div className="slot-day">{dayLabel(list[0].local_start)}</div>
              {list.map((s) => (
                <div key={s.id} className="appt">
                  <div className="date"><b style={{ fontSize: 16 }}>{timeLabel(s.local_start)}</b><small>{s.local_zone.split("/").pop()}</small></div>
                  <div className="info"><b>{s.service.name}</b><small>{s.location.name}</small></div>
                  <button className="btn ghost" disabled={busy}
                    aria-label={t("clin.times.withdrawFor", { time: timeLabel(s.local_start), day: dayLabel(s.local_start), service: s.service.name })}
                    onClick={() => void take(s)}>{t("clin.times.withdraw")}</button>
                </div>
              ))}
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
