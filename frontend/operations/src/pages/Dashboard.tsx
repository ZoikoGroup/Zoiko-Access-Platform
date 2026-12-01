import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getDashboard } from "../api";
import type { Dashboard as DashboardData, Health } from "../types";
import { Gate, useLoad } from "../useLoad";
import type { PageId } from "../nav";
import { Card, Donut, Icon, Pill, StatCard, Table, timeOf } from "../ui";

const PLANNED: { titleKey: MessageKey; noteKey: MessageKey }[] = [
  { titleKey: "ops.dash.plannedClaimsTitle", noteKey: "ops.dash.plannedClaimsNote" },
  { titleKey: "ops.dash.plannedRegionTitle", noteKey: "ops.dash.plannedRegionNote" },
];

export function Dashboard({ tenantName, api, database, onGo }: {
  tenantName: string; api: Health; database: Health; onGo: (page: PageId) => void;
}) {
  const result = useLoad(getDashboard);
  return (
    <Gate result={result}>
      {(d) => <View d={d} tenantName={tenantName} api={api} database={database} onGo={onGo} />}
    </Gate>
  );
}

const ATTENTION: { key: keyof DashboardData["attention"]; text: (n: number) => string; page: PageId }[] = [
  { key: "bookings_to_confirm", page: "appointments", text: (n) => t(n === 1 ? "ops.dash.attBookingsOne" : "ops.dash.attBookingsMany", { count: n }) },
  { key: "messages", page: "messages", text: (n) => t(n === 1 ? "ops.dash.attMessagesOne" : "ops.dash.attMessagesMany", { count: n }) },
  { key: "referrals_to_decide", page: "referrals", text: (n) => t(n === 1 ? "ops.dash.attReferralsOne" : "ops.dash.attReferralsMany", { count: n }) },
  { key: "data_requests", page: "rights", text: (n) => t(n === 1 ? "ops.dash.attDataReqOne" : "ops.dash.attDataReqMany", { count: n }) },
  { key: "partner_hold_escalated", page: "exchange", text: (n) => t(n === 1 ? "ops.dash.attPartnerEscOne" : "ops.dash.attPartnerEscMany", { count: n }) },
  { key: "partner_held_mine", page: "exchange", text: (n) => t(n === 1 ? "ops.dash.attPartnerMineOne" : "ops.dash.attPartnerMineMany", { count: n }) },
  { key: "partner_on_hold", page: "exchange", text: (n) => t(n === 1 ? "ops.dash.attPartnerHoldOne" : "ops.dash.attPartnerHoldMany", { count: n }) },
  { key: "partner_results", page: "exchange", text: (n) => t(n === 1 ? "ops.dash.attPartnerResOne" : "ops.dash.attPartnerResMany", { count: n }) },
  { key: "workflows_without_owner", page: "engine", text: (n) => t(n === 1 ? "ops.dash.attWorkflowsOne" : "ops.dash.attWorkflowsMany", { count: n }) },
  { key: "webhooks_gave_up", page: "integrations", text: (n) => t(n === 1 ? "ops.dash.attWebhooksOne" : "ops.dash.attWebhooksMany", { count: n }) },
  { key: "family_requests", page: "family", text: (n) => t(n === 1 ? "ops.dash.attFamilyOne" : "ops.dash.attFamilyMany", { count: n }) },
  { key: "waiting_list", page: "waitlist", text: (n) => t(n === 1 ? "ops.dash.attWaitlistOne" : "ops.dash.attWaitlistMany", { count: n }) },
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
        <div className="mono" title={t("ops.dash.clockTitle")}>{new Date().toLocaleString()}</div>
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

      <div className="grid cols-3">
        {PLANNED.map((p) => (
          <Card key={p.titleKey} className="planned" title={<>{t(p.titleKey)} <Pill kind="warn">{t("planned.notBuilt")}</Pill></>}>
            <div className="empty">{t(p.noteKey)}</div>
          </Card>
        ))}
      </div>
    </>
  );
}
