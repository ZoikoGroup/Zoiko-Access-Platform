import { ReadOnlyBanner } from "@shared/readOnly";
import { LostLinkNotice } from "@shared/lostLink";
import { useCallback, useEffect, useRef, useState } from "react";
import { dropDevLogin } from "@shared/devLogin";
import { ApiError, checkIn, openAppointmentLink, downloadMyData, resendVerification, getBookings, getCoverage, getMe, getAllProfiles, getActingFor, getProfiles, setActingFor, getReferrals, getWaitlist, getNotifications, loadSession, setSession, signOutEverywhere, type Booking, type Me, type Notice, type CoverageRow, type ProfileRow, type Referral, type Session, type WaitEntry } from "./api";
import { displayName } from "./format";
import { Appointments } from "./pages/Appointments";
import { CareTeam } from "./pages/CareTeam";
import { Dashboard } from "./pages/Dashboard";
import { EmergencyAlternatives, EmergencyNumber, useEmergency } from "./pages/Emergency";
import { Family } from "./pages/Family";
import { FindCare } from "./pages/FindCare";
import { Insurance } from "./pages/Insurance";
import { Messages } from "./pages/Messages";
import { clearLink, LinkPage, readLinkAction } from "./pages/LinkActions";
import { dropAppointmentLink, dropCheckInCode, takeAppointmentLink, takeCheckInCode } from "./appointmentLink";
import { Notifications } from "./pages/Notifications";
import { Planned } from "./pages/Planned";
import { Bills } from "./pages/Bills";
import { Privacy } from "./pages/Privacy";
import { RightsRequests } from "./pages/RightsRequests";
import { Profile } from "./pages/Profile";
import { Help } from "./pages/Help";
import { Referrals } from "./pages/Referrals";
import { MyClaims } from "./pages/MyClaims";
import { Records } from "./pages/Records";
import { MyNotes } from "./pages/MyNotes";
import { MyProgramme } from "./pages/MyProgramme";
import { Results } from "./pages/Results";
import { MyRequests } from "./pages/MyRequests";
import { SignIn } from "./pages/SignIn";
import { QuickSearch } from "./QuickSearch";
import { Doctors } from "./pages/Doctors";
import { Icon, Logo } from "./ui";
import { formatClock, t, translated } from "@shared/i18n";
import { usePathPage, useSignInAddress, type PathTable } from "@shared/paths";

export type PageId =
  | "results" | "dashboard" | "find" | "doctors" | "appointments" | "referrals" | "records" | "careteam" | "family"
  | "bills" | "insurance" | "messages" | "notifications" | "privacy" | "profile" | "help" | "requests" | "notes" | "claims" | "programme";

interface NavItem { id: PageId; label: string; icon: string; waitsFor?: string; capability?: string; windDown?: boolean }

const NAV: NavItem[] = translated<NavItem[]>([  // labels are catalogue keys, read as words
  { id: "dashboard", label: "pat.nav.dashboard", icon: "dashboard" },
  { id: "find", label: "pat.nav.find", icon: "search", capability: "provider_directory" },
  { id: "doctors", label: "pat.nav.doctors", icon: "providers", capability: "provider_directory" },
  { id: "appointments", label: "pat.nav.appointments", icon: "appointments", capability: "booking", windDown: true },
  { id: "referrals", label: "pat.nav.referrals", icon: "referrals", capability: "referrals" },
  { id: "results", label: "pat.nav.results", icon: "reports" },
  { id: "requests", label: "pat.nav.requests", icon: "services" },
  { id: "notes", label: "pat.nav.notes", icon: "services" },
  { id: "claims", label: "pat.nav.claims", icon: "compliance" },
  { id: "programme", label: "pat.nav.programme", icon: "patients" },
  { id: "records", label: "pat.nav.records", icon: "services" },
  { id: "careteam", label: "pat.nav.careteam", icon: "providers" },
  { id: "family", label: "pat.nav.family", icon: "patients" },
  { id: "bills", label: "pat.nav.bills", icon: "billing" },
  { id: "insurance", label: "pat.nav.insurance", icon: "compliance" },
  { id: "messages", label: "pat.nav.messages", icon: "messages", capability: "messaging" },
  { id: "notifications", label: "pat.nav.notifications", icon: "bell" },
  { id: "privacy", label: "pat.nav.privacy", icon: "shield" },
  { id: "profile", label: "pat.nav.profile", icon: "settings" },
  { id: "help", label: "pat.nav.help", icon: "integrations" },
]);
const LIVE: PageId[] = ["dashboard", "find", "doctors", "appointments", "referrals", "notifications", "profile", "insurance", "records", "careteam", "privacy", "family", "messages", "help", "bills", "requests", "notes", "claims", "programme", "results"];

