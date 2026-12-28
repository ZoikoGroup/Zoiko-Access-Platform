import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import type { Referral } from "../api";
import { Card, Pill, type PillKind } from "../ui";

// Keys only: the words are looked up when the screen is drawn, in the chosen language.
const STATE: Record<Referral["state"], { text: MessageKey; kind: PillKind; hint: MessageKey }> = {
  issued: { text: "referrals.issued", kind: "warn", hint: "referrals.issuedHint" },
  accepted: { text: "referrals.accepted", kind: "ok", hint: "referrals.acceptedHint" },
  needs_info: { text: "referrals.needsInfo", kind: "info", hint: "referrals.needsInfoHint" },
  declined: { text: "referrals.declined", kind: "bad", hint: "referrals.declinedHint" },
};

function Row({ r, onBook }: { r: Referral; onBook?: (serviceId: string) => void }) {
  const s = STATE[r.state];
  return (
    <div className="appt">
      <div className="info">
        <b>{r.service.name}</b>
        <small>{t("referrals.from", { clinic: r.organization.name, doctor: r.referrer.name, date: r.created_at.slice(0, 10) })}</small>
        <small>{t("referrals.reason", { reason: r.reason })}</small>
        <small>{t(s.hint)}{r.decision_reason ? ` ${t("referrals.clinicNote", { note: r.decision_reason })}` : ""}</small>
      </div>
      {r.urgency === "urgent" && <Pill kind="bad">{t("referrals.urgent")}</Pill>}
      <Pill kind={s.kind}>{t(s.text)}</Pill>
      {r.state === "accepted" && onBook && (
        <button className="btn" onClick={() => onBook(r.service.id)}>
          {t("referrals.bookNow")}<span className="sr-only"> {t("referrals.bookNowFor", { service: r.service.name, clinic: r.organization.name })}</span>
        </button>
      )}
    </div>
  );
}

export function Referrals({ referrals, onBook }: { referrals: Referral[]; onBook?: (serviceId: string) => void }) {
  const open = referrals.filter((r) => r.state === "issued" || r.state === "needs_info");
  const closed = referrals.filter((r) => !open.includes(r));
  return (
    <>
      <div className="hero"><div>
        <h1>{t("referrals.title")}</h1>
        <p>{t("referrals.lead")}</p>
      </div></div>
      <div className="grid">
        <Card title={t("referrals.waiting", { count: open.length })}>
          {open.length === 0 ? <div className="empty">{t("referrals.nothingWaiting")}</div> : open.map((r) => <Row key={r.id} r={r} />)}
        </Card>
        <Card title={t("referrals.answered", { count: closed.length })}>
          {closed.length === 0 ? <div className="empty">{t("common.nothingYet")}</div> : closed.map((r) => <Row key={r.id} r={r} onBook={onBook} />)}
        </Card>
      </div>
    </>
  );
}
