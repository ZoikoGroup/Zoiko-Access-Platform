import { useState } from "react";
import { addMemberRole, endMemberRole, getDepartedWork, inviteStaff, resendInvite, resetMemberTwoStep, setMemberStatus, ApiError, type DepartedWork, type MovedWork } from "../api";
import { getDirectory } from "../api";
import type { Directory } from "../types";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill, Table } from "../ui";
import { OnCall } from "./OnCall";
import { formatWhen, t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

// What a role may do, in words (DEV-444). The same words the partner portal uses.
const VERB: Record<string, MessageKey> = { read: "part.verb.read", write: "part.verb.write", attest: "part.verb.attest" };
const SCOPE: Record<string, MessageKey> = {
  OWN: "ops.perm.scopeOwn", ORG: "ops.perm.scopeOrg", REL: "ops.perm.scopeRel", ANY: "part.scope.any",
};
const THING: Record<string, MessageKey> = {
  diagnostic: "part.thing.diagnostic", medication: "part.thing.medication", workflow: "part.thing.workflow", comms: "part.thing.comms",
  catalog: "part.thing.catalog", partner: "part.thing.partner", billing: "part.thing.billing", coverage: "part.thing.coverage",
  analytics: "part.thing.analytics", person: "part.thing.person", booking: "part.thing.booking", referral: "part.thing.referral",
  evidence: "part.thing.evidence", directory: "part.thing.directory", ops: "part.thing.ops", rights: "part.thing.rights",
  attestation: "part.thing.attestation", staff: "part.thing.staff",
};
const word = (map: Record<string, MessageKey>, key: string) => (map[key] ? t(map[key]) : key);

const TYPE_LABEL: Record<string, MessageKey> = {
  clinician: "ops.team.typeDoctor", facility_user: "ops.team.typeClinicStaff", support: "ops.team.typeSupport",
  employer_user: "ops.team.typeEmployer", payer_user: "ops.team.typePayer", workload: "ops.team.typeIntegration",
};

export function Team() {
  const [version, setVersion] = useState(0);        // bump to reload after a change
  const result = useLoad(() => getDirectory(), 10_000, version);
  return (
    <>
      <Gate result={result}>{(dir) => <View dir={dir} onChanged={() => setVersion((v) => v + 1)} />}</Gate>
      <OnCall />
    </>
  );
}

const LEFT_KINDS: { key: keyof DepartedWork; what: MessageKey; next: MessageKey }[] = [
  { key: "appointments", what: "ops.team.leftAppointment", next: "ops.team.nextAppointment" },
  { key: "results", what: "ops.team.leftResult", next: "ops.team.nextResult" },
  { key: "care_tasks", what: "ops.team.leftTask", next: "ops.team.nextTask" },
  { key: "handoffs", what: "ops.team.leftHandoff", next: "ops.team.nextHandoff" },
  { key: "referrals", what: "ops.team.leftReferrals", next: "ops.team.nextReferrals" },
];

/** Work left behind by people who were switched off or whose role ended (DEV-588). */
function Departed({ reload }: { reload: number }) {
  const result = useLoad(() => getDepartedWork(), 60_000, reload);
  const found = result.data;
  if (!found) return null;
  const rows = LEFT_KINDS.flatMap(({ key, what, next }) => (found[key] ?? []).map((r, i) => [
    <span key={`${key}${i}`}>{t(what)}</span>,
    r.who || "-",
    // an appointment is shown on the clinic's own clock, as everywhere else
    !r.when ? "" : r.zone ? `${r.when.replace("T", " ").slice(0, 16)} (${r.zone})` : r.when.includes("T") ? formatWhen(r.when) : r.when,
    t(next),
  ]));
  if (rows.length === 0) return null;
  return (
    <div className="grid">
      <Card title={t("ops.team.leftTitle", { count: rows.length })} sub={t("ops.team.leftSub")}>
        <Table headers={[t("ops.team.leftColWhat"), t("ops.team.leftColWho"), t("ops.team.leftColWhen"), t("ops.team.leftColNext")]} rows={rows} empty="" />
      </Card>
    </div>
  );
}

function View({ dir, onChanged }: { dir: Directory; onChanged: () => void }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState(dir.grantable_roles[0]?.code ?? "");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [open, setOpen] = useState("");             // the member whose roles are being changed

  const [changes, setChanges] = useState(0);

  async function run(key: string, work: () => Promise<unknown>, success: string | ((done: unknown) => string)) {
    setBusy(key); setError(""); setNote("");
    try {
      const done = await work();
      const text = typeof success === "string" ? success : success(done);
      const m = (done as { moved?: MovedWork } | undefined)?.moved;
      const any = m && Object.values(m).some((n) => n > 0);
      setNote(any ? `${text}. ${t("ops.team.movedWork", { items: m.work_items ?? 0, handoffs: m.handoffs ?? 0, inboxes: m.referral_inboxes ?? 0, tasks: m.care_tasks ?? 0 })}` : text);
      setChanges((n) => n + 1);
      onChanged();
    }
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

      {dir.can_manage && <Departed reload={changes} />}
      <RoleCatalogue dir={dir} />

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
                          m.status === "active" ? (done) => {
                            const { released = 0, rerouted = 0 } = (done as Awaited<ReturnType<typeof setMemberStatus>>).member;
                            return t("ops.team.msgSwitchedOff") + (released || rerouted ? ` ${t("ops.team.handedBack", { released, rerouted })}` : "");
                          } : t("ops.team.msgSwitchedBackOn"))}>
                        {m.status === "active" ? t("ops.team.switchOff") : t("ops.team.switchOn")}
                      </button>
                    )}{" "}
                    {!me && m.status === "active" && (
                      <button className="btn ghost" disabled={busy !== ""} aria-expanded={open === m.id}
                        onClick={() => setOpen(open === m.id ? "" : m.id)}>
                        {t("ops.perm.change")}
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
      {dir.can_manage && open && dir.staff.some((m) => m.id === open) && (
        <RoleEditor key={open} dir={dir} member={dir.staff.find((m) => m.id === open)!} busy={busy !== ""}
          onAdd={(role) => run(`add${open}`, () => addMemberRole(open, role), t("ops.perm.added", { role: roleName(role) }))}
          onEnd={(role, reason) => run(`end${open}`, () => endMemberRole(open, role, reason), t("ops.perm.ended", { role: roleName(role) }))}
          onClose={() => setOpen("")} />
      )}
    </>
  );
}

