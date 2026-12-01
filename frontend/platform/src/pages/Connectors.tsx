import { useCallback, useEffect, useState } from "react";
import { connectorStep, decideCertApplication, getConnectors, type ConnectorCert } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
type PillKind = "ok" | "warn" | "bad" | "info";
const STAGE: Record<ConnectorCert["stage"], { text: string; kind: PillKind }> = {
  sandbox: { text: "In the sandbox", kind: "info" },
  certified: { text: "Certified, not live", kind: "warn" },
  live: { text: "Live", kind: "ok" },
  suspended: { text: "Suspended", kind: "bad" },
};

const SOURCE: Record<string, string> = {
  built_in: "Part of the product.",
  plugin: "Plugged in: adapter code named in this server's settings.",
  http: "Plugged in: a partner speaking Zoiko's JSON contract, set up in this server's settings.",
};

/** Partner systems and their certification (DEV-230). Three different people: support enrols,
 * a safety officer certifies, another support officer puts it live. A new version starts over. */
export function Connectors() {
  const [data, setData] = useState<Awaited<ReturnType<typeof getConnectors>> | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const load = useCallback(async () => {
    try { setData(await getConnectors()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not load partner systems"); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function decide(id: string, step: "accept" | "decline") {
    setError("");
    try { await decideCertApplication(id, step, step === "decline" ? note : ""); setNote(""); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "That did not work"); }
  }
  async function act(key: string, step: "enrol" | "certify" | "live" | "suspend") {
    setError("");
    try { await connectorStep(key, step, step === "suspend" ? { note } : {}); setNote(""); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : "That did not work"); }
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
          <b>Partner systems named in this server's settings that did not load:</b>
          <ul>{data!.not_loaded!.map((p) => <li key={p.name}>{p.name}: {p.reason}</li>)}</ul>
        </div>
      )}
      <p><small>A partner is added by this server's settings, not on this page: adapter code (ZOIKO_CONNECTOR_PLUGINS), or a partner speaking Zoiko's JSON contract (ZOIKO_CONNECTOR_HTTP). Each then starts in the sandbox below.</small></p>
      {(data?.applications ?? []).length > 0 && (
        <div className="grid">
          <Card title="Applications from partner developers" sub="A developer asks for their system to be certified. Accepting enrols its current version in the sandbox; declining needs a reason the developer will see.">
            {(data?.applications ?? []).map((a) => (
              <div key={a.id} className="appt">
                <div className="info">
                  <b>{a.connector_key} (version {a.profile_version}) <Pill kind={a.status === "submitted" ? "warn" : a.status === "accepted" ? "ok" : "bad"}>{a.status === "submitted" ? "Waiting" : a.status === "accepted" ? `Accepted${a.stage ? `: ${a.stage}` : ""}` : "Declined"}</Pill></b>
                  <small>From {a.applicant}, {new Date(a.created_at).toLocaleDateString()}.{a.note ? ` They wrote: ${a.note}` : ""}{!a.known_here ? " No connector by this name is installed here yet." : ""}</small>
                  {a.decision_note && <small>Reason given: {a.decision_note}</small>}
                </div>
                {a.status === "submitted" && data?.can_write && (
                  <div className="row">
                    <button className="btn" disabled={!a.known_here} onClick={() => void decide(a.id, "accept")}>Accept and enrol</button>
                    <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Reason to decline" aria-label={`Reason to decline ${a.connector_key}`} maxLength={300} />
                    <button className="btn ghost" disabled={note.trim().length < 3} onClick={() => void decide(a.id, "decline")}>Decline</button>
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
            <Card key={c.connector_key} title={`${c.connector_key} (version ${c.profile_version})`}
              sub={c.simulated ? "Pretend partner for development: synthetic data only, needs no certificate."
                : SOURCE[c.source ?? "built_in"]}>
              {!c.simulated && (
                <>
                  <p>{cert ? <Pill kind={STAGE[cert.stage].kind}>{STAGE[cert.stage].text}</Pill> : <Pill kind="info">{t("plat.connectors.notEnrolled")}</Pill>}</p>
                  {cert && <small>Enrolled by {cert.enrolled_by}{cert.certified_by && `; certified by ${cert.certified_by}`}{cert.live_by && `; put live by ${cert.live_by}`}.{cert.note && ` Note: ${cert.note}`}</small>}
                  <div className="form-row">
                    {!cert && data?.can_write && <button className="btn" onClick={() => void act(c.connector_key, "enrol")}>{t("plat.connectors.enrolInTheSandbox")}</button>}
                    {cert?.stage === "sandbox" && data?.can_attest && <button className="btn" onClick={() => void act(c.connector_key, "certify")}>{t("plat.connectors.certify")}</button>}
                    {cert?.stage === "certified" && data?.can_write && <button className="btn" onClick={() => void act(c.connector_key, "live")}>{t("plat.connectors.putLive")}</button>}
                    {cert && cert.stage !== "suspended" && (
                      <>
                        {" "}<input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("plat.connectors.reasonToSuspend")} aria-label={`Reason to suspend ${c.connector_key}`} />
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
