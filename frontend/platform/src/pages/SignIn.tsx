import { useEffect, useState } from "react";
import { readDevLogin } from "@shared/devLogin";
import { AuthShell, PasswordField, RememberRow, SsoButtons } from "../AuthShell";
import { finishSecondStep, getSession, setSession, signIn, signOutEverywhere, twoStepApi, type LoginReply, type Session } from "../api";
import { RequiredSetUp, SecondStepForm } from "@shared/TwoStep";

import { t, translated } from "@shared/i18n";
// Where each kind of person belongs.
const OTHER_APPS: Record<string, { name: string; url: string }> = translated({
  partner: { name: "clin.in.partnerApp", url: "http://localhost:5177/" },
  payer: { name: "clin.in.partnerApp", url: "http://localhost:5177/" },
  employer: { name: "clin.in.partnerApp", url: "http://localhost:5177/" },
  developer: { name: "clin.in.partnerApp", url: "http://localhost:5177/" },
  patient: { name: "clin.in.patientApp", url: "http://localhost:5174/" },
  operations: { name: "clin.in.staffConsole", url: "http://localhost:5173/" },
  clinician: { name: "part.in.doctorApp", url: "http://localhost:5176/" },
});

export function SignIn({ onSignedIn }: { onSignedIn: (s: Session) => void }) {
  const [organization, setOrganization] = useState("");
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [elsewhere, setElsewhere] = useState<string | null>(null);
  // Two-step sign-in (DEV-380): the ticket while the code is due, and a required set-up.
  const [ticket, setTicket] = useState("");
  const [settingUp, setSettingUp] = useState(false);

  useEffect(() => {                       // development only: see shared/src/devLogin.ts
    const dev = readDevLogin();
    if (dev) void attempt(dev.org, dev.login, dev.pw);
  }, []);                                 // eslint-disable-line react-hooks/exhaustive-deps

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    await attempt(organization, login, password);
  }

  /** A session from sign-in (with or without the code): only for this app's people. */
  function arrive(reply: LoginReply) {
    if (reply.home !== "platform") {
      setElsewhere(reply.home);            // right password, wrong app: do not keep the token
      setPassword("");
      return;
    }
    const session: Session = {
      token: reply.token, tenantName: reply.tenant.name, login: reply.actor.login, roles: reply.roles,
    };
    setSession(session);
    if (reply.must_set_up_two_step) setSettingUp(true);   // the organization requires it
    else onSignedIn(session);
  }

  async function enterCode(code: string) {
    setBusy(true); setError("");
    try {
      const reply = await finishSecondStep(ticket, code);
      setTicket("");
      arrive(reply);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("clin.in.failed"));
    } finally { setBusy(false); }
  }

  async function attempt(
    organization: string, login: string, password: string,
    preset?: Awaited<ReturnType<typeof signIn>>,
  ) {
    setBusy(true); setError(""); setElsewhere(null);
    try {
      const reply = preset ?? await signIn(organization, login, password);
      if (reply.second_step && reply.ticket) {      // right password: now the code
        setTicket(reply.ticket);
        setPassword("");
        return;
      }
      arrive(reply);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("clin.in.failed"));
      setPassword("");
    } finally { setBusy(false); }
  }

  if (settingUp) {
    return (
    <AuthShell headline={t("plat.signIn.keepEveryCustomerS")} accent={t("plat.signIn.runningSafely")}
      subtitle={t("plat.signIn.customersIncidentsReleasesAnd")}
      points={[t("plat.signIn.seeTheHealthOf"), t("plat.signIn.spotTamperingOrBacklogs"), t("plat.signIn.neverSeeAPatient")]}>
        <RequiredSetUp api={twoStepApi}
          onDone={() => { const now = getSession(); setSettingUp(false); if (now) onSignedIn(now); }}
          onCancel={() => { void signOutEverywhere(); setSettingUp(false); }} />
      </AuthShell>
    );
  }
  if (ticket) {
    return (
    <AuthShell headline={t("plat.signIn.keepEveryCustomerS")} accent={t("plat.signIn.runningSafely")}
      subtitle={t("plat.signIn.customersIncidentsReleasesAnd")}
      points={[t("plat.signIn.seeTheHealthOf"), t("plat.signIn.spotTamperingOrBacklogs"), t("plat.signIn.neverSeeAPatient")]}>
        <div className="auth-card">
          <h2>{t("auth.twoStepTitle")}</h2>
          <p className="lead">{t("auth.twoStepLead")}</p>
          <SecondStepForm busy={busy} error={error} onCode={(c: string) => void enterCode(c)}
            onBack={() => { setTicket(""); setError(""); }} />
        </div>
      </AuthShell>
    );
  }
  const other = elsewhere ? OTHER_APPS[elsewhere] : undefined;
  return (
    <AuthShell headline={t("plat.signIn.keepEveryCustomerS")} accent={t("plat.signIn.runningSafely")}
      subtitle={t("plat.signIn.customersIncidentsReleasesAnd")}
      points={[t("plat.signIn.seeTheHealthOf"), t("plat.signIn.spotTamperingOrBacklogs"), t("plat.signIn.neverSeeAPatient")]}>
      <div className="auth-card">
        <h2>{t("plat.signIn.platformSignIn")}</h2>
        <p className="lead">{t("plat.signIn.forZoikoSupportAnd")}</p>

        <SsoButtons organization={organization} onError={setError}
          onReply={(r) => attempt(organization, "", "", r as Awaited<ReturnType<typeof signIn>>)} />
        <div className="divider">{t("plat.signIn.orUseYourZoiko")}</div>

        <form onSubmit={(e) => void submit(e)}>
          <label htmlFor="org">{t("common.organization")}</label>
          <input id="org" className="field" value={organization} onChange={(e) => setOrganization(e.target.value)}
            autoComplete="organization" required />
          <label htmlFor="login">{t("clin.in.login")}</label>
          <input id="login" className="field" value={login} onChange={(e) => setLogin(e.target.value)}
            autoComplete="username" required />
          <PasswordField id="password" label={t("common.password")} value={password} onChange={setPassword}
            autoComplete="current-password" />
          <RememberRow />
          {error && <div className="error" role="alert">{error}</div>}
          {elsewhere && (
            <div className="notice" role="alert">
              {other ? <>This account belongs in {other.name}. <a href={other.url}>{t("auth.openIt")}</a>.</>
                : <>This account does not have an app yet (role area: {elsewhere}).</>}
            </div>
          )}
          <button className="btn wide" type="submit" disabled={busy || !organization || !login || !password}>
            {busy ? t("clin.in.signingIn") : t("clin.in.logIn")}
          </button>
        </form>
        <p className="switch">{t("plat.signIn.everyViewInThis")}</p>
      </div>
    </AuthShell>
  );
}
