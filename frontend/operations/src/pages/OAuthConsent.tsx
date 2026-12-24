import { useEffect, useState } from "react";
import { approveOAuth, getOAuthApp, type OAuthApp } from "../api";
import { Card } from "../ui";

import { t } from "@shared/i18n";
// A partner app asks to act for this clinic (GHE-13 T-09, DEV-765). The app sent the browser here
// with its client id, redirect address, PKCE challenge and state. They are kept only for this tab
// (sessionStorage), because signing in drops the query. Nothing is granted until Approve.

const KEY = "zoiko.oauth.request";
const FIELDS = ["client_id", "redirect_uri", "code_challenge", "code_challenge_method", "scope", "state"] as const;
type Request = Record<(typeof FIELDS)[number], string>;

/** Called on every load: on /authorize, remember what the app asked (never a token or password). */
export function keepOAuthRequest() {
  if (window.location.pathname.toLowerCase() !== "/authorize") return;
  const q = new URLSearchParams(window.location.search);
  if (!q.get("client_id")) return;
  const kept: Partial<Request> = {};
  for (const f of FIELDS) kept[f] = (q.get(f) ?? "").slice(0, 400);
  sessionStorage.setItem(KEY, JSON.stringify(kept));
}

export function readOAuthRequest(): Request | null {
  try { return JSON.parse(sessionStorage.getItem(KEY) ?? "null") as Request | null; } catch { return null; }
}

function leave(to: string) {
  sessionStorage.removeItem(KEY);
  window.location.assign(to);
}

export function OAuthConsent() {
  const req = readOAuthRequest();
  const [app, setApp] = useState<OAuthApp | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!req) return;
    getOAuthApp(req.client_id, req.scope).then(setApp).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  if (!req) return null;
  // Only an address the clinic registered for this app may be returned to, never one from the link.
  const registered = !!app && app.redirect_uris.includes(req.redirect_uri);

  async function approve() {
    if (!req) return;
    setBusy(true); setError("");
    try { leave((await approveOAuth(req)).redirect_to); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); setBusy(false); }
  }
  function deny() {
    if (!req || !registered) { sessionStorage.removeItem(KEY); window.location.assign("/"); return; }
    const sep = req.redirect_uri.includes("?") ? "&" : "?";
    leave(`${req.redirect_uri}${sep}error=access_denied${req.state ? `&state=${encodeURIComponent(req.state)}` : ""}`);
  }

  return (
    <main style={{ maxWidth: 560, margin: "2rem auto", padding: "0 1rem" }}>
      <h1>{t("ops.oauth.title")}</h1>
      {error && <div className="error" role="alert">{error}</div>}
      {!app && !error ? <p>{t("common.loading")}</p> : app && (
        <Card title={app.label} sub={t("ops.oauth.sub")}>
          <p>{t("ops.oauth.asks", { name: app.label })}</p>
          <ul>{app.scopes.map((s) => <li key={s}><b>{t(`ops.oauth.scope_${s.replace(":", "_")}` as "ops.oauth.scope_catalog_read")}</b></li>)}</ul>
          {app.environment === "sandbox" && <p className="muted">{t("ops.oauth.sandbox")}</p>}
          {registered
            ? <p className="muted">{t("ops.oauth.returnsTo", { host: new URL(req.redirect_uri).host })}</p>
            : <div className="error" role="alert">{t("ops.oauth.notRegistered")}</div>}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button className="btn" type="button" disabled={busy || !registered} onClick={() => void approve()}>{t("ops.oauth.approve")}</button>
            <button className="btn ghost" type="button" disabled={busy} onClick={deny}>{t("ops.oauth.deny")}</button>
          </div>
        </Card>
      )}
    </main>
  );
}
