import { useState } from "react";
import { inviteStaff, resendInvite, resetMemberTwoStep, setMemberStatus, ApiError } from "../api";
import { getDirectory } from "../api";
import type { Directory } from "../types";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill, Table } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const TYPE_LABEL: Record<string, MessageKey> = {
  clinician: "ops.team.typeDoctor", facility_user: "ops.team.typeClinicStaff", support: "ops.team.typeSupport",
  employer_user: "ops.team.typeEmployer", payer_user: "ops.team.typePayer", workload: "ops.team.typeIntegration",
};

export function Team() {
  const [version, setVersion] = useState(0);        // bump to reload after a change
  const result = useLoad(() => getDirectory(), 10_000, version);
  return <Gate result={result}>{(dir) => <View dir={dir} onChanged={() => setVersion((v) => v + 1)} />}</Gate>;
}

function View({ dir, onChanged }: { dir: Directory; onChanged: () => void }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState(dir.grantable_roles[0]?.code ?? "");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");

  async function run(key: string, work: () => Promise<unknown>, success: string) {
    setBusy(key); setError(""); setNote("");
    try { await work(); setNote(success); onChanged(); }
    catch (e) { setError(friendly(e)); }
    finally { setBusy(""); }
  }

  const roleName = (code: string) => dir.grantable_roles.find((r) => r.code === code)?.label ?? code;

  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.team")}</h1>
        <p>{t("ops.team.lead")}
          {dir.can_manage ? t("ops.team.leadCanManage") : t("ops.team.leadReadOnly")}</p>
      </div></div>
      {error && <div className="error">{error}</div>}
      {note && <div className="notice" style={{ background: "var(--ok-bg)", color: "var(--ok)" }}>{note}</div>}

      {dir.can_manage && (
        <div className="grid">
          <Card title={t("ops.team.inviteTitle")} sub={t("ops.team.inviteSub")}>
            <div className="form-row" style={{ marginTop: 0 }}>
              <input aria-label={t("ops.team.emailAria")} type="email" placeholder={t("ops.team.emailPlaceholder")} value={email}
                onChange={(e) => setEmail(e.target.value)} />
              <select aria-label={t("ops.team.role")} value={role} onChange={(e) => setRole(e.target.value)}
                style={{ padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }}>
                {dir.grantable_roles.map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}
              </select>
              <button className="btn" disabled={busy !== "" || !email.trim() || !role}
                onClick={() => void run("invite", () => inviteStaff(email.trim(), role).then(() => setEmail("")), t("ops.team.invitationSent"))}>
                {t("ops.team.sendInvitation")}
              </button>
            </div>
          </Card>
        </div>
      )}

      <div className="grid">
        <Card title={t(dir.staff.length === 1 ? "ops.team.memberCountOne" : "ops.team.memberCountMany", { count: dir.staff.length })}>
          <Table headers={[t("ops.lists.colLogin"), t("ops.team.colKind"), t("ops.team.colRoleAt"), t("ops.lists.colStatus"), ...(dir.can_manage ? [t("ops.team.colActions")] : [])]}
            empty={t("ops.team.emptyMembers")}
            rows={dir.staff.map((m) => {
              const active = m.roles.filter((r) => r.status === "active");
              const me = m.id === dir.me;
              return [
                <span key="l">{m.name ? <><b>{m.name}</b><br /><small>{m.login}</small></> : m.login}{me && <Pill kind="info">{t("ops.team.you")}</Pill>}</span>,
                TYPE_LABEL[m.type] ? t(TYPE_LABEL[m.type]) : m.type,
                active.map((r) => t("ops.lists.roleAtOrg", { role: roleName(r.role), org: r.organization_name })).join(", ") || t("ops.lists.none"),
                m.pending_invite ? <Pill key="p" kind="warn">{t("ops.team.invitedNotAccepted")}</Pill>
                  : <Pill key="s" kind={m.status === "active" ? "ok" : "bad"}>{m.status === "active" ? t("ops.team.active") : t("ops.team.switchedOff")}</Pill>,
                ...(dir.can_manage ? [
                  <span key="a">
                    {!me && (
                      <button className="btn ghost" disabled={busy !== ""}
                        onClick={() => void run(m.id, () => setMemberStatus(m.id, m.status === "active" ? "suspended" : "active"),
                          m.status === "active" ? t("ops.team.msgSwitchedOff") : t("ops.team.msgSwitchedBackOn"))}>
                        {m.status === "active" ? t("ops.team.switchOff") : t("ops.team.switchOn")}
                      </button>
                    )}{" "}
                    {m.pending_invite && (
                      <button className="btn ghost" disabled={busy !== ""}
                        onClick={() => void run(`r${m.id}`, () => resendInvite(m.id), t("ops.team.invitationSentAgain"))}>
                        {t("ops.team.resendInvitation")}
                      </button>
                    )}
                    {!me && m.two_step_on && (
                      <>{" "}
                        <button className="btn ghost" disabled={busy !== ""}
                          onClick={() => void run(`t${m.id}`, () => resetMemberTwoStep(m.id), t("ops.team.twoStepReset"))}>
                          {t("ops.team.resetTwoStep")}
                        </button>
                      </>
                    )}
                  </span>,
                ] : []),
              ];
            })} />
        </Card>
      </div>
    </>
  );
}

function friendly(e: unknown): string {
  const text = e instanceof Error ? e.message : t("common.didNotWork");
  if (text.includes("Conflict") || text.includes("version")) return "That email already has an account here.";
  if (text.includes("Too many") || text.includes("rate")) return "Please wait a minute before asking again.";
  if (e instanceof ApiError && e.code === "POLICY_DENIED") return "That role does not fit this kind of organization, or your account may not give it.";
  return text;
}
