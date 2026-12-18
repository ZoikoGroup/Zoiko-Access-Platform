import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, createBooking, getSlots, joinWaitlist, searchServices, type Booking, type CategoryOption, type Me, type Near, type Service, type ServiceFilters, type ProfileRow, type Slot, type WaitEntry } from "../api";
import type { PageId } from "../App";
import { dayKey, dayLabel, timeLabel, whenLabel } from "../format";
import { Card, Pill, VerifiedMark } from "../ui";
import { t } from "@shared/i18n";

const isWaiting = (list: WaitEntry[], s: Service) => list.some((w) => w.service.id === s.id);

/** Hours as a patient would say them: under an hour, a few hours, or days. */
function usuallyText(h: number): string {
  if (h < 1) return t("find.anHour");
  if (h < 48) return t(Math.round(h) === 1 ? "find.oneHour" : "find.hours", { n: Math.max(1, Math.round(h)) });
  return t("find.days", { n: Math.round(h / 24) });
}

const FIRST_DAYS = 5;       // days of free times shown at first; the rest behind "Show more days"
const WITHIN_KM = [5, 10, 25, 50];   // the distance limits a patient can pick

const kmLabel = (km: number) => t("find.km", { km: km < 10 ? km.toFixed(1) : String(Math.round(km)) });

