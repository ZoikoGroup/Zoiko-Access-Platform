import { useEffect, useState } from "react";
import { changePassword, clearDisplayName, getDisplayName, getEmailStatus, getSettings, resendVerification, saveDisplayName, setEmail, setResponseTarget, setWaitlistOfferHours, setWeeklyReport, getBusinessHours, setBusinessHours, getTwoStepRule, setTwoStepRule, twoStepApi, getSupportAccess, supportAccessStep, type SupportAccessRow, type Staff, getBookingSystem, setBookingSystem, setPrivilegesEnforced, setRegion, setUrgentContact, securityCall } from "../api";
import { TwoStepCard } from "@shared/TwoStep";
import { PushCard } from "@shared/PushCard";
import { pushApi } from "../api";
import { SecurityCards } from "@shared/Security";
import { ChangePassword } from "../ChangePassword";
import { EmailCard } from "../EmailCard";
import { NameCard } from "../NameCard";
import type { ClinicSettings } from "../types";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill, Table } from "../ui";
import { NoStaff } from "./Appointments";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

/** The customer's rule (DEV-380): every staff login must use two-step sign-in. Only the
 *  administrator changes it, and must have it on themselves first. */
function TwoStepRule() {
  const [version, setVersion] = useState(0);
  const rule = useLoad(getTwoStepRule, 60_000, version);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(required: boolean) {
    setBusy(true); setError("");
    try { await setTwoStepRule(required); setVersion((v) => v + 1); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "CONFLICT_VERSION" ? t("ops.settings.turnOnOwnFirstError") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const r = rule.data;
  return (
    <Card title={t("ops.settings.twoStepAllTitle")}
      sub={t("ops.settings.twoStepAllSub")}>
      {!r ? <p>{t("common.loading")}</p> : <>
        <p><Pill kind={r.required ? "ok" : "info"}>{r.required ? t("ops.settings.required") : t("ops.settings.notRequired")}</Pill>{" "}
          {t(r.staff_without_two_step === 1 ? "ops.settings.withoutTwoStepOne" : "ops.settings.withoutTwoStepMany", { count: r.staff_without_two_step })}
          {r.required ? t("ops.settings.setupNextSignIn") : ""}.</p>
        {r.can_set && <div style={{ display: "flex", gap: 8 }}>
          {r.required
            ? <button className="btn ghost" type="button" disabled={busy} onClick={() => void save(false)}>{t("ops.settings.stopRequiring")}</button>
            : <button className="btn" type="button" disabled={busy || !r.mine_on} onClick={() => void save(true)}>{t("ops.settings.requireAll")}</button>}
        </div>}
        {r.can_set && !r.required && !r.mine_on && <p className="muted">{t("ops.settings.turnOnOwnFirst")}</p>}
        {error && <div className="error" role="alert">{error}</div>}
      </>}
    </Card>
  );
}

const SUPPORT_STATE: Record<SupportAccessRow["state"], { textKey: MessageKey; kind: "ok" | "warn" | "bad" | "info" }> = {
  requested: { textKey: "ops.settings.supportStateRequested", kind: "warn" },
  lapsed: { textKey: "ops.settings.supportStateLapsed", kind: "info" },
  active: { textKey: "ops.settings.supportStateActive", kind: "ok" },
  expired: { textKey: "ops.settings.supportStateExpired", kind: "info" },
  refused: { textKey: "ops.settings.supportStateRefused", kind: "bad" },
  ended: { textKey: "ops.settings.supportStateEnded", kind: "info" },
};

/** Zoiko support asking for short access to this organization (DEV-381). Only the administrator
 *  approves, refuses or ends it; support never sees patients, and every look is listed here. */
function SupportAccessCard() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getSupportAccess, 30_000, version);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  async function step(id: string, what: "approve" | "refuse" | "end") {
    setBusy(id); setError("");
    try { await supportAccessStep(id, what); setVersion((v) => v + 1); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }
  const d = result.data;
  const labels = Object.fromEntries((d?.scopes ?? []).map((s) => [s.code, s.label]));
  return (
    <Card title={t("ops.settings.supportTitle")}
      sub={t("ops.settings.supportSub")}>
      {!d ? <p>{t("common.loading")}</p> : d.access.length === 0 ? <p>{t("ops.settings.supportNeverAsked")}</p> : (
        <div style={{ display: "grid", gap: 10 }}>
          {d.access.map((r) => (
            <div key={r.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
              <div className="info">
                <b>{t("ops.settings.ticketLine", { requester: r.requester, ticket: r.ticket })}</b>{" "}
                <Pill kind={SUPPORT_STATE[r.state].kind}>{t(SUPPORT_STATE[r.state].textKey)}</Pill>
                <small>{t("ops.settings.askedForMinutes", { at: r.asked_at.slice(0, 16).replace("T", " "), minutes: r.minutes })}
                  {r.ends_at && r.state === "active" ? t("ops.settings.endsAt", { time: r.ends_at.slice(11, 16) }) : ""}
                  {r.decided_by ? t("ops.settings.decidedBy", { who: r.decided_by }) : ""}{t(r.uses === 1 ? "ops.settings.looksOne" : "ops.settings.looksMany", { count: r.uses })}</small>
                <small>{t("ops.settings.supportWhy", { reason: r.reason })}</small>
                <small>{t("ops.settings.supportWouldSee", { scopes: r.scopes.map((s) => labels[s] ?? s).join("; ") })}</small>
              </div>
              {d.can_decide && (r.state === "requested" || r.state === "active") && (
                <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
                  {r.state === "requested" && <>
                    <button className="btn" type="button" disabled={busy === r.id} onClick={() => void step(r.id, "approve")}>{t("ops.settings.approve")}</button>
                    <button className="btn ghost" type="button" disabled={busy === r.id} onClick={() => void step(r.id, "refuse")}>{t("ops.settings.refuse")}</button>
                  </>}
                  {r.state === "active" && <button className="btn ghost" type="button" disabled={busy === r.id} onClick={() => void step(r.id, "end")}>{t("ops.settings.endNow")}</button>}
                </div>
              )}
            </div>
          ))}
          {!d.can_decide && <p className="muted">{t("ops.settings.supportOnlyAdmin")}</p>}
        </div>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </Card>
  );
}

/** One of the clinic's own time rules (the response target, the waiting-list offer window). Only its
 * administrator can change it. */
function Target({ hours, standard, canSet, onSaved, title = t("ops.settings.targetDefaultTitle"),
  sub = t("ops.settings.targetDefaultSub"),
  noun = t("ops.settings.targetDefaultNoun"), saveHours = setResponseTarget }: {
  hours: number; standard: number; canSet: boolean; onSaved: () => void;
  title?: string; sub?: string; noun?: string; saveHours?: (hours: number | null) => Promise<unknown>;
}) {
  const [text, setText] = useState(String(hours));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  async function save(value: number | null) {
    setBusy(true); setError(""); setNote("");
    try { await saveHours(value); setNote(value === null ? t("ops.settings.backToStandard", { noun }) : t("common.saved")); onSaved(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  const n = Number(text);
  return (
    <Card title={title} sub={sub}>
      <p>{t("ops.settings.yourRuleIs", { noun })}<b>{t("ops.settings.hoursCount", { hours })}</b>{hours === standard ? t("ops.settings.theStandard") : t("ops.settings.theStandardIs", { standard })}.</p>
      {canSet ? (
        <div className="form-row">
          <label>{t("ops.settings.hoursRange")}
            <input type="number" min={1} max={168} value={text} onChange={(e) => setText(e.target.value)} aria-label={t("ops.settings.hoursInAria", { title })} style={{ maxWidth: 110 }} />
          </label>{" "}
          <button className="btn" disabled={busy || !Number.isInteger(n) || n < 1 || n > 168} onClick={() => void save(n)}>{t("ops.settings.save")}</button>{" "}
          <button className="btn ghost" disabled={busy} onClick={() => void save(null)}>{t("ops.settings.useStandard")}</button>
        </div>
      ) : <small>{t("ops.settings.onlyAdminChange")}</small>}
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
    </Card>
  );
}

const WEEKDAY_KEYS: MessageKey[] = [
  "ops.settings.mon", "ops.settings.tue", "ops.settings.wed", "ops.settings.thu",
  "ops.settings.fri", "ops.settings.sat", "ops.settings.sun",
];

/** The clinic's working days and opening times (DEV-367, from the maruthi branch). */
function OpeningHours() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getBusinessHours, 60_000, version);
  const [days, setDays] = useState<number[] | null>(null);
  const [opens, setOpens] = useState<string | null>(null);
  const [closes, setCloses] = useState<string | null>(null);
  const [holidays, setHolidays] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  async function save(clear: boolean, d: number[], o: string, c: string, h: string) {
    setBusy(true); setError(""); setNote("");
    try {
      await setBusinessHours(clear ? null : {
        days: d, opens: o, closes: c, holidays: h.split(/[\s,]+/).filter(Boolean),
      });
      setNote(clear ? t("ops.settings.hoursCleared") : t("ops.settings.hoursSaved"));
      setDays(null); setOpens(null); setCloses(null); setHolidays(null); setVersion((v) => v + 1);
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Gate result={result}>
      {(b) => {
        const cur = b.business_hours;
        const d = days ?? cur?.days ?? [0, 1, 2, 3, 4];
        const o = opens ?? cur?.opens ?? "09:00";
        const c = closes ?? cur?.closes ?? "17:00";
        const h = holidays ?? (cur?.holidays ?? []).join(", ");
        return (
          <Card title={t("ops.settings.openingHoursTitle")} sub={t("ops.settings.openingHoursSub", { zone: b.zone })}>
            {b.zone_source !== "places" && <p><Pill kind="warn">{t("ops.settings.noSingleClock")}</Pill> {t("ops.settings.noSingleClockBody")}</p>}
            <p>{cur ? <>{t("ops.settings.todayPrefix")}<b>{cur.days.map((n) => t(WEEKDAY_KEYS[n])).join(", ")}</b>{t("ops.settings.openToClose", { opens: cur.opens, closes: cur.closes })}{cur.holidays.length ? t("ops.settings.holidaysCount", { count: cur.holidays.length }) : ""}.</>
              : t("ops.settings.notSetDeadlines")}</p>
            {b.can_set ? (
              <div className="form-row">
                <div role="group" aria-label={t("ops.settings.workingDaysAria")}>
                  {WEEKDAY_KEYS.map((key, n) => (
                    <label key={key} style={{ marginRight: 8 }}>
                      <input type="checkbox" checked={d.includes(n)}
                        onChange={() => setDays(d.includes(n) ? d.filter((x) => x !== n) : [...d, n].sort())} /> {t(key)}
                    </label>
                  ))}
                </div>
                <label>{t("ops.settings.opens")} <input type="time" value={o} onChange={(e) => setOpens(e.target.value)} aria-label={t("ops.settings.openingTimeAria")} /></label>{" "}
                <label>{t("ops.settings.closes")} <input type="time" value={c} onChange={(e) => setCloses(e.target.value)} aria-label={t("ops.settings.closingTimeAria")} /></label>
                <label style={{ display: "block" }}>{t("ops.settings.holidaysLabel")}
                  <input value={h} onChange={(e) => setHolidays(e.target.value)} aria-label={t("ops.settings.holidaysAria")} style={{ width: "100%" }} />
                </label>
                <button className="btn" disabled={busy || d.length === 0 || o >= c} onClick={() => void save(false, d, o, c, h)}>{t("ops.settings.save")}</button>{" "}
                <button className="btn ghost" disabled={busy || !cur} onClick={() => void save(true, d, o, c, h)}>{t("ops.settings.countEveryHour")}</button>
              </div>
            ) : <small>{t("ops.settings.onlyAdminChange")}</small>}
            {error && <div className="error" role="alert">{error}</div>}
            {note && <div className="success" role="status">{note}</div>}
          </Card>
        );
      }}
    </Gate>
  );
}

/** The weekly summary email to the clinic's administrators (DEV-392): counts only, small numbers
 *  hidden, sent once a week when the clinic turns it on. */
function WeeklySummary({ on, recipients, canSet, onSaved }: {
  on: boolean; recipients: number; canSet: boolean; onSaved: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function flip() {
    setBusy(true); setError("");
    try { await setWeeklyReport(!on); onSaved(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.settings.weeklyTitle")} sub={t("ops.settings.weeklySub")}>
      <p><Pill kind={on ? "ok" : "info"}>{on ? t("common.on") : t("common.off")}</Pill>{" "}
        {on && recipients === 0 ? t("ops.settings.weeklyNoRecipients")
          : on ? t(recipients === 1 ? "ops.settings.weeklyRecipientsOne" : "ops.settings.weeklyRecipientsMany", { count: recipients }) : t("ops.settings.weeklyNobody")}</p>
      {canSet && <button className="btn ghost" disabled={busy} onClick={() => void flip()}>{on ? t("ops.settings.turnItOff") : t("ops.settings.turnItOn")}</button>}
      {error && <div className="error" role="alert">{error}</div>}
    </Card>
  );
}


function BookingSystemCard() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getBookingSystem, 60_000, version);
  const [choice, setChoice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  async function save(value: string) {
    setBusy(true); setError(""); setNote("");
    try { await setBookingSystem(value); setNote("Saved. It applies to bookings asked about from now on."); setChoice(null); setVersion((v) => v + 1); }
    catch (e) { setError(e instanceof Error ? e.message : "That did not work"); }
    finally { setBusy(false); }
  }
  return (
    <Gate result={result}>
      {(b) => {
        const shown = choice ?? b.system;
        const current = b.options.find((o) => o.key === b.system)?.label ?? b.system;
        return (
          <Card title="Who confirms bookings" sub="By default your staff confirm each booking. A clinic can instead ask its own booking system: the booking is then confirmed only when that system says so itself.">
            <p>Today: <b>{current}</b>.</p>
            {b.can_set ? (
              <div className="form-row">
                <label>Confirmed by
                  <select value={shown} onChange={(e) => setChoice(e.target.value)} aria-label="Who confirms bookings">
                    {b.options.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
                  </select>
                </label>{" "}
                <button className="btn" disabled={busy || shown === b.system} onClick={() => void save(shown)}>Save</button>
              </div>
            ) : <small>Only your clinic administrator can change this.</small>}
            {error && <div className="error" role="alert">{error}</div>}
            {note && <div className="success" role="status">{note}</div>}
          </Card>
        );
      }}
    </Gate>
  );
}

const CAPABILITY_WORDS: Record<string, string> = {
  provider_directory: "Find a doctor", booking: "Booking", messaging: "Messages", referrals: "Referrals",
  waiting_list: "Waiting list", partner_booking: "Bookings confirmed by a partner's system",
  diagnostics: "Lab orders (diagnostics)", clinical_ai: "Clinical AI", record_exchange: "Sending records to partners",
};

function RegionCard({ region, canSet, onSaved }: { region: string; canSet: boolean; onSaved: () => void }) {
  const [value, setValue] = useState(region);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => setValue(region), [region]);
  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError("");
    try { await setRegion(value); onSaved(); } catch (err) { setError(err instanceof Error ? err.message : "Could not save"); }
    finally { setBusy(false); }
  }
  return (
    <Card title="Region" sub="The area this site serves, in your own words. Used only to count patients by region on the Dashboard.">
      {error && <div className="error" role="alert">{error}</div>}
      {canSet ? (
        <form className="form-row" onSubmit={(e) => void save(e)}>
          <label>Region<input value={value} maxLength={60} placeholder="North" onChange={(e) => setValue(e.target.value)} /></label>
          <button className="btn" type="submit" disabled={busy || value.trim() === region}>{busy ? "Saving…" : "Save"}</button>
        </form>
      ) : <p>{region ? <Pill kind="info">{region}</Pill> : "Not set."} Only your clinic administrator can change it.</p>}
    </Card>
  );
}

function UrgentContactCard({ value, canSet, onSaved }: { value: ClinicSettings["urgent_contact"]; canSet: boolean; onSaved: () => void }) {
  const [contact, setContact] = useState(value?.contact ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => setContact(value?.contact ?? ""), [value?.contact]);
  async function save() {
    setBusy(true); setError("");
    try { await setUrgentContact(contact); onSaved(); } catch (e) { setError(e instanceof Error ? e.message : "Could not save"); }
    finally { setBusy(false); }
  }
  return (
    <Card title="Urgent contact" sub="Who staff call when a critical result reaches no doctor by app, email or text. Confirm it at least every 30 days.">
      {error && <div className="error" role="alert">{error}</div>}
      <p><Pill kind={value?.stale ? "warn" : "ok"}>{value?.stale ? "needs confirming" : "current"}</Pill>{" "}
        {value?.confirmed_at ? `Last confirmed ${new Date(value.confirmed_at).toLocaleDateString()}.` : "Never confirmed."}</p>
      {canSet ? (
        <div className="form-row">
          <label>Phone or pager<input value={contact} maxLength={80} placeholder="+44 20 7946 0000 (on-call)" onChange={(e) => setContact(e.target.value)} /></label>
          <button className="btn" disabled={busy || contact.trim().length < 3} onClick={() => void save()}>{value?.contact === contact.trim() ? "Confirm it is still right" : "Save"}</button>
        </div>
      ) : <p>{value?.contact || "Not set."} Only your clinic administrator can change it.</p>}
    </Card>
  );
}

function PrivilegesCard({ on, canSet, onSaved }: { on: boolean; canSet: boolean; onSaved: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function flip() {
    setBusy(true); setError("");
    try { await setPrivilegesEnforced(!on); onSaved(); } catch (err) { setError(err instanceof Error ? err.message : "Could not save"); }
    finally { setBusy(false); }
  }
  return (
    <Card title="Doctors' privileges" sub="When enforced, a doctor can be given times for a service, and patients can book them, only while the doctor holds a privilege for that service here (Providers, then a doctor's credentials).">
      {error && <div className="error" role="alert">{error}</div>}
      <p><Pill kind={on ? "ok" : "info"}>{on ? "Enforced" : "Recorded only"}</Pill>{" "}
        {on ? "Times of a doctor without a privilege for the service cannot be added or booked." : "Privileges are kept as a record; booking works as before."}</p>
      {canSet ? <button className="btn ghost" disabled={busy} onClick={() => void flip()}>{on ? "Stop enforcing" : "Enforce privileges"}</button>
        : <small>Only your clinic administrator can change this.</small>}
    </Card>
  );
}

function PackCard({ market }: { market: NonNullable<ClinicSettings["market"]> }) {
  return (
    <Card title="What your country allows" sub={market.enforced
      ? `Set by Zoiko's signed country pack for ${market.country || "your country (not recorded yet)"}. Anything not switched on is refused when someone tries to start it.`
      : "Country packs are not enforced on this service, so booking, messages and referrals work everywhere. The list below is what a signed pack would allow."}>
      <ul className="checklist">
        {market.all.map((c) => (
          <li key={c}><Pill kind={market.on.includes(c) ? "ok" : "info"}>{market.on.includes(c) ? "On" : "Off"}</Pill> {CAPABILITY_WORDS[c] ?? c.replace(/_/g, " ")}</li>
        ))}
      </ul>
    </Card>
  );
}
export function Settings({ staff }: { staff: Staff | null }) {
  const [version, setVersion] = useState(0);
  const result = useLoad(getSettings, 60_000, version);
  if (!staff) return <NoStaff />;
  return (
    <Gate result={result}>
      {(s) => (
        <>
          <div className="hero"><div>
            <h1>{t("ops.nav.settings")}</h1>
            <p>{t("ops.settings.lead", { org: staff.organizationName })}</p>
          </div></div>
          <div className="grid">
            <Target hours={s.response_target_hours} standard={s.response_target_default ?? s.response_target_hours}
              canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)} />
            <Target key={`offer-${s.waitlist_offer_hours}`} hours={s.waitlist_offer_hours}
              standard={s.waitlist_offer_default ?? s.waitlist_offer_hours}
              canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)}
              title={t("ops.settings.offerTitle")} noun={t("ops.settings.offerNoun")} saveHours={setWaitlistOfferHours}
              sub={t("ops.settings.offerSub")} />
            <OpeningHours />
            <RegionCard region={s.region ?? ""} canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)} />
            <UrgentContactCard value={s.urgent_contact} canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)} />
            <PrivilegesCard on={s.privileges_enforced ?? false} canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)} />
            {s.market && <PackCard market={s.market} />}
            <BookingSystemCard />
            <Card title="Timing rules">
              <Table headers={["Rule", "Value", "What it does"]} empty=""
                rows={[
                  [t("ops.settings.ruleResponseTarget"), t("ops.settings.hoursCount", { hours: s.response_target_hours }), t("ops.settings.ruleResponseDesc")],
                  [t("ops.settings.ruleReminder"), t("ops.settings.hoursBefore", { hours: s.reminder_lead_hours }), t("ops.settings.ruleReminderDesc")],
                  [t("ops.settings.ruleWaitlistOffer"), t("ops.settings.hoursCount", { hours: s.waitlist_offer_hours }), t("ops.settings.ruleWaitlistOfferDesc")],
                ]} />
            </Card>
            <WeeklySummary on={!!s.weekly_report} recipients={s.weekly_report_recipients ?? 0}
              canSet={!!s.can_set_target} onSaved={() => setVersion((v) => v + 1)} />
            <Card title={t("ops.settings.dailyLateTitle")}>
              {s.late_email_recipients === 0
                ? <p><Pill kind="warn">{t("ops.settings.nobodyWouldReceive")}</Pill> {t("ops.settings.dailyLateNone")}</p>
                : <p>{t(s.late_email_recipients === 1 ? "ops.settings.dailyLateOne" : "ops.settings.dailyLateMany", { count: s.late_email_recipients })}</p>}
            </Card>
            <NameCard load={getDisplayName} onSave={saveDisplayName} onClear={clearDisplayName} />
            <EmailCard load={getEmailStatus} onSave={setEmail} onResend={resendVerification} />
            <ChangePassword onChange={changePassword} />
            <TwoStepCard api={twoStepApi} />
            <PushCard api={pushApi} sub={t("notices.pushSubStaff")} />
            <TwoStepRule />
            <SupportAccessCard />
            <SecurityCards call={securityCall} />
          </div>
        </>
      )}
    </Gate>
  );
}