// Each page's address (URL path architecture v1.0, section 14; DEV-446). "coverage" and the pages
// the document does not list are named here; the account pages live under /account.
const PATHS: PathTable<PageId> = {
  base: "/portal/patient",
  home: "dashboard",
  pages: {
    dashboard: "", find: "appointments/new", appointments: "appointments", referrals: "referrals",
    results: "results", messages: "messages", notifications: "notifications",
    records: "health-information", claims: "authorizations", insurance: "coverage",
    family: "representatives", doctors: "doctors", careteam: "care-team", bills: "bills",
    requests: "requests", notes: "notes", programme: "programme", help: "help",
    profile: "/account/profile", privacy: "/account/privacy",
  },
  extra: {
    "/": "dashboard", "/account": "profile", "/account/security": "profile",
    "/account/notifications": "profile", "/account/permissions": "privacy",
    "/portal/caregiver": "family",
  },
};
const isPage = (p: string): p is PageId => NAV.some((n) => n.id === p);

export default function App() {
  const [session, setSessionState] = useState<Session | null>(loadSession());
  useEffect(() => { if (session) dropDevLogin(); }, [session]);   // development only
  const [me, setMe] = useState<Me | null>(null);
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [referrals, setReferrals] = useState<Referral[]>([]);
  const [waiting, setWaiting] = useState<WaitEntry[]>([]);
  const [profiles, setProfiles] = useState<ProfileRow[]>([]);
  const [everyone, setEveryone] = useState<ProfileRow[]>([]);       // whose account to act in
  const [acting, setActing] = useState(getActingFor());
  const [coverage, setCoverage] = useState<CoverageRow[]>([]);
  const [notices, setNotices] = useState<Notice[]>([]);
  const [unread, setUnread] = useState(0);
  // Taken before the page is read from the address: /a/<token> becomes the Appointments page.
  const [apptLink, setApptLink] = useState(takeAppointmentLink);     // DEV-898
  // A result opened from the list: its own Back button goes back in the browser history, so the
  // browser's Back afterwards does not open the same result again.
  const resultFromList = useRef(false);
  const [apptNote, setApptNote] = useState("");
  const [checkCode, setCheckCode] = useState(takeCheckInCode);       // DEV-901: the desk QR
  const [checkChoices, setCheckChoices] = useState<{ code: string; rows: Booking[] } | null>(null);
  const { page, id: recordId, go } = usePathPage(PATHS, isPage);
  const setPage = useCallback((id: PageId) => go(id), [go]);
  const [findQuery, setFindQuery] = useState("");        // set by the top-bar search
  const [findService, setFindService] = useState("");    // a service to open straight away (DEV-357)
  const [findFrom, setFindFrom] = useState("");          // a follow-up date to list its times from (DEV-808)
  const [findNote, setFindNote] = useState("");          // the note whose follow-up is being booked (DEV-812)
  const openPage = (id: PageId) => { setFindQuery(""); setFindService(""); setFindFrom(""); setFindNote(""); setPage(id); };
  const bookAgain = (serviceId: string, from = "", note = "") => { setFindQuery(""); setFindService(serviceId); setFindFrom(from); setFindNote(note); setPage("find"); };
  const [error, setError] = useState("");
  const [asOf, setAsOf] = useState<number | null>(null);   // when the data on screen last loaded
  const [link, setLink] = useState(readLinkAction);
  useSignInAddress(!!session, !!link, { forgot: true });    // /login and back (DEV-447)

  useEffect(() => { if (page !== "results" || !recordId) resultFromList.current = false; }, [page, recordId]);
  const openResult = useCallback((id: string) => {
    if (id) { resultFromList.current = true; go("results", id); }
    else if (resultFromList.current) { resultFromList.current = false; window.history.back(); }
    else go("results", "", true);
  }, [go]);

  const forget = useCallback(() => {
    setSession(null);
    setActing("");
    setEveryone([]);
    setSessionState(null);
    setMe(null);
    setBookings([]);
    setReferrals([]);
    setWaiting([]);
    setProfiles([]);
    setCoverage([]);
    setNotices([]);
    setUnread(0);
    setAsOf(null);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const first = await getMe();
      if (first.suspended) { setMe(first); setError(""); return; }   // nothing else may be asked for
      const [who, list, inbox, sent, queue, mine, cover, all] = await Promise.all([
        getMe(), getBookings(), getNotifications(), getReferrals(), getWaitlist(), getProfiles(),
        getCoverage(), getAllProfiles()]);
      setEveryone(all);
      if (getActingFor() && !all.some((x) => x.person === getActingFor())) {   // access ended
        setActingFor(""); setActing("");
      }
      setMe(who);
      setBookings(list);
      setReferrals(sent);
      setWaiting(queue);
      setProfiles(mine);
      setCoverage(cover);
      setNotices(inbox.notifications);
      setUnread(inbox.unread);
      setAsOf(Date.now());
      setError("");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) forget();
      else setError(e instanceof Error ? e.message : t("pat.shell.unreachable"));
    }
  }, [forget]);

  useEffect(() => {
    if (!session) return;
    void refresh();
    // Not too often: every check is recorded in the audit log.
    const timer = setInterval(() => void refresh(), 60_000);
    return () => clearInterval(timer);
  }, [session, refresh]);

  // Signed in with an appointment link waiting: open that appointment, in the right account.
  useEffect(() => {
    if (!session || !me || !apptLink) return;
    const token = apptLink;
    setApptLink(""); dropAppointmentLink();
    openAppointmentLink(token).then(({ booking, person }) => {
      const own = everyone.find((x) => x.own)?.person ?? "";
      const current = getActingFor() || own;
      if (person && person !== current && everyone.some((x) => x.person === person)) {
        const next = person === own ? "" : person;
        setActingFor(next); setActing(next); void refresh();
      }
      setApptNote(""); go("appointments", booking, true);
    }).catch((e) => {
      setApptNote(e instanceof ApiError && e.fields.includes("expired") ? t("pat.applink.expired") : t("pat.applink.notOpened"));
      go("appointments", "", true);
    });
  }, [session, me, apptLink, everyone, go, refresh]);

  // Signed in with a desk check-in code waiting: say "I'm here" for that appointment.
  const runCheckIn = useCallback((code: string, booking?: string) => {
    checkIn(code, booking).then((r) => {
      if (r.choose) { setCheckChoices({ code, rows: r.choose }); go("appointments", "", true); return; }
      setCheckChoices(null);
      if (r.booking) {
        setApptNote(t("pat.checkin.done", { service: r.booking.service.name, time: r.booking.local_start.slice(11, 16) }));
        void refresh();
        go("appointments", r.booking.id, true);
      }
    }).catch((e) => {
      setCheckChoices(null);
      setApptNote(e instanceof ApiError && e.fields.includes("expired") ? t("pat.checkin.oldCode")
        : e instanceof ApiError && e.fields.includes("appointment") ? t("pat.checkin.none")
        : t("pat.checkin.failed"));
      go("appointments", "", true);
    });
  }, [go, refresh]);
  useEffect(() => {
    if (!session || !me || !checkCode) return;
    const code = checkCode;
    setCheckCode(""); dropCheckInCode();
    runCheckIn(code);
  }, [session, me, checkCode, runCheckIn]);

  if (link) {
    return <LinkPage link={link} onDone={() => { clearLink(); setLink(null); }} />;
  }

  if (!session) {
    return <SignIn note={checkCode ? t("pat.checkin.signIn") : apptLink ? t("pat.applink.signIn") : ""} onSignedIn={(s) => { setSession(s); setSessionState(s); }} />;
  }

  if (me?.suspended) {
    return <Suspended tenant={me.tenant} onSignOut={() => { void signOutEverywhere().then(forget); }} />;
  }

  const item = NAV.find((n) => n.id === page) ?? NAV[0];
  const off = me?.switched_off ?? [];
  const visibleNav = NAV.filter((n) => !n.capability || !off.includes(n.capability) || n.windDown);
  // The patient's own saved name (My Profile) when there is one; otherwise a name made from the login.
  const ownName = everyone.find((x) => x.own)?.name.trim() ?? profiles.find((x) => x.own)?.name.trim() ?? "";
  const label = (x: ProfileRow) => (x.own ? t("pat.act.me") : x.name.trim() || t("pat.act.unnamed"));
  const actingAs = everyone.find((x) => x.person === acting);
  function chooseAccount(person: string) {
    setActingFor(person); setActing(person); void refresh();
  }
  const name = ownName ? ownName.split(" ")[0] : displayName(session.login);
  let body;
  if (!me) body = <div className="notice">Loading…</div>;
  else if (!LIVE.includes(page)) body = <Planned title={item.label} waitsFor={item.waitsFor ?? ""} />;
  else if (item.capability && off.includes(item.capability) && !item.windDown) body = <SwitchedOff label={item.label} />;
  else if (page === "find") body = <FindCare key={`${findQuery}|${findService}|${findFrom}`} initialQuery={findQuery} initialService={findService} initialFrom={findFrom} followUpNote={findNote} me={me} waiting={waiting} profiles={profiles} onBooked={refresh} goTo={setPage} />;
  else if (page === "doctors") body = <Doctors onFind={(q) => { setFindQuery(q); setPage("find"); }} />;
  else if (page === "appointments") body = <>{checkChoices && (
    <div className="card" role="region" aria-label={t("pat.checkin.which")} style={{ marginBottom: 12 }}>
      <h3>{t("pat.checkin.which")}</h3>
      {checkChoices.rows.map((b) => (
        <div key={b.id} className="appt"><div className="info"><b>{b.service.name}</b><small>{b.local_start.slice(11, 16)} · {b.location.name}</small></div>
          <button className="btn" onClick={() => runCheckIn(checkChoices.code, b.id)}>{t("pat.checkin.thisOne")}<span className="sr-only"> {b.service.name}</span></button></div>
      ))}
    </div>)}
    <Appointments bookings={bookings} waiting={waiting} onChanged={refresh} onBookAgain={bookAgain} windDown={off.includes("booking")} focus={recordId} note={apptNote} /></>;
  else if (page === "messages") body = <Messages onChanged={refresh} />;
  else if (page === "help") body = <Help bookings={bookings} goTo={setPage} />;
  else if (page === "family") body = <Family onChanged={refresh} />;
  else if (page === "careteam") body = <CareTeam />;
  else if (page === "privacy") body = <Privacy />;
  else if (page === "bills") body = <Bills />;
  else if (page === "records") body = <Records goTo={setPage} />;
  else if (page === "insurance") body = <Insurance coverage={coverage} hasPatient={me.persons.length > 0} onChanged={refresh} people={everyone} />;
  else if (page === "profile") body = <Profile key={profiles.map((x) => x.name).join("|")} profiles={profiles} onSaved={refresh} />;
  else if (page === "referrals") body = <Referrals referrals={referrals} onBook={bookAgain} />;
  else if (page === "requests") body = <MyRequests />;
  else if (page === "results") body = <Results openId={recordId} onOpen={openResult} />;
  else if (page === "notes") body = <MyNotes onBook={bookAgain} />;
  else if (page === "claims") body = <MyClaims />;
  else if (page === "programme") body = <MyProgramme />;
  else if (page === "notifications") body = <Notifications notices={notices} unread={unread} onChanged={refresh} goToProfile={() => setPage("profile")} />;
  else body = <Dashboard name={name} me={me} bookings={bookings} notices={notices} referrals={referrals} goTo={setPage} onBook={(id) => bookAgain(id)} />;

  return (
    <div className="shell">
      <a className="skip-link" href="#main">{t("shell.skip")}</a>
      <header className="topbar">
        <div className="brand">
          <Logo />
          <div><b>Zoiko Access</b><small>{t("ops.brand")}</small></div>
        </div>
        <QuickSearch pages={visibleNav.filter((n) => LIVE.includes(n.id))} onPage={(id) => openPage(id as PageId)}
          fallback={{ icon: "search", label: (q) => t("pat.shell.findCare", { q }), onChoose: (q) => { setFindQuery(q); setPage("find"); } }} />
        <span className="spacer" />
        <button className="bell" onClick={() => setPage("notifications")}
          aria-label={t("pat.shell.bellLabel", { count: unread })} title={t("pat.nav.notifications")}>
          <Icon name="bell" size={20} />
          {unread > 0 && <span className="bell-badge">{unread > 9 ? "9+" : unread}</span>}
        </button>
        {everyone.length > 1 && (
          <label className="acting-for">{t("pat.act.label")}
            <select value={acting} onChange={(e) => chooseAccount(e.target.value)}>
              <option value="">{t("pat.act.everyone")}</option>
              {everyone.map((x) => <option key={x.person} value={x.person}>{label(x)}</option>)}
            </select>
          </label>
        )}
        <span className="chip" title={t("pat.shell.groupTitle")}>{me?.tenant ?? "…"}</span>
        <div className="user">
          <div className="avatar">{name.slice(0, 2).toUpperCase()}</div>
          <div><b>{name}</b><small>{t("pat.shell.patient")}</small></div>
        </div>
        <button className="btn ghost" onClick={() => { void signOutEverywhere().then(forget); }}>{t("common.signOut")}</button>
      </header>
      <nav className="sidebar" aria-label="Main">
        {visibleNav.map((n) => (
          <button key={n.id} className={`nav-item ${page === n.id ? "active" : ""}`}
            onClick={() => openPage(n.id)} aria-current={page === n.id ? "page" : undefined}>
            <Icon name={n.icon} />
            {n.label}
            {!LIVE.includes(n.id) && <span className="soon">{t("shell.soon")}</span>}
            {n.id === "notifications" && unread > 0 && <span className="count">{unread}</span>}
          </button>
        ))}
        <div className="side-foot">
          <div>{t("account.signedInAs")} {session.login}</div>
          <div className="cell">{me?.cell ?? "…"}</div>
        </div>
      </nav>
      <main className="content" id="main" tabIndex={0}><ReadOnlyBanner /><LostLinkNotice />
        {me?.email?.email && !me.email.verified && <VerifyBanner address={me.email.email} />}
        {error && (
          <div className="error" role="alert">
            {t("pat.shell.cannotReach", { error })} (<code>docker compose up -d</code>)?
            {asOf && ` ${t("shell.staleData", { time: formatClock(asOf) })}`}
          </div>
        )}
        {actingAs && !actingAs.own && (
          <div className="notice" role="status">
            {t("pat.act.banner", { name: label(actingAs) })}{" "}
            <button className="btn ghost" onClick={() => chooseAccount("")}>{t("pat.act.showAll")}</button>
          </div>
        )}
        <div key={acting || "everyone"}>{body}</div>
      </main>
    </div>
  );
}

