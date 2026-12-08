import { useCallback, useEffect, useState } from "react";
import { EmergencyUses } from "./CareCards";
import { delegateAction, getAccess, setConsent, type AccessData, type DelegateRow } from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const SCOPE: Record<string, MessageKey> = {
  appointments: "who.scopeAppointments", messages: "who.scopeMessages", referrals: "who.scopeReferrals", insurance: "who.scopeInsurance",
};
const scope = (s: string) => (SCOPE[s] ? t(SCOPE[s]) : s);
const DURATIONS: [MessageKey, number][] = [["who.untilIStop", 0], ["who.days30", 30], ["who.days90", 90], ["who.year1", 365]];
const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });

/** Who can see my information: what I have chosen to share, and who may act for me. I can give a family
 *  member LESS access or end it; giving more is the clinic's decision after it has seen proof. */
export function WhoCanSee() {
  const [data, setData] = useState<AccessData | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [days, setDays] = useState<Record<string, number>>({});
  const [editing, setEditing] = useState("");            // the delegate whose access is being narrowed
  const [keep, setKeep] = useState<string[]>([]);
  const [until, setUntil] = useState("");
  const [ending, setEnding] = useState("");

  const load = useCallback(async () => {
    try { setData(await getAccess()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function run(work: () => Promise<void>, success: string) {
    setBusy(true); setError(""); setNote("");
    try { await work(); setNote(success); setEditing(""); setEnding(""); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  function startNarrowing(d: DelegateRow) { setEditing(d.id); setKeep(d.scopes); setUntil(""); setEnding(""); }
  function toggle(scope: string) {
    setKeep((k) => (k.includes(scope) ? k.filter((s) => s !== scope) : [...k, scope]));
  }

  if (!data) return <Card title={t("who.title")}>{error ? <div className="error" role="alert">{error}</div> : <div className="empty">{t("common.loading")}</div>}</Card>;
  if (!data.person) return null;                         // a login with no record of its own: nothing to show
  const waiting = data.delegates.filter((d) => d.waiting_for_you);

  return (
    <>
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
      {waiting.map((d) => (
        <div key={d.id} className="notice" role="alert">
          <b>{t("who.comeOfAge", { age: data.age_of_majority })}</b> {t("who.comeOfAgeBody", { who: d.who, relationship: d.relationship })}
          <div className="form-row">
            <button className="btn" disabled={busy} onClick={() => void run(() => delegateAction(d.id, "keep"), t("who.theyKeep"))}>
              {t("who.letKeep")}<span className="sr-only"> ({d.who})</span></button>
            <button className="btn ghost" disabled={busy} onClick={() => void run(() => delegateAction(d.id, "end"), t("who.ended"))}>
              {t("who.endTheir")}<span className="sr-only"> ({d.who})</span></button>
          </div>
        </div>
      ))}
      <div className="grid"><EmergencyUses /></div>
      <div className="grid">
        <Card title={t("who.chosenTitle")} sub={t("who.chosenSub")}>
          {data.consents.map((c) => (
            <div key={c.purpose} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
              <div className="info">
                <b>{c.label}</b>{" "}
                {c.state === "granted" && <Pill kind="ok">{c.expires_at ? t("who.allowedUntil", { date: day(c.expires_at) }) : c.default_on && !c.chosen ? t("who.onNotChosen") : t("who.allowed")}</Pill>}
                {c.state === "expired" && <Pill kind="warn">{c.expires_at ? t("who.endedOn", { date: day(c.expires_at) }) : t("who.endedPill")}</Pill>}
                {c.state === "withdrawn" && <Pill kind="info">{t("who.notAllowed")}</Pill>}
              </div>
              <div className="form-row">
                {c.shared
                  ? <button className="btn ghost" disabled={busy} onClick={() => void run(() => setConsent(c.purpose, false), t("who.stopped"))}>
                      {c.no_label ?? t("who.stopSharing")}<span className="sr-only"> ({c.label})</span></button>
                  : <>
                      <label>{t("who.howLong")}
                        <select value={days[c.purpose] ?? 0} onChange={(e) => setDays({ ...days, [c.purpose]: Number(e.target.value) })}>
                          {DURATIONS.map(([text, n]) => <option key={n} value={n}>{t(text)}</option>)}
                        </select>
                      </label>
                      <button className="btn" disabled={busy} onClick={() => void run(() => setConsent(c.purpose, true, days[c.purpose] || undefined), t("common.saved"))}>
                        {c.yes_label ?? t("who.share")}<span className="sr-only"> ({c.label})</span></button>
                    </>}
              </div>
            </div>
          ))}
        </Card>
        <Card title={t("who.actTitle")} sub={t("who.actSub")}>
          {data.delegates.length === 0 ? <div className="empty">{t("who.nobody")}</div> : data.delegates.map((d) => (
            <div key={d.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
              <div className="info">
                <b>{d.who}</b> <small>({d.relationship})</small>{" "}
                {d.status === "active" && <Pill kind="ok">{t("who.hasAccess")}</Pill>}
                {d.status === "suspended" && <Pill kind="warn">{d.waiting_for_you ? t("who.pausedYou") : t("who.pausedClinic")}</Pill>}
                {d.status === "expired" && <Pill kind="info">{t("who.endedPill")}</Pill>}
                <small style={{ display: "block" }}>
                  {t("who.canUse", { what: d.scopes.map(scope).join(", ") || t("who.nothing") })}
                  {d.valid_until ? `. ${t("who.until", { date: day(d.valid_until) })}` : `. ${t("who.noEnd")}`}
                  {d.proof_kind ? `. ${t("who.proof", { kind: d.proof_kind.replace(/_/g, " ") })}` : ""}
                </small>
              </div>
              {editing === d.id ? (
                <div className="notice" role="group" aria-label={t("who.giveLessTo", { who: d.who })}>
                  <fieldset style={{ border: 0, padding: 0 }}>
                    <legend>{t("who.mayUse")}</legend>
                    {d.scopes.map((s) => (
                      <label key={s} style={{ marginInlineEnd: 12 }}>
                        <input type="checkbox" checked={keep.includes(s)} onChange={() => toggle(s)} /> {scope(s)}
                      </label>
                    ))}
                  </fieldset>
                  <label>{t("who.endOn")}
                    <input type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
                  </label>
                  <div className="form-row">
                    <button className="btn" disabled={busy} onClick={() => void run(() => delegateAction(d.id, "narrow", {
                      ...(keep.length !== d.scopes.length ? { scopes: keep } : {}), ...(until ? { valid_until: until } : {}) }),
                      keep.length === 0 ? t("who.ended") : t("who.reduced"))}>{t("who.save")}</button>
                    <button className="btn ghost" onClick={() => setEditing("")}>{t("who.cancel")}</button>
                  </div>
                  {keep.length === 0 && <small>{t("who.everythingEnds")}</small>}
                </div>
              ) : ending === d.id ? (
                <div className="notice" role="group" aria-label={t("who.endAccessOf", { who: d.who })}>
                  {t("who.endConfirm", { who: d.who })}
                  <div className="form-row">
                    <button className="btn" disabled={busy} onClick={() => void run(() => delegateAction(d.id, "end"), t("who.ended"))}>{t("who.yesEnd")}</button>
                    <button className="btn ghost" onClick={() => setEnding("")}>{t("who.cancel")}</button>
                  </div>
                </div>
              ) : (d.status !== "expired" && !d.waiting_for_you) && (
                <div className="form-row">
                  <button className="btn ghost" disabled={busy} onClick={() => startNarrowing(d)}>{t("who.giveLess")}<span className="sr-only"> ({d.who})</span></button>
                  <button className="btn ghost" disabled={busy} onClick={() => { setEnding(d.id); setEditing(""); }}>{t("who.endAccess")}<span className="sr-only"> ({d.who})</span></button>
                </div>
              )}
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
