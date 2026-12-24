import { ReadOnlyBanner } from "@shared/readOnly";
import { LostLinkNotice } from "@shared/lostLink";
import { useCallback, useEffect, useMemo, useState } from "react";
import { dropDevLogin } from "@shared/devLogin";
import { changePassword, clearDisplayName, getDisplayName, getNameCheck, saveDisplayName, checkHealth, getEmailStatus, resendVerification, setEmail, getMe, loadSession, setSession, signOutEverywhere, twoStepApi, type Session, securityCall } from "./api";
import { isHomeCareOnly, menuFor, type PageId } from "./nav";
import { Account } from "./Account";
import { Documents } from "./pages/Documents";
import { Sandbox } from "./pages/Sandbox";
import { Authorizations } from "./pages/Authorizations";
import { Certification } from "./pages/Certification";
import { Home } from "./pages/Home";
import { Keys } from "./pages/Keys";
import { Webhooks } from "./pages/Webhooks";
import { Plans } from "./pages/Plans";
import { Programme } from "./pages/Programme";
import { Claims } from "./pages/Claims";
import { Requests } from "./pages/Requests";
import { Services } from "./pages/Services";
import { Team } from "./pages/Team";
import { SignIn } from "./pages/SignIn";
import { clearLink, LinkPage, readLinkAction } from "./pages/LinkActions";
import { Sidebar, Topbar } from "./Shell";
import type { Health } from "./types";
import { useLoad } from "./useLoad";
import { t } from "@shared/i18n";
import { usePathPage, useSignInAddress, type PathTable } from "@shared/paths";

// Each page's address (URL path architecture v1.0, section 15; DEV-446). The document's role
// allowlist names the workspace: a laboratory, a pharmacy, a payer, an employer, a developer, or
// another partner organization. Static developer paths are the document's own.
function workspaceRole(session: Session): string {
  if (session.area !== "partner") return session.area;      // payer, employer, developer
  const codes = session.roles.map((r) => r.role);
  return codes.includes("R05") ? "laboratory" : codes.includes("R06") ? "pharmacy" : "organization";
}

function pathsFor(session: Session): PathTable<PageId> {
  const tasksHome = isHomeCareOnly(session.area, session.roles.map((r) => r.role));
  return {
    base: `/portal/${workspaceRole(session)}`,
    home: tasksHome ? "requests" : "home",
    pages: {
      home: "", services: "services", requests: "worklist", programme: "reports", plans: "plans",
      claims: "claims", authorizations: "authorizations", keys: "credentials", webhooks: "events",
      documents: "documents", sandbox: "sandbox", certification: "certification", team: "team",
      account: "/account",
    },
    extra: { "/": tasksHome ? "requests" : "home", "/account/profile": "account", "/account/security": "account" },
  };
}

export default function App() {
  const [session, setSessionState] = useState<Session | null>(loadSession());
  const [link, setLink] = useState(readLinkAction);   // a link from one of our emails
  useSignInAddress(!!session, !!link);    // /login and back (DEV-447)
  useEffect(() => { if (session) dropDevLogin(); }, [session]);   // development only
  if (link) {
    return <LinkPage link={link} onDone={() => { clearLink(); setLink(null); }} />;
  }
  if (!session) {
    return <SignIn onSignedIn={(s) => { setSession(s); setSessionState(s); }} />;
  }
  const signOut = () => { void signOutEverywhere().then(() => setSessionState(null)); };
  return <Console session={session} onSignOut={signOut} />;
}

function Console({ session, onSignOut }: { session: Session; onSignOut: () => void }) {
  const roleCodes = session.roles.map((r) => r.role);
  const items = menuFor(session.area, roleCodes);
  const tasksHome = isHomeCareOnly(session.area, roleCodes);
  const paths = useMemo(() => pathsFor(session), [session]);
  const isPage = useCallback((p: string): p is PageId => items.some((n) => n.id === p), [items]);
  const { page, go } = usePathPage(paths, isPage);
  const setPage = useCallback((id: PageId) => go(id), [go]);
  const [shownName, setShownName] = useState("");      // the name this person chose, if any
  useEffect(() => {
    getDisplayName().then(setShownName).catch(() => setShownName(""));
  }, [page, session.token]);
  const [health, setHealth] = useState<{ api: Health; database: Health }>({ api: "checking", database: "checking" });
  const me = useLoad(getMe, 120_000);

  const poll = useCallback(async () => setHealth(await checkHealth()), []);
  useEffect(() => {
    void poll();
    const timer = setInterval(() => void poll(), 15_000);
    return () => clearInterval(timer);
  }, [poll]);

  const item = items.find((n) => n.id === page) ?? items[0];
  let body;
  if (item.id === "account") body = <Account login={session.login} tenantName={session.tenantName} roles={session.roles.map((r) => r.role)} security={securityCall} onChangePassword={changePassword}
    name={{ load: getDisplayName, onSave: saveDisplayName, onClear: clearDisplayName }}
    nameCheck={getNameCheck}
    email={{ load: getEmailStatus, onSave: setEmail, onResend: resendVerification }} twoStep={twoStepApi} />;
  else if (item.id === "services") body = <Services />;
  else if (item.id === "team") body = <Team />;
  else if (item.id === "requests") body = <Requests tasks={tasksHome} />;
  else if (item.id === "claims") body = <Claims />;
  else if (item.id === "authorizations") body = <Authorizations />;
  else if (item.id === "keys") body = <Keys />;
  else if (item.id === "webhooks") body = <Webhooks />;
  else if (item.id === "documents") body = <Documents />;
  else if (item.id === "sandbox") body = <Sandbox />;
  else if (item.id === "certification") body = <Certification />;
  else if (item.id === "programme") body = <Programme />;
  else if (item.id === "plans") body = <Plans />;
  else body = <Home />;

  return (
    <div className="shell">
      <a className="skip-link" href="#main">{t("shell.skip")}</a>
      <Topbar displayName={shownName} tenantName={session.tenantName} login={session.login}
        roles={session.roles.map((r) => r.role)} onSignOut={onSignOut} />
      <Sidebar items={items} page={item.id} onPage={setPage} cell={me.data?.cell ?? ""} api={health.api} database={health.database} />
      <main className="content" id="main" tabIndex={0}><ReadOnlyBanner /><LostLinkNotice />{body}</main>
    </div>
  );
}
