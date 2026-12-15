import { ServiceNotices } from "@shared/ServiceNotices";
import { getDashboard, getOverview, getServiceNotices } from "../api";
import type { Dashboard, PortalRole } from "../types";
import { Card, Pill, StatCard, Table } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { Gate, useLoad } from "../useLoad";

const VERB: Record<string, MessageKey> = { read: "part.verb.read", write: "part.verb.write", attest: "part.verb.attest" };
const SCOPE: Record<string, MessageKey> = {
  OWN: "part.scope.own", ORG: "part.scope.org", REL: "part.scope.rel", ANY: "part.scope.any",
};
const THING: Record<string, MessageKey> = {
  diagnostic: "part.thing.diagnostic", medication: "part.thing.medication", workflow: "part.thing.workflow", comms: "part.thing.comms",
  catalog: "part.thing.catalog", partner: "part.thing.partner", billing: "part.thing.billing", coverage: "part.thing.coverage",
  analytics: "part.thing.analytics", person: "part.thing.person", booking: "part.thing.booking", referral: "part.thing.referral",
  evidence: "part.thing.evidence", directory: "part.thing.directory", ops: "part.thing.ops", rights: "part.thing.rights",
  attestation: "part.thing.attestation", staff: "part.thing.staff",
};
const word = (map: Record<string, MessageKey>, key: string) => (map[key] ? t(map[key]) : key);

function RoleCard({ role }: { role: PortalRole }) {
  return (
    <Card title={<>{role.name} <Pill kind="info">{role.code}</Pill></>} sub={`${role.workspace} · ${role.organization.name}`}>
      <Table label={t("part.home.mayReach")} headers={[t("part.home.area"), t("part.home.mayDo"), t("part.home.which")]}
        rows={role.can.map((c) => [
          word(THING, c.resource),
          c.verbs.map((v) => word(VERB, v)).join(", "),
          word(SCOPE, c.scope),
        ])} empty={t("part.home.noAccess")} />
      <h3 style={{ margin: "16px 0 6px", fontSize: 14 }}>{t("part.home.never")}</h3>
      <ul style={{ margin: 0, paddingInlineStart: 18 }}>
        {role.prohibitions.map((p) => <li key={p}>{p}</li>)}
      </ul>
    </Card>
  );
}

function Numbers({ d }: { d: Dashboard }) {
  const hidden = (s: { value: number | null; hidden: boolean }) => s.hidden ? t("part.prog.hidden") : String(s.value);
  const cards: { icon: string; label: string; value: string; note?: string }[] = [];
  if (d.services) {
    cards.push({ icon: "services", label: t("part.home.listed"), value: String(d.services.listed), note: t("part.home.inAll", { n: d.services.total }) });
    cards.push({ icon: "referrals", label: t("part.home.waitingReview"), value: String(d.services.waiting_review), note: d.to_review ? t("part.home.forYou", { n: d.to_review }) : t("part.home.noneForYou") });
    cards.push({ icon: "dashboard", label: t("part.home.notListed"), value: String(d.services.not_listed) });
  }
  if (d.requests) {
    cards.push({ icon: "referrals", label: t("part.home.newRequests"), value: String(d.requests.new), note: t("part.home.requestsNote", { progress: d.requests.in_progress, delivered: d.requests.delivered }) });
  }
  if (d.plans) {
    cards.push({ icon: "services", label: t("part.home.plansOn"), value: String(d.plans.plans_on), note: t("part.home.inAll", { n: d.plans.plans }) });
    cards.push({ icon: "patients", label: t("part.home.members"), value: String(d.plans.members), note: t("part.home.ended", { n: d.plans.members_ended }) });
  }
  if (d.programme) {
    cards.push({ icon: "patients", label: t("part.home.peopleEnrolled"), value: hidden(d.programme.enrolled), note: d.programme.enrolled.hidden ? t("part.home.fewerHidden", { k: d.programme.min_group }) : undefined });
    cards.push({ icon: "referrals", label: t("part.prog.withdrawnLabel"), value: hidden(d.programme.withdrawn) });
  }
  if (d.keys && d.webhooks && d.deliveries) {
    cards.push({ icon: "integrations", label: t("part.home.keysActive"), value: String(d.keys.active), note: t("part.home.inAll", { n: d.keys.total }) });
    cards.push({ icon: "referrals", label: t("part.home.hooksActive"), value: String(d.webhooks.active), note: t("part.home.inAll", { n: d.webhooks.total }) });
    cards.push({ icon: "reports", label: t("part.home.gaveUp"), value: String(d.deliveries.gave_up), note: t("part.home.deliveriesNote", { delivered: d.deliveries.delivered, recent: d.deliveries.recent, retrying: d.deliveries.retrying }) });
  }
  cards.push({ icon: "patients", label: t("part.home.team"), value: String(d.team) });
  return <div className="grid" aria-label={t("part.home.numbers")}>{cards.map((c) => <StatCard key={c.label} {...c} />)}</div>;
}

export function Home() {
  const numbers = useLoad(getDashboard, 60_000);
  const result = useLoad(getOverview, 120_000);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.nav.home")}</h1>
        <p>{t("part.home.lead")}</p>
      </div></div>
      <ServiceNotices load={getServiceNotices} />
      <Gate result={numbers}>{(d) => <Numbers d={d} />}</Gate>
      <Gate result={result}>
        {(o) => (
          <div className="grid">
            {o.roles.map((r) => <RoleCard key={r.code} role={r} />)}
            <Card title={t("part.home.connected")}>
              {o.connected.length === 0
                ? <div className="empty">Nothing is connected for your kind of account yet. See what is not available yet below.</div>
                : <ul style={{ margin: 0, paddingInlineStart: 18 }}>{o.connected.map((c) => <li key={c}>{c}</li>)}</ul>}
            </Card>
            {o.waiting.length > 0 && (
              <Card title={t("part.home.notAvailable")} sub={t("part.home.notAvailableSub")}>
                <ul style={{ margin: 0, paddingInlineStart: 18 }}>{o.waiting.map((w) => <li key={w}>{w}</li>)}</ul>
              </Card>
            )}
          </div>
        )}
      </Gate>
    </>
  );
}
