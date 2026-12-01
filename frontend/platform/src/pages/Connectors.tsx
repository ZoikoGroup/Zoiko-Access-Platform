import { useCallback, useEffect, useState } from "react";
import { connectorStep, getConnectors, type ConnectorCert, type ConnectorRow } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
type PillKind = "ok" | "warn" | "bad" | "info";
const STAGE: Record<ConnectorCert["stage"], { text: string; kind: PillKind }> = {
  sandbox: { text: "In the sandbox", kind: "info" },
  certified: { text: "Certified, not live", kind: "warn" },
  live: { text: "Live", kind: "ok" },
  suspended: { text: "Suspended", kind: "bad" },
};

/** Partner systems and their certification (DEV-230). Three different people: support enrols,
 * a safety officer certifies, another support officer puts it live. A new version starts over. */
export function Connectors() {
  const [data, setData] = useState<{ connectors: ConnectorRow[]; can_write: boolean; can_attest: boolean } | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const load = useCallback(async () => {
    try { setData(await getConnectors()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not load partner systems"); }
  }, []);
  useEffect(() => { void load(); }, [load]);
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
      <div className="grid">
        {(data?.connectors ?? []).map((c) => {
          const cert = c.certification;
          return (
            <Card key={c.connector_key} title={`${c.connector_key} (version ${c.profile_version})`}
              sub={c.simulated ? "Pretend partner for development: synthetic data only, needs no certificate." : undefined}>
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
