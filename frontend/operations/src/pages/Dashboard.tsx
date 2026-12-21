import { t, formatWhen } from "@shared/i18n";
import { getDashboard, getServiceNotices } from "../api";
import { ServiceNotices } from "@shared/ServiceNotices";
import type { Dashboard as DashboardData, Health } from "../types";
import { Gate, useLoad } from "../useLoad";
import type { PageId } from "../nav";
import { Card, Donut, Icon, Pill, StatCard, Table, timeOf } from "../ui";
import { Forecast } from "./Forecast";
import { UrgentUnreached } from "./SafetyCards";


export function Dashboard({ tenantName, api, database, onGo }: {
  tenantName: string; api: Health; database: Health; onGo: (page: PageId) => void;
}) {
  const result = useLoad(getDashboard);
  return (
    <>
      <ServiceNotices load={getServiceNotices} />
      <Gate result={result}>
        {(d) => <View d={d} tenantName={tenantName} api={api} database={database} onGo={onGo} />}
      </Gate>
    </>
  );
}

const ATTENTION: { key: keyof DashboardData["attention"]; text: (n: number) => string; page: PageId }[] = [
  { key: "bookings_to_confirm", page: "appointments", text: (n) => `${n} appointment${n === 1 ? "" : "s"} waiting for you to confirm` },
  { key: "messages", page: "messages", text: (n) => `${n} conversation${n === 1 ? "" : "s"} with a new message from a patient` },
  { key: "referrals_to_decide", page: "referrals", text: (n) => `${n} referral${n === 1 ? "" : "s"} waiting for a decision` },
  { key: "data_requests", page: "rights", text: (n) => `${n} data request${n === 1 ? "" : "s"} from patients waiting for the clinic` },
  { key: "partner_critical_overdue", page: "exchange", text: (n) => `${n} critical result${n === 1 ? " has" : "s have"} not been reviewed for over an hour: please reach the doctor` },
  { key: "partner_hold_escalated", page: "exchange", text: (n) => `${n} held partner request${n === 1 ? " has" : "s have"} waited over 3 days: please decide` },
  { key: "partner_held_mine", page: "exchange", text: (n) => `${n} held request${n === 1 ? " is" : "s are"} yours to decide` },
  { key: "partner_on_hold", page: "exchange", text: (n) => `${n} request${n === 1 ? "" : "s"} on hold because the partner is unavailable: cancel or wait` },
  { key: "partner_results", page: "exchange", text: (n) => `${n} result${n === 1 ? "" : "s"} from a partner waiting for a doctor to review` },
  { key: "workflows_without_owner", page: "engine", text: (n) => `${n} workflow${n === 1 ? "" : "s"} whose owner can no longer act, waiting to be reassigned` },
  { key: "webhooks_gave_up", page: "integrations", text: (n) => `${n} webhook deliver${n === 1 ? "y" : "ies"} gave up and need${n === 1 ? "s" : ""} someone to look` },
  { key: "handoffs_timed_out", page: "workflows", text: (n) => `${n} handoff${n === 1 ? "" : "s"} nobody answered: back with ${n === 1 ? "its" : "their"} sender` },
  { key: "care_tasks_overdue", page: "patients", text: (n) => `${n} care-plan task${n === 1 ? " is" : "s are"} overdue` },
  { key: "family_requests", page: "family", text: (n) => `${n} family request${n === 1 ? "" : "s"} waiting for proof to be checked` },
  { key: "on_call_gap", page: "team", text: () => t("ops.oncall.gap") },
  { key: "waiting_list", page: "waitlist", text: (n) => `${n} ${n === 1 ? "person" : "people"} on a waiting list` },
];

