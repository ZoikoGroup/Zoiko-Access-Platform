import { useCallback, useEffect, useState } from "react";
import { connectorStep, decideCertApplication, getConnectors, type ConnectorCert } from "../api";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
type PillKind = "ok" | "warn" | "bad" | "info";
const STAGE: Record<ConnectorCert["stage"], { text: string; kind: PillKind }> = translated({
  sandbox: { text: "plat.connectors.inTheSandbox", kind: "info" },
  certified: { text: "plat.connectors.certifiedNotLive", kind: "warn" },
  live: { text: "plat.connectors.live", kind: "ok" },
  suspended: { text: "clin.note.suspended", kind: "bad" },
});

const SOURCE: Record<string, string> = translated({
  built_in: "plat.connectors.partOfTheProduct",
  plugin: "plat.connectors.pluggedInAdapterCode",
  http: "plat.connectors.pluggedInAPartner",
});

/** Partner systems and their certification (DEV-230). Three different people: support enrols,
 * a safety officer certifies, another support officer puts it live. A new version starts over. */
export function Connectors() {
  const [data, setData] = useState<Awaited<ReturnType<typeof getConnectors>> | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const load = useCallback(async () => {
    try { setData(await getConnectors()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("plat.connectors.couldNotLoadPartner")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function decide(id: string, step: "accept" | "decline") {
    setError("");
    try { await decideCertApplication(id, step, step === "decline" ? note : ""); setNote(""); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
  }
  async function act(key: string, step: "enrol" | "certify" | "live" | "suspend") {
    setError("");
    try { await connectorStep(key, step, step === "suspend" ? { note } : {}); setNote(""); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.connectors.partnerSystems")}</h1>
        <p>{t("plat.connectors.noClinicCanUse")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {(data?.not_loaded ?? []).length > 0 && (
        <div className="error" role="alert">
          <b>{t("plat.connectors.partnerSystemsNamedIn")}</b>
          <ul>{data!.not_loaded!.map((p) => <li key={p.name}>{p.name}: {p.reason}</li>)}</ul>
        </div>
      )}
      <p><small>{t("plat.connectors.aPartnerIsAdded")}</small></p>
      {(data?.applications ?? []).length > 0 && (
        <div className="grid">
          <Card title={t("plat.connectors.applicationsFromPartnerDevelopers")} sub={t("plat.connectors.aDeveloperAsksFor")}>
            {(data?.applications ?? []).map((a) => (
              <div key={a.id} className="appt">
                <div className="info">
                  <b>{a.connector_key} (version {a.profile_version}) <Pill kind={a.status === "submitted" ? "warn" : a.status === "accepted" ? "ok" : "bad"}>{a.status === "submitted" ? t("appts.waiting") : a.status === "accepted" ? `Accepted${a.stage ? `: ${a.stage}` : ""}` : t("referrals.declined")}</Pill></b>
                  <small>From {a.applicant}, {new Date(a.created_at).toLocaleDateString()}.{a.note ? t("plat.connectors.theyWroteNote", { note: a.note }) : ""}{!a.known_here ? t("plat.connectors.noConnectorByThis") : ""}</small>
                  {a.decision_note && <small>{t("plat.connectors.reasonGiven", { note: a.decision_note })}</small>}
                </div>
                {a.status === "submitted" && data?.can_write && (
                  <div className="row">
                    <button className="btn" disabled={!a.known_here} onClick={() => void decide(a.id, "accept")}>{t("plat.connectors.acceptAndEnrol")}</button>
                    <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("plat.connectors.reasonToDecline")} aria-label={t("plat.connectors.reasonToDeclineConnector", { connector_key: a.connector_key })} maxLength={300} />
                    <button className="btn ghost" disabled={note.trim().length < 3} onClick={() => void decide(a.id, "decline")}>{t("clin.ref.decline")}</button>
                  </div>
                )}
              </div>
            ))}
          </Card>
        </div>
      )}
      <div className="grid">
        {(data?.connectors ?? []).map((c) => {
          const cert = c.certification;
          return (
            <Card key={c.connector_key} title={t("plat.connectors.connectorKeyVersionProfile", { connector_key: c.connector_key, profile_version: c.profile_version })}
              sub={c.simulated ? t("plat.connectors.pretendPartnerForDevelopment")
                : SOURCE[c.source ?? "built_in"]}>
              {!c.simulated && (
                <>
                  <p>{cert ? <Pill kind={STAGE[cert.stage].kind}>{STAGE[cert.stage].text}</Pill> : <Pill kind="info">{t("plat.connectors.notEnrolled")}</Pill>}</p>
                  <p><small>{c.cancels ? t("plat.connectors.sendsCancellations") : t("plat.connectors.noCancellations")}</small></p>
                  {c.changed && <p><small style={{ color: "var(--bad)" }}>{t("plat.connectors.changed", { auth: c.auth_method ?? "" })}</small></p>}
                  {cert && <small>Enrolled by {cert.enrolled_by}{cert.certified_by && `; certified by ${cert.certified_by}`}{cert.live_by && `; put live by ${cert.live_by}`}.{cert.note && t("plat.connectors.noteNote", { note: cert.note })}</small>}
                  {cert && cert.stage !== "suspended" && <p><small>{t("plat.connectors.suspendEffect")}</small></p>}
                  <div className="form-row">
                    {!cert && data?.can_write && <button className="btn" onClick={() => void act(c.connector_key, "enrol")}>{t("plat.connectors.enrolInTheSandbox")}</button>}
                    {cert?.stage === "sandbox" && data?.can_attest && <button className="btn" onClick={() => void act(c.connector_key, "certify")}>{t("plat.connectors.certify")}</button>}
                    {cert?.stage === "certified" && data?.can_write && <button className="btn" onClick={() => void act(c.connector_key, "live")}>{t("plat.connectors.putLive")}</button>}
                    {cert && cert.stage !== "suspended" && (
                      <>
                        {" "}<input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("plat.connectors.reasonToSuspend")} aria-label={t("plat.connectors.reasonToSuspendConnector", { connector_key: c.connector_key })} />
                        {" "}<button className="btn ghost" disabled={note.trim().length < 3} onClick={() => void act(c.connector_key, "suspend")}>{t("part.team.suspend")}</button>
                      </>
                    )}
                  </div>
                </>
              )}
            </Card>
          );
        })}
      </div>
    </>
  );
}
