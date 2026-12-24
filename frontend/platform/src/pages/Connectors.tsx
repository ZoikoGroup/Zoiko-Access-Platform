import { useCallback, useEffect, useState } from "react";
import { connectorStep, decideCertApplication, getConnectors, type Compatibility, type ConnectorCert } from "../api";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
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
  async function act(key: string, step: "enrol" | "certify" | "carry_over" | "live" | "suspend") {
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
                  {c.changed && <p><small style={{ color: "var(--bad)" }}>{t("plat.connectors.changed", { auth: c.auth_scheme ?? "" })}</small></p>}
                  {!cert && c.change && <ChangeLine change={c.change} />}
                  {cert?.compatibility?.ok === false && <p><Pill kind="bad">{t("plat.connectors.compatFailed", { problems: cert.compatibility.problems.join(", ") })}</Pill></p>}
                  {cert?.carried_from_version && <p><small>{t("plat.connectors.carriedFrom", { version: cert.carried_from_version })}</small></p>}
                  {cert && <ScopeLine cert={cert} />}
                  {cert?.stage === "sandbox" && data?.can_write && <ScopeForm cert={cert} onSaved={load} />}
                  {cert && (cert.stage === "live" || cert.stage === "certified") && cert.signed === false && <p><Pill kind="bad">{t("plat.connectors.signatureBrokenPill")}</Pill> <small>{t("plat.connectors.signatureBroken")}</small></p>}
                  {cert?.approvals && cert.approvals.length > 0 && cert.signed !== false && <p><small>{t("plat.connectors.signedSteps", { steps: cert.approvals.map((a) => a.step).join(", ") })}</small></p>}
                  {cert && <small>Enrolled by {cert.enrolled_by}{cert.certified_by && `; certified by ${cert.certified_by}`}{cert.live_by && `; put live by ${cert.live_by}`}.{cert.note && t("plat.connectors.noteNote", { note: cert.note })}</small>}
                  {cert && cert.stage !== "suspended" && <p><small>{t("plat.connectors.suspendEffect")}</small></p>}
                  <div className="form-row">
                    {!cert && data?.can_write && <button className="btn" onClick={() => void act(c.connector_key, "enrol")}>{t("plat.connectors.enrolInTheSandbox")}</button>}
                    {!cert && c.change?.risk === "low" && c.change.ok && data?.can_attest && <button className="btn" onClick={() => void act(c.connector_key, "carry_over")}>{t("plat.connectors.carryOver")}</button>}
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

const USE_CASES: { key: string; text: MessageKey }[] = [
  { key: "booking", text: "plat.connectors.ucBooking" },
  { key: "lab_order", text: "plat.connectors.ucLab" },
  { key: "pharmacy_request", text: "plat.connectors.ucPharmacy" },
  { key: "homecare_referral", text: "plat.connectors.ucHomecare" },
];

/** T-44 (DEV-611): what this certification covers. */
function ScopeLine({ cert }: { cert: ConnectorCert }) {
  if (!cert.scoped) return <p><Pill kind="warn">{t("plat.connectors.noScope")}</Pill></p>;
  const uses = (cert.use_cases ?? []).map((u) => { const f = USE_CASES.find((x) => x.key === u); return f ? t(f.text) : u; });
  return (
    <p><small>
      {t("plat.connectors.scopeLine", { regions: (cert.regions ?? []).join(", "), uses: uses.join(", "), contract: cert.contract_ref ?? "" })}
      {cert.max_response_ms ? ` ${t("plat.connectors.termsSpeed", { ms: cert.max_response_ms })}` : ""}
      {cert.failures_to_open ? ` ${t("plat.connectors.termsFailures", { n: cert.failures_to_open })}` : ""}
    </small></p>
  );
}

function ScopeForm({ cert, onSaved }: { cert: ConnectorCert; onSaved: () => Promise<void> }) {
  const [regions, setRegions] = useState((cert.regions ?? []).join(", "));
  const [uses, setUses] = useState<string[]>(cert.use_cases ?? []);
  const [contract, setContract] = useState(cert.contract_ref ?? "");
  const [speed, setSpeed] = useState(cert.max_response_ms ? String(cert.max_response_ms) : "");
  const [failures, setFailures] = useState(cert.failures_to_open ? String(cert.failures_to_open) : "");
  const [error, setError] = useState("");
  async function save() {
    setError("");
    const list = regions.split(",").map((r) => r.trim().toUpperCase()).filter(Boolean);
    const terms = {
      max_response_ms: speed.trim() ? Number(speed) : null,
      failures_to_open: failures.trim() ? Number(failures) : null,
    };
    try { await connectorStep(cert.connector_key, "scope", { regions: list, use_cases: uses, contract_ref: contract.trim(), ...terms }); await onSaved(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
  }
  return (
    <fieldset className="notice">
      <legend>{t("plat.connectors.scopeTitle")}</legend>
      <label className="field"><span>{t("plat.connectors.scopeRegions")}</span>
        <input value={regions} onChange={(e) => setRegions(e.target.value)} placeholder="GB, IE" /></label>
      <div className="form-row">
        {USE_CASES.map((u) => (
          <label key={u.key}><input type="checkbox" checked={uses.includes(u.key)}
            onChange={(e) => setUses((now) => e.target.checked ? [...now, u.key] : now.filter((x) => x !== u.key))} /> {t(u.text)}</label>
        ))}
      </div>
      <label className="field"><span>{t("plat.connectors.scopeContract")}</span>
        <input value={contract} maxLength={40} onChange={(e) => setContract(e.target.value)} placeholder="MSA-2026-014" /></label>
      <div className="form-row">
        <label className="field"><span>{t("plat.connectors.termsSpeedLabel")}</span>
          <input type="number" min={100} max={120000} value={speed} onChange={(e) => setSpeed(e.target.value)} placeholder="2000" /></label>
        <label className="field"><span>{t("plat.connectors.termsFailuresLabel")}</span>
          <input type="number" min={1} max={20} value={failures} onChange={(e) => setFailures(e.target.value)} placeholder="5" /></label>
      </div>
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn" disabled={!regions.trim() || uses.length === 0 || contract.trim().length < 3} onClick={() => void save()}>{t("plat.connectors.scopeSave")}</button>
    </fieldset>
  );
}

const REASON: Record<string, MessageKey> = {
  auth_changed: "plat.connectors.whyAuth", major_version_changed: "plat.connectors.whyMajor",
  idempotence_lost: "plat.connectors.whyIdem",
};

/** T-48 (DEV-612): what a change since the last live version means, before anyone enrols it. */
function ChangeLine({ change }: { change: Compatibility }) {
  const why = change.reasons.map((r) => (REASON[r] ? t(REASON[r]) : r)).join(", ");
  if (!change.ok) return <p><Pill kind="bad">{t("plat.connectors.compatFailed", { problems: change.problems.join(", ") })}</Pill></p>;
  if (change.risk === "new") return null;
  return (
    <p>
      <Pill kind={change.risk === "high" ? "bad" : "warn"}>{change.risk === "high" ? t("plat.connectors.riskHigh") : t("plat.connectors.riskLow")}</Pill>{" "}
      <small>{change.against && t("plat.connectors.changeSince", { version: change.against.profile_version })}{why && ` ${why}.`}</small>
    </p>
  );
}
