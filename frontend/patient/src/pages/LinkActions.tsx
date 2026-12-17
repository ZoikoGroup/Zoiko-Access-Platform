import { useEffect, useRef, useState } from "react";
import { AuthShell, PasswordField } from "../AuthShell";
import { resetPassword, verifyEmail } from "../api";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

export interface LinkAction { action: "verify" | "reset" | "undo"; token: string }

/** Reads ?action=verify|reset&token=... from the address bar (the links we email). */
export function readLinkAction(): LinkAction | null {
  const q = new URLSearchParams(window.location.search);
  const action = q.get("action");
  const token = q.get("token");
  return token && (action === "verify" || action === "reset" || action === "undo") ? { action, token } : null;
}

export function clearLink(): void {
  window.history.replaceState({}, "", window.location.pathname);
}

const POINTS: MessageKey[] = ["link.pointBook", "link.pointFamily", "link.pointWho"];

/** The page a person lands on after clicking a link in an email. */
export function LinkPage({ link, onDone }: { link: LinkAction; onDone: () => void }) {
  return (
    <AuthShell headline={t("link.headline")} points={POINTS.map((k) => t(k))}>
      <div className="auth-card">
        {link.action === "verify" ? <Verify token={link.token} onDone={onDone} />
          : link.action === "undo" ? <Undo token={link.token} onDone={onDone} />
          : <Reset token={link.token} onDone={onDone} />}
      </div>
    </AuthShell>
  );
}

function Verify({ token, onDone }: { token: string; onDone: () => void }) {
  const [state, setState] = useState<"working" | "ok" | "bad">("working");
  const started = useRef(false);        // a link works once: never call twice (React dev double-run)

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    verifyEmail(token).then((ok) => setState(ok ? "ok" : "bad"));
  }, [token]);

  return (
    <>
      <h2>{state === "ok" ? t("link.verified") : state === "bad" ? t("link.didNotWork") : t("link.verifying")}</h2>
      <p className="lead">
        {state === "ok" && t("link.verifiedBody")}
        {state === "bad" && t("link.didNotWorkBody")}
        {state === "working" && t("link.oneMoment")}
      </p>
      {state !== "working" && <button className="btn wide" onClick={onDone}>{t("link.continue")}</button>}
    </>
  );
}

/** "That was not me": the old address's owner undoes an email change from the link sent there. */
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

function Reset({ token, onDone }: { token: string; onDone: () => void }) {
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
      await resetPassword(token, password);
      setDone(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("link.couldNotReset"));
    } finally { setBusy(false); }
  }

  if (done) {
    return (
      <>
        <h2>{t("link.changed")}</h2>
        <p className="lead">{t("link.changedBody")}</p>
        <button className="btn wide" onClick={onDone}>{t("link.goToSignIn")}</button>
      </>
    );
  }
  return (
    <form onSubmit={(e) => void submit(e)}>
      <h2>{t("link.choose")}</h2>
      <p className="lead">{t("link.chooseBody")}</p>
      <PasswordField id="new-password" label={t("link.newPassword")} value={password} onChange={setPassword} autoComplete="new-password" />
      <PasswordField id="confirm-password" label={t("link.confirmNew")} value={confirm} onChange={setConfirm} autoComplete="new-password" />
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn wide" type="submit" disabled={busy || !password || !confirm}>
        {busy ? t("link.saving") : t("link.setNew")}
      </button>
    </form>
  );
}