function View({ d, tenantName, api, database, onGo }: {
  d: DashboardData; tenantName: string; api: Health; database: Health; onGo: (page: PageId) => void;
}) {
  const late = d.late.bookings + d.late.messages + d.late.data_requests;
  const open = ATTENTION.filter((a) => d.attention[a.key] > 0);
  const allowed = d.decisions.filter((x) => x.allowed).length;
  const denied = d.decisions.length - allowed;
  const chain = d.chain;
  return (
    <>
      <div className="hero">
        <div>
          <h1>{tenantName}</h1>
          <p>{t("ops.dash.heroSub")}</p>
        </div>
        <span className="spacer" />
        <div className="mono" title={t("ops.dash.clockTitle")}>{formatWhen(new Date())}</div>
      </div>

      <div className="grid">
        <Card title={t("ops.dash.needsAttention")} sub={open.length === 0 ? t("ops.dash.nothingWaiting") : t("ops.dash.workWaiting")}>
          {late > 0 && (
            <div className="appt" role="alert">
              <div className="info"><b>{t(late === 1 ? "ops.dash.lateOne" : "ops.dash.lateMany", { count: late })}</b>
                <span className="sub">{t("ops.dash.lateDetail", {
                  bookings: t(d.late.bookings === 1 ? "ops.dash.bookingCountOne" : "ops.dash.bookingCountMany", { count: d.late.bookings }),
                  messages: t(d.late.messages === 1 ? "ops.dash.messageCountOne" : "ops.dash.messageCountMany", { count: d.late.messages }),
                  hours: d.late.hours,
                  requests: t(d.late.data_requests === 1 ? "ops.dash.requestCountOne" : "ops.dash.requestCountMany", { count: d.late.data_requests }),
                })}</span></div>
              <button className="btn" onClick={() => onGo("workflows")}>{t("ops.dash.openWorkQueue")}</button>
            </div>
          )}
          {open.length === 0 ? <div className="empty">{t("ops.dash.allClear")}</div> : open.map((a) => (
            <div className="appt" key={a.key}>
              <div className="info"><b>{a.text(d.attention[a.key])}</b></div>
              <button className="btn" onClick={() => onGo(a.page)}>{t("ops.dash.open")}</button>
            </div>
          ))}
        </Card>
      </div>

      <div className="grid">
        <Card title={t("ops.dash.today")} sub={t("ops.dash.todaySub")}
          action={<button className="btn ghost" onClick={() => onGo("appointments")}>{t("ops.dash.openAppointments")}</button>}>
          {d.today.confirmed + d.today.waiting === 0 ? <div className="empty">{t("ops.dash.noAppointmentsToday")}</div> : (
            <div className="appt">
              <div className="info">
                <b>{t("ops.dash.confirmedCount", { count: d.today.confirmed })}{d.today.waiting > 0 ? t("ops.dash.stillWaiting", { count: d.today.waiting }) : ""}</b>
                <span className="sub">{t("ops.dash.notStarted", { count: d.today.still_to_come })}</span>
              </div>
            </div>
          )}
        </Card>
      </div>

      <div className="grid stats">
        <StatCard icon="patients" label={t("ops.nav.patients")} value={d.counts.patients} note={t("ops.dash.statPatientsNote")} />
        <StatCard icon="organizations" label={t("ops.nav.organizations")} value={d.counts.organizations} note={t("ops.dash.statOrgsNote")} />
        <StatCard icon="providers" label={t("ops.dash.statStaffLabel")} value={d.counts.staff} note={t("ops.dash.statStaffNote")} />
        <StatCard icon="shield" label={t("ops.dash.statRolesLabel")} value={d.counts.roles_in_force} note={t("ops.dash.statRolesNote")} />
        <StatCard icon="link" label={t("ops.dash.statCareLabel")} value={d.counts.care_links} note={t("ops.dash.statCareNote")} />
        {d.evidence && <StatCard icon="bolt" label={t("ops.dash.statChecksLabel")} value={d.decisions.length} note={t("ops.dash.statChecksDenied", { count: denied })} />}
      </div>

      {d.claims && (
        <div className="grid">
          <Card title={t("ops.dash2.claims")} sub={t("ops.dash2.claimsSub")}
            action={<button className="btn ghost" onClick={() => onGo("claims")}>{t("ops.dash2.openClaims")}</button>}>
            {d.claims.waiting + d.claims.approved + d.claims.paid + d.claims.declined === 0
              ? <div className="empty">{t("ops.dash2.noClaims")}</div> : (
                <div className="appt">
                  <div className="info">
                    <b>{t("ops.dash2.claimCounts", { waiting: d.claims.waiting, approved: d.claims.approved, paid: d.claims.paid, declined: d.claims.declined })}</b>
                  </div>
                </div>
              )}
          </Card>
        </div>
      )}

      {!d.evidence && (
        <div className="notice">{t("ops.dash.evidenceHidden")}</div>
      )}

      <div className="grid cols-3">
        {d.evidence && (
          <Card title={t("ops.dash.outcomeTitle")} sub={t("ops.dash.outcomeSub")}>
            {d.decisions.length === 0 ? <div className="empty">{t("ops.dash.noChecks")}</div> : (
              <Donut centerLabel={t("ops.dash.checksCenter")} slices={[
                { label: t("ops.dash.allowed"), value: allowed, color: "#22a35a" },
                { label: t("ops.dash.denied"), value: denied, color: "#e5483c" },
              ]} />
            )}
          </Card>
        )}
        <Card title={t("ops.dash.auditTitle")} sub={t("ops.dash.auditSub")}>
          <ul className="checklist">
            <li>
              <Icon name="check" size={16} /> {t("ops.dash.auditChain")}
              <span className="right">
                {chain ? (chain.ok ? <Pill kind="ok">{t("ops.dash.intact")}</Pill> : <Pill kind="bad">{t("ops.dash.brokenAt", { seq: chain.bad_seq ?? 0 })}</Pill>)
                  : <Pill kind="warn">{t("ops.dash.notVisibleRole")}</Pill>}
              </span>
            </li>
            <li><Icon name="check" size={16} /> {t("ops.dash.auditEntries")} <span className="right">{chain?.checked ?? "-"}</span></li>
            {d.evidence && <li><Icon name="check" size={16} /> {t("ops.dash.deniedChecks")} <span className="right">{denied}</span></li>}
            <li><Icon name="check" size={16} /> {t("ops.dash.api")} <span className="right"><i className={`dot ${api}`} />{api}</span></li>
            <li><Icon name="check" size={16} /> {t("ops.dash.database")} <span className="right"><i className={`dot ${database}`} />{database}</span></li>
          </ul>
        </Card>
        {d.evidence && (
          <Card title={t("ops.dash.latestAudit")} sub={t("ops.dash.latestAuditSub")}>
            <Table headers={[t("ops.dash.colHash"), t("ops.dash.colTime"), t("ops.dash.colAction")]} empty={t("ops.dash.nothingAudited")}
              rows={d.events.slice(0, 6).map((e) => [e.seq, timeOf(e.at), e.action])} />
          </Card>
        )}
      </div>

      {d.evidence && (
        <div className="grid">
          <Card title={t("ops.dash.recentDecisions")} sub={t("ops.dash.recentDecisionsSub")}>
            <Table headers={[t("ops.dash.colTimeUtc"), t("ops.dash.colWho"), t("ops.dash.colOperation"), t("ops.dash.colPurpose"), t("ops.dash.colResult"), t("ops.dash.colReason")]}
              empty={t("ops.dash.noChecks")}
              rows={d.decisions.slice(0, 8).map((x) => [
                timeOf(x.at), x.actor, x.operation, x.purpose,
                <Pill key="r" kind={x.allowed ? "ok" : "bad"}>{x.allowed ? t("ops.dash.pillAllowed") : t("ops.dash.pillDenied")}</Pill>, x.reason,
              ])} />
          </Card>
        </div>
      )}

      {d.market_hold && <div className="grid"><MarketHold hold={d.market_hold} onGo={onGo} /></div>}

      <div className="grid"><UrgentUnreached items={d.urgent ?? []} contact={d.urgent_contact ?? null} onDone={() => window.location.reload()} /></div>

      <Forecast />

      {d.patients_by_region && (
        <div className="grid">
          <Card title={t("ops.dash2.byRegion")} sub={t("ops.dash2.byRegionSub")}>
            {d.patients_by_region.length === 0 ? <div className="empty">{t("ops.dash2.noSite")}</div> : (
              <Table headers={[t("ops.dash2.colRegion"), t("ops.dash2.colPatients"), t("ops.dash2.colSites")]} empty=""
                rows={d.patients_by_region.map((r) => [
                  r.region || <i key="n">{t("ops.dash2.noRegion")}</i>, String(r.patients),
                  r.sites.map((s) => `${s.name} (${s.patients})`).join(", "),
                ])} />
            )}
          </Card>
        </div>
      )}
    </>
  );
}

/** The country's market is switched off for booking: what is still in this clinic's hands, and who
 *  to call to carry it on (GHE-04 AT-20, AT-29). Counts only. */
function MarketHold({ hold, onGo }: { hold: NonNullable<DashboardData["market_hold"]>; onGo: (page: PageId) => void }) {
  return (
    <Card title={t("ops.dash.holdTitle")} sub={t("ops.dash.holdSub")}>
      <p><Pill kind="warn">{t("ops.dash.holdPill")}</Pill>{" "}
        {t("ops.dash.holdCounts", { requested: hold.requested, confirmed: hold.confirmed })}</p>
      {hold.contact?.contact
        ? <p>{t("ops.dash.holdContact", { contact: hold.contact.contact })}{hold.contact.stale ? ` ${t("ops.dash.holdStale")}` : ""}</p>
        : <p><b>{t("ops.dash.holdNoContact")}</b></p>}
      <button className="btn ghost" onClick={() => onGo("appointments")}>{t("ops.dash.holdOpen")}</button>
    </Card>
  );
}
