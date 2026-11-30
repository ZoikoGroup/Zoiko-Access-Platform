import { useEffect, useState } from "react";
import { getResponsibilities, type Responsibilities as Data } from "../api";
import { Card, Pill } from "../ui";

// Who is responsible for what (DEV-416). Two levels, never mixed: Zoiko itself (named once, for
// the whole platform) and each hospital (set up by that hospital in its own staff console).

const list = (names: string[]) => (names.length ? names.join(", ") : "nobody yet");

export function Responsibilities() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getResponsibilities().then(setData).catch((e) => setError(e instanceof Error ? e.message : "Could not load"));
  }, []);
  return (
    <>
      <div className="hero"><div>
        <h1>Who does what</h1>
        <p>Two levels. <b>Zoiko</b> names a few people once, for the whole platform: they hold the master key's recovery copies and sign production releases. <b>Each hospital</b> sets up its own people in its own staff console: administrators change settings and approve; receptionists run the day; doctors answer referrals and review results. Adding a hospital never means naming anyone in the code.</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {!data ? (!error && <div className="empty">Loading…</div>) : (
        <div className="grid">
          <Card title="Zoiko (once, for the whole platform)" sub="Named and confirmed on the Go-live readiness page.">
            <div className="info" style={{ display: "grid", gap: 4 }}>
              <small>Master-key recovery copies: <b>{data.zoiko.key_holders.length} of {data.zoiko.key_holders_needed}</b> ({list(data.zoiko.key_holders)})</small>
              <small>Signs production releases: CTO <b>{list(data.zoiko.cto)}</b>; Clinical safety lead <b>{list(data.zoiko.clinical_safety_lead)}</b></small>
              <small>Support officers: <b>{data.zoiko.support_officers}</b> · safety officers: <b>{data.zoiko.safety_officers}</b>{data.zoiko.waiting_to_confirm > 0 ? ` · ${data.zoiko.waiting_to_confirm} named, waiting to confirm` : ""}</small>
            </div>
            {data.zoiko.gaps.length === 0
              ? <p><Pill kind="ok">Complete</Pill></p>
              : <ul style={{ margin: "8px 0 0" }}>{data.zoiko.gaps.map((g) => <li key={g}><Pill kind="warn">gap</Pill> {g}</li>)}</ul>}
          </Card>
          <Card title={`Hospitals (${data.hospitals.length})`} sub="Each one set up by its own administrator. Counts of roles only, never people's names.">
            {data.hospitals.length === 0 && <div className="empty">No hospital yet.</div>}
            {data.hospitals.map((h) => (
              <div key={h.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
                <div className="info">
                  <b>{h.name} {h.status !== "active" && <Pill kind="warn">{h.status}</Pill>} {h.gaps.length === 0 ? <Pill kind="ok">Complete</Pill> : <Pill kind="warn">{h.gaps.length} gap{h.gaps.length === 1 ? "" : "s"}</Pill>}</b>
                  <small>Administrators <b>{h.administrators}</b> · receptionists <b>{h.receptionists}</b> · doctors <b>{h.doctors}</b> · sites <b>{h.sites}</b></small>
                  <small>Journeys in use: {h.journeys.length ? h.journeys.join(", ") : "none"} · two-step: {h.two_step_required ? "required" : "not required"} ({h.staff_with_two_step} of {h.staff} staff use it)</small>
                  {h.gaps.map((g) => <small key={g} style={{ color: "var(--warn, #9a6700)" }}>• {g}</small>)}
                </div>
              </div>
            ))}
          </Card>
        </div>
      )}
    </>
  );
}
