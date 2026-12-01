import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { answerMyClaim, getMyClaimsPage, type MyClaim } from "../api";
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
                        Billed {money(c.amount_minor, c.currency)}.{" "}
                        {c.state === "declined" ? `The payer declined it${c.decline_reason ? ` (${c.decline_reason.replace(/_/g, " ")})` : ""}; you may owe the full amount: ask your clinic.`
                          : `${c.payer} approved ${money(c.approved_minor ?? c.amount_minor, c.currency)}${c.paid_at ? " and paid it" : ""}. You may owe ${money(c.patient_share_minor ?? 0, c.currency)}.`}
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
      </div>
    </>
  );
}
