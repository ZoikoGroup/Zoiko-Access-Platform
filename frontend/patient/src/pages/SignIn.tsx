import { useEffect, useState } from "react";
import { showSignInAddress } from "@shared/paths";
import { readDevLogin } from "@shared/devLogin";
import { t, translated } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { SecondStepForm } from "@shared/TwoStep";
import { AuthShell, PasswordField, RememberRow, SsoButtons } from "../AuthShell";
import { CodeSignIn } from "./CodeSignIn";
import { finishSecondStep, forgotPassword, listSignUpClinics, registerAccount, setSession, signIn, type LoginReply, type Session, type SignUpClinic } from "../api";

// Where each kind of person belongs. Only the staff console exists besides this app.
const OTHER_APPS: Record<string, { nameKey: MessageKey; url: string }> = {
  partner: { nameKey: "ops.signIn.appPartner", url: "http://localhost:5177/" },
  payer: { nameKey: "ops.signIn.appPartner", url: "http://localhost:5177/" },
  employer: { nameKey: "ops.signIn.appPartner", url: "http://localhost:5177/" },
  developer: { nameKey: "ops.signIn.appPartner", url: "http://localhost:5177/" },
  operations: { nameKey: "clin.in.staffConsole", url: "http://localhost:5173/" },
  platform: { nameKey: "ops.signIn.appPlatform", url: "http://localhost:5175/" },
  clinician: { nameKey: "ops.signIn.appClinician", url: "http://localhost:5176/" },
};

// What the left panel says. Two of the owner's lines were softened because nothing backs them yet
// ("trusted and compliant": no compliance review; "better outcomes": nothing measures outcomes).
// Catalogue keys, read as words in the chosen language when used (translated()).
const BRAND = translated({
  headline: "pat.in.headline", accent: "pat.in.accent", after: "pat.in.after",
  subtitle: "pat.in.subtitle",
  points: [
    { title: "pat.in.p1", sub: "pat.in.p1sub", icon: "patients" },
    { title: "pat.in.p2", sub: "pat.in.p2sub", icon: "shield" },
    { title: "pat.in.p3", sub: "pat.in.p3sub", icon: "services" },
    { title: "pat.in.p4", sub: "pat.in.p4sub", icon: "reports" },
  ],
  chips: [
    { title: "pat.in.c1", sub: "pat.in.c1sub" }, { title: "pat.in.c2", sub: "pat.in.c2sub" },
    { title: "pat.in.c3", sub: "pat.in.c3sub" },
  ],
  strip: "pat.in.strip",
});

const TABS = translated([
  { id: "signin", label: "clin.in.login" }, { id: "register", label: "common.register" }, { id: "forgot", label: "pat.in.tabReset" },
]);

