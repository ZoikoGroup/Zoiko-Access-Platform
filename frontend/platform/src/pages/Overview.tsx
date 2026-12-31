import type { PageId } from "../nav";
import type { Health, Overview as OverviewData } from "../types";
import { Card, Icon, Pill, StatCard } from "../ui";
import { SetupAndForecast } from "./Completeness";
import { CustomersTable } from "./Customers";

import { t, formatClock } from "@shared/i18n";
interface Concern { kind: "bad" | "warn"; text: string; go?: PageId }

function concerns(d: OverviewData): Concern[] {
  const out: Concern[] = [];
  for (const tn of d.tenants) {
    if (!tn.audit.chain_ok) out.push({ kind: "bad", text: t("plat.overview.nameAuditLogTampering", { name: tn.name, chain_bad_seq: tn.audit.chain_bad_seq ?? "" }) });
    if (tn.status !== "active") out.push({ kind: "warn", text: t("plat.overview.nameIsStatus", { name: tn.name, status: tn.status }) });
    if (tn.audit.failed_logins >= 5) out.push({ kind: "warn", text: t("plat.overview.nameFailedLoginsFailed", { name: tn.name, failed_logins: tn.audit.failed_logins }) });
  }
  const w = d.work;
  if (d.key_service?.down) out.push({ kind: "bad", text: t("plat.overview.keysDown", { minutes: Math.max(1, Math.round((d.key_service.down_seconds ?? 0) / 60)), events: d.outbox.pending, emails: d.mail.queued }), go: "incidents" });
  if (w.high_incidents > 0) out.push({ kind: "bad", text: t(w.high_incidents === 1 ? "plat.overview.highIncidentsOne" : "plat.overview.highIncidentsMany", { count: w.high_incidents }), go: "incidents" });
  if (w.open_incidents > w.high_incidents) out.push({ kind: "warn", text: t((w.open_incidents - w.high_incidents) === 1 ? "plat.overview.otherIncidentsOne" : "plat.overview.otherIncidentsMany", { count: (w.open_incidents - w.high_incidents) }), go: "incidents" });
  if (w.suspensions_waiting > 0) out.push({ kind: "warn", text: t(w.suspensions_waiting === 1 ? "plat.overview.suspensionsOne" : "plat.overview.suspensionsMany", { count: w.suspensions_waiting }), go: "settings" });
  if ((w.missing_control_tests ?? 0) > 0) out.push({ kind: "bad", text: t((w.missing_control_tests ?? 0) === 1 ? "plat.overview.missingTestsOne" : "plat.overview.missingTestsMany", { count: (w.missing_control_tests ?? 0) }), go: "hazards" });
  if ((w.unverified_controls ?? 0) > 0) out.push({ kind: "warn", text: t((w.unverified_controls ?? 0) === 1 ? "plat.overview.unverifiedOne" : "plat.overview.unverifiedMany", { count: (w.unverified_controls ?? 0) }), go: "hazards" });
  if (d.outbox.quarantined > 0) out.push({ kind: "bad", text: t("plat.overview.quarantinedEventSGave", { quarantined: d.outbox.quarantined }) });
  if (d.mail.failed > 0) out.push({ kind: "bad", text: t("plat.overview.failedEmailSCould", { failed: d.mail.failed }) });
  if ((d.outbox.oldest_pending_seconds ?? 0) > 300) {
    out.push({ kind: "warn", text: t("plat.overview.oldestWaiting", { minutes: Math.round((d.outbox.oldest_pending_seconds ?? 0) / 60) }) });
  }
  return out;
}

