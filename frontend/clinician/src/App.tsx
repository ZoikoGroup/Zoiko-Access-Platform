import { useCallback, useEffect, useState } from "react";
import { dropDevLogin } from "@shared/devLogin";
import { changePassword, clearDisplayName, getDisplayName, getNameCheck, getPartnerRequests, getThreads, saveDisplayName, checkHealth, getEmailStatus, resendVerification, setEmail, getMe, getPurpose, loadSession, setPurpose, setSession, signOutEverywhere, twoStepApi, type Purpose, type Session, securityCall } from "./api";
import { NAV, type PageId } from "./nav";
import { Account } from "./Account";
import { AlertPhone } from "./pages/AlertPhone";
import { PushCard } from "@shared/PushCard";
import { pushApi } from "./api";
import { Patients } from "./pages/Patients";
import { Planned } from "./pages/Planned";
import { Credentials } from "./pages/Credentials";
import { CarePlans } from "./pages/CarePlans";
import { Emergency } from "./pages/Emergency";
import { Handoffs } from "./pages/Handoffs";
import { Medicines } from "./pages/Medicines";
import { Messages } from "./pages/Messages";
import { Notes } from "./pages/Notes";
import { PartnerResults } from "./pages/PartnerResults";
import { Referrals } from "./pages/Referrals";
import { clearLink, LinkPage, readLinkAction } from "./pages/LinkActions";
import { Schedule } from "./pages/Schedule";
import { SignIn } from "./pages/SignIn";
import { Sidebar, Topbar } from "./Shell";
import type { Health } from "./types";
import { useLoad } from "./useLoad";
import { t } from "@shared/i18n";

function startPage(): PageId {
  const wanted = new URLSearchParams(window.location.search).get("page");
  return NAV.find((n) => n.id === wanted)?.id ?? "schedule";
}

export default function App() {
  const [session, setSessionState] = useState<Session | null>(loadSession());
  useEffect(() => { if (session) dropDevLogin(); }, [session]);   // development only
  const [link, setLink] = useState(readLinkAction());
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
  const [shownName, setShownName] = useState("");      // the name this person chose, if any
  useEffect(() => {
    getDisplayName().then(setShownName).catch(() => setShownName(""));
  }, [page, session.token]);                            // re-read after visiting another page
  const [patientQuery, setPatientQuery] = useState("");      // set by the top-bar search
  const [health, setHealth] = useState<{ api: Health; database: Health }>({ api: "checking", database: "checking" });
  const me = useLoad(getMe, 120_000);
  const threads = useLoad(getThreads, 60_000);
  const partnerRequests = useLoad(getPartnerRequests, 60_000);
  const badges = {
    messages: (threads.data ?? []).filter((t) => (t.unread_for_me ?? t.unread) > 0).length,
    results: (partnerRequests.data ?? []).filter((r) => r.state === "result_available").length,
  };
  const [why, setWhy] = useState<Purpose>(getPurpose());         // the reason sent with every request

  const poll = useCallback(async () => setHealth(await checkHealth()), []);
  useEffect(() => {
    void poll();
    const timer = setInterval(() => void poll(), 15_000);
    return () => clearInterval(timer);
  }, [poll]);

  const item = NAV.find((n) => n.id === page) ?? NAV[0];
  const off = me.data?.switched_off ?? [];
  let body;
  if (!item.live) body = <Planned item={item} />;
  else if (item.capability && off.includes(item.capability)) body = <SwitchedOff label={item.label} />;
  else if (page === "account") body = <Account login={session.login} tenantName={session.tenantName} roles={session.roles.map((r) => r.role)} security={securityCall} onChangePassword={changePassword}
    name={{ load: getDisplayName, onSave: saveDisplayName, onClear: clearDisplayName }}
    nameCheck={getNameCheck}
    email={{ load: getEmailStatus, onSave: setEmail, onResend: resendVerification }} twoStep={twoStepApi} />;
  if (page === "account" && item.live && !(item.capability && off.includes(item.capability))) body = <>{body}<AlertPhone admin={false} /><div className="grid"><PushCard api={pushApi} sub={t("notices.pushSubStaff")} /></div></>;
  else if (page === "patients") body = <Patients key={patientQuery} initialSearch={patientQuery} />;
  else if (page === "referrals" && !(item.capability && off.includes(item.capability))) body = <Referrals />;
  else if (page === "notes") body = <Notes />;
  else if (page === "messages" && !(item.capability && off.includes(item.capability))) body = <Messages />;
  else if (page === "results") body = <PartnerResults />;
  else if (page === "credentials") body = <Credentials />;
  else if (page === "handoffs") body = <Handoffs />;
  else if (page === "medicines") body = <Medicines />;
  else if (page === "careplans") body = <CarePlans />;
  else if (page === "emergency") body = <Emergency onOpen={(id) => { setPatientQuery(id); setPage("patients"); }} />;
  else if (!(item.capability && off.includes(item.capability)) && page !== "account") body = <Schedule />;

  return (
    <div className="shell">
      <a className="skip-link" href="#main">{t("shell.skip")}</a>
      <Topbar displayName={shownName} tenantName={session.tenantName} login={session.login}
        roles={session.roles.map((r) => r.role)} onSignOut={onSignOut}
        onGo={(p, query) => { setPatientQuery(query ?? ""); setPage(p); }} off={off} />
      <Sidebar page={page} onPage={(p) => { setPatientQuery(""); setPage(p); }} cell={me.data?.cell ?? ""} api={health.api} database={health.database} badges={badges} off={off} />
      <main className="content" id="main" tabIndex={0}>
        <div className="notice" role="group" aria-label={t("clin.whyWorking")} style={{ marginBottom: 12 }}>
          <label>{t("clin.whyOpening")}{" "}
            <select value={why} onChange={(e) => { setPurpose(e.target.value as Purpose); setWhy(e.target.value as Purpose); }}>
              <option value="DIRECT_CARE">{t("clin.directCare")}</option>
              <option value="CONTINUITY_OF_CARE">{t("clin.continuity")}</option>
            </select>
          </label>
          {why === "CONTINUITY_OF_CARE" && <small style={{ display: "block" }}>{t("clin.readOnly")}</small>}
        </div>
        <div key={why}>{body}</div>
      </main>
    </div>
  );
}

/** A screen whose feature the organization's country pack has not switched on (DEV-383). */
function SwitchedOff({ label }: { label: string }) {
  return (
    <div className="card" role="status">
      <h2>{label} is not switched on here</h2>
      <p>This feature is not yet approved for your organization&apos;s country. Zoiko switches features on
        country by country, once the legal, privacy and safety checks for that country are signed. Ask
        Zoiko support if you expected to have it.</p>
    </div>
  );
}