export function SignIn({ onSignedIn, note = "" }: { onSignedIn: (s: Session) => void; note?: string }) {
  // /auth/forgot-password opens the reset request; the other tabs live at /login (DEV-447).
  const [mode, setMode] = useState<"signin" | "register" | "forgot">(
    () => (window.location.pathname === "/auth/forgot-password" ? "forgot" : "signin"));
  const [organization, setOrganization] = useState("");
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [signUpSent, setSignUpSent] = useState(false);     // AT-28: "check your email"
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [elsewhere, setElsewhere] = useState<string | null>(null);
  const [remember, setRemember] = useState(false);
  const [ticket, setTicket] = useState("");
  const [assist, setAssist] = useState(false);
  // DEV-896: a code to the email or phone is the usual way in; the password form stays one tap away.
  const [byCode, setByCode] = useState(true);

  const registering = mode === "register";
  // Clinics that take sign-ups here (DEV-475): undefined = not asked yet, null = could not be read.
  const [clinics, setClinics] = useState<SignUpClinic[] | null | undefined>(undefined);
  useEffect(() => {
    if (!registering || clinics !== undefined) return;
    let live = true;
    void listSignUpClinics().then((list) => { if (live) setClinics(list); });
    return () => { live = false; };
  }, [registering, clinics]);
  const pickClinic = registering && !!clinics && clinics.length > 0;
  const nobodySignsUp = registering && !!clinics && clinics.length === 0;
  useEffect(() => {                       // a typed name not on the list would be refused anyway
    if (pickClinic && !clinics.some((c) => c.name === organization)) setOrganization("");
  }, [pickClinic, clinics, organization]);

  useEffect(() => {                       // development only: see shared/src/devLogin.ts
    const dev = readDevLogin();
    if (dev) void devSignIn(dev.org, dev.login, dev.pw);
  }, []);                                 // eslint-disable-line react-hooks/exhaustive-deps

  function switchTo(next: "signin" | "register" | "forgot") {
    setMode(next); setError(""); setElsewhere(null); setPassword("");
    showSignInAddress(next === "forgot" ? "/auth/forgot-password" : "/login");
  }

  if (mode === "forgot") {
    return <Forgot organization={organization} login={login} onBack={() => switchTo("signin")}
      onTab={(id) => switchTo(id)} />;
  }

  function finish(reply: LoginReply) {
    if (reply.home !== "patient") {
      setElsewhere(reply.home);              // right password, wrong app: do not keep the token
      setPassword("");
      return;
    }
    const session: Session = { token: reply.token, tenantName: reply.tenant.name, login: reply.actor.login };
    if (reply.remembered && reply.expires_at) session.expiresAt = reply.expires_at;
    setSession(session);
    onSignedIn(session);
  }

  async function devSignIn(org: string, who: string, secret: string) {   // development only
    setError(""); setElsewhere(null); setBusy(true);
    try {
      const reply = await signIn(org, who, secret);
      if (reply.second_step && reply.ticket) { setTicket(reply.ticket); return; }
      finish(reply);
    }
    catch (err) { setError(err instanceof Error ? err.message : t("common.somethingWrong")); }
    finally { setBusy(false); }
  }

  async function enterCode(code: string) {
    setBusy(true); setError("");
    try {
      const reply = await finishSecondStep(ticket, code);
      setTicket("");
      finish(reply);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("common.somethingWrong"));
    } finally { setBusy(false); }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(""); setElsewhere(null);
    setBusy(true);
    try {
      if (registering) {           // AT-28: always "check your email"; the link sets the password
        await registerAccount(organization, login);
        setSignUpSent(true);
        return;
      }
      const reply = await signIn(organization, login, password, remember);
      if (reply.second_step && reply.ticket) {
        setTicket(reply.ticket);
        setPassword("");
        return;
      }
      finish(reply);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("common.somethingWrong"));
      setPassword("");
    } finally { setBusy(false); }
  }

  if (ticket) {
    return (
      <AuthShell {...BRAND}
        tabs={TABS} tab={mode} onTab={(id) => { setTicket(""); switchTo(id as "signin" | "register" | "forgot"); }}>
        <div className="auth-card">
          <h2>{t("auth.twoStepTitle")}</h2>
          <p className="lead">{t("auth.twoStepLead")}</p>
          <SecondStepForm busy={busy} error={error} onCode={(c: string) => void enterCode(c)}
            onBack={() => { setTicket(""); setError(""); }} />
        </div>
      </AuthShell>
    );
  }

  if (registering && signUpSent) {
    return (
      <AuthShell {...BRAND} tabs={TABS} tab={mode} onTab={(id) => { setSignUpSent(false); switchTo(id as "signin" | "register" | "forgot"); }}>
        <div className="auth-card">
          <h2>{t("pat.in.checkEmailTitle")}</h2>
          <p className="lead">{t("pat.in.checkEmailBody", { email: login })}</p>
          <button className="btn wide" onClick={() => { setSignUpSent(false); switchTo("signin"); }}>{t("common.backToSignIn")}</button>
        </div>
      </AuthShell>
    );
  }

  const other = elsewhere ? OTHER_APPS[elsewhere] : undefined;
  return (
    <AuthShell {...BRAND}
      tabs={TABS} tab={mode} onTab={(id) => switchTo(id as "signin" | "register" | "forgot")}>
      <div className="auth-card">
        <h2>{registering ? t("pat.in.createTitle") : t("pat.in.welcome")}</h2>
        <p className="lead">{registering ? t("pat.in.createLead") : t("pat.in.signInLead")}</p>
        {note && !registering && <div className="notice" role="status">{note}</div>}

        <SsoButtons organization={organization} onError={setError}
          onReply={(r) => {        // an outside sign-in may still owe the two-step code
            const reply = r as LoginReply;
            if (reply.second_step && reply.ticket) setTicket(reply.ticket); else finish(reply);
          }} />
        <div className="divider">{t("pat.in.orEmail")}</div>

        {!registering && byCode ? (
          <CodeSignIn onPassword={() => { setByCode(false); setError(""); }}
            onReply={(reply) => { if (reply.second_step && reply.ticket) setTicket(reply.ticket); else finish(reply); }} />
        ) : <>
        <form onSubmit={(e) => void submit(e)}>
          <label htmlFor="org">{t("common.organization")}</label>
          {pickClinic ? (
            <select id="org" className="field" value={organization} onChange={(e) => setOrganization(e.target.value)} required>
              <option value="">{t("pat.in.chooseClinic")}</option>
              {clinics.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
            </select>
          ) : (
            <input id="org" className="field" value={organization} onChange={(e) => setOrganization(e.target.value)}
              autoComplete="organization" placeholder={t("auth.organizationHint")} required />
          )}
          {nobodySignsUp && <div className="notice" role="status">{t("pat.in.noSelfSignUp")}</div>}
          <label htmlFor="login">{t("common.email")}</label>
          <input id="login" className="field" type={registering ? "email" : "text"} value={login}
            onChange={(e) => setLogin(e.target.value)} autoComplete={registering ? "email" : "username"} required />
          {!registering && (
            <PasswordField id="password" label={t("common.password")} value={password} onChange={setPassword}
              autoComplete="current-password" />
          )}
          {!registering && <RememberRow onForgot={() => switchTo("forgot")} checked={remember} onChange={setRemember} />}
          {!registering && remember && <p className="fine-print">{t("auth.rememberNote")}</p>}
          {registering && <p className="fine-print">{t("pat.in.passwordByEmail")}</p>}
          {error && <div className="error" role="alert">{error}</div>}
          {elsewhere && (
            <div className="notice" role="alert">
              {other ? <>{t("auth.otherAccount", { name: t(other.nameKey) })} <a href={other.url}>{t("auth.openIt")}</a>.</>
                : t("pat.in.noAppYet", { area: elsewhere })}
            </div>
          )}
          <button className="btn wide" type="submit"
            disabled={busy || nobodySignsUp || !organization || !login || (!registering && !password)}>
            {busy ? t("pat.in.wait") : registering ? t("pat.in.create") : t("clin.in.logIn")}
          </button>
          {!registering && <p className="switch"><button type="button" onClick={() => { setByCode(true); setError(""); }}>{t("pat.code.useCode")}</button></p>}
        </form>
        </>}

        <p className="switch">
          {registering ? <>{t("auth.haveAccount")} <button onClick={() => switchTo("signin")}>{t("common.signIn")}</button></>
            : <>{t("auth.newHere")} <button onClick={() => switchTo("register")}>{t("common.register")}</button></>}
          {" · "}
          <button type="button" onClick={() => setAssist((v) => !v)}>
            {assist ? t("pat.in.hideHelp") : t("pat.in.getHelp")}
          </button>
        </p>
        {assist && (
          <div className="notice" role="region" aria-label={t("pat.in.helpRegion")}>
            <b>{t("auth.needHelp")}</b>
            <p style={{ margin: "6px 0" }}>
              {t("pat.in.help1")} <button type="button" className="link" onClick={() => switchTo("forgot")}>{t("pat.in.resetHere")}</button>.
              {" "}{t("pat.in.help2")}
            </p>
            <small>
              {t("pat.in.emergency")}
            </small>
          </div>
        )}
      </div>
    </AuthShell>
  );
}