/** The clinic is suspended (AT-30, DEV-603): no care is offered, but a patient can still ask about
 *  their data and download it. */
function Suspended({ tenant, onSignOut }: { tenant: string; onSignOut: () => void }) {
  const [failed, setFailed] = useState(false);
  const emergency = useEmergency();
  return (
    <main className="content suspended-page" id="main" tabIndex={0}>
      <div className="notice" role="status">
        <b>{t("suspended.title", { tenant })}</b>
        <p>{t("suspended.patient")}</p>
        <EmergencyNumber number={emergency.number} />
        <EmergencyAlternatives emergency={emergency} />
        <button className="btn" onClick={() => { setFailed(false); downloadMyData().catch(() => setFailed(true)); }}>{t("suspended.download")}</button>{" "}
        <button className="btn ghost" onClick={onSignOut}>{t("common.signOut")}</button>
        {failed && <p role="alert">{t("common.didNotWork")}</p>}
      </div>
      <RightsRequests />
    </main>
  );
}

function VerifyBanner({ address }: { address: string }) {
  const [state, setState] = useState<"idle" | "sent" | "wait" | "error">("idle");
  async function resend() {
    try { setState(await resendVerification()); } catch { setState("error"); }
  }
  return (
    <div className="notice" role="status" style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
      <span>{t("pat.shell.verify", { address })}</span>
      <button className="btn ghost" onClick={() => void resend()} disabled={state === "sent"}>
        {state === "sent" ? t("pat.shell.emailSent") : t("pat.shell.resend")}
      </button>
      {state === "wait" && <span>{t("pat.shell.waitMinute")}</span>}
      {state === "error" && <span>{t("pat.shell.couldNotSend")}</span>}
    </div>
  );
}

/** A screen whose feature the organization's country pack has not switched on (DEV-383). */
function SwitchedOff({ label }: { label: string }) {
  return (
    <div className="card" role="status">
      <h2>{t("pat.shell.offTitle", { label })}</h2>
      <p>{t("pat.shell.offBody")}</p>
    </div>
  );
}
