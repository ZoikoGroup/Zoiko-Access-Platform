import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getServices, type Booking, type Me, type Notice, type Referral, type Service, getMyHealth, type MyHealth } from "../api";
import type { PageId } from "../App";
import { dateBlock, timeLabel, whenLabel } from "../format";
import { Card, Icon, Pill, type PillKind } from "../ui";
import { NearbyCard } from "./NearbyCard";

// Keys only: the words are looked up when the screen is drawn, in the chosen language.
const REFERRAL: Record<Referral["state"], { text: MessageKey; kind: PillKind }> = {
  issued: { text: "dashboard.ref.issued", kind: "warn" },
  accepted: { text: "referrals.accepted", kind: "ok" },
  needs_info: { text: "dashboard.ref.needsInfo", kind: "warn" },
  declined: { text: "referrals.declined", kind: "bad" },
};

const STATUS: Record<Booking["status"], { text: MessageKey; kind: PillKind }> = {
  requested: { text: "family.waitingClinic", kind: "warn" },
  confirmed: { text: "dashboard.confirmed", kind: "ok" },
  cancelled: { text: "dashboard.cancelled", kind: "bad" },
};

/** The patient's health record at a glance (DEV-362). */
function HealthOverview({ goTo }: { goTo: (page: PageId) => void }) {
  const [data, setData] = useState<MyHealth | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => { getMyHealth().then(setData).catch(() => setFailed(true)); }, []);
  return (
    <Card title={t("dashboard.health.title")} action={<button className="btn ghost" onClick={() => goTo("records")}>{t("dashboard.health.open")}</button>}>
      {failed ? <div className="error" role="alert">{t("dashboard.health.failed")}</div>
        : data === null ? <div className="empty">{t("common.loading")}</div> : (
          <div className="info">
            <b>{t("dashboard.health.counts", { notes: data.counts.notes, results: data.counts.results, references: data.counts.references })}</b>
            <small style={{ display: "block", marginTop: 6 }}>{data.counts.values_ready > 0 ? t("dashboard.health.valuesReady", { count: data.counts.values_ready }) : t("dashboard.health.noValues")}</small>
          </div>
        )}
    </Card>
  );
}

