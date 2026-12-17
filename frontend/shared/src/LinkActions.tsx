import { useEffect, useRef, useState } from "react";
import { AuthShell, PasswordField } from "./AuthShell";
import { t } from "./i18n";

export interface LinkAction { action: "verify" | "reset" | "invite" | "undo"; token: string }

// Where each emailed link is shown (URL path architecture v1.0, section 13; DEV-447).
const LINK_PATHS: Record<LinkAction["action"], string> = {
  verify: "/auth/verify", reset: "/auth/reset-password", invite: "/auth/invite", undo: "/auth/undo-email",
};
const KEPT = "zoiko.link";

/** Reads ?action=verify|reset|invite&token=... from the links we email. The token is taken out of
 *  the address at once (kept only for this tab, until the step is done) and the page moves to its
 *  own address, so the token stays out of the history, bookmarks and anything copied from the
 *  address bar. An invitation sets the first password like a reset, but welcomes the person. */
export function readLinkAction(): LinkAction | null {
  const q = new URLSearchParams(window.location.search);
  const action = q.get("action");
  const token = q.get("token");
  if (token && (action === "verify" || action === "reset" || action === "invite" || action === "undo")) {
    try { window.sessionStorage.setItem(KEPT, JSON.stringify({ action, token })); } catch { /* kept in memory only */ }
    window.history.replaceState({}, "", LINK_PATHS[action]);
    return { action, token };
  }
  let kept: LinkAction | null = null;
  try { kept = JSON.parse(window.sessionStorage.getItem(KEPT) ?? "null") as LinkAction | null; } catch { kept = null; }
  if (kept && LINK_PATHS[kept.action] === window.location.pathname && typeof kept.token === "string") return kept;
  try { window.sessionStorage.removeItem(KEPT); } catch { /* nothing kept */ }
  return null;
}

export function clearLink(): void {
  try { window.sessionStorage.removeItem(KEPT); } catch { /* nothing kept */ }
  window.history.replaceState({}, "", "/");
}

export interface LinkCopy {
  headline: string;
  points: string[];
  verifyEmail: (token: string) => Promise<boolean>;
  resetPassword: (token: string, password: string) => Promise<void>;
}

/** The page a person lands on after clicking a link in an email. Each app supplies its own
 *  headline and its own two server calls. */
export function LinkPage({ link, onDone, copy }: { link: LinkAction; onDone: () => void; copy: LinkCopy }) {
  return (
    <AuthShell headline={copy.headline} points={copy.points}>
      <div className="auth-card">
        {link.action === "verify" ? <Verify token={link.token} onDone={onDone} verify={copy.verifyEmail} />
          : link.action === "undo" ? <Undo token={link.token} onDone={onDone} />
          : <Reset token={link.token} onDone={onDone} reset={copy.resetPassword} invite={link.action === "invite"} />}
      </div>
    </AuthShell>
  );
}

function Verify({ token, onDone, verify }: { token: string; onDone: () => void; verify: LinkCopy["verifyEmail"] }) {
  const [state, setState] = useState<"working" | "ok" | "bad">("working");
  const started = useRef(false);        // a link works once: never call twice (React dev double-run)

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    verify(token).then((ok) => setState(ok ? "ok" : "bad"));
  }, [token, verify]);

  return (
    <>
      <h2>{state === "ok" ? t("link.verified") : state === "bad" ? t("link.didNotWork") : t("link.verifying")}</h2>
      <p className="lead">
        {state === "ok" && t("link.verifiedBody")}
        {state === "bad" && t("link.didNotWorkStaff")}
        {state === "working" && t("link.oneMoment")}
      </p>
      {state !== "working" && <button className="btn wide" onClick={onDone}>{t("link.continue")}</button>}
    </>
  );
}

/** "That was not me": the old address's owner undoes an email change from the link sent there. The
 *  server puts the old address back, signs everyone out and emails a link to choose a new password. */
function Undo({ token, onDone }: { token: string; onDone: () => void }) {
  const [state, setState] = useState<"working" | "ok" | "bad">("working");
  const started = useRef(false);        // a link works once: never call twice (React dev double-run)

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    fetch("/api/v1/auth/email/undo", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token }),
    }).then((res) => setState(res.ok ? "ok" : "bad")).catch(() => setState("bad"));
  }, [token]);

  return (
    <>
      <h2>{state === "ok" ? t("link.undone") : state === "bad" ? t("link.didNotWork") : t("link.undoing")}</h2>
      <p className="lead">
        {state === "ok" && t("link.undoneBody")}
        {state === "bad" && t("link.undoDidNotWork")}
        {state === "working" && t("link.oneMoment")}
      </p>
      {state !== "working" && <button className="btn wide" onClick={onDone}>{t("link.goToSignIn")}</button>}
    </>
  );
}

function Reset({ token, onDone, reset, invite }: {
  token: string; onDone: () => void; reset: LinkCopy["resetPassword"]; invite: boolean;
}) {
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    if (password !== confirm) { setError(t("link.noMatch")); return; }
    setBusy(true);
    try {
      await reset(token, password);
      setDone(true);
    } catch (err) {
      setError(invite ? t("link.inviteDidNotWork") : err instanceof Error ? err.message : t("link.couldNotReset"));
    } finally { setBusy(false); }
  }

  if (done) {
    return (
      <>
        <h2>{t(invite ? "link.inviteDone" : "link.changed")}</h2>
        <p className="lead">{t(invite ? "link.inviteDoneBody" : "link.changedBody")}</p>
        <button className="btn wide" onClick={onDone}>{t("link.goToSignIn")}</button>
      </>
    );
  }
  return (
    <form onSubmit={(e) => void submit(e)}>
      <h2>{t(invite ? "link.inviteWelcome" : "link.choose")}</h2>
      <p className="lead">{t(invite ? "link.inviteBody" : "link.chooseBody")}</p>
      <PasswordField id="new-password" label={t(invite ? "link.yourPassword" : "link.newPassword")} value={password} onChange={setPassword} autoComplete="new-password" />
      <PasswordField id="confirm-password" label={t("link.confirmNew")} value={confirm} onChange={setConfirm} autoComplete="new-password" />
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn wide" type="submit" disabled={busy || !password || !confirm}>
        {busy ? t("link.saving") : t(invite ? "link.inviteAccept" : "link.setNew")}
      </button>
    </form>
  );
}
