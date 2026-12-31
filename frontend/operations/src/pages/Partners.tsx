import { useCallback, useEffect, useState } from "react";
import { formatWhen, t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { addPartner, listExchangePartners, listInboundEventsPage, listPartners, partnerStep, setPartnerAuthority, setPartnerRedirects, setPartnerSource } from "../api";
import type { InboundEvent, PartnerClient } from "../types";
import { Card, Pill, type PillKind } from "../ui";

const CLIENT_STATE: Record<PartnerClient["state"], { textKey: MessageKey; kind: PillKind }> = {
  pending: { textKey: "ops.partners.statePending", kind: "warn" },
  active: { textKey: "ops.partners.stateActive", kind: "ok" }, suspended: { textKey: "ops.partners.stateSuspended", kind: "info" },
  revoked: { textKey: "ops.integ.epRevoked", kind: "bad" },
};
const REASON: Record<string, MessageKey> = {
  schema: "ops.partners.reasonSchema", unsupported_event: "ops.partners.reasonUnsupported",
  workflow_source_old: "ops.partners.reasonSourceOld", workflow_source_missing: "ops.partners.reasonSourceMissing",
};

/** Who issues the patient numbers this system sends; a message naming another issuer is held. */
function Authority({ c, onDone }: { c: PartnerClient; onDone: () => Promise<void> }) {
  const [value, setValue] = useState(c.patient_id_authority);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  async function save(ev: React.FormEvent) {
    ev.preventDefault();
    setBusy(true); setNote(null);
    try {
      await setPartnerAuthority(c.public_id, value);
      setNote({ ok: true, text: t("ops.partners.authoritySaved") });
      await onDone();
    } catch (e) { setNote({ ok: false, text: e instanceof Error ? e.message : t("common.didNotWork") }); }
    finally { setBusy(false); }
  }
  return (
    <form className="profile-form" onSubmit={(ev) => void save(ev)}>
      <label>{t("ops.partners.authority")}<input value={value} maxLength={60} onChange={(ev) => { setValue(ev.target.value); setNote(null); }} /></label>
      <small>{t("ops.partners.authorityHelp")}</small>
      <div><button className="btn ghost" type="submit" disabled={busy || value === c.patient_id_authority}>{t("ops.partners.authoritySave")}</button></div>
      {note && <small role={note.ok ? "status" : "alert"} style={note.ok ? undefined : { color: "var(--bad)" }}>{note.text}</small>}
    </form>
  );
}

/** DEV-826: an older results sender with no partner named; the administrator names it here. */
function LinkSource({ c, onDone, partners }: { c: PartnerClient; onDone: () => Promise<void>; partners: { id: string; name: string }[] }) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  async function save(ev: React.FormEvent) {
    ev.preventDefault();
    setBusy(true); setNote(null);
    try { await setPartnerSource(c.public_id, value); setNote({ ok: true, text: t("ops.partners.linkSaved") }); await onDone(); }
    catch (e) { setNote({ ok: false, text: e instanceof Error ? e.message : t("common.didNotWork") }); }
    finally { setBusy(false); }
  }
  return (
    <form className="profile-form" role="alert" onSubmit={(ev) => void save(ev)}>
      <small style={{ color: "var(--bad)" }}>{t("ops.partners.needsLink")}</small>
      <label>{t("ops.partners.speaksFor")}
        <select value={value} onChange={(ev) => { setValue(ev.target.value); setNote(null); }}>
          <option value="">-</option>
          {partners.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>
      <div><button className="btn" type="submit" disabled={busy || !value}>{t("ops.partners.linkSave")}</button></div>
      {note && <small role={note.ok ? "status" : "alert"}>{note.text}</small>}
    </form>
  );
}

/** T-09 (DEV-765): the exact addresses a partner app may be sent back to after a person agrees. */
function Redirects({ c, onDone }: { c: PartnerClient; onDone: () => Promise<void> }) {
  const [text, setText] = useState((c.redirect_uris ?? []).join("\n"));
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  async function save(ev: React.FormEvent) {
    ev.preventDefault();
    setBusy(true); setNote(null);
    try { await setPartnerRedirects(c.public_id, text.split("\n").map((x) => x.trim()).filter(Boolean)); setNote({ ok: true, text: t("ops.partners.redirectsSaved") }); await onDone(); }
    catch (e) { setNote({ ok: false, text: e instanceof Error ? e.message : t("common.didNotWork") }); }
    finally { setBusy(false); }
  }
  return (
    <form className="profile-form" onSubmit={(ev) => void save(ev)}>
      <label>{t("ops.partners.redirectsLabel")}
        <textarea rows={2} value={text} maxLength={1600} onChange={(ev) => { setText(ev.target.value); setNote(null); }} />
      </label>
      <small>{t("ops.partners.redirectsHint")}</small>
      <div><button className="btn ghost" type="submit" disabled={busy}>{t("ops.partners.redirectsSave")}</button></div>
      {note && <small role={note.ok ? "status" : "alert"}>{note.text}</small>}
    </form>
  );
}

const CHECKS = ["identity", "legal", "security", "sandbox_test", "licence", "independent_test", "dpia"] as const;
/** What Zoiko has not recorded yet, so a partner that cannot connect says why (GHE-04 AT-27). */
const missingChecks = (c: PartnerClient): MessageKey[] =>
  CHECKS.filter((name) => ((name !== "licence" && name !== "independent_test" && name !== "dpia") || name in c.checks) && !c.checks[name]).map((name): MessageKey => `ops.partners.check.${name}`);

function PartnerRow({ c, onDone, names, partners }: { c: PartnerClient; onDone: () => Promise<void>; names: Record<string, string>; partners: { id: string; name: string }[] }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [secret, setSecret] = useState("");
  const [overlap, setOverlap] = useState(0);
  async function run(step: "suspend" | "resume" | "revoke" | "rotate-secret" | "issue-secret" | "approve-subprocessors") {
    setBusy(true); setError("");
    try {
      const done = await partnerStep(c.public_id, step, step === "rotate-secret" ? { overlap_hours: overlap } : {});
      setSecret(step === "rotate-secret" || step === "issue-secret" ? done.secret ?? "" : "");
      await onDone();
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{c.label} <Pill kind={CLIENT_STATE[c.state].kind}>{t(CLIENT_STATE[c.state].textKey)}</Pill></b>
        <small>{t("ops.partners.metaLine", {
          keyId: c.key_id,
          types: c.allowed_types.join(" "),
          rate: c.rate_per_minute,
          used: c.last_used_at ? t("ops.partners.lastHeard", { at: c.last_used_at.slice(0, 16).replace("T", " ") }) : t("ops.partners.neverUsed"),
        })}</small>
        {c.speaks_for && <small>{t("ops.partners.speaksForLine", { name: names[c.speaks_for] ?? c.speaks_for })}</small>}
        {c.state !== "revoked" && <Redirects c={c} onDone={onDone} />}
        {c.secret_expires_at && c.state !== "revoked" && (
          new Date(c.secret_expires_at) <= new Date()
            ? <small style={{ color: "var(--bad)" }}>{t("ops.partners.keyExpired", { when: formatWhen(c.secret_expires_at) })}</small>
            : <small>{t("ops.partners.keyExpires", { when: formatWhen(c.secret_expires_at) })}</small>)}
        {c.previous_secret_until && c.state === "active" && new Date(c.previous_secret_until) > new Date() && (
          <small>{t("ops.partners.oldSecretUntil", { when: formatWhen(c.previous_secret_until) })}</small>)}
        {c.state === "pending" && missingChecks(c).length > 0 && <small role="status">{t("ops.partners.pendingChecks", { missing: missingChecks(c).map((key) => t(key)).join(", ") })}</small>}
        {c.held && c.proposed_subprocessors && (
          <div role="alert">
            <small style={{ color: "var(--bad)" }}>{t("ops.partners.subHeld")}</small>
            <ul>{c.proposed_subprocessors.map((s) => <li key={`${s.name}-${s.country}`}><small>{s.name} ({s.country}): {s.purpose}</small></li>)}</ul>
            <button className="btn" disabled={busy} onClick={() => void run("approve-subprocessors")}>{t("ops.partners.subApprove")}</button>
          </div>
        )}
        {secret && <small role="status">{t("ops.integ.newSecretCopied")}<b>{secret}</b></small>}
        {error && <small style={{ color: "var(--bad)" }} role="alert">{error}</small>}
      </div>
      {c.state === "pending" && (
        <div className="form-row">
          <button className="btn" disabled={busy || missingChecks(c).length > 0} onClick={() => void run("issue-secret")}>{t("ops.partners.getSecret")}</button>
          <button className="btn ghost" disabled={busy} onClick={() => void run("revoke")}>{t("ops.integ.revoke")}</button>
        </div>
      )}
      {c.state !== "revoked" && c.state !== "pending" && (
        <div className="form-row">
          {c.state === "active" ? <button className="btn ghost" disabled={busy} onClick={() => void run("suspend")}>{t("ops.partners.suspend")}</button>
            : <button className="btn ghost" disabled={busy} onClick={() => void run("resume")}>{t("ops.family.resume")}</button>}
          <label>{t("ops.partners.overlap")}
            <select value={overlap} onChange={(e) => setOverlap(Number(e.target.value))}>
              {[0, 24, 72].map((h) => <option key={h} value={h}>{h === 0 ? t("ops.partners.overlapNone") : t("ops.partners.overlapHours", { hours: h })}</option>)}
            </select>
          </label>
          <button className="btn ghost" disabled={busy} onClick={() => void run("rotate-secret")}>{t("ops.integ.newSecretBtn")}</button>
          <button className="btn ghost" disabled={busy} onClick={() => void run("revoke")}>{t("ops.integ.revoke")}</button>
        </div>
      )}
      {c.needs_partner_link && <LinkSource c={c} onDone={onDone} partners={partners} />}
      {c.state !== "revoked" && <Authority c={c} onDone={onDone} />}
    </div>
  );
}

function NewPartner({ onDone, partners }: { onDone: () => Promise<void>; partners: { id: string; name: string }[] }) {
  const [label, setLabel] = useState("");
  const [speaksFor, setSpeaksFor] = useState("");
  const [types, setTypes] = useState("partner.");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState<string | null>(null);
  async function save(ev: React.FormEvent) {
    ev.preventDefault();
    setBusy(true); setError(""); setCreated(null);
    try {
      const made = await addPartner(label, types.split(/[\s,]+/).filter(Boolean), speaksFor);
      setCreated(made.key_id);
      setLabel("");
      await onDone();
    } catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.partners.newPartnerTitle")} sub={t("ops.partners.newPartnerSub")}>
      <form className="profile-form" onSubmit={(ev) => void save(ev)}>
        <label>{t("ops.partners.partnerName")}<input value={label} maxLength={80} onChange={(ev) => setLabel(ev.target.value)} required /></label>
        <label>{t("ops.partners.kindsAllowed")}
          <input value={types} onChange={(ev) => setTypes(ev.target.value)} placeholder={t("ops.partners.kindsPlaceholder")} required />
        </label>
        <label>{t("ops.partners.speaksFor")}
          <select value={speaksFor} onChange={(ev) => setSpeaksFor(ev.target.value)}>
            <option value="">{t("ops.partners.speaksForAny")}</option>
            {partners.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        {error && <div className="error" role="alert">{error}</div>}
        {created && <div className="success" role="status">{t("ops.partners.addedBefore")}<b>{created}</b>{t("ops.partners.addedAfter")}</div>}
        <div><button className="btn" type="submit" disabled={busy}>{busy ? t("ops.integ.addingBtn") : t("ops.partners.addPartnerBtn")}</button></div>
      </form>
    </Card>
  );
}

const getEvents = (p: { events: InboundEvent[] }) => p.events;
const eventKey = (e: InboundEvent) => e.public_id;

/** Partners that may send signed messages to this clinic, and what arrived. Administrators only. */
export function Partners() {
  const [clients, setClients] = useState<PartnerClient[] | null>(null);
  const [orgs, setOrgs] = useState<{ id: string; name: string }[]>([]);
  const { rows: eventRows, applyFirst, loadOlder, hasMore, busy, error: moreError } = usePagedList(listInboundEventsPage, getEvents, eventKey);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const [c, ev] = await Promise.all([listPartners(), listInboundEventsPage()]);
      setClients(c); applyFirst(ev); setError("");
      setOrgs(await listExchangePartners().catch(() => []));     // optional: the "results come from" list
    }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.partners.couldNotLoad")); }
  }, [applyFirst]);
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);
  const events = eventRows ?? [];
  const held = events.filter((e) => e.state === "quarantined").length;
  return (
    <>
      {error && <div className="error" role="alert">{error}</div>}
      <NewPartner onDone={load} partners={orgs} />
      <Card title={t((clients?.length ?? 0) === 1 ? "ops.partners.countOne" : "ops.partners.countMany", { count: clients?.length ?? 0 })}>
        {clients === null ? <div className="empty">{t("common.loading")}</div> : clients.length === 0
          ? <div className="empty">{t("ops.partners.emptyPartners")}</div>
          : clients.map((c) => <PartnerRow key={c.public_id} c={c} onDone={load} partners={orgs} names={Object.fromEntries(orgs.map((o) => [o.id, o.name]))} />)}
      </Card>
      <Card title={t("ops.partners.messagesReceivedTitle", { held: held ? t("ops.partners.heldCount", { count: held }) : "" })} sub={t("ops.partners.messagesReceivedSub")}>
        {events.length === 0 ? <div className="empty">{t("ops.partners.emptyReceived")}</div> : events.map((e) => (
          <div key={e.public_id} className="appt"><div className="info">
            <b>{e.event_type || t("ops.partners.unreadable")} <Pill kind={e.state === "received" ? "ok" : "warn"}>{e.state === "received" ? t("ops.integ.delDelivered") : t("ops.partners.heldPill")}</Pill></b>
            <small>{t("ops.partners.fromLine", { label: e.client_label, at: e.created_at.slice(0, 16).replace("T", " "), reason: e.reason ? ` ${REASON[e.reason] ? t(REASON[e.reason]) : e.reason}.` : "" })}</small>
          </div></div>
        ))}
        <OlderButton hasMore={hasMore} busy={busy} error={moreError} label={t("common.showOlderEvents")} onMore={loadOlder} />
      </Card>
    </>
  );
}