export function Dashboard({ name, me, bookings, notices, referrals, goTo, onBook }: {
  name: string; me: Me; bookings: Booking[]; notices: Notice[]; referrals: Referral[]; goTo: (p: PageId) => void;
  onBook: (serviceId: string) => void;     // open Find care on this service (DEV-893)
}) {
  const [services, setServices] = useState<Service[]>([]);
  const [servicesFailed, setServicesFailed] = useState(false);
  useEffect(() => { getServices().then(setServices).catch(() => setServicesFailed(true)); }, []);

  const now = new Date().toISOString();
  const upcoming = bookings
    .filter((b) => b.status !== "cancelled" && b.starts_at > now)
    .sort((a, b) => a.starts_at.localeCompare(b.starts_at))
    .slice(0, 3);
  const latestReferrals = [...referrals].sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 3);
  const recent = [...bookings].sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 4);

  return (
    <>
      <div className="hero banner">
        <div>
          <h1>{t("dashboard.welcome", { name })}</h1>
          <p>{t("dashboard.lead")}</p>
        </div>
        <span className="spacer" />
        <Pill kind="info">{me.persons.length > 0 ? t("dashboard.recordLinked") : t("dashboard.noRecord")}</Pill>
      </div>

      <div className="grid tiles">
        <button className="tile" onClick={() => goTo("find")}>
          <span className="icon"><Icon name="search" size={22} /></span>
          <span><b>{t("dashboard.tile.find")}</b><small>{t("dashboard.tile.findSub")}</small></span>
        </button>
        <button className="tile" onClick={() => goTo("find")}>
          <span className="icon"><Icon name="appointments" size={22} /></span>
          <span><b>{t("dashboard.tile.book")}</b><small>{t("dashboard.tile.bookSub")}</small></span>
        </button>
        <button className="tile" onClick={() => goTo("records")}>
          <span className="icon"><Icon name="services" size={22} /></span>
          <span><b>{t("dashboard.tile.records")}</b><small>{t("dashboard.tile.recordsWhere")}</small></span>
        </button>
        <button className="tile" onClick={() => goTo("referrals")}>
          <span className="icon"><Icon name="referrals" size={22} /></span>
          <span><b>{t("referrals.title")}</b><small>{t("dashboard.tile.referralsSub")}</small></span>
        </button>
      </div>

      <NearbyCard onBook={onBook} />

      <div className="grid cols-2">
        <Card title={t("dashboard.upcoming")} action={<button className="btn ghost" onClick={() => goTo("appointments")}>{t("dashboard.viewAll")}</button>}>
          {upcoming.length === 0 ? (
            <div className="empty">
              {t("dashboard.noUpcoming")} <button className="btn" onClick={() => goTo("find")}>{t("dashboard.findCare")}</button>
            </div>
          ) : upcoming.map((b) => {
            const d = dateBlock(b.local_start);
            return (
              <div key={b.id} className="appt">
                <div className="date"><small>{d.month}</small><b>{d.day}</b><small>{d.weekday}</small></div>
                <div className="info">
                  <b>{b.service.name}</b>
                  <small>{b.organization.name}, {b.location.name}</small>
                  <small>{timeLabel(b.local_start)} ({b.local_zone}) - {b.service.mode === "video" ? t("dashboard.video") : t("dashboard.inPerson")}{b.provider ? ` - ${t("dashboard.with", { name: b.provider.name })}` : ""}</small>
                </div>
                <Pill kind={STATUS[b.status].kind}>{t(STATUS[b.status].text)}</Pill>
              </div>
            );
          })}
        </Card>

        <HealthOverview goTo={goTo} />
      </div>

      <div className="grid cols-2">
        <Card title={t("dashboard.services")} sub={t("dashboard.servicesSub")}
          action={<button className="btn ghost" onClick={() => goTo("find")}>{t("dashboard.viewAll")}</button>}>
          {servicesFailed ? <div className="error" role="alert">{t("dashboard.servicesFailed")}</div>
            : services.length === 0 ? <div className="empty">{t("dashboard.noServices")}</div> : (
            <div className="service-grid">
              {services.slice(0, 4).map((s) => (
                <div key={s.id} className="service">
                  <h3>{s.name}</h3>
                  <span className="meta">{s.organization.name} - {t("dashboard.minutes", { n: s.duration_minutes })}</span>
                  <span className="next">
                    {s.next_slot_local && s.next_slot_zone
                      ? <>{t("dashboard.next")} <b>{whenLabel(s.next_slot_local, s.next_slot_zone)}</b></>
                      : <Pill kind="warn">{t("dashboard.noFreeTimes")}</Pill>}
                  </span>
                  <button className="btn" onClick={() => goTo("find")}>{t("dashboard.tile.book")}</button>
                </div>
              ))}
            </div>
          )}
        </Card>

        <div className="grid" style={{ margin: 0 }}>
          <Card title={t("dashboard.referralStatus")} sub={t("dashboard.referralStatusSub")}
            action={<button className="btn ghost" onClick={() => goTo("referrals")}>{t("dashboard.viewAll")}</button>}>
            {latestReferrals.length === 0 ? <div className="empty">{t("dashboard.noReferrals")}</div> : latestReferrals.map((r) => (
              <div key={r.id} className="appt" style={{ padding: "8px 0" }}>
                <div className="info">
                  <b>{r.service.name}</b>
                  <small>{r.organization.name} - {t("dashboard.from", { name: r.referrer.name })}{r.urgency === "urgent" ? ` - ${t("dashboard.urgent")}` : ""}</small>
                </div>
                <Pill kind={REFERRAL[r.state].kind}>{t(REFERRAL[r.state].text)}</Pill>
              </div>
            ))}
          </Card>
          <Card title={t("dashboard.bills.title")} action={<button className="btn ghost" onClick={() => goTo("bills")}>{t("dashboard.bills.view")}</button>}>
            <div className="empty">{t("dashboard.bills.note")}</div>
          </Card>
        </div>
      </div>

      <div className="grid cols-2">
        <Card title={t("dashboard.recentNotices")} sub={t("dashboard.recentNoticesSub")}
          action={<button className="btn ghost" onClick={() => goTo("notifications")}>{t("dashboard.viewAll")}</button>}>
          {notices.length === 0 ? <div className="empty">{t("dashboard.noNotices")}</div> : notices.slice(0, 3).map((n) => (
            <div key={n.id} className="appt" style={{ padding: "8px 0" }}>
              <div className="info">
                <b>{!n.read && <span className="unread-dot" role="img" aria-label={t("notices.unreadMark")} />}{n.title}</b>
                <small>{n.body}</small>
              </div>
              <small style={{ color: "var(--muted)" }}>{n.created_at.slice(0, 10)}</small>
            </div>
          ))}
        </Card>
        <Card title={t("dashboard.recentActivity")} sub={t("dashboard.recentActivitySub")} action={<button className="btn ghost" onClick={() => goTo("appointments")}>{t("dashboard.viewAll")}</button>}>
          {recent.length === 0 ? <div className="empty">{t("dashboard.nothingYet")}</div> : recent.map((b) => (
            <div key={b.id} className="appt" style={{ padding: "8px 0" }}>
              <div className="info">
                <b>{b.status === "cancelled" ? t("dashboard.apptCancelled") : t("dashboard.apptBooked")}</b>
                <small>{b.service.name} - {b.organization.name}</small>
              </div>
              <small style={{ color: "var(--muted)" }}>{b.created_at.slice(0, 10)}</small>
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
