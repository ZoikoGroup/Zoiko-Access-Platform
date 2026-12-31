import { useEffect, useState } from "react";
import { changePassword, clearDisplayName, getDisplayName, getEmailStatus, getSettings, resendVerification, saveDisplayName, setEmail, setResponseTarget, setWaitlistOfferHours, setWeeklyReport, setClinicQuietHours, setUrgentChannels, getBusinessHours, setBusinessHours, getTwoStepRule, setTwoStepRule, getSsoRule, setSsoRule, setSsoDomains, getIdentityRule, setIdentityRule, twoStepApi, getSupportAccess, supportAccessStep, type SupportAccessRow, type Staff, getBookingSystem, setBookingSystem, setPrivilegesEnforced, setNation, setRegion, setUrgentContact, securityCall } from "../api";
import { TwoStepCard } from "@shared/TwoStep";
import { SecurityCards } from "@shared/Security";
import { ChangePassword } from "../ChangePassword";
import { EmailCard } from "../EmailCard";
import { NameCard } from "../NameCard";
import { IncidentNoticesCard } from "../IncidentNoticesCard";
import type { ClinicSettings } from "../types";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill, Table } from "../ui";
import { NoStaff } from "./Appointments";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { CriticalCoverCard } from "./CriticalCover";
import { LanguagePicker } from "@shared/LanguagePicker";

/** The customer's rule (DEV-614): every staff login must use the organization's own sign-in.
 *  Only the administrator changes it, and must have linked their own first. */
