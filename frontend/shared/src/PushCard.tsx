import { useEffect, useState } from "react";
import { t } from "./i18n";
import { Card, Pill } from "./ui";

export interface PushDevice { id: string; label: string; since: string }
export interface PushState { available: boolean; public_key: string; devices: PushDevice[]; this_device?: string }

/** The three server calls a doctor or staff app supplies (`my/push`). */
export interface PushApi {
  get: () => Promise<PushState>;
  subscribe: (subscription: PushSubscriptionJSON, label: string) => Promise<PushState>;
  off: (device: string) => Promise<PushState>;
}

const HERE_KEY = "zoiko.push.thisDevice";
const hereId = () => { try { return localStorage.getItem(HERE_KEY) ?? ""; } catch { return ""; } };
const rememberHere = (id: string) => {
  try { if (id) localStorage.setItem(HERE_KEY, id); else localStorage.removeItem(HERE_KEY); } catch { /* private window */ }
};

export const pushSupported = () =>
  typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

function keyBytes(base64url: string): Uint8Array {
  const pad = "=".repeat((4 - (base64url.length % 4)) % 4);
  const raw = atob((base64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

/** A short name for this device so a person can tell their devices apart (no identifiers). */
function deviceLabel(): string {
  const ua = navigator.userAgent;
  const browser = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Browser";
  const system = /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iPhone or iPad" : /Windows/.test(ua) ? "Windows" : /Mac OS/.test(ua) ? "Mac" : /Linux/.test(ua) ? "Linux" : "";
  return system ? `${browser} on ${system}` : browser;
}

const registration = () => navigator.serviceWorker.register("/push-sw.js");

async function currentSubscription(): Promise<PushSubscription | null> {
  if (!pushSupported()) return null;
  const reg = await navigator.serviceWorker.getRegistration("/push-sw.js");
  return reg ? reg.pushManager.getSubscription() : null;
}

/**
 * "Urgent alerts on this device" for a doctor or a member of staff: turns Web Push on or off for
 * this browser and lists the person's other devices. The alert only ever says that something needs
 * a person (a critical result, or a decision for an administrator), never what or about whom,
 * because a lock screen can be read by anyone. Shown only when the server has push set up.
 */
export function PushCard({ api }: { api: PushApi }) {
  const [state, setState] = useState<PushState | null>(null);
  const [subscribed, setSubscribed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    api.get().then(setState).catch(() => setState(null));
    currentSubscription().then((s) => setSubscribed(Boolean(s))).catch(() => setSubscribed(false));
  }, [api]);
  if (!state || !state.available) return null;
  const here = state.devices.find((d) => d.id === hereId() && subscribed);

  async function on() {
    if (!state) return;
    setBusy(true); setError("");
    try {
      if (!pushSupported() || !state.public_key) throw new Error("unsupported");
      if ((await Notification.requestPermission()) !== "granted") throw new Error("denied");
      const reg = await registration();
      const sub = (await reg.pushManager.getSubscription()) ?? await reg.pushManager.subscribe({
        userVisibleOnly: true, applicationServerKey: keyBytes(state.public_key) as BufferSource,
      });
      const got = await api.subscribe(sub.toJSON(), deviceLabel());
      rememberHere(got.this_device ?? ""); setSubscribed(true); setState(got);
    } catch (e) {
      setError(e instanceof Error && e.message === "denied" ? t("push.denied") : t("common.couldNotChange"));
    } finally { setBusy(false); }
  }
  async function off(id: string) {
    setBusy(true); setError("");
    try {
      const mine = id === hereId();
      if (mine) { const sub = await currentSubscription(); await sub?.unsubscribe(); }
      const got = await api.off(id);
      if (mine) { rememberHere(""); setSubscribed(false); }
      setState(got);
    } catch { setError(t("common.couldNotChange")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("push.title")} sub={t("push.sub")}>
      {!pushSupported() ? <p className="sub">{t("push.unsupported")}</p>
        : here ? <p><Pill kind="ok">{t("push.onHere")}</Pill></p>
        : <button className="btn" disabled={busy} onClick={() => void on()}>{t("push.turnOn")}</button>}
      {state.devices.length > 0 && (
        <ul style={{ margin: "8px 0 0", paddingLeft: 18 }}>
          {state.devices.map((d) => (
            <li key={d.id} style={{ margin: "4px 0" }}>
              {d.label || t("push.device")}{d.id === here?.id ? ` (${t("push.thisDevice")})` : ""}{" "}
              <small>{t("push.since", { date: d.since.slice(0, 10) })}</small>{" "}
              <button className="btn ghost" disabled={busy} onClick={() => void off(d.id)}>{t("push.turnOff")}</button>
            </li>
          ))}
        </ul>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </Card>
  );
}