/** "Forgot password": always shows the same confirmation, so it never reveals who has an account. */
function Forgot({ organization, login, onBack, onTab }: {
  organization: string; login: string; onBack: () => void; onTab: (id: "signin" | "register") => void;
}) {
  const [org, setOrg] = useState(organization);
  const [email, setEmail] = useState(login);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await forgotPassword(org, email);
      setSent(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("common.somethingWrong"));
    } finally { setBusy(false); }
  }

  return (
    <AuthShell {...BRAND}
      tabs={TABS} tab="forgot" onTab={(id) => { if (id !== "forgot") onTab(id as "signin" | "register"); }}>
      <div className="auth-card">
        <h2>{t("auth.resetTitle")}</h2>
        {sent ? (
          <>
            <p className="lead">
              {t("pat.in.resetSent")}
            </p>
            <button className="btn wide" onClick={onBack}>{t("common.backToSignIn")}</button>
          </>
        ) : (
          <form onSubmit={(e) => void submit(e)}>
            <p className="lead">{t("auth.resetLead")}</p>
            <label htmlFor="f-org">{t("common.organization")}</label>
            <input id="f-org" className="field" value={org} onChange={(e) => setOrg(e.target.value)} required />
            <label htmlFor="f-email">{t("common.email")}</label>
            <input id="f-email" className="field" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
            {error && <div className="error" role="alert">{error}</div>}
            <button className="btn wide" type="submit" disabled={busy || !org || !email}>{busy ? t("pat.in.wait") : t("pat.in.sendReset")}</button>
            <p className="switch"><button type="button" onClick={onBack}>{t("common.backToSignIn")}</button></p>
          </form>
        )}
      </div>
    </AuthShell>
  );
}