export function OverviewPage({ data, api, database, onRefresh, busy, onGo }: {
  data: OverviewData; api: Health; database: Health; onRefresh: () => void; busy: boolean;
  onGo: (page: PageId) => void;
}) {
  const customers = data.tenants.filter((t) => t.type !== "platform");
  const sum = (pick: (t: OverviewData["tenants"][number]) => number) => customers.reduce((n, t) => n + pick(t), 0);
  const issues = concerns(data);
  return (
    <>
      <div className="hero">
        <div>
          <h1>{t("plat.overview.platformOverview")}</h1>
          <p>{t("plat.overview.lead", { cell: data.cell })}</p>
        </div>
        <span className="spacer" />
        <span className="mono" title={t("plat.overview.whenTheseNumbersWere")}>{formatClock(data.generated_at)}</span>
        <button className="btn" onClick={onRefresh} disabled={busy}>{busy ? t("plat.overview.refreshing") : t("plat.app.refresh")}</button>
      </div>

      <div className="grid stats">
        <StatCard icon="organizations" label={t("plat.app.customers")} value={customers.length} note={t("plat.overview.organizationsOnThePlatform")} />
        <StatCard icon="patients" label={t("plat.overview.patients")} value={sum((t) => t.counts.patients)} note={t("plat.overview.acrossAllCustomers")} />
        <StatCard icon="appointments" label={t("plat.overview.bookingsWaiting")} value={sum((t) => t.bookings.requested)} note={t("plat.overview.notYetConfirmed")} />
        <StatCard icon="bolt" label={t("plat.overview.eventsWaiting")} value={data.outbox.pending} note={`${data.outbox.quarantined} stuck`} />
        <StatCard icon="shield" label={t("plat.overview.needsAttention")} value={issues.length} note={issues.length ? t("plat.overview.seeTheListBelow") : t("plat.overview.allClear")} />
        <StatCard icon="integrations" label={t("plat.overview.latestRelease")} value={data.work.latest_release?.version ?? "none"}
          note={data.work.latest_release ? t("plat.overview.wentLiveReleasedOn", { released_on: data.work.latest_release.released_on }) : t("plat.overview.nothingRecordedYet")} />
      </div>

      <div className="grid cols-2">
        <Card title={t("plat.overview.needsAttention")} sub={t("plat.overview.thingsAPersonShould")}>
          {issues.length === 0 ? (
            <div className="empty">{t("plat.overview.nothingNeedsAttentionEvery")}</div>
          ) : (
            <ul className="checklist">
              {issues.map((c) => (
                <li key={c.text}>
                  <Pill kind={c.kind}>{c.kind === "bad" ? "urgent" : "check"}</Pill> {c.text}
                  {c.go && <> <button className="btn ghost" onClick={() => onGo(c.go!)}>{t("messages.open")}</button></>}
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title={t("plat.overview.systemHealth")} sub={t("plat.overview.thisCellRightNow")}>
          <ul className="checklist">
            <li><Icon name="check" size={16} /> {t("plat.overview.api")} <span className="right"><i className={`dot ${api}`} />{api}</span></li>
            <li><Icon name="check" size={16} /> {t("plat.overview.database")} <span className="right"><i className={`dot ${database}`} />{database}</span></li>
            <li><Icon name="check" size={16} /> {t("plat.overview.eventsWaitingToBe")} <span className="right">{data.outbox.pending}</span></li>
            <li><Icon name="check" size={16} /> {t("plat.overview.eventsThatGaveUp")} <span className="right">{data.outbox.quarantined}</span></li>
            <li><Icon name="check" size={16} /> {t("plat.overview.emailsWaitingToBe")} <span className="right">{data.mail.queued}</span></li>
            <li><Icon name="check" size={16} /> {t("plat.overview.emailsThatGaveUp")} <span className="right">{data.mail.failed}</span></li>
            <li><Icon name="check" size={16} /> {t("plat.overview.sendTriesThatFailed")} <span className="right">{data.mail.failed_attempts_24h ?? 0}</span></li>
            <li><Icon name="check" size={16} /> {t("plat.overview.emailsRefused")} <span className="right">{data.mail.rejected ?? 0}</span></li>
            <li><Icon name="check" size={16} /> {t("plat.overview.oldestWaitingEvent")} <span className="right">{data.outbox.oldest_pending_seconds === null ? "none" : `${data.outbox.oldest_pending_seconds}s`}</span></li>
          </ul>
        </Card>
      </div>

      <SetupAndForecast />

      <div className="grid">
        <Card title={t("plat.app.customers")} sub={t("plat.overview.oneRowEachAggregate")}>
          <CustomersTable rows={data.tenants} detailed={false} />
        </Card>
      </div>
    </>
  );
}
