// Push notifications on this device and the login's others (A11): a card any app can show. The
// server sends only a fixed line (an update to sign in for, or something that needs a person), so
// the card never promises more. Each app gives its own three API calls.
import { useEffect, useState } from "react";
import { t } from "./i18n";
import { Card, Pill } from "./ui";

export interface PushDevice { id: string; label: string; since: string }
export interface PushState { available: boolean; public_key: string; devices: PushDevice[]; this_device?: string }
export interface PushApi {
  get: () => Promise<PushState>;
  subscribe: (subscription: PushSubscriptionJSON, label: string) => Promise<PushState>;
  off: (deviceId: string) => Promise<PushState>;
}

const WORKER = "/push-sw.js";
const HERE_KEY = "zoiko.push.thisDevice";

export const pushSupported = () =>
  typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

function hereId(): string { try { return localStorage.getItem(HERE_KEY) ?? ""; } catch { return ""; } }
function rememberHere(id: string) {
  try { if (id) localStorage.setItem(HERE_KEY, id); else localStorage.removeItem(HERE_KEY); } catch { /* private window */ }
}

function keyBytes(base64url: string): Uint8Array {
  const pad = "=".repeat((4 - (base64url.length % 4)) % 4);
  const raw = atob((base64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

/** A short name so a person can tell their devices apart (no identifiers). */
function deviceLabel(): string {
  const ua = navigator.userAgent;
  const browser = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Browser";
  const system = /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iPhone or iPad" : /Windows/.test(ua) ? "Windows" : /Mac OS/.test(ua) ? "Mac" : /Linux/.test(ua) ? "Linux" : "";
  return system ? `${browser} on ${system}` : browser;
}

async function currentSubscription(): Promise<PushSubscription | null> {
  if (!pushSupported()) return null;
  const reg = await navigator.serviceWorker.getRegistration(WORKER);
  return reg ? reg.pushManager.getSubscription() : null;
}

/** `urgent` is for doctors and clinic staff (A11b): the same card, titled "Urgent alerts on this
 *  device", whose alerts are a critical result or a decision an administrator owes. */
export function PushCard({ api, sub, urgent = false }: { api: PushApi; sub?: string; urgent?: boolean }) {
  const [state, setState] = useState<PushState | null>(null);
  const [subscribed, setSubscribed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    api.get().then(setState).catch(() => setState(null));
    currentSubscription().then((s) => setSubscribed(Boolean(s))).catch(() => setSubscribed(false));
  }, [api]);
  if (!state || !state.available) return null;           // this server has no push set up
  const here = state.devices.find((d) => d.id === hereId() && subscribed);

  async function on() {
    if (!state) return;
    setBusy(true); setError("");
    try {
      if (!pushSupported() || !state.public_key) throw new Error("unsupported");
      if (await Notification.requestPermission() !== "granted") throw new Error("denied");
      const reg = await navigator.serviceWorker.register(WORKER);
      const sub = (await reg.pushManager.getSubscription()) ?? await reg.pushManager.subscribe({
        userVisibleOnly: true, applicationServerKey: keyBytes(state.public_key) as BufferSource,
      });
      const got = await api.subscribe(sub.toJSON(), deviceLabel());
      rememberHere(got.this_device ?? ""); setSubscribed(true); setState(got);
    } catch (e) {
      setError(e instanceof Error && e.message === "denied" ? t("notices.pushDenied") : t("common.couldNotChange"));
    } finally { setBusy(false); }
  }
  async function off(id: string) {
    setBusy(true); setError("");
    try {
      const mine = id === hereId();
      if (mine) { const sub = await currentSubscription(); await sub?.unsubscribe(); rememberHere(""); setSubscribed(false); }
      setState(await api.off(id));
    } catch { setError(t("common.couldNotChange")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t(urgent ? "push.title" : "notices.pushTitle")} sub={sub ?? t(urgent ? "notices.pushSubStaff" : "notices.pushSub")}>
      {!pushSupported() ? <p className="sub">{t("notices.pushUnsupported")}</p>
        : here ? <p><Pill kind="ok">{t(urgent ? "push.onHere" : "notices.pushOnHere")}</Pill></p>
        : <button className="btn" disabled={busy} onClick={() => void on()}>{t(urgent ? "push.turnOn" : "notices.pushTurnOn")}</button>}
      {state.devices.length > 0 && (
        <ul style={{ margin: "8px 0 0", paddingInlineStart: 18 }}>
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
