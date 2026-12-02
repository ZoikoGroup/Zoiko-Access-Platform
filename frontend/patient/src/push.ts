// Turning push notifications on and off for THIS device (A11). The browser makes the subscription
// with the server's public key; the server keeps it and sends only a fixed "update" line.
import { getPush, setPushSubscription, turnPushOff, type PushState } from "./api";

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

async function registration(): Promise<ServiceWorkerRegistration> {
  return navigator.serviceWorker.register("/push-sw.js");
}

/** The subscription this browser already has, if any. */
export async function currentSubscription(): Promise<PushSubscription | null> {
  if (!pushSupported()) return null;
  const reg = await navigator.serviceWorker.getRegistration("/push-sw.js");
  return reg ? reg.pushManager.getSubscription() : null;
}

/** Ask the person, subscribe this browser, and tell the server. Throws with a plain reason. */
export async function turnOnHere(state: PushState): Promise<PushState> {
  if (!pushSupported() || !state.available || !state.public_key) throw new Error("unsupported");
  const permission = await Notification.requestPermission();
  if (permission !== "granted") throw new Error("denied");
  const reg = await registration();
  const sub = (await reg.pushManager.getSubscription()) ?? await reg.pushManager.subscribe({
    userVisibleOnly: true, applicationServerKey: keyBytes(state.public_key) as BufferSource,
  });
  return setPushSubscription(sub.toJSON(), deviceLabel());
}

/** Stop pushes to one device; when it is this one, also drop the browser's subscription. */
export async function turnOff(deviceId: string, here: boolean): Promise<PushState> {
  if (here) { const sub = await currentSubscription(); await sub?.unsubscribe(); }
  return turnPushOff(deviceId);
}

export { getPush };
