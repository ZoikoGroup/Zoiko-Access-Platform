import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { answerMyClaim, getMyAuthorization, getMyAuthorizations, getMyClaimsPage, type MyAuthorization, type MyClaim } from "../api";
import { Card, Pill, type PillKind } from "../ui";

const money = (minor: number, currency: string) => `${(minor / 100).toFixed(2)} ${currency}`;

function words(c: MyClaim): { text: MessageKey; kind: PillKind } {
  if (c.consent === "pending" && c.state === "submitted") return { text: "claims.needsAgreement", kind: "warn" };
  if (c.consent === "declined") return { text: "claims.youSaidNo", kind: "info" };
  if (c.consent === "withdrawn") return { text: "claims.tookBack", kind: "info" };
  switch (c.state) {
    case "submitted": return { text: "claims.sent", kind: "info" };
    case "approved": return { text: "claims.approved", kind: "ok" };
    case "paid": return { text: "claims.paid", kind: "ok" };
    case "declined": return { text: "claims.notAccepted", kind: "bad" };
    default: return { text: "claims.withdrawn", kind: "info" };
  }
}

const AUTH_STATE: Record<MyAuthorization["state"], { text: MessageKey; kind: PillKind }> = {
  requested: { text: "auth.requested", kind: "info" }, info_needed: { text: "auth.infoNeeded", kind: "warn" },
  approved: { text: "auth.approved", kind: "ok" }, declined: { text: "auth.declined", kind: "bad" },
  expired: { text: "auth.expired", kind: "info" },
};
const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString() : "");

/** Approvals the clinic asked a payer for before a service (URL architecture
 *  /portal/patient/authorizations; DEV-442). One opens with the claims that used it. */
function Authorizations() {
  const [rows, setRows] = useState<MyAuthorization[] | null>(null);
  const [open, setOpen] = useState<MyAuthorization | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getMyAuthorizations().then(setRows).catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);
  async function show(id: string) {
    if (open?.id === id) { setOpen(null); return; }
    setError("");
    try { setOpen(await getMyAuthorization(id)); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }
  return (
    <Card title={t("auth.title", { n: rows?.length ?? 0 })} sub={t("auth.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows === null ? <div className="empty">{t("common.loading")}</div>
        : rows.length === 0 ? <div className="empty">{t("auth.none")}</div> : rows.map((a) => {
          const s = AUTH_STATE[a.state];
          return (
            <div key={a.id} className="appt" style={{ flexWrap: "wrap" }}>
              <div className="info">
                <b>{a.label} <Pill kind={s.kind}>{t(s.text)}</Pill></b>
                <small>{t("auth.line", { payer: a.payer, member: a.member, date: day(a.created_at) })}</small>
                {a.state === "approved" && <small>{t("auth.approvedLine", { ref: a.payer_ref, until: day(a.valid_until) })}</small>}
                {a.state === "expired" && <small>{t("auth.expiredLine", { until: day(a.valid_until) })}</small>}
                {a.state === "declined" && <small>{t("auth.declinedLine", { reason: a.reason.replace(/_/g, " ") })}</small>}
                {a.state === "info_needed" && <small>{t("auth.infoLine", { what: a.info_needed.replace(/_/g, " ") })}</small>}
              </div>
              <button className="btn ghost" onClick={() => void show(a.id)}>{open?.id === a.id ? t("auth.hide") : t("auth.details")}</button>
              {open?.id === a.id && (
                <div style={{ flexBasis: "100%" }}>
                  <small>{t("auth.askedBy", { clinic: open.clinic, no: open.auth_no })}</small>
                  {(open.claims ?? []).length === 0 ? <div className="empty">{t("auth.noClaims")}</div> : (
                    <ul>{(open.claims ?? []).map((c) => (
                      <li key={c.id}>{t("auth.claimLine", { label: c.label, date: c.service_date, amount: money(c.amount_minor, c.currency), state: c.state })}</li>
                    ))}</ul>
                  )}
                </div>
              )}
            </div>
          );
        })}
    </Card>
  );
}

const getClaimRows = (p: { claims: MyClaim[] }) => p.claims;
const claimKey = (c: MyClaim) => c.id;

export function MyClaims() {
  const { rows, applyFirst, loadOlder, hasMore, busy: moreBusy, error: moreError } = usePagedList(getMyClaimsPage, getClaimRows, claimKey);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const load = useCallback(() => getMyClaimsPage().then(applyFirst).catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad"))), [applyFirst]);
  useEffect(() => { void load(); }, [load]);
  async function answer(id: string, step: "agree" | "decline" | "withdraw") {
    setBusy(id); setError("");
    try { await answerMyClaim(id, step); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>{t("claims.title")}</h1>
        <p>{t("claims.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("claims.count", { count: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
            ? <div className="empty">{t("claims.none")}</div>
            : rows.map((c) => {
              const w = words(c);
              return (
                <div className="appt" key={c.id}>
                  <div className="info">
                    <b>{c.label}</b>
                    <small>{t("claims.line", { payer: c.payer, amount: money(c.amount_minor, c.currency), date: c.service_date })}</small>
                    {(c.state === "approved" || c.state === "paid" || c.state === "declined") && (
                      <small>
                        {t("claims.billed", { amount: money(c.amount_minor, c.currency) })}{" "}
                        {c.state === "declined" ? t("claims.declinedOwe")
                          : t(c.paid_at ? "claims.paidOwe" : "claims.approvedOwe", {
                            payer: c.payer, approved: money(c.approved_minor ?? c.amount_minor, c.currency),
                            owe: money(c.patient_share_minor ?? 0, c.currency) })}
                      </small>
                    )}
                    {c.consent === "pending" && c.state === "submitted" && (
                      <small><b>{t("claims.agreementNeeded")}</b> {t("claims.ifYouAgree", { payer: c.payer })}</small>
                    )}
                    {c.consent === "pending" && c.state === "submitted" && (
                      <span style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                        <button className="btn" disabled={busy === c.id} onClick={() => void answer(c.id, "agree")}>{t("claims.agree")}</button>
                        <button className="btn ghost" disabled={busy === c.id} onClick={() => void answer(c.id, "decline")}>{t("claims.decline")}</button>
                      </span>
                    )}
                    {c.consent === "granted" && c.state === "submitted" && (
                      <span><button className="btn ghost" disabled={busy === c.id} onClick={() => void answer(c.id, "withdraw")}>{t("claims.takeBack")}</button></span>
                    )}
                  </div>
                  <Pill kind={w.kind}>{t(w.text)}</Pill>
                </div>
              );
            })}
          <OlderButton hasMore={hasMore} busy={moreBusy} error={moreError} label={t("common.showOlderClaims")} onMore={loadOlder} />
        </Card>
        <Authorizations />
      </div>
    </>
  );
}
