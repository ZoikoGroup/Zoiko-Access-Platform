import { OAuthConsent, keepOAuthRequest, readOAuthRequest } from "./pages/OAuthConsent";
import { ReadOnlyBanner } from "@shared/readOnly";
import { LostLinkNotice } from "@shared/lostLink";
import { useCallback, useEffect, useMemo, useState } from "react";
import { dropDevLogin } from "@shared/devLogin";
import { t } from "@shared/i18n";
import { usePathPage, useSignInAddress, type PathTable } from "@shared/paths";
import { checkHealth, getDisplayName, getMe, loadSession, setSession, signOutEverywhere, staffFromSession, type Session } from "./api";
import { NAV, type PageId } from "./nav";
import { Sidebar, Topbar } from "./Shell";
import type { Health } from "./types";
import { useLoad } from "./useLoad";
import { Compliance } from "./pages/Compliance";
import { AuditTrail } from "./pages/AuditTrail";
import { Appointments } from "./pages/Appointments";
import { Dashboard } from "./pages/Dashboard";
import { Organizations, Patients } from "./pages/Lists";
import { Planned } from "./pages/Planned";
import { Providers } from "./pages/Providers";
import { PartnerSystems } from "./pages/PartnerSystems";
import { Retention } from "./pages/Retention";
import { Settings } from "./pages/Settings";
import { AlertPhone } from "./pages/AlertPhone";
import { ClinicNotices } from "./pages/ClinicNotices";
import { WorkQueue } from "./pages/WorkQueue";
import { FamilyRequests } from "./pages/FamilyRequests";
import { Messages } from "./pages/Messages";
import { Referrals } from "./pages/Referrals";
import { Billing } from "./pages/Billing";
import { Money } from "./pages/Money";
import { Ledger } from "./pages/Ledger";
import { Engine } from "./pages/Engine";
import { Integrations } from "./pages/Integrations";
import { Claims } from "./pages/Claims";
import { InsuranceStatus } from "./pages/InsuranceStatus";
import { PartnerRequests } from "./pages/PartnerRequests";
import { RightsRequests } from "./pages/RightsRequests";
import { Reports } from "./pages/Reports";
import { WaitingList } from "./pages/WaitingList";
import { Services } from "./pages/Services";
import { AiPermits } from "./pages/AiPermits";
import { Exceptions } from "./pages/Exceptions";
import { Matches } from "./pages/Matches";
import { Team } from "./pages/Team";
import { SignIn } from "./pages/SignIn";
import { clearLink, LinkPage, readLinkAction } from "./pages/LinkActions";

// Each page's address (URL path architecture v1.0, section 15; DEV-446). A clinic's staff work at
// /portal/hospital, the document's role for a care organization. Pages the document names keep
// its words (worklist, eligibility, diagnostics...); the others are named here.
const PATHS: PathTable<PageId> = {
  base: "/portal/hospital",
  home: "dashboard",
  pages: {
    dashboard: "", workflows: "worklist", appointments: "appointments", referrals: "referrals",
    exchange: "diagnostics", claims: "claims", insurance: "eligibility", reports: "reports",
    messages: "messages", team: "team", integrations: "integrations", audit: "audit",
    patients: "patients", matches: "duplicates", providers: "providers", organizations: "organizations",
    services: "services", waitlist: "waiting-list", family: "family-requests", billing: "billing",
    ledger: "ledger", money: "money", compliance: "compliance", rights: "data-requests", engine: "workflow-engine",
    exceptions: "exceptions", "partner-systems": "partner-systems", ai: "ai-permits",
    retention: "keeping-records", settings: "settings",
  },
  extra: { "/": "dashboard", "/portal/hospital/permissions": "team" },
};
const isPage = (p: string): p is PageId => NAV.some((n) => n.id === p);

export default function App() {
  keepOAuthRequest();
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => {
    const follow = () => setPath(window.location.pathname);
    window.addEventListener("popstate", follow);
    return () => window.removeEventListener("popstate", follow);
  }, []);
  const [session, setSessionState] = useState<Session | null>(loadSession());
  useEffect(() => { if (session) dropDevLogin(); }, [session]);   // development only
  const [link, setLink] = useState(readLinkAction);
  useSignInAddress(!!session, !!link);    // /login and back (DEV-447)
  if (link) {
    return <LinkPage link={link} onDone={() => { clearLink(); setLink(null); }} />;
  }
  if (!session) {
    return <SignIn onSignedIn={(s) => { setSession(s); setSessionState(s); }} />;
  }
  // Sign-in puts the address back to "/authorize" (or home) after this render, so those all count.
  if (["/authorize", "/login", "/"].includes(path.toLowerCase().replace(/(.)\/+$/, "$1")) && readOAuthRequest()) {
    return <OAuthConsent />;        // a partner app asks to act for this clinic (T-09, DEV-765)
  }
  const signOut = () => { void signOutEverywhere().then(() => setSessionState(null)); };
  return <Console session={session} onSignOut={signOut} />;
}

