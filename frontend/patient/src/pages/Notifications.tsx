import { useEffect, useState } from "react";
import { getEmailNotices, markNotificationRead, setEmailNotices, confirmPhoneCode, sendPhoneCode, setQuietHours, setTexts, type EmailNotices, type Notice } from "../api";
import { language, t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { Card, Pill, type PillKind } from "../ui";
import { currentSubscription, getPush, pushSupported, turnOff, turnOnHere } from "../push";
import type { PushState } from "../api";

// Keys only: the words are looked up when the screen is drawn, in the chosen language.
const KIND: Record<string, { label: MessageKey; kind: PillKind }> = {
  booking_requested: { label: "notices.kind.requested", kind: "warn" },
  booking_confirmed: { label: "notices.kind.confirmed", kind: "ok" },
  booking_cancelled: { label: "notices.kind.cancelled", kind: "bad" },
  booking_rescheduled: { label: "notices.kind.moved", kind: "info" },
  booking_reminder: { label: "notices.kind.reminder", kind: "warn" },
  waitlist_offer: { label: "notices.kind.timeOpen", kind: "ok" },
  family_approved: { label: "notices.kind.family", kind: "ok" },
  message_received: { label: "notices.kind.message", kind: "info" },
  family_rejected: { label: "notices.kind.family", kind: "warn" },
  booking_attended: { label: "notices.kind.attended", kind: "ok" },
  booking_no_show: { label: "notices.kind.missed", kind: "bad" },
  referral_issued: { label: "notices.kind.referral", kind: "info" },
  referral_accepted: { label: "notices.kind.referralAccepted", kind: "ok" },
  referral_needs_info: { label: "notices.kind.referral", kind: "warn" },
  referral_declined: { label: "notices.kind.referralDeclined", kind: "bad" },
};

function when(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString(language(), { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

const HERE_KEY = "zoiko.push.thisDevice";
function hereId(): string { try { return localStorage.getItem(HERE_KEY) ?? ""; } catch { return ""; } }
function rememberHere(id: string) { try { if (id) localStorage.setItem(HERE_KEY, id); else localStorage.removeItem(HERE_KEY); } catch { /* private window */ } }

/** Push notifications on this device and the others the patient turned on (A11). The alert only
 *  ever says there is an update to sign in for. */
function PushSwitch() {
  const [state, setState] = useState<PushState | null>(null);
  const [subscribed, setSubscribed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    getPush().then(setState).catch(() => setState(null));
    currentSubscription().then((s) => setSubscribed(Boolean(s))).catch(() => setSubscribed(false));
  }, []);
  if (!state || !state.available) return null;
  const here = state.devices.find((d) => d.id === hereId() && subscribed);
  async function on() {
    if (!state) return;
    setBusy(true); setError("");
    try { const got = await turnOnHere(state); rememberHere(got.this_device ?? ""); setSubscribed(true); setState(got); }
    catch (e) { setError(e instanceof Error && e.message === "denied" ? t("notices.pushDenied") : t("common.couldNotChange")); }
    finally { setBusy(false); }
  }
  async function off(id: string) {
    setBusy(true); setError("");
    try { const mine = id === hereId(); const got = await turnOff(id, mine); if (mine) { rememberHere(""); setSubscribed(false); } setState(got); }
    catch { setError(t("common.couldNotChange")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("notices.pushTitle")} sub={t("notices.pushSub")}>
      {!pushSupported() ? <p className="sub">{t("notices.pushUnsupported")}</p>
        : here ? <p><Pill kind="ok">{t("notices.pushOnHere")}</Pill></p>
        : <button className="btn" disabled={busy} onClick={() => void on()}>{t("notices.pushTurnOn")}</button>}
      {state.devices.length > 0 && (
        <ul style={{ margin: "8px 0 0", paddingLeft: 18 }}>
          {state.devices.map((d) => (
            <li key={d.id} style={{ margin: "4px 0" }}>
              {d.label || t("notices.pushDevice")}{d.id === here?.id ? ` (${t("notices.pushThisDevice")})` : ""}{" "}
              <small>{t("notices.pushSince", { date: d.since.slice(0, 10) })}</small>{" "}
              <button className="btn ghost" disabled={busy} onClick={() => void off(d.id)}>{t("notices.pushTurnOff")}</button>
            </li>
          ))}
        </ul>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </Card>
  );
}

/** The switch for short emails ("something changed, sign in to see"). Off until turned on, and it
 *  needs an email address the patient has confirmed (My Profile). */
function EmailSwitch({ goToProfile }: { goToProfile: () => void }) {
  const [state, setState] = useState<EmailNotices | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    getEmailNotices().then(setState).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);

  async function change(enabled: boolean) {
    setBusy(true); setError("");
    try { setState(await setEmailNotices(enabled)); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotChange")); }
    finally { setBusy(false); }
  }

  const [times, setTimes] = useState({ start: "22:00", end: "07:00" });
  const [codeSent, setCodeSent] = useState(false);
  const [code, setCode] = useState("");
  useEffect(() => {
    if (state?.quiet) setTimes({ start: state.quiet.start, end: state.quiet.end });
  }, [state?.quiet]);
  async function saveQuiet(clear: boolean) {
    setBusy(true); setError("");
    try {
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
      setState(await setQuietHours(clear ? null : { start: times.start, end: times.end, zone }));
    } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotChange")); }
    finally { setBusy(false); }
  }

  return (
    <Card title={t("notices.emailTitle")}
      sub={t("notices.emailSub")}>
      {state === null ? <div className="empty">{error || t("common.loading")}</div> : (
        <>
          <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <input type="checkbox" checked={state.enabled} disabled={busy} onChange={(e) => void change(e.target.checked)} />
            {t("notices.sendEmails")}
          </label>
          {state.enabled && (
            <label style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 8 }}>
              <input type="checkbox" checked={state.texts} disabled={busy}
                onChange={async (e) => { const on = e.target.checked; setBusy(true); setError(""); try { setState(await setTexts(on)); } catch (err) { setError(err instanceof Error ? err.message : t("common.couldNotChange")); } finally { setBusy(false); } }} />
              {t("notices.alsoText")}
            </label>
          )}
          {state.enabled && state.texts && (state.phone_verified ? (
            <p className="sub">{t("notices.phoneVerified")}</p>
          ) : (
            <div className="form-row" style={{ marginTop: 8 }}>
              <span className="sub">{t("notices.proveNumber")}</span>
              {codeSent ? (
                <>
                  <input aria-label={t("notices.codeLabel")} inputMode="numeric" maxLength={6} value={code}
                    onChange={(e) => setCode(e.target.value.replace(/[^0-9]/g, ""))} />
                  <button className="btn" disabled={busy || code.length !== 6}
                    onClick={async () => { setBusy(true); setError(""); try { await confirmPhoneCode(code); setState(await getEmailNotices()); setCodeSent(false); setCode(""); } catch { setError(t("notices.codeWrong")); } finally { setBusy(false); } }}>
                    {t("common.confirm")}
                  </button>
                </>
              ) : (
                <button className="btn ghost" disabled={busy}
                  onClick={async () => { setBusy(true); setError(""); try { await sendPhoneCode(); setCodeSent(true); } catch { setError(t("notices.codeNotSent")); } finally { setBusy(false); } }}>
                  {t("notices.textMeCode")}
                </button>
              )}
            </div>
          ))}
          {state.enabled && !state.can_email && (
            <p><Pill kind="warn">{t("notices.noAddress")}</Pill> {t("notices.addAddress")} <button className="link" onClick={goToProfile}>{t("notices.myProfile")}</button>.</p>
          )}
          {state.enabled && (
            <fieldset style={{ border: 0, padding: 0, margin: "12px 0 0" }}>
              <legend><b>{t("notices.quietHours")}</b></legend>
              <p className="sub">{t("notices.quietLead")}</p>
              <div className="form-row">
                <label>{t("notices.from")} <input type="time" value={times.start} disabled={busy} onChange={(e) => setTimes({ ...times, start: e.target.value })} /></label>
                <label>{t("notices.until")} <input type="time" value={times.end} disabled={busy} onChange={(e) => setTimes({ ...times, end: e.target.value })} /></label>
                <button className="btn" disabled={busy || !times.start || !times.end || times.start === times.end} onClick={() => void saveQuiet(false)}>{t("notices.saveQuiet")}</button>
                {state.quiet && <button className="btn ghost" disabled={busy} onClick={() => void saveQuiet(true)}>{t("common.clear")}</button>}
              </div>
              {state.quiet && <p className="sub">{t("notices.quietFrom", { start: state.quiet.start, end: state.quiet.end, zone: state.quiet.zone })}</p>}
            </fieldset>
          )}
          {error && <div className="error" role="alert">{error}</div>}
        </>
      )}
    </Card>
  );
}

export function Notifications({ notices, unread, onChanged, goToProfile }: {
  notices: Notice[]; unread: number; onChanged: () => Promise<void>; goToProfile: () => void;
}) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  async function read(ids: string[]) {
    setError("");
    try {
      for (const id of ids) {
        setBusy(id);
        await markNotificationRead(id);
      }
      await onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.couldNotUpdate"));
    } finally { setBusy(""); }
  }

  const unreadIds = notices.filter((n) => !n.read).map((n) => n.id);
  return (
    <>
      <div className="hero">
        <div>
          <h1>{t("notices.title")}</h1>
          <p>{t("notices.lead")} {unread > 0 ? <b>{t("notices.unread", { count: unread })}</b> : t("notices.caughtUp")}</p>
        </div>
        <span className="spacer" />
        <button className="btn ghost" disabled={unreadIds.length === 0 || busy !== ""} onClick={() => void read(unreadIds)}>
          {t("notices.markAll")}
        </button>
      </div>
      {error && <div className="error">{error}</div>}
      <div className="grid">
        <EmailSwitch goToProfile={goToProfile} />
        <PushSwitch />
        <Card title={t(notices.length === 1 ? "notices.countOne" : "notices.countMany", { count: notices.length })}>
          {notices.length === 0 ? <div className="empty">{t("notices.empty")}</div> : notices.map((n) => (
            <div key={n.id} className={`appt note ${n.read ? "" : "unread"}`}>
              <div className="info">
                <b>{!n.read && <span className="unread-dot" role="img" aria-label={t("notices.unreadMark")} />}{n.title}</b>
                <small>{n.body}</small>
                <small>{when(n.created_at)}</small>
              </div>
              <Pill kind={(KIND[n.kind] ?? { kind: "info" as PillKind }).kind}>{KIND[n.kind] ? t(KIND[n.kind].label) : n.kind}</Pill>
              {!n.read && (
                <button className="btn ghost" disabled={busy === n.id} onClick={() => void read([n.id])}>{t("notices.markRead")}</button>
              )}
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
