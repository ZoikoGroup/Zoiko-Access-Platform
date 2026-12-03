import { useCallback, useEffect, useState } from "react";
import { authorizationStep, getPayerAuthorizations, type PayerAuthorization } from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATE: Record<string, MessageKey> = { requested: "part.auth.toDecide", info_needed: "part.auth.waitingClinic", approved: "part.auth.approved", declined: "part.auth.declined", expired: "part.auth.expired" };
const words = (s: string) => s.replace(/_/g, " ");

/** Prior authorization requests from clinics (DEV-384): approve with your reference and an end date,
 *  decline with a reason, or ask for more information. Approving pays nothing: it is not a claim. */
export function Authorizations() {
  const [data, setData] = useState<{ authorizations: PayerAuthorization[]; decline_reasons: string[]; info_needed: string[] } | null>(null);
  const [form, setForm] = useState<Record<string, { payer_ref: string; valid_until: string; reason: string; info_needed: string }>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setData(await getPayerAuthorizations()); setError(""); } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function run(id: string, step: "approve" | "decline" | "ask") {
    const f = form[id] ?? { payer_ref: "", valid_until: "", reason: "", info_needed: "" };
    setBusy(true); setError("");
    try { await authorizationStep(id, step, f); await load(); }
    catch (e) {
      const fields = (e as { fields?: string[] }).fields ?? [];
      setError(fields.length ? t("part.auth.checkFields", { fields: fields.map(words).join(", ") }) : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.auth.title")}</h1>
        <p>{t("part.auth.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("part.auth.requests", { n: data?.authorizations.length ?? 0 })}>
          {data === null ? <div className="empty">{t("common.loading")}</div> : data.authorizations.length === 0 ? <div className="empty">{t("part.auth.none")}</div> : data.authorizations.map((a) => {
            const f = form[a.id] ?? { payer_ref: "", valid_until: "", reason: data.decline_reasons[0] ?? "", info_needed: data.info_needed[0] ?? "" };
            const set = (k: string, v: string) => setForm({ ...form, [a.id]: { ...f, [k]: v } });
            return (
              <div key={a.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
                <div className="info">
                  <b>{a.label} <Pill kind={a.state === "approved" ? "ok" : a.state === "requested" ? "warn" : "info"}>{STATE[a.state] ? t(STATE[a.state]) : a.state}</Pill></b>
                  <small>{t("part.auth.from", { from: a.from })} · {t("part.auth.member", { member: a.member })} · {words(a.category)} · {a.auth_no}{a.payer_ref ? ` · ${t("part.auth.yourRefIs", { ref: a.payer_ref })}` : ""}{a.valid_until ? ` · ${t("part.auth.until", { date: a.valid_until })}` : ""}</small>
                </div>
                {a.state === "requested" && (
                  <div className="form-row">
                    <input aria-label={t("part.auth.yourRef")} placeholder={t("part.auth.yourRef")} maxLength={40} value={f.payer_ref} onChange={(e) => set("payer_ref", e.target.value)} />
                    <input aria-label={t("part.auth.validUntil")} type="date" value={f.valid_until} onChange={(e) => set("valid_until", e.target.value)} />
                    <button className="btn" disabled={busy || !f.payer_ref || !f.valid_until} onClick={() => void run(a.id, "approve")}>{t("part.auth.approve")}</button>
                    <select aria-label={t("part.auth.reasonToDecline")} value={f.reason} onChange={(e) => set("reason", e.target.value)}>{data.decline_reasons.map((r) => <option key={r} value={r}>{words(r)}</option>)}</select>
                    <button className="btn ghost" disabled={busy} onClick={() => void run(a.id, "decline")}>{t("part.auth.decline")}</button>
                    <select aria-label={t("part.auth.infoNeeded")} value={f.info_needed} onChange={(e) => set("info_needed", e.target.value)}>{data.info_needed.map((r) => <option key={r} value={r}>{words(r)}</option>)}</select>
                    <button className="btn ghost" disabled={busy} onClick={() => void run(a.id, "ask")}>{t("part.auth.askForThis")}</button>
                  </div>
                )}
              </div>
            );
          })}
        </Card>
      </div>
    </>
  );
}
