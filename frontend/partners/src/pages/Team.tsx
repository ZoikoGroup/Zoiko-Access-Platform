import { useState } from "react";
import { getTeam, inviteColleague, teamStep } from "../api";
import type { TeamMember } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import { Gate, useLoad } from "../useLoad";

function Person({ m, onChanged }: { m: TeamMember; onChanged: (said?: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(step: "suspend" | "reinstate" | "resend") {
    setBusy(true); setError("");
    try { await teamStep(m.id, step); onChanged(); }
    catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt">
      <div className="info">
        <b>{m.login} {m.you && <Pill kind="info">{t("part.team.you")}</Pill>} {m.status === "suspended" && <Pill kind="warn">{t("part.team.suspended")}</Pill>} {m.pending_invite && <Pill kind="info">{t("part.team.pending")}</Pill>}</b>
        <small>{m.roles.join(", ") || t("shell.noRole")}</small>
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {!m.you && (
        <div style={{ display: "flex", gap: 8 }}>
          {m.pending_invite && <button className="btn ghost" disabled={busy} onClick={() => void run("resend")}>{t("part.team.resend")}</button>}
          {m.status === "active"
            ? <button className="btn ghost" disabled={busy} onClick={() => void run("suspend")}>{t("part.team.suspend")}</button>
            : <button className="btn ghost" disabled={busy} onClick={() => void run("reinstate")}>{t("part.team.reinstate")}</button>}
        </div>
      )}
    </div>
  );
}

function Invite({ onDone }: { onDone: (said?: string) => void }) {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await inviteColleague(email);
      setEmail("");
      onDone(t("part.team.invited", { email }));
    } catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "CONFLICT_VERSION" ? t("part.team.exists")
        : code === "VALIDATION_FAILED" ? t("part.team.notEmail")
        : err instanceof Error ? err.message : t("part.team.couldNotSend"));
    } finally { setBusy(false); }
  }
  return (
    <form className="ref-form" onSubmit={(e) => void submit(e)}>
      <label>{t("part.team.email")}<input className="field" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="off" /></label>
      <small>{t("part.team.sameKind")}</small>
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn" type="submit" disabled={busy || !email.trim()}>{busy ? t("appts.sending") : t("part.team.send")}</button>
    </form>
  );
}

export function Team() {
  const [n, setN] = useState(0);              // changing the key loads everything again
  const [said, setSaid] = useState("");       // kept here so a reload does not erase it
  return <TeamInner key={n} said={said} onChanged={(m) => { setSaid(m ?? ""); setN(n + 1); }} />;
}

function TeamInner({ onChanged, said }: { onChanged: (said?: string) => void; said: string }) {
  const team = useLoad(getTeam, 60_000);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.nav.team")}</h1>
        <p>{t("part.team.lead")}</p>
      </div></div>
      <div className="grid">
        <Card title={t("part.team.people")}>
          <Gate result={team}>{(rows) => rows.map((m) => <Person key={m.id} m={m} onChanged={onChanged} />)}</Gate>
        </Card>
        <Card title={t("part.team.add")}>
          <Invite onDone={onChanged} />
          {said && <div className="success" role="status">{said}</div>}
        </Card>
      </div>
    </>
  );
}