function Console({ session, onSignOut }: { session: Session; onSignOut: () => void }) {
  const { page, go } = usePathPage(PATHS, isPage);
  const setPage = useCallback((id: PageId) => go(id), [go]);
  const [shownName, setShownName] = useState("");      // the name this person chose, if any
  useEffect(() => {
    getDisplayName().then(setShownName).catch(() => setShownName(""));
  }, [page, session.token]);                            // re-read after visiting another page
  const [patientQuery, setPatientQuery] = useState("");      // set by the top-bar search
  const [health, setHealth] = useState<{ api: Health; database: Health }>({ api: "checking", database: "checking" });
  const me = useLoad(getMe, 60_000);

  const pollHealth = useCallback(async () => setHealth(await checkHealth()), []);
  useEffect(() => {
    void pollHealth();
    const timer = setInterval(() => void pollHealth(), 10_000);
    return () => clearInterval(timer);
  }, [pollHealth]);

  // One object for as long as the session is the same: a new one on every render made each page that
  // reloads when `staff` changes (Services, Appointments...) blank itself and reload every 10 seconds.
  const staff = useMemo(() => staffFromSession(session), [session]);
  // Suspended (AT-30, DEV-603): only the data requests, which the administrator still answers.
  if (me.data?.suspended) {
    return (
      <main className="content suspended-page" id="main" tabIndex={0}>
        <div className="notice" role="status">
          <b>{t("suspended.title", { tenant: me.data.tenant })}</b>
          <p>{t("suspended.staff")}</p>
          <button className="btn ghost" onClick={onSignOut}>{t("common.signOut")}</button>
        </div>
        <RightsRequests />
      </main>
    );
  }

  const item = NAV.find((n) => n.id === page) ?? NAV[0];

  // Every screen below fetches its own data from the signed-in /api/v1 staff endpoints, as you.
  const off = me.data?.switched_off ?? [];
  let body;
  if (!item.live) body = <Planned item={item} />;
  else if (item.capability && off.includes(item.capability) && !item.windDown) body = <SwitchedOff label={item.label} />;
  else if (page === "services") body = <Services staff={staff} />;
  else if (page === "appointments") body = <Appointments staff={staff} windDown={off.includes("booking")} />;
  else if (page === "patients") body = <Patients key={patientQuery} initialSearch={patientQuery} />;
  else if (page === "organizations") body = <Organizations />;
  else if (page === "team") body = <Team />;
  else if (page === "ai") body = <AiPermits />;
  else if (page === "exceptions") body = <Exceptions />;
  else if (page === "matches") body = <Matches />;
  else if (page === "insurance") body = <InsuranceStatus />;
  else if (page === "referrals") body = <Referrals />;
  else if (page === "rights") body = <RightsRequests />;
  else if (page === "exchange") body = <PartnerRequests />;
  else if (page === "claims") body = <Claims />;
  else if (page === "engine") body = <Engine />;
  else if (page === "billing") body = <Billing />;
  else if (page === "ledger") body = <Ledger />;
  else if (page === "money") body = <Money onGo={setPage} />;
  else if (page === "integrations") body = <Integrations />;
  else if (page === "reports") body = <Reports staff={staff} />;
  else if (page === "providers") body = <Providers staff={staff} />;
  else if (page === "retention") body = <Retention staff={staff} />;
  else if (page === "partner-systems") body = <PartnerSystems staff={staff} />;
  else if (page === "settings") body = <><Settings staff={staff} /><AlertPhone admin={session.roles.some((r) => r.role === "R13")} /></>;
  else if (page === "workflows") body = <WorkQueue staff={staff} onGo={setPage} />;
  else if (page === "messages") body = <><Messages staff={staff} admin={session.roles.some((r) => r.role === "R13")} />{session.roles.some((r) => r.role === "R13") && <ClinicNotices />}</>;
  else if (page === "family") body = <FamilyRequests staff={staff} />;
  else if (page === "waitlist") body = <WaitingList staff={staff} />;
  else if (page === "compliance") body = <Compliance />;
  else if (page === "audit") body = <AuditTrail />;
  else body = <Dashboard tenantName={session.tenantName} api={health.api} database={health.database} onGo={setPage} />;

  return (
    <div className="shell">
      <a className="skip-link" href="#main">{t("shell.skip")}</a>
      <Topbar displayName={shownName} tenantName={session.tenantName} login={session.login}
        roles={session.roles.map((r) => r.role)} onSignOut={onSignOut}
        onGo={(p, query) => { setPatientQuery(query ?? ""); setPage(p); }} />
      <Sidebar page={page} onPage={(p) => { setPatientQuery(""); setPage(p); }} cell={me.data?.cell ?? ""} api={health.api} database={health.database} off={off} admin={session.roles.some((r) => r.role === "R13")} />
      <main className="content" id="main" tabIndex={0}><ReadOnlyBanner /><LostLinkNotice />{body}</main>
    </div>
  );
}

/** A screen whose feature the organization's country pack has not switched on (DEV-383). */
function SwitchedOff({ label }: { label: string }) {
  return (
    <div className="card" role="status">
      <h2>{t("ops.switchedOff.title", { label })}</h2>
      <p>{t("ops.switchedOff.body")}</p>
    </div>
  );
}
