import { useState } from "react";
import { t } from "@shared/i18n";
import { RememberRow } from "../AuthShell";
import { askSignInCode, chooseCodeAccount, verifySignInCode, type CodeChoice, type LoginReply } from "../api";

/** Sign in with a one-time code (DEV-896): only an email address or a mobile number, then the
 code. No clinic name, no password. The server answers the same whether or not the address or
 number has an account, so this page says "if it belongs to an account". When one address or
 phone belongs to more than one account (two clinics, a family phone), the accounts are shown
 only after the right code. */
export function CodeSignIn({ onReply, onPassword }: {
  onReply: (reply: LoginReply) => void;          // a session, or the two-step ticket
  onPassword: () => void;
}) {
  const [contact, setContact] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState(false);
  const [remember, setRemember] = useState(false);
  const [choices, setChoices] = useState<CodeChoice[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [again, setAgain] = useState(false);

  async function run(work: () => Promise<void>) {
    setBusy(true); setError("");
    try { await work(); }
    catch (err) { setError(err instanceof Error ? err.message : t("common.somethingWrong")); }
    finally { setBusy(false); }
  }

  const send = (resend: boolean) => {
    void run(async () => { await askSignInCode(contact.trim()); setSent(true); setCode(""); setAgain(resend); });
  };

  const check = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const reply = await verifySignInCode(contact.trim(), code.trim(), remember);
      if ("choose" in reply) setChoices(reply.choose);
      else onReply(reply);
    });
  };

  if (choices) {
    return (
      <div className="code-sign-in">
        <p className="lead">{t("pat.code.choose")}</p>
        <ul className="code-choices" aria-label={t("pat.code.chooseLabel")}>
          {choices.map((c) => (
            <li key={c.ticket}>
              <button type="button" className="btn ghost wide" disabled={busy}
                onClick={() => void run(async () => onReply(await chooseCodeAccount(c.ticket)))}>
                <b>{c.clinic}</b> <span className="mono">{c.login}</span>
              </button>
            </li>
          ))}
        </ul>
        {error && <div className="error" role="alert">{error}</div>}
      </div>
    );
  }

  if (sent) {
    return (
      <form className="code-sign-in" onSubmit={check}>
        <p className="lead" role="status">{t("pat.code.sent", { contact: contact.trim() })}</p>
        <label htmlFor="code">{t("pat.code.code")}</label>
        <input id="code" className="field mono" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}"
          maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} required autoFocus />
        <p className="fine-print">{t("pat.code.codeNote")}</p>
        {error && <div className="error" role="alert">{error}</div>}
        {again && <div className="notice" role="status">{t("pat.code.sentAgain")}</div>}
        <button className="btn wide" type="submit" disabled={busy || code.length !== 6}>
          {busy ? t("pat.in.wait") : t("pat.code.signIn")}
        </button>
        <p className="switch">
          <button type="button" disabled={busy} onClick={() => send(true)}>{t("pat.code.resend")}</button>
          {" · "}
          <button type="button" onClick={() => { setSent(false); setCode(""); setError(""); setAgain(false); }}>{t("pat.code.different")}</button>
        </p>
      </form>
    );
  }

  return (
    <form className="code-sign-in" onSubmit={(e) => { e.preventDefault(); send(false); }}>
      <label htmlFor="contact">{t("pat.code.contact")}</label>
      <input id="contact" className="field" value={contact} onChange={(e) => setContact(e.target.value)}
        autoComplete="username" inputMode="email" required autoFocus />
      <p className="fine-print">{t("pat.code.contactHint")}</p>
      <RememberRow checked={remember} onChange={setRemember} />
      {remember && <p className="fine-print">{t("auth.rememberNote")}</p>}
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn wide" type="submit" disabled={busy || !contact.trim()}>
        {busy ? t("pat.in.wait") : t("pat.code.send")}
      </button>
      <p className="switch"><button type="button" onClick={onPassword}>{t("pat.code.usePassword")}</button></p>
    </form>
  );
}