/** What each role this organization can give may do, from the server's own rules. */
function RoleCatalogue({ dir }: { dir: Directory }) {
  if (!dir.grantable_roles.length) return null;
  return (
    <div className="grid">
      <Card title={t("ops.perm.title")} sub={t("ops.perm.sub")}>
        {dir.grantable_roles.map((r) => (
          <details key={r.code} style={{ borderTop: "1px solid var(--line)", padding: "8px 0" }}>
            <summary style={{ cursor: "pointer" }}>
              <b>{r.label}</b> <Pill kind="info">{r.code}</Pill>{" "}
              <small>{t("ops.perm.holders", { n: dir.staff.filter((m) => m.roles.some((x) => x.role === r.code && x.status === "active")).length })}</small>
            </summary>
            <Table label={t("ops.perm.mayReach", { role: r.label })}
              headers={[t("part.home.area"), t("ops.perm.mayDo"), t("part.home.which")]}
              rows={r.can.map((c) => [word(THING, c.resource), c.verbs.map((v) => word(VERB, v)).join(", "), word(SCOPE, c.scope)])}
              empty={t("part.home.noAccess")} />
          </details>
        ))}
      </Card>
    </div>
  );
}

/** Add a role to a team member, or end one of theirs with a reason. */
function RoleEditor({ dir, member, busy, onAdd, onEnd, onClose }: {
  dir: Directory; member: Directory["staff"][number]; busy: boolean;
  onAdd: (role: string) => Promise<void>; onEnd: (role: string, reason: string) => Promise<void>; onClose: () => void;
}) {
  const held = member.roles.filter((r) => r.status === "active").map((r) => r.role);
  const addable = dir.grantable_roles.filter((r) => !held.includes(r.code) && (r.code === "R13" || r.login_kind === member.type));
  const [role, setRole] = useState(addable[0]?.code ?? "");
  const [ending, setEnding] = useState("");
  const [reason, setReason] = useState("");
  const label = (code: string) => dir.grantable_roles.find((r) => r.code === code)?.label ?? code;
  const who = member.name || member.login;
  return (
    <div className="grid">
      <Card title={t("ops.perm.editTitle", { who })} sub={t("ops.perm.editSub")}
        action={<button className="btn ghost" onClick={onClose}>{t("ops.perm.close")}</button>}>
        <h3 style={{ margin: "0 0 6px", fontSize: 14 }}>{t("ops.perm.holds")}</h3>
        <ul style={{ margin: "0 0 12px", paddingInlineStart: 18 }}>
          {held.map((code) => (
            <li key={code} style={{ marginBottom: 6 }}>
              {label(code)}{" "}
              {held.length > 1 && ending !== code && (
                <button className="btn ghost" disabled={busy} onClick={() => { setEnding(code); setReason(""); }}>{t("ops.perm.end")}</button>
              )}
              {ending === code && (
                <span className="form-row" style={{ display: "inline-flex", marginTop: 0 }}>
                  <input aria-label={t("ops.perm.reason")} placeholder={t("ops.perm.reason")} maxLength={64}
                    value={reason} onChange={(e) => setReason(e.target.value)} />
                  <button className="btn" disabled={busy || reason.trim().length < 3}
                    onClick={() => void onEnd(code, reason.trim()).then(() => setEnding(""))}>{t("ops.perm.endConfirm")}</button>
                  <button className="btn ghost" onClick={() => setEnding("")}>{t("ops.services.cancel")}</button>
                </span>
              )}
            </li>
          ))}
        </ul>
        {held.length === 1 && <p className="info" style={{ marginTop: 0 }}>{t("ops.perm.onlyRole")}</p>}
        {addable.length ? (
          <div className="form-row" style={{ marginTop: 0 }}>
            <select aria-label={t("ops.perm.addRole")} value={role} onChange={(e) => setRole(e.target.value)}
              style={{ padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }}>
              {addable.map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}
            </select>
            <button className="btn" disabled={busy || !role} onClick={() => void onAdd(role)}>{t("ops.perm.add")}</button>
          </div>
        ) : <p className="info">{t("ops.perm.nothingToAdd")}</p>}
      </Card>
    </div>
  );
}

function friendly(e: unknown): string {
  const text = e instanceof Error ? e.message : t("common.didNotWork");
  if (text.includes("Conflict") || text.includes("version")) return "That email already has an account here.";
  if (text.includes("Too many") || text.includes("rate")) return "Please wait a minute before asking again.";
  if (e instanceof ApiError && e.code === "POLICY_DENIED") return "That role does not fit this kind of organization, or your account may not give it.";
  return text;
}
