import { ReadOnlyBanner } from "@shared/readOnly";
import { useCallback, useEffect, useState } from "react";
import { dropDevLogin } from "@shared/devLogin";
import { securityCall, ApiError, changePassword, clearDisplayName, getDisplayName, saveDisplayName, checkHealth, getEmailStatus, resendVerification, setEmail, getOverview, loadSession, setSession, signOutEverywhere, twoStepApi, type Session } from "./api";
import { Account } from "./Account";
import { NAV, type PageId } from "./nav";
import { Sidebar, Topbar } from "./Shell";
import type { Health, Overview } from "./types";
import { Card } from "./ui";
import { AddCustomer } from "./pages/AddCustomer";
import { CustomersTable } from "./pages/Customers";
import { clearLink, LinkPage, readLinkAction } from "./pages/LinkActions";
import { OverviewPage } from "./pages/Overview";
import { Planned } from "./pages/Planned";
import { Hazards } from "./pages/Hazards";
import { Packs } from "./pages/Packs";
import { Incidents } from "./pages/Incidents";
import { WebsiteRequests } from "./pages/WebsiteRequests";
import { Matrix } from "./pages/Matrix";
import { CodeMaps } from "./pages/CodeMaps";
import { SafetyHolds } from "./pages/SafetyHolds";
import { DeliveryAttempts } from "./pages/DeliveryAttempts";
import { SupportAccess } from "./pages/SupportAccess";
import { Egress } from "./pages/Egress";
import { Transfers } from "./pages/Transfers";
import { TelemetryFilter } from "./pages/TelemetryFilter";
import { ControlPlane } from "./pages/ControlPlane";
import { Aggregates } from "./pages/Aggregates";
import { RecoveryCheck } from "./pages/RecoveryCheck";
import { AiPermits } from "./pages/AiPermits";
import { Responsibilities } from "./pages/Responsibilities";
import { Templates } from "./pages/Templates";
import { Connectors } from "./pages/Connectors";
import { Readiness } from "./pages/Readiness";
import { ServiceLevels } from "./pages/ServiceLevels";
import { PartnerChecks } from "./pages/PartnerChecks";
import { Purposes } from "./pages/Purposes";
import { Releases } from "./pages/Releases";
import { Settings } from "./pages/Settings";
import { SignIn } from "./pages/SignIn";

import { t, formatClock } from "@shared/i18n";
import { useSignInAddress } from "@shared/paths";
function startPage(): PageId {
  const wanted = new URLSearchParams(window.location.search).get("page");
  return NAV.find((n) => n.id === wanted)?.id ?? "overview";
}

export default function App() {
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
  const signOut = () => { void signOutEverywhere().then(() => setSessionState(null)); };
  return <Console session={session} onSignOut={signOut} />;
}

