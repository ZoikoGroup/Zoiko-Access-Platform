import { useCallback, useEffect, useState } from "react";
import { decideEgress, getEgress, proposeEgress, type EgressData, type EgressPermit } from "../api";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
// Outgoing addresses (DEV-384): a clinic's data leaves the cell only for a host Zoiko approved for
// that clinic. Clinics ask by registering a webhook address; Zoiko staff approve, refuse or revoke.

const STATE: Record<EgressPermit["state"], { text: string; kind: "ok" | "warn" | "bad" | "info" }> = translated({
  proposed: { text: "plat.egress.waitingForApproval", kind: "warn" },
  approved: { text: "claims.approved", kind: "ok" },
  refused: { text: "ops.settings.supportStateRefused", kind: "bad" },
  revoked: { text: "part.code.revoked", kind: "info" },
});
const MODE: Record<string, string> = translated({
  enforce: "plat.egress.enforcedNothingGoesTo",
  report: "plat.egress.reportOnlyDevelopmentSends",
  off: "plat.egress.offNotChecked",
});

export function Egress() {
  const [data, setData] = useState<EgressData | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState<Record<string, string>>({});
  const [country, setCountry] = useState<Record<string, string>>({});
  const [form, setForm] = useState({ customer: "", host: "", purpose: "connector" });

  const load = useCallback(async () => {
    try { setData(await getEgress()); } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function run(work: () => Promise<unknown>, message: string) {
    setBusy(true); setError(""); setDone("");
    try { await work(); setDone(message); await load(); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "POLICY_DENIED" ? t("plat.egress.youCannotApproveAn")
        : code === "VALIDATION_FAILED" ? ((e as { fields?: string[] }).fields?.[0] === "sandbox_address" ? t("plat.egress.sandboxRefused") : t("plat.egress.giveAnExactHost"))
        : code === "CONFLICT_VERSION" ? t("plat.egress.itHasAlreadyBeen")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }

  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.egress.outgoingAddresses")}</h1>
        <p>{t("plat.egress.aClinicSWebhooks")}</p>
        {data && <p><Pill kind={data.mode === "enforce" ? "ok" : "warn"}>{data.mode}</Pill> {MODE[data.mode] ?? ""}</p>}
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <Card title={t("plat.egress.addresses")} sub={t("plat.egress.waitingOnesFirst")}>
        {!data ? <p>{t("common.loading")}</p> : data.permits.length === 0 ? <p>{t("plat.egress.noAddressHasBeen")}</p> : data.permits.map((x) => (
          <div key={x.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
            <div className="info">
              <b><code>{x.host}</code> · {x.customer_name || x.customer} <Pill kind={STATE[x.state].kind}>{STATE[x.state].text}</Pill></b>
              <small>{x.purpose === "webhook" ? t("plat.egress.theClinicSOwn") : t("plat.egress.aPartnerSystem")} · asked by {x.proposed_by} on {x.asked_at.slice(0, 10)}
                {x.decided_by ? ` · ${x.state} by ${x.decided_by}${x.reason ? `: ${x.reason}` : ""}` : ""}</small>
            </div>
            {data.can_decide && (x.state === "proposed" || x.state === "approved") && (
              <div className="form-row">
                <input aria-label={t("plat.egress.reasonForHost", { host: x.host })} placeholder={t("plat.egress.reasonNeededToRefuse")} maxLength={300}
                  value={reason[x.id] ?? ""} onChange={(e) => setReason({ ...reason, [x.id]: e.target.value })} />
                {x.state === "proposed" && <>
                  <input aria-label={t("plat.egress.dataCountryFor", { host: x.host })} maxLength={2} style={{ width: 64 }} value={country[x.id] ?? "GB"}
                    onChange={(e) => setCountry({ ...country, [x.id]: e.target.value.toUpperCase() })} />
                  <button className="btn" disabled={busy || (country[x.id] ?? "GB").length !== 2} onClick={() => void run(() => decideEgress(x.id, "approve", "", country[x.id] ?? "GB"), `${x.host} approved.`)}>{t("part.claim.approve")}</button>
                  <button className="btn ghost" disabled={busy || (reason[x.id] ?? "").trim().length < 3}
                    onClick={() => void run(() => decideEgress(x.id, "refuse", reason[x.id] ?? ""), `${x.host} refused.`)}>{t("plat.egress.refuse")}</button>
                </>}
                {x.state === "approved" && (
                  <button className="btn ghost" disabled={busy || (reason[x.id] ?? "").trim().length < 3}
                    onClick={() => void run(() => decideEgress(x.id, "revoke", reason[x.id] ?? ""), t("plat.egress.hostRevokedNothingMore", { host: x.host }))}>{t("part.code.revoke")}</button>
                )}
              </div>
            )}
          </div>
        ))}
      </Card>
      {data?.can_decide && (
        <Card title={t("plat.egress.proposeAnAddress")} sub={t("plat.egress.forAPartnerSystem")}>
          <div className="form-row">
            <select aria-label={t("plat.aiPermits.customer")} value={form.customer} onChange={(e) => setForm({ ...form, customer: e.target.value })}>
              <option value="">{t("plat.egress.customer")}</option>
              {data.customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
            <input aria-label={t("plat.egress.hostName")} placeholder="lab.example.com" value={form.host} onChange={(e) => setForm({ ...form, host: e.target.value })} />
            <select aria-label={t("plat.egress.purpose")} value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })}>
              <option value="connector">{t("plat.egress.partnerSystem")}</option>
              <option value="webhook">{t("plat.egress.clinicWebhookReceiver")}</option>
            </select>
            <button className="btn" disabled={busy || !form.customer || !form.host.trim()}
              onClick={() => void run(async () => { await proposeEgress(form.customer, form.host.trim(), form.purpose); setForm({ ...form, host: "" }); }, t("plat.egress.proposedAColleagueMust"))}>{t("plat.egress.propose")}</button>
          </div>
        </Card>
      )}
    </>
  );
}