function SsoRule() {
  const [version, setVersion] = useState(0);
  const rule = useLoad(getSsoRule, 60_000, version);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(required: boolean) {
    setBusy(true); setError("");
    try { await setSsoRule(required); setVersion((v) => v + 1); }
    catch (e) {
      const err = e as { code?: string; fields?: string[] };
      setError(err.code === "CONFLICT_VERSION"
        ? t(err.fields?.includes("provider") ? "ops.settings.ssoNoProvider" : "ops.settings.ssoLinkOwnFirst")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const [domains, setDomains] = useState<string | null>(null);
  async function saveDomains(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const list = (domains ?? "").split(/[\s,;]+/).map((d) => d.trim()).filter(Boolean);
    try { await setSsoDomains(list); setDomains(null); setVersion((v) => v + 1); }
    catch (e2) {
      const err = e2 as { code?: string };
      setError(err.code === "VALIDATION_FAILED" ? t("ops.settings.ssoDomainsBad") : e2 instanceof Error ? e2.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const r = rule.data;
  if (r && !r.required && r.providers_offered === 0) return null;   // nothing to choose
  return (
    <Card title={t("ops.settings.ssoAllTitle")} sub={t("ops.settings.ssoAllSub")}>
      {!r ? <p>{t("common.loading")}</p> : <>
        <p><Pill kind={r.required ? (r.enforced ? "ok" : "warn") : "info"}>{r.required ? t("ops.settings.required") : t("ops.settings.notRequired")}</Pill>{" "}
          {t(r.staff_without_sso === 1 ? "ops.settings.withoutSsoOne" : "ops.settings.withoutSsoMany", { count: r.staff_without_sso })}
          {r.required && r.staff_without_sso > 0 ? t("ops.settings.ssoLinkNextSignIn") : ""}.</p>
        {r.required && !r.enforced && <p className="muted">{t("ops.settings.ssoNotEnforced")}</p>}
        {r.outage_until && <p role="status"><Pill kind="warn">{t("ops.settings.ssoOutageOpen")}</Pill> {t("ops.settings.ssoOutageUntil", { time: new Date(r.outage_until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) })}</p>}
        {r.can_set && <div style={{ display: "flex", gap: 8 }}>
          {r.required
            ? <button className="btn ghost" type="button" disabled={busy} onClick={() => void save(false)}>{t("ops.settings.stopRequiring")}</button>
            : <button className="btn" type="button" disabled={busy || !r.mine_linked} onClick={() => void save(true)}>{t("ops.settings.requireAll")}</button>}
        </div>}
        {r.can_set && !r.required && !r.mine_linked && <p className="muted">{t("ops.settings.ssoLinkOwnFirst")}</p>}
        <p className="muted">{(r.domains ?? []).length ? t("ops.settings.ssoDomainsSet", { domains: (r.domains ?? []).join(", ") }) : t("ops.settings.ssoDomainsAny")}</p>
        {r.can_set && <form onSubmit={(e) => void saveDomains(e)} style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <label style={{ flex: 1, minWidth: 220 }}>{t("ops.settings.ssoDomainsLabel")}
            <input value={domains ?? (r.domains ?? []).join(", ")} placeholder="northclinic.nhs.uk" onChange={(e) => setDomains(e.target.value)} />
          </label>
          <button className="btn ghost" type="submit" disabled={busy || domains === null}>{t("ops.settings.ssoDomainsSave")}</button>
        </form>}
        {error && <div className="error" role="alert">{error}</div>}
      </>}
    </Card>
  );
}

/** The customer's rule (DEV-671, GHE-06 AT-01): patients see their own clinical records only once
 *  someone here has checked their identity. Off until the administrator turns it on. */
function IdentityRule() {
  const [version, setVersion] = useState(0);
  const rule = useLoad(getIdentityRule, 60_000, version);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(required: boolean) {
    setBusy(true); setError("");
    try { await setIdentityRule(required); setVersion((v) => v + 1); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  const r = rule.data;
  return (
    <Card title={t("ops.settings.idRuleTitle")} sub={t("ops.settings.idRuleSub")}>
      {!r ? <p>{t("common.loading")}</p> : <>
        <p><Pill kind={r.required ? "ok" : "info"}>{r.required ? t("ops.settings.required") : t("ops.settings.notRequired")}</Pill>{" "}
          {t(r.patients_unchecked === 1 ? "ops.settings.idRuleUncheckedOne" : "ops.settings.idRuleUncheckedMany", { count: r.patients_unchecked })}
          {r.required && r.patients_unchecked > 0 ? t("ops.settings.idRuleHeldNow") : ""}.</p>
        {r.can_set && <div style={{ display: "flex", gap: 8 }}>
          {r.required
            ? <button className="btn ghost" type="button" disabled={busy} onClick={() => void save(false)}>{t("ops.settings.stopRequiring")}</button>
            : <button className="btn" type="button" disabled={busy} onClick={() => void save(true)}>{t("ops.settings.idRuleRequire")}</button>}
        </div>}
        {error && <div className="error" role="alert">{error}</div>}
      </>}
    </Card>
  );
}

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
                {r.working_from && <small>{t("ops.settings.supportWorkingFrom", { country: r.working_from })}</small>}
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
                    <label key={key} style={{ marginInlineEnd: 8 }}>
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

/** Which channels count for an urgent (critical-result) alert to the clinic's doctors (GHE-13 T-59,
 *  DEV-730). Email, text and push are all on until the administrator narrows them; email or text
 *  must stay on because a push is never confirmed as seen. */
const URGENT = ["email", "text", "push"] as const;
function UrgentChannelsCard() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getBusinessHours, 60_000, version);
  const [chosen, setChosen] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  async function save(list: string[]) {
    setBusy(true); setError(""); setNote("");
    try { await setUrgentChannels(list); setNote(t("ops.settings.urgentSaved")); setChosen(null); setVersion((v) => v + 1); }
    catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Gate result={result}>
      {(b) => {
        const now = chosen ?? b.urgent_channels ?? [...URGENT];
        const ok = now.includes("email") || now.includes("text");
        return (
          <Card title={t("ops.settings.urgentTitle")} sub={t("ops.settings.urgentSub")}>
            <fieldset disabled={!b.can_set || busy} style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className="sub">{t("ops.settings.urgentLegend")}</legend>
              {URGENT.map((c) => (
                <label key={c} style={{ display: "flex", flexDirection: "row", gap: 8, alignItems: "center" }}>
                  <input type="checkbox" style={{ width: "auto" }} checked={now.includes(c)}
                    onChange={(ev) => setChosen(ev.target.checked ? [...now, c] : now.filter((x) => x !== c))} />
                  {t(`ops.settings.urgent_${c}`)}
                </label>
              ))}
            </fieldset>
            {!ok && <div className="error" role="alert">{t("ops.settings.urgentNeedOne")}</div>}
            {b.can_set
              ? <div><button className="btn" disabled={busy || !ok || chosen === null} onClick={() => void save(now)}>{t("ops.settings.save")}</button></div>
              : <small>{t("ops.settings.onlyAdminChange")}</small>}
            {error && <div className="error" role="alert">{error}</div>}
            {note && <div className="success" role="status">{note}</div>}
          </Card>
        );
      }}
    </Gate>
  );
}

/** Quiet hours for routine reminders and clinic news (GHE-16 TC30, DEV-642). A patient's own hours
 *  come first, then these, then the country's. Urgent and appointment-change notices never wait. */
function QuietHoursCard() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getBusinessHours, 60_000, version);
  const [start, setStart] = useState<string | null>(null);
  const [end, setEnd] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  async function save(clear: boolean, s: string, e: string) {
    setBusy(true); setError(""); setNote("");
    try {
      await setClinicQuietHours(clear ? null : { start: s, end: e });
      setNote(clear ? t("ops.settings.quietCleared") : t("ops.settings.quietSaved"));
      setStart(null); setEnd(null); setVersion((v) => v + 1);
    } catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Gate result={result}>
      {(b) => {
        const cur = b.quiet_hours;
        const s = start ?? cur?.start ?? "21:00";
        const e = end ?? cur?.end ?? "08:00";
        const country = b.country_quiet_hours;
        return (
          <Card title={t("ops.settings.quietTitle")} sub={t("ops.settings.quietSub", { zone: b.zone })}>
            <p>{cur ? t("ops.settings.quietToday", { start: cur.start, end: cur.end }) : t("ops.settings.quietNone")}</p>
            {country && <p><Pill kind="info">{t("ops.settings.quietCountry")}</Pill>{" "}
              {t("ops.settings.quietCountryBody", { start: country.start, end: country.end, zone: country.zone })}</p>}
            {b.can_set ? (
              <div className="form-row">
                <label>{t("ops.settings.quietFrom")} <input type="time" value={s} onChange={(ev) => setStart(ev.target.value)} aria-label={t("ops.settings.quietFromAria")} /></label>{" "}
                <label>{t("ops.settings.quietTo")} <input type="time" value={e} onChange={(ev) => setEnd(ev.target.value)} aria-label={t("ops.settings.quietToAria")} /></label>{" "}
                <button className="btn" disabled={busy || s === e} onClick={() => void save(false, s, e)}>{t("ops.settings.save")}</button>{" "}
                <button className="btn ghost" disabled={busy || !cur} onClick={() => void save(true, s, e)}>{t("ops.settings.quietClear")}</button>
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
    try { await setBookingSystem(value); setNote(t("ops.set2.savedBooking")); setChoice(null); setVersion((v) => v + 1); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Gate result={result}>
      {(b) => {
        const shown = choice ?? b.system;
        const current = b.options.find((o) => o.key === b.system)?.label ?? b.system;
        return (
          <Card title={t("ops.set2.whoConfirms")} sub={t("ops.set2.whoConfirmsSub")}>
            <p>{t("ops.set2.today")} <b>{current}</b>.</p>
            {b.can_set ? (
              <div className="form-row">
                <label>{t("ops.set2.confirmedBy")}
                  <select value={shown} onChange={(e) => setChoice(e.target.value)} aria-label={t("ops.set2.whoConfirms")}>
                    {b.options.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
                  </select>
                </label>{" "}
                <button className="btn" disabled={busy || shown === b.system} onClick={() => void save(shown)}>{t("ops.settings.save")}</button>
              </div>
            ) : <small>{t("ops.set2.adminOnlyThis")}</small>}
            {error && <div className="error" role="alert">{error}</div>}
            {note && <div className="success" role="status">{note}</div>}
          </Card>
        );
      }}
    </Gate>
  );
}

const CAPABILITY_WORDS: Record<string, MessageKey> = {
  provider_directory: "ops.set2.capDirectory", booking: "ops.set2.capBooking", messaging: "ops.set2.capMessaging", referrals: "ops.set2.capReferrals",
  waiting_list: "ops.set2.capWaiting", partner_booking: "ops.set2.capPartnerBooking",
  diagnostics: "ops.set2.capDiagnostics", clinical_ai: "ops.set2.capAi", record_exchange: "ops.set2.capRecords",
};

function RegionCard({ region, canSet, onSaved }: { region: string; canSet: boolean; onSaved: () => void }) {
  const [value, setValue] = useState(region);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => setValue(region), [region]);
  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError("");
    try { await setRegion(value); onSaved(); } catch (err) { setError(err instanceof Error ? err.message : t("ops.set2.couldNotSave")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.set2.region")} sub={t("ops.set2.regionSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {canSet ? (
        <form className="form-row" onSubmit={(e) => void save(e)}>
          <label>{t("ops.set2.region")}<input value={value} maxLength={60} placeholder={t("ops.set2.regionPlaceholder")} onChange={(e) => setValue(e.target.value)} /></label>
          <button className="btn" type="submit" disabled={busy || value.trim() === region}>{busy ? t("ops.set2.saving") : t("ops.settings.save")}</button>
        </form>
      ) : <p>{region ? <Pill kind="info">{region}</Pill> : t("ops.set2.notSet")} {t("ops.set2.adminOnlyIt")}</p>}
    </Card>
  );
}

function NationCard({ nation, nations, canSet, onSaved }: { nation: string; nations: { code: string; name: string }[]; canSet: boolean; onSaved: () => void }) {
  const [value, setValue] = useState(nation);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => setValue(nation), [nation]);
  const name = nations.find((n) => n.code === nation)?.name ?? nation;
  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError("");
    try { await setNation(value); onSaved(); } catch (err) { setError(err instanceof Error ? err.message : t("ops.set2.couldNotSave")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.set2.nation")} sub={t("ops.set2.nationSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {canSet ? (
        <form className="form-row" onSubmit={(e) => void save(e)}>
          <label>{t("ops.set2.nation")}
            <select value={value} onChange={(e) => setValue(e.target.value)}>
              <option value="">{t("ops.set2.notSet")}</option>
              {nations.map((n) => <option key={n.code} value={n.code}>{n.name}</option>)}
            </select>
          </label>
          <button className="btn" type="submit" disabled={busy || value === nation}>{busy ? t("ops.set2.saving") : t("ops.settings.save")}</button>
        </form>
      ) : <p>{nation ? <Pill kind="info">{name}</Pill> : t("ops.set2.notSet")} {t("ops.set2.adminOnlyIt")}</p>}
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
    try { await setUrgentContact(contact); onSaved(); } catch (e) { setError(e instanceof Error ? e.message : t("ops.set2.couldNotSave")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.set2.urgent")} sub={t("ops.set2.urgentSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      <p><Pill kind={value?.stale ? "warn" : "ok"}>{value?.stale ? t("ops.set2.needsConfirming") : t("ops.set2.current")}</Pill>{" "}
        {value?.confirmed_at ? t("ops.set2.lastConfirmed", { date: new Date(value.confirmed_at).toLocaleDateString() }) : t("ops.set2.neverConfirmed")}</p>
      {canSet ? (
        <div className="form-row">
          <label>{t("ops.set2.phoneOrPager")}<input value={contact} maxLength={80} placeholder="+44 20 7946 0000 (on-call)" onChange={(e) => setContact(e.target.value)} /></label>
          <button className="btn" disabled={busy || contact.trim().length < 3} onClick={() => void save()}>{value?.contact === contact.trim() ? t("ops.set2.stillRight") : t("ops.settings.save")}</button>
        </div>
      ) : <p>{value?.contact || t("ops.set2.notSet")} {t("ops.set2.adminOnlyIt")}</p>}
    </Card>
  );
}

function PrivilegesCard({ on, canSet, onSaved }: { on: boolean; canSet: boolean; onSaved: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function flip() {
    setBusy(true); setError("");
    try { await setPrivilegesEnforced(!on); onSaved(); } catch (err) { setError(err instanceof Error ? err.message : t("ops.set2.couldNotSave")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.set2.priv")} sub={t("ops.set2.privSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      <p><Pill kind={on ? "ok" : "info"}>{on ? t("ops.set2.enforced") : t("ops.set2.recordedOnly")}</Pill>{" "}
        {on ? t("ops.set2.enforcedBody") : t("ops.set2.recordedBody")}</p>
      {canSet ? <button className="btn ghost" disabled={busy} onClick={() => void flip()}>{on ? t("ops.set2.stopEnforcing") : t("ops.set2.enforce")}</button>
        : <small>{t("ops.set2.adminOnlyThis")}</small>}
    </Card>
  );
}

function PackCard({ market }: { market: NonNullable<ClinicSettings["market"]> }) {
  return (
    <Card title={t("ops.set2.pack")} sub={market.enforced
      ? t("ops.set2.packEnforced", { country: market.country || t("ops.set2.packNoCountry") })
      : t("ops.set2.packOff")}>
      <ul className="checklist">
        {market.all.map((c) => (
          <li key={c}><Pill kind={market.on.includes(c) ? "ok" : "info"}>{market.on.includes(c) ? t("common.on") : t("common.off")}</Pill> {CAPABILITY_WORDS[c] ? t(CAPABILITY_WORDS[c]) : c.replace(/_/g, " ")}</li>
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
            <IncidentNoticesCard />
            <Target hours={s.response_target_hours} standard={s.response_target_default ?? s.response_target_hours}
              canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)} />
            <Target key={`offer-${s.waitlist_offer_hours}`} hours={s.waitlist_offer_hours}
              standard={s.waitlist_offer_default ?? s.waitlist_offer_hours}
              canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)}
              title={t("ops.settings.offerTitle")} noun={t("ops.settings.offerNoun")} saveHours={setWaitlistOfferHours}
              sub={t("ops.settings.offerSub")} />
            <OpeningHours />
            <QuietHoursCard />
            <UrgentChannelsCard />
            <RegionCard region={s.region ?? ""} canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)} />
            <NationCard nation={s.nation ?? ""} nations={s.nations ?? []} canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)} />
            <UrgentContactCard value={s.urgent_contact} canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)} />
            <PrivilegesCard on={s.privileges_enforced ?? false} canSet={s.can_set_target ?? false} onSaved={() => setVersion((v) => v + 1)} />
            {s.market && <PackCard market={s.market} />}
            <BookingSystemCard />
            {s.can_set_target && <CriticalCoverCard />}
            <Card title={t("ops.set2.timing")}>
              <Table headers={[t("ops.set2.colRule"), t("ops.set2.colValue"), t("ops.set2.colWhat")]} empty=""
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
            <Card title={t("sh.lang.label")}><LanguagePicker /></Card>
            <ChangePassword onChange={changePassword} />
            <TwoStepCard api={twoStepApi} />
            <TwoStepRule />
            <SsoRule />
            <IdentityRule />
            <SupportAccessCard />
            <SecurityCards call={securityCall} />
          </div>
        </>
      )}
    </Gate>
  );
}