function Console({ session, onSignOut }: { session: Session; onSignOut: () => void }) {
  const [page, setPage] = useState<PageId>(startPage());
  const [customerQuery, setCustomerQuery] = useState("");   // set by the top-bar search
  const [shownName, setShownName] = useState("");      // the name this person chose, if any
  useEffect(() => {
    getDisplayName().then(setShownName).catch(() => setShownName(""));
  }, [page, session.token]);                            // re-read after visiting another page
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const [asOf, setAsOf] = useState<number | null>(null);   // when the overview last loaded
  const [denied, setDenied] = useState(false);
  const [busy, setBusy] = useState(true);
  const [health, setHealth] = useState<{ api: Health; database: Health }>({ api: "checking", database: "checking" });

  // Every load is written to the platform audit log, so we load on open and on request: no polling.
  const refresh = useCallback(async () => {
    setBusy(true);
    try {
      setData(await getOverview());
      setAsOf(Date.now());
      setError(""); setDenied(false);
    } catch (e) {
      setDenied(e instanceof ApiError && e.code === "POLICY_DENIED");
      setError(e instanceof Error ? e.message : t("common.couldNotLoad"));
    }
    setHealth(await checkHealth());
    setBusy(false);
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  const item = NAV.find((n) => n.id === page) ?? NAV[0];
  const word = customerQuery.trim().toLowerCase();
  const shown = word && data ? data.tenants.filter((t) => t.name.toLowerCase().includes(word)) : data?.tenants ?? [];
  let body;
  if (!item.live) body = <Planned item={item} />;
  else if (page === "account") body = <Account login={session.login} tenantName={session.tenantName} roles={session.roles.map((r) => r.role)} security={securityCall} onChangePassword={changePassword}
    name={{ load: getDisplayName, onSave: saveDisplayName, onClear: clearDisplayName }}
    email={{ load: getEmailStatus, onSave: setEmail, onResend: resendVerification }} twoStep={twoStepApi} />;
  else if (page === "hazards") body = <Hazards />;
  else if (page === "purposes") body = <Purposes canPropose canDecide={session.roles.some((r) => r.role === "R12")} />;
  else if (page === "partnerchecks") body = <PartnerChecks canWrite={session.roles.some((r) => r.role === "R11")} />;
  else if (page === "incidents") body = <Incidents canWrite={session.roles.some((r) => r.role === "R11")} canAssess={session.roles.some((r) => r.role === "R12")} />;
  else if (page === "inquiries") body = <WebsiteRequests />;
  else if (page === "matrix") body = <Matrix canWrite={session.roles.some((r) => r.role === "R11")} />;
  else if (page === "readiness") body = <Readiness canWrite={session.roles.some((r) => r.role === "R11")} canAttest={session.roles.some((r) => r.role === "R12")} />;
  else if (page === "levels") body = <ServiceLevels />;
  else if (page === "connectors") body = <Connectors />;
  else if (page === "codemaps") body = <CodeMaps />;
  else if (page === "safetyholds") body = <SafetyHolds />;
  else if (page === "attempts") body = <DeliveryAttempts />;
  else if (page === "support") body = <SupportAccess />;
  else if (page === "egress") body = <Egress />;
  else if (page === "transfers") body = <Transfers />;
  else if (page === "telemetry") body = <TelemetryFilter />;
  else if (page === "controlplane") body = <ControlPlane />;
  else if (page === "aggregates") body = <Aggregates />;
  else if (page === "recovery") body = <RecoveryCheck />;
  else if (page === "aipermits") body = <AiPermits />;
  else if (page === "responsibilities") body = <Responsibilities />;
  else if (page === "templates") body = <Templates />;
  else if (page === "packs") body = <Packs canWrite={session.roles.some((r) => r.role === "R11")} canAttest={session.roles.some((r) => r.role === "R12")} />;
  else if (page === "releases") body = <Releases canAdd={session.roles.some((r) => r.role === "R11")} />;
  else if (denied) body = <div className="notice">{t("plat.app.yourAccountIsNot")}</div>;
  else if (!data) body = error ? <div className="error">{error}</div> : <div className="notice">{t("common.loading")}</div>;
  else if (page === "settings") body = <Settings tenants={data.tenants} canWrite={session.roles.some((r) => r.role === "R11")} onChanged={refresh} />;
  else if (page === "customers") {
    body = (
      <>
        <div className="hero">
          <div><h1>{t("plat.app.customers")}</h1><p>Every customer in cell {data.cell}, in detail. Numbers only.</p></div>
          <span className="spacer" />
          <button className="btn" onClick={() => void refresh()} disabled={busy}>{t("plat.app.refresh")}</button>
        </div>
        <div className="grid">
          {session.roles.some((r) => r.role === "R11") && <AddCustomer onAdded={refresh} />}
          <Card title={word ? t("plat.app.showncountOfTenantscountCustomers", { shownCount: shown.length, tenantsCount: data.tenants.length }) : `${data.tenants.length} customers`}
            action={<input aria-label={t("plat.app.searchCustomersByName")} placeholder={t("clin.searchByName")} value={customerQuery}
              onChange={(e) => setCustomerQuery(e.target.value)}
              style={{ padding: "7px 10px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }} />}>
            {word && shown.length === 0 ? <div className="empty">{t("plat.app.noCustomerMatchesThat")}</div> : <CustomersTable rows={shown} detailed />}
          </Card>
        </div>
      </>
    );
  } else {
    body = <OverviewPage data={data} api={health.api} database={health.database} onRefresh={() => void refresh()} busy={busy} onGo={setPage} />;
  }

  return (
    <div className="shell">
      <a className="skip-link" href="#main">{t("shell.skip")}</a>
      <Topbar displayName={shownName} tenantName={session.tenantName} login={session.login}
        roles={session.roles.map((r) => r.role)} onSignOut={onSignOut}
        onGo={(p, query) => { setCustomerQuery(query ?? ""); setPage(p); }} />
      <Sidebar page={page} onPage={(p) => { setCustomerQuery(""); setPage(p); }} cell={data?.cell ?? ""} api={health.api} database={health.database} />
      <main className="content" id="main" tabIndex={0}><ReadOnlyBanner />{error && data && (
        <div className="error" role="alert">
          {error}
          {asOf && t("plat.app.theInformationBelowIs", { v: formatClock(asOf) })}
        </div>
      )}{body}</main>
    </div>
  );
}