export function FindCare({ me, waiting, profiles, onBooked, goTo, initialQuery = "", initialService = "", initialFrom = "", followUpNote = "" }: {
  initialQuery?: string; initialService?: string;
  initialFrom?: string;            // a follow-up's date (YYYY-MM-DD): list times from that day first
  followUpNote?: string;           // DEV-697: a booking of the opened service is that note's follow-up
  me: Me; waiting: WaitEntry[]; profiles: ProfileRow[]; onBooked: () => Promise<void>; goTo: (p: PageId) => void;
}) {
  const [query, setQuery] = useState(initialQuery);
  const [services, setServices] = useState<Service[] | null>(null);
  const [service, setService] = useState<Service | null>(null);
  const [slots, setSlots] = useState<Slot[] | null>(null);
  const [slot, setSlot] = useState<Slot | null>(null);
  // Book for yourself by default (the list is sorted by id, so the first entry may be a child).
  const own = profiles.find((x) => x.own)?.person ?? me.persons[0] ?? "";
  const [chosen, setChosen] = useState("");
  const person = chosen || own;
  const setPerson = setChosen;
  const labelOf = (id: string, i: number) =>
    id === own ? t("find.myself") : profiles.find((x) => x.person === id)?.name || t("profile.familyMember", { n: i });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<Booking | null>(null);
  const [days, setDays] = useState(FIRST_DAYS);
  const [from, setFrom] = useState(initialFrom);
  const confirmRef = useRef<HTMLDivElement | null>(null);
  const openedRef = useRef(false);

  const [category, setCategory] = useState("");
  const [mode, setMode] = useState<ServiceFilters["mode"]>("");
  const [available, setAvailable] = useState(false);
  const [sort, setSort] = useState<NonNullable<ServiceFilters["sort"]>>("name");
  const [categories, setCategories] = useState<CategoryOption[]>([]);
  // Where the patient is, only after they ask for it. Held in memory: never stored.
  const [near, setNear] = useState<Near | null>(null);
  const [locating, setLocating] = useState(false);
  const [locateError, setLocateError] = useState("");
  const [withinKm, setWithinKm] = useState<number | null>(null);

  const [applied, setApplied] = useState(initialQuery);        // the search text that was actually submitted

  // Only the newest search may fill the list: an older, slower answer (the first load before the
  // patient asked for their location, say) arriving last would otherwise replace it.
  const latestRef = useRef(0);
  const loadServices = useCallback(async () => {
    const mine = ++latestRef.current;
    try {
      const found = await searchServices({ q: applied, category, mode, available, sort, near, withinKm });
      if (mine !== latestRef.current) return;
      setServices(found.services);
      setCategories(found.categories);
      setError("");
    } catch (e) {
      if (mine === latestRef.current) setError(e instanceof Error ? e.message : t("find.couldNotLoadServices"));
    }
  }, [applied, category, mode, available, sort, near, withinKm]);

  function locate() {
    if (!("geolocation" in navigator)) { setLocateError(t("find.locationUnsupported")); return; }
    setLocating(true); setLocateError("");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setNear({ lat: pos.coords.latitude, lng: pos.coords.longitude });
        setSort("nearest");
        setLocating(false);
      },
      () => { setLocateError(t("find.locationDenied")); setLocating(false); },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 600000 },
    );
  }

  function forgetLocation() {
    setNear(null); setWithinKm(null);
    if (sort === "nearest") setSort("name");
  }

  // Reload when a filter changes or a search is submitted (typing alone waits for the button).
  useEffect(() => { void loadServices(); }, [loadServices]);

  // Opened with a service already chosen ("Book again", a waiting-list time): show its times once.
  useEffect(() => {
    if (openedRef.current || !initialService || !services) return;
    const found = services.find((s) => s.id === initialService);
    openedRef.current = true;
    if (found) void choose(found);
    else setError(t("find.notOffered"));
  }, [services, initialService]); // eslint-disable-line react-hooks/exhaustive-deps

  // After a time is chosen, bring the confirm box into view and give it focus (keyboard and
  // screen-reader users would otherwise have to find it at the bottom of a long list).
  useEffect(() => {
    if (slot && confirmRef.current) {
      confirmRef.current.scrollIntoView({ behavior: "smooth", block: "center" });
      confirmRef.current.focus();
    }
  }, [slot]);

  async function choose(s: Service) {
    setService(s); setSlot(null); setSlots(null); setDone(null); setError(""); setDays(FIRST_DAYS);
    if (s.id !== initialService) setFrom("");        // the follow-up date is for that service only
    try { setSlots(await getSlots(s.id, near)); }
    catch (e) { setError(e instanceof Error ? e.message : t("appts.couldNotLoadTimes")); }
  }

  async function wait(s: Service) {
    setError("");
    try { await joinWaitlist(s.id, person || undefined); await onBooked(); }
    catch (e) {
      setError(e instanceof ApiError && e.status === 409 ? t("find.alreadyWaiting")
        : e instanceof Error ? e.message : t("find.couldNotJoin"));
    }
  }

  async function book() {
    if (!slot || !service) return;
    setBusy(true); setError("");
    try {
      const booking = await createBooking(slot.id, person || undefined,
        followUpNote && service.id === initialService ? followUpNote : undefined);
      setDone(booking); setSlot(null);
      await onBooked();
      setSlots(await getSlots(service.id, near));
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        setError(t("find.justTaken"));
        setSlot(null);
        setSlots(await getSlots(service.id, near));
      } else if (e instanceof ApiError && e.status === 403) {
        setError(t("find.notAllowed"));
      } else {
        setError(e instanceof Error ? e.message : t("find.bookingFailed"));
      }
    } finally { setBusy(false); }
  }

  const byDay = new Map<string, Slot[]>();
  for (const s of slots ?? []) byDay.set(dayKey(s.local_start), [...(byDay.get(dayKey(s.local_start)) ?? []), s]);
  // From a follow-up (DEV-693): start at the day the doctor asked for, earlier times one click away.
  const allDays = [...byDay.entries()];
  const fromDays = from ? allDays.filter(([day]) => day >= from) : allDays;
  const shownDays = fromDays.length ? fromDays : allDays;
  const earlier = allDays.length - shownDays.length;

  return (
    <>
      <div className="hero">
        <div><h1>{t("find.title")}</h1><p>{t("find.lead")}</p></div>
        <span className="spacer" />
        <form onSubmit={(e) => { e.preventDefault(); setApplied(query); }} style={{ display: "flex", gap: 8 }}>
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("find.searchServices")}
            aria-label={t("find.searchServices")} style={{ padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }} />
          <button className="btn" type="submit">{t("find.search")}</button>
        </form>
      </div>

      <div className="filters" role="group" aria-label={t("find.filterServices")}>
        <label>{t("find.specialty")}
          <select value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">{t("find.all")}</option>
            {categories.map((c) => (
              <option key={c.category} value={c.category}>{c.category.replace(/_/g, " ")} ({c.count})</option>
            ))}
          </select>
        </label>
        <label>{t("find.how")}
          <select value={mode} onChange={(e) => setMode(e.target.value as ServiceFilters["mode"])}>
            <option value="">{t("find.any")}</option>
            <option value="in_person">{t("appts.inPerson")}</option>
            <option value="video">{t("appts.video")}</option>
          </select>
        </label>
        <label>{t("find.sortBy")}
          <select value={sort} onChange={(e) => setSort(e.target.value as typeof sort)}>
            <option value="name">{t("find.name")}</option>
            <option value="soonest">{t("find.soonest")}</option>
            {near && <option value="nearest">{t("find.nearest")}</option>}
          </select>
        </label>
        {near && (
          <label>{t("find.within")}
            <select value={withinKm ?? ""} onChange={(e) => setWithinKm(e.target.value ? Number(e.target.value) : null)}>
              <option value="">{t("find.anyDistance")}</option>
              {WITHIN_KM.map((km) => <option key={km} value={km}>{t("find.km", { km })}</option>)}
            </select>
          </label>
        )}
        <label className="check">
          <input type="checkbox" checked={available} onChange={(e) => setAvailable(e.target.checked)} />
          {t("find.onlyFree")}
        </label>
        {near ? (
          <span><Pill kind="info">{t("find.nearYou")}</Pill>{" "}
            <button className="linklike" style={{ marginTop: 0 }} onClick={forgetLocation}>{t("find.forgetLocation")}</button></span>
        ) : (
          <button className="btn ghost" disabled={locating} onClick={locate} title={t("find.locationPrivacy")}>
            {locating ? t("find.locating") : t("find.useMyLocation")}
          </button>
        )}
        {(category || mode || available || sort !== "name" || withinKm || query || applied) && (
          <button className="btn ghost" onClick={() => { setCategory(""); setMode(""); setAvailable(false); setSort(near ? "nearest" : "name"); setWithinKm(null); setQuery(""); setApplied(""); }}>
            {t("common.clear")}
          </button>
        )}
      </div>
      {locateError && <div className="notice" role="status">{locateError}</div>}

      {me.persons.length === 0 && (
        <div className="notice">{t("find.notLinked")}</div>
      )}
      {error && <div className="error">{error}</div>}

      <div className="grid">
        {services === null ? <div className="notice">{t("find.loadingServices")}</div> : services.length === 0 ? (
          <Card title={t("find.noServices")}><div className="empty">{t("find.noServicesText")}</div></Card>
        ) : (
          <div className="service-grid">
            {services.map((s) => (
              <div key={s.id} className={`service ${service?.id === s.id ? "selected" : ""}`}>
                <h3><button className="service-pick" aria-pressed={service?.id === s.id} onClick={() => void choose(s)}>{s.name}</button></h3>
                <span className="meta">{t("find.serviceMeta", { org: s.organization.name, min: s.duration_minutes, mode: s.mode === "video" ? t("appts.video") : t("appts.inPerson") })}</span>
                <span className="meta">{s.description}</span>
                {s.usual_confirmation_hours != null && (
                  <span className="meta">{t("find.typically", { time: usuallyText(s.usual_confirmation_hours) })}</span>
                )}
                {near && s.mode !== "video" && (
                  <span className="meta">
                    {s.nearest_place
                      ? t("find.nearestPlace", { place: s.nearest_place.name, distance: kmLabel(s.nearest_place.distance_km) })
                      : t("find.distanceUnknown")}
                  </span>
                )}
                <span className="next">
                  {s.next_slot_local && s.next_slot_zone
                    ? <>{t("find.next")} <b>{whenLabel(s.next_slot_local, s.next_slot_zone)}</b></>
                    : isWaiting(waiting, s) ? <Pill kind="info">{t("find.onWaitingList")}</Pill>
                    : <span><Pill kind="warn">{t("find.noFreeTimes")}</Pill>{" "}
                        <button className="linklike" style={{ marginTop: 0 }} onClick={() => void wait(s)}>{t("find.tellMe")}</button></span>}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      {service && (
        <div className="grid">
          <Card title={t("find.freeTimesFor", { name: service.name })} sub={service.organization.name}>
            {slots === null ? <div className="empty">{t("find.loadingTimes")}</div> : slots.length === 0 ? (
              <div className="empty">{t("find.noFreeNow")}</div>
            ) : (
              <>
              {earlier > 0 && (
                <div className="notice" role="status">
                  {t("find.fromFollowUp", { date: from })}{" "}
                  <button className="btn ghost" onClick={() => { setFrom(""); setDays(FIRST_DAYS); }}>{t("find.showEarlier", { n: earlier })}</button>
                </div>
              )}
              {shownDays.slice(0, days).map(([day, list]) => (
                <div key={day}>
                  <div className="slot-day">{dayLabel(list[0].local_start)} - {list[0].location}{list[0].distance_km != null ? ` (${kmLabel(list[0].distance_km)})` : ""} ({list[0].local_zone})</div>
                  <div className="slots" role="group" aria-label={t("find.freeTimesOn", { day: dayLabel(list[0].local_start) })}>
                    {list.map((s) => (
                      <button key={s.id} className={`slot ${slot?.id === s.id ? "chosen" : ""}`} aria-pressed={slot?.id === s.id}
                        aria-label={`${whenLabel(s.local_start, s.local_zone)}${s.provider ? t("find.withComma", { name: s.provider.name }) : ""}`}
                        onClick={() => { setSlot(s); setDone(null); }}>
                        {timeLabel(s.local_start)}{s.provider ? <small style={{ display: "block", fontWeight: 400 }}>{s.provider.name} <VerifiedMark on={s.provider.verified} /></small> : null}
                      </button>
                    ))}
                  </div>
                </div>
              ))}
              </>
            )}

            {slots && shownDays.length > days && (
              <button className="btn ghost" onClick={() => setDays(days + FIRST_DAYS)}>
                {t("find.moreDays", { n: shownDays.length - days })}
              </button>
            )}

            {slot && (
              <div className="confirm-box" ref={confirmRef} tabIndex={-1} role="region" aria-label={t("find.confirmYourBooking")}>
                <b>{t("find.book", { name: service.name })}</b>
                <div>{whenLabel(slot.local_start, slot.local_zone)} - {slot.location}{slot.provider ? t("appts.withProvider", { name: slot.provider.name }) : ""}{slot.provider && <VerifiedMark on={slot.provider.verified} />}</div>
                {me.persons.length > 1 && (
                  <label style={{ display: "block", marginTop: 8 }}>{t("find.for")}
                    <select value={person} onChange={(e) => setPerson(e.target.value)} style={{ marginInlineStart: 8 }}>
                      {me.persons.map((p, i) => <option key={p} value={p}>{labelOf(p, i)}</option>)}
                    </select>
                  </label>
                )}
                <div className="row">
                  <button className="btn" disabled={busy || me.persons.length === 0} onClick={() => void book()}>
                    {busy ? t("find.booking") : t("find.confirmBooking")}
                  </button>
                  <button className="btn ghost" onClick={() => setSlot(null)}>{t("find.chooseAnother")}</button>
                </div>
              </div>
            )}

            {done && (
              <div className="notice" role="status">
                {t("find.requestSent", { when: whenLabel(done.local_start, done.local_zone) })}{" "}
                <button className="btn ghost" onClick={() => goTo("appointments")}>{t("find.viewAppointments")}</button>{" "}
                <button className="btn ghost" onClick={() => goTo("notifications")}>{t("find.reminders")}</button>
              </div>
            )}
          </Card>
        </div>
      )}
    </>
  );
}
