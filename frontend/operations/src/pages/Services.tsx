import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import {
  addSlots, coordinate, createLocation, createService, updateLocationContact, getDirectory, listLocations, listStaffServices,
  listFreeTimes, setServiceStatus, withdrawSlot, withdrawSlots, changeListing, type Staff,
} from "../api";
import type { Directory, FreeTime, LocationRow, ServiceRow } from "../types";
import { Card, Pill, Table } from "../ui";
import { NoStaff } from "./Appointments";

const ZONES = ["Asia/Kolkata", "Asia/Dubai", "Asia/Singapore", "Europe/London", "Europe/Berlin",
  "America/New_York", "America/Los_Angeles", "Australia/Sydney", "UTC"];

function defaultStart(): string {
  const d = new Date(Date.now() + 3 * 86_400_000);
  d.setHours(9, 0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T09:00`;
}

const LISTING: Record<ServiceRow["listing_state"], { textKey: MessageKey; kind: "ok" | "warn" | "info" | "bad" }> = {
  draft: { textKey: "ops.services.listingDraft", kind: "warn" },
  evidence_pending: { textKey: "ops.services.listingPending", kind: "info" },
  reviewed: { textKey: "ops.services.listingReviewed", kind: "info" },
  published: { textKey: "ops.services.listingPublished", kind: "ok" },
  suspended: { textKey: "ops.services.listingSuspended", kind: "bad" },
};

/** Where a service is on its way to patients, and the next step for this person. A service is offered
 *  only when it is published; nobody approves a listing they asked for themselves. */
function ListingCell({ s, onChange }: { s: ServiceRow; onChange: (work: () => Promise<unknown>, done: string) => void }) {
  const [text, setText] = useState("");
  const info = LISTING[s.listing_state];
  const mine = s.listing?.you_requested ?? false;
  const approver = s.listing?.can_approve ?? false;
  const held = !!s.safety_hold && !s.safety_hold.cleared_at;      // waiting for Zoiko's safety officer
  const cleared = !!s.safety_hold?.cleared_at;
  const field = (label: string, ph: string) => (
    <input aria-label={t("ops.services.fieldFor", { label, name: s.name })} placeholder={ph} value={text} maxLength={200}
      onChange={(e) => setText(e.target.value)} style={{ marginTop: 4 }} />
  );
  return (
    <span>
      <Pill kind={info.kind}>{t(info.textKey)}</Pill>
      {s.listing?.evidence_note && s.listing_state !== "draft" && <small style={{ display: "block" }}>{t("ops.services.evidenceNote", { note: s.listing.evidence_note })}</small>}
      {s.listing_state === "draft" && (
        <span style={{ display: "block" }}>
          {field(t("ops.services.evidenceLabel"), t("ops.services.evidencePlaceholder"))}{" "}
          <button className="btn ghost" disabled={text.trim().length < 5}
            onClick={() => onChange(() => changeListing(s.id, "request", text), t("ops.services.listingRequested"))}>{t("ops.services.askForListing")}</button>
        </span>
      )}
      {s.listing_state === "evidence_pending" && (mine || !approver
        ? <small style={{ display: "block" }}>{mine ? t("ops.services.youAskedReview") : t("ops.services.adminMustReview")}</small>
        : (
          <span style={{ display: "block" }}>
            <button className="btn ghost" onClick={() => onChange(() => changeListing(s.id, "review"), t("ops.services.markedReviewed"))}>{t("ops.services.approveReview")}</button>{" "}
            {field(t("ops.services.reasonLabel"), t("ops.services.reasonSendBack"))}{" "}
            <button className="btn ghost" disabled={text.trim().length < 3}
              onClick={() => onChange(() => changeListing(s.id, "return", text), t("ops.services.sentBackDraft"))}>{t("ops.services.sendBack")}</button>
          </span>
        ))}
      {s.listing_state === "reviewed" && (mine || !approver
        ? <small style={{ display: "block" }}>{mine ? t("ops.services.youAskedPublish") : t("ops.services.adminMustPublish")}</small>
        : <button className="btn" style={{ marginTop: 4 }} onClick={() => onChange(() => changeListing(s.id, "publish"), t("ops.services.publishedMsg"))}>{t("ops.services.publish")}</button>)}
      {s.listing_state === "published" && approver && (
        <span style={{ display: "block" }}>
          {field(t("ops.services.reasonLabel"), t("ops.services.reasonWithdraw"))}{" "}
          <button className="btn ghost" disabled={text.trim().length < 3}
            onClick={() => onChange(() => changeListing(s.id, "suspend", text), t("ops.services.withdrawnMsg"))}>{t("ops.services.withdraw")}</button>{" "}
          <button className="btn ghost" disabled={text.trim().length < 3}
            onClick={() => onChange(() => changeListing(s.id, "suspend", text, true), t("ops.services.safetyWithdrawnMsg"))}>{t("ops.services.withdrawForSafety")}</button>
        </span>
      )}
      {s.listing_state === "suspended" && held && (
        <small style={{ display: "block" }}>{t("ops.services.safetyHeld", { reason: s.safety_hold?.reason ?? "" })}</small>
      )}
      {s.listing_state === "suspended" && cleared && (
        <small style={{ display: "block" }}>{t("ops.services.safetyCleared", { note: s.safety_hold?.clearance_note ?? "" })}</small>
      )}
      {s.listing_state === "suspended" && approver && !held && (
        <span style={{ display: "block" }}>
          <button className="btn ghost" style={{ marginTop: 4 }} onClick={() => onChange(() => changeListing(s.id, "restart"), t("ops.services.restartMsg"))}>{t("ops.services.startAgain")}</button>
          {!cleared && (
            <span style={{ display: "block" }}>
              {field(t("ops.services.reasonLabel"), t("ops.services.reasonSafety"))}{" "}
              <button className="btn ghost" disabled={text.trim().length < 3}
                onClick={() => onChange(() => changeListing(s.id, "suspend", text, true), t("ops.services.safetyWithdrawnMsg"))}>{t("ops.services.markSafety")}</button>
            </span>
          )}
        </span>
      )}
    </span>
  );
}

export function Services({ staff }: { staff: Staff | null }) {
  const [services, setServices] = useState<ServiceRow[] | null>(null);
  const [locations, setLocations] = useState<LocationRow[]>([]);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const [svc, setSvc] = useState({ name: "", category: "", duration: "30", mode: "in_person", description: "" });
  const [loc, setLoc] = useState({ name: "", zone: "Asia/Kolkata", address: "", phone: "", lat: "", lng: "" });
  const [editing, setEditing] = useState<{ id: string; phone: string; address: string; lat: string; lng: string } | null>(null);
  const [slotFor, setSlotFor] = useState("");
  const [slots, setSlots] = useState({ location: "", start: defaultStart(), count: "8", provider: "", days: "1", weekdaysOnly: false });
  const [doctors, setDoctors] = useState<Directory["staff"]>([]);
  const [away, setAway] = useState({ first: "", last: "", provider: "" });          // "Remove free times"
  const [awayCount, setAwayCount] = useState<number | null>(null);                  // how many would go
  const [times, setTimes] = useState<FreeTime[]>([]);                              // the chosen service's free times
  const total = (Number(slots.count) || 0) * (Number(slots.days) || 0);   // how many times the form will make

  const load = useCallback(async () => {
    if (!staff) return;
    try {
      const [s, l, dir] = await Promise.all([listStaffServices(), listLocations(), getDirectory()]);
      setServices(s); setLocations(l); setError("");
      setDoctors(dir.staff.filter((m) => m.status === "active" && m.type === "clinician"
        && m.roles.some((r) => r.role === "R03" && r.status === "active" && r.organization_id === staff.organization)));
      setSlots((cur) => (cur.location || !l[0] ? cur : { ...cur, location: l[0].id }));
    } catch (e) { setError(e instanceof Error ? e.message : t("ops.services.couldNotLoadCatalog")); }
  }, [staff]);

  useEffect(() => { setServices(null); void load(); }, [load]);
  // the open service's free times: reloaded after every change (`services` is reloaded by each action)
  useEffect(() => {
    if (!slotFor) { setTimes([]); return; }
    listFreeTimes(slotFor).then(setTimes).catch(() => setTimes([]));
  }, [slotFor, services]);

  async function run(work: () => Promise<unknown>, success: string) {
    setBusy(true); setError(""); setNote("");
    try { await work(); setNote(success); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  if (!staff) return <NoStaff />;
  const org = staff.organization;

  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.services")}</h1>
        <p>{t("ops.services.lead", { org: staff.organizationName })}</p>
      </div></div>
      {error && <div className="error">{error}</div>}
      {note && <div className="notice" style={{ background: "var(--ok-bg)", color: "var(--ok)" }}>{note}</div>}

      <div className="grid cols-2">
        <Card title={t("ops.services.locations")} sub={t("ops.services.locationsSub")}>
          <Table headers={[t("ops.services.colName"), t("ops.services.colTimeZone"), t("ops.services.colAddress"), t("ops.services.colPhone"), t("ops.services.colMap"), ""]} empty={t("ops.services.emptyLocations")}
            rows={locations.map((l) => [l.name, l.time_zone, l.address || "-", l.phone || <Pill key="p" kind="warn">{t("ops.services.noPhone")}</Pill>,
              l.latitude != null && l.longitude != null ? `${l.latitude}, ${l.longitude}` : <Pill key="m" kind="warn">{t("ops.services.noMap")}</Pill>,
              <button key="e" className="btn ghost" onClick={() => setEditing({ id: l.id, phone: l.phone, address: l.address, lat: l.latitude?.toString() ?? "", lng: l.longitude?.toString() ?? "" })}>{t("ops.services.editContact")}</button>])} />
          {editing && (
            <div className="form-row">
              <input aria-label={t("ops.services.phoneAria")} placeholder={t("ops.services.phonePlaceholder")} value={editing.phone} onChange={(e) => setEditing({ ...editing, phone: e.target.value })} />
              <input aria-label={t("ops.services.addressAria")} placeholder={t("ops.services.addressAria")} value={editing.address} onChange={(e) => setEditing({ ...editing, address: e.target.value })} />
              <input aria-label={t("ops.services.latitudeAria")} placeholder={t("ops.services.latitudePlaceholder")} inputMode="decimal" value={editing.lat} onChange={(e) => setEditing({ ...editing, lat: e.target.value })} />
              <input aria-label={t("ops.services.longitudeAria")} placeholder={t("ops.services.longitudePlaceholder")} inputMode="decimal" value={editing.lng} onChange={(e) => setEditing({ ...editing, lng: e.target.value })} />
              <button className="btn" disabled={busy}
                onClick={() => void run(() => updateLocationContact(editing.id, editing.phone, editing.address, coordinate(editing.lat), coordinate(editing.lng)).then(() => setEditing(null)), t("ops.services.contactSaved"))}>{t("ops.settings.save")}</button>
              <button className="btn ghost" onClick={() => setEditing(null)}>{t("ops.services.cancel")}</button>
            </div>
          )}
          <div className="form-row">
            <input aria-label={t("ops.services.locationNameAria")} placeholder={t("ops.services.locationNamePlaceholder")} value={loc.name} onChange={(e) => setLoc({ ...loc, name: e.target.value })} />
            <input aria-label={t("ops.services.colTimeZone")} list="zones" value={loc.zone} onChange={(e) => setLoc({ ...loc, zone: e.target.value })} />
            <datalist id="zones">{ZONES.map((z) => <option key={z} value={z} />)}</datalist>
            <input aria-label={t("ops.services.addressAria")} placeholder={t("ops.services.addressOptionalPlaceholder")} value={loc.address} onChange={(e) => setLoc({ ...loc, address: e.target.value })} />
            <input aria-label={t("ops.services.newLocationPhoneAria")} placeholder={t("ops.services.phoneOptionalPlaceholder")} value={loc.phone} onChange={(e) => setLoc({ ...loc, phone: e.target.value })} />
            <input aria-label={t("ops.services.latitudeAria")} placeholder={t("ops.services.latitudePlaceholder")} inputMode="decimal" value={loc.lat} onChange={(e) => setLoc({ ...loc, lat: e.target.value })} />
            <input aria-label={t("ops.services.longitudeAria")} placeholder={t("ops.services.longitudePlaceholder")} inputMode="decimal" value={loc.lng} onChange={(e) => setLoc({ ...loc, lng: e.target.value })} />
            <button className="btn" disabled={busy || !loc.name.trim()}
              onClick={() => void run(() => createLocation({ organization: org, name: loc.name, time_zone: loc.zone, address: loc.address, phone: loc.phone, latitude: coordinate(loc.lat), longitude: coordinate(loc.lng) }).then(() => setLoc({ ...loc, name: "", address: "", phone: "", lat: "", lng: "" })), t("ops.services.locationAdded"))}>
              {t("ops.services.addLocation")}
            </button>
          </div>
          <p className="sub" style={{ margin: "6px 0 0", fontSize: 13, color: "var(--muted)" }}>{t("ops.services.mapHelp")}</p>
        </Card>

        <Card title={t("ops.services.addServiceTitle")}>
          <div className="form-row" style={{ marginTop: 0 }}>
            <input aria-label={t("ops.services.serviceNameAria")} placeholder={t("ops.services.serviceNamePlaceholder")} value={svc.name} onChange={(e) => setSvc({ ...svc, name: e.target.value })} />
            <input aria-label={t("ops.services.categoryAria")} placeholder={t("ops.services.categoryPlaceholder")} value={svc.category} onChange={(e) => setSvc({ ...svc, category: e.target.value })} />
            <input aria-label={t("ops.services.minutesAria")} type="number" min={5} max={480} style={{ maxWidth: 110, flex: "0 0 110px" }} value={svc.duration} onChange={(e) => setSvc({ ...svc, duration: e.target.value })} />
            <select aria-label={t("ops.services.modeAria")} value={svc.mode} onChange={(e) => setSvc({ ...svc, mode: e.target.value })}
              style={{ padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }}>
              <option value="in_person">{t("ops.services.modeInPerson")}</option><option value="video">{t("ops.services.modeVideo")}</option>
            </select>
            <input aria-label={t("ops.services.descriptionAria")} placeholder={t("ops.services.descriptionPlaceholder")} value={svc.description} onChange={(e) => setSvc({ ...svc, description: e.target.value })} />
            <button className="btn" disabled={busy || !svc.name.trim() || !svc.category.trim()}
              onClick={() => void run(() => createService({ organization: org, name: svc.name, category: svc.category, duration_minutes: Number(svc.duration), mode: svc.mode, description: svc.description }).then(() => setSvc({ ...svc, name: "", category: "", description: "" })), t("ops.services.serviceAdded"))}>
              {t("ops.services.addServiceBtn")}
            </button>
          </div>
        </Card>
      </div>

      <div className="grid">
        <Card title={t((services?.length ?? 0) === 1 ? "ops.services.serviceCountOne" : "ops.services.serviceCountMany", { count: services?.length ?? 0 })}>
          {services === null ? <div className="empty">{t("common.loading")}</div> : (
            <Table headers={[t("ops.services.colService"), t("ops.services.colCategory"), t("ops.services.colLength"), t("ops.services.colMode"), t("ops.services.colListing"), t("ops.services.colStatus"), t("ops.services.colNextFreeTime"), t("ops.services.colWaiting"), t("ops.services.colActions")]}
              empty={t("ops.services.emptyServices")}
              rows={services.map((s) => [
                s.name, s.category, t("ops.services.lengthMin", { min: s.duration_minutes }), s.mode === "video" ? t("ops.services.modeVideo") : t("ops.services.modeInPerson"),
                <ListingCell key="l" s={s} onChange={(work, done) => void run(work, done)} />,
                <Pill key="s" kind={s.status === "active" ? "ok" : "bad"}>{s.status === "active" ? t("ops.services.visible") : t("ops.services.hidden")}</Pill>,
                s.next_slot_local ? `${s.next_slot_local.replace("T", " ").slice(0, 16)} (${s.next_slot_zone})` : <Pill key="n" kind="warn">{t("ops.services.noFreeTimes")}</Pill>,
                s.waiting ? <Pill key="w" kind="info">{t("ops.services.waitingCount", { count: s.waiting })}</Pill> : "",
                <span key="a">
                  <button className="btn ghost" disabled={busy}
                    onClick={() => void run(() => setServiceStatus(s.id, s.status === "active" ? "inactive" : "active"), s.status === "active" ? t("ops.services.serviceHiddenMsg") : t("ops.services.serviceVisibleMsg"))}>
                    {s.status === "active" ? t("ops.services.hide") : t("ops.services.show")}
                  </button>{" "}
                  <button className="btn ghost" onClick={() => setSlotFor(slotFor === s.id ? "" : s.id)}>{t("ops.services.addTimes")}</button>
                </span>,
              ])} />
          )}
          {slotFor && (
            <div className="form-row">
              <select aria-label={t("ops.services.locationForTimesAria")} value={slots.location} onChange={(e) => setSlots({ ...slots, location: e.target.value })}
                style={{ padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }}>
                {locations.length === 0 && <option value="">{t("ops.services.addLocationFirst")}</option>}
                {locations.map((l) => <option key={l.id} value={l.id}>{l.name} ({l.time_zone})</option>)}
              </select>
              <select aria-label={t("ops.services.doctorForTimesAria")} value={slots.provider}
                onChange={(e) => setSlots({ ...slots, provider: e.target.value })}
                style={{ padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }}>
                <option value="">{t("ops.services.noSpecificDoctor")}</option>
                {doctors.map((d) => <option key={d.id} value={d.id}>{d.login}</option>)}
              </select>
              <input aria-label={t("ops.services.firstTimeAria")} type="datetime-local" value={slots.start} onChange={(e) => setSlots({ ...slots, start: e.target.value })} />
              <input aria-label={t("ops.services.howManyTimesAria")} type="number" min={1} max={200} style={{ maxWidth: 110, flex: "0 0 110px" }} value={slots.count} onChange={(e) => setSlots({ ...slots, count: e.target.value })} />
              <input aria-label={t("ops.services.repeatDaysAria")} type="number" min={1} max={31} style={{ maxWidth: 110, flex: "0 0 110px" }} value={slots.days} onChange={(e) => setSlots({ ...slots, days: e.target.value })} />
              <label style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <input type="checkbox" checked={slots.weekdaysOnly} onChange={(e) => setSlots({ ...slots, weekdaysOnly: e.target.checked })} />
                {t("ops.services.skipWeekends")}
              </label>
              <button className="btn" disabled={busy || !slots.location || total < 1 || total > 400}
                onClick={() => void run(() => addSlots(slotFor, { location: slots.location, first_local: `${slots.start}:00`, count: Number(slots.count), days: Number(slots.days), weekdays_only: slots.weekdaysOnly, ...(slots.provider ? { provider: slots.provider } : {}) }).then(() => setSlotFor("")), t("ops.services.timesAdded"))}>
                {total > 0 && total <= 400 ? t(total === 1 ? "ops.services.createTimeOne" : "ops.services.createTimeMany", { count: total }) : t("ops.services.createTimes")}
              </button>
              {total > 400 && <div className="error" style={{ flexBasis: "100%" }}>{t("ops.services.tooManyTimes", { total })}</div>}
              <div style={{ flexBasis: "100%", borderTop: "1px solid var(--line)", paddingTop: 12, marginTop: 4 }}>
                <b>{t("ops.services.nextFreeTimes")}</b>
                <div className="sub">{t("ops.services.nextFreeTimesSub")}</div>
                <Table headers={[t("ops.services.colWhenClinicClock"), t("ops.services.colDoctor"), t("ops.services.colPlace"), ""]} empty={t("ops.services.emptyFreeTimes")}
                  rows={times.slice(0, 15).map((slot) => [
                    `${slot.local_start.replace("T", " ").slice(0, 16)} (${slot.local_zone})`, slot.provider?.name ?? t("ops.services.anyProvider"), slot.location,
                    <button key="r" className="btn ghost" disabled={busy}
                      onClick={() => void run(() => withdrawSlot(slot.id), t("ops.services.timeRemoved"))}>{t("ops.services.remove")}</button>,
                  ])} />
                {times.length > 15 && <div className="sub">{t("ops.services.showingNext15", { total: times.length })}</div>}
              </div>
              <div style={{ flexBasis: "100%", borderTop: "1px solid var(--line)", paddingTop: 12, marginTop: 4 }}>
                <b>{t("ops.services.removeFreeTimesTitle")}</b>
                <div className="sub">{t("ops.services.removeFreeTimesSub")}</div>
                <div className="form-row">
                  <input aria-label={t("ops.services.fromDayAria")} type="date" value={away.first} onChange={(e) => { setAway({ ...away, first: e.target.value }); setAwayCount(null); }} />
                  <input aria-label={t("ops.services.toDayAria")} type="date" value={away.last} onChange={(e) => { setAway({ ...away, last: e.target.value }); setAwayCount(null); }} />
                  <select aria-label={t("ops.services.onlyThisDoctorAria")} value={away.provider}
                    onChange={(e) => { setAway({ ...away, provider: e.target.value }); setAwayCount(null); }}
                    style={{ padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }}>
                    <option value="">{t("ops.services.everyDoctor")}</option>
                    {doctors.map((d) => <option key={d.id} value={d.id}>{d.login}</option>)}
                  </select>
                  {awayCount === null ? (
                    <button className="btn ghost" disabled={busy || !away.first || !away.last}
                      onClick={() => void run(async () => { setAwayCount((await withdrawSlots(slotFor, { first_day: away.first, last_day: away.last, ...(away.provider ? { provider: away.provider } : {}), dry_run: true })).count); }, "")}>
                      {t("ops.services.countThem")}
                    </button>
                  ) : (
                    <>
                      <span>{awayCount === 0 ? t("ops.services.noneInDays") : t(awayCount === 1 ? "ops.services.freeTimeRemoveOne" : "ops.services.freeTimeRemoveMany", { count: awayCount })}</span>
                      {awayCount > 0 && (
                        <button className="btn" disabled={busy}
                          onClick={() => void run(() => withdrawSlots(slotFor, { first_day: away.first, last_day: away.last, ...(away.provider ? { provider: away.provider } : {}) }).then(() => { setAwayCount(null); setAway({ first: "", last: "", provider: "" }); }), t("ops.services.timesRemoved"))}>
                          {t("ops.services.yesRemoveThem")}
                        </button>
                      )}
                      <button className="btn ghost" onClick={() => setAwayCount(null)}>{t("ops.services.change")}</button>
                    </>
                  )}
                </div>
              </div>
              <div className="sub" style={{ flexBasis: "100%" }}>
                {t("ops.services.clockFootnote")}
              </div>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
