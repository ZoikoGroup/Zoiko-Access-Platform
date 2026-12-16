import { useEffect, useState } from "react";
import { getAuditEntry, getDirectory, searchAudit } from "../api";
import type { AuditEntry, AuditFilter, AuditRow } from "../api";
import { allRows, saveCsv } from "../listCsv";
import { Card, Pill, Table, timeOf } from "../ui";
import { t } from "@shared/i18n";

/** The whole audit trail (DEV-445): search by who, what, result, record and day, a page at a time;
 *  open one entry to see everything on it and whether its seal holds; save what matches. Every
 *  search and every opened entry is itself recorded by the server. */
export function AuditTrail() {
  const [draft, setDraft] = useState<AuditFilter>({});
  const [filter, setFilter] = useState<AuditFilter>({});
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [families, setFamilies] = useState<string[]>([]);
  const [people, setPeople] = useState<{ id: string; label: string }[]>([]);
  const [open, setOpen] = useState<AuditEntry | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  useEffect(() => {
    getDirectory().then((d) => setPeople(d.staff.map((m) => ({ id: m.id, label: m.name || m.login })))).catch(() => setPeople([]));
  }, []);

  useEffect(() => {
    let live = true;
    setBusy(true); setError(""); setOpen(null);
    searchAudit(filter)
      .then((r) => { if (live) { setRows(r.events); setNext(r.next); setFamilies(r.families); } })
      .catch((e) => { if (live) setError(e instanceof Error ? e.message : t("common.didNotWork")); })
      .finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [filter]);

  async function more() {
    if (!next) return;
    setBusy(true);
    try { const r = await searchAudit(filter, next); setRows((old) => [...old, ...r.events]); setNext(r.next); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  async function show(seq: number) {
    setError("");
    try { setOpen((await getAuditEntry(seq)).event); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
  }

  async function save() {
    setBusy(true); setNote("");
    try {
      const { rows: all, cut } = await allRows(async (cursor) => {
        const r = await searchAudit(filter, cursor);
        return { rows: r.events, next: r.next };
      });
      saveCsv("audit-trail",
        ["seq", "time_utc", "who", "who_id", "kind", "action", "result", "reason", "purpose", "record_type", "record"],
        all.map((e) => [e.seq, e.at, e.actor_label, e.actor, e.actor_kind, e.action, e.outcome, e.reason, e.purpose, e.object_type, e.object_ref]));
      if (cut) setNote(t("ops.audit.cut", { n: all.length }));
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  const set = (key: keyof AuditFilter) => (e: { target: { value: string } }) => setDraft((d) => ({ ...d, [key]: e.target.value }));
  const field = { padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" };

  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.audit.title")}</h1>
        <p>{t("ops.audit.lead")}</p>
      </div></div>
      {error && <div className="error">{error}</div>}
      {note && <div className="notice">{note}</div>}

      <div className="grid">
        <Card title={t("ops.audit.search")}>
          <form className="form-row" style={{ marginTop: 0, flexWrap: "wrap" }}
            onSubmit={(e) => { e.preventDefault(); setFilter({ ...draft }); }}>
            <select aria-label={t("ops.audit.who")} value={draft.actor ?? ""} onChange={set("actor")} style={field}>
              <option value="">{t("ops.audit.anyone")}</option>
              <option value="system">{t("ops.audit.system")}</option>
              {people.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
            </select>
            <select aria-label={t("ops.audit.what")} value={draft.action ?? ""} onChange={set("action")} style={field}>
              <option value="">{t("ops.audit.anything")}</option>
              {families.map((f) => <option key={f} value={f}>{f}</option>)}
            </select>
            <select aria-label={t("ops.audit.result")} value={draft.outcome ?? ""} onChange={set("outcome")} style={field}>
              <option value="">{t("ops.audit.anyResult")}</option>
              <option value="allowed">{t("ops.dash.pillAllowed")}</option>
              <option value="denied">{t("ops.dash.pillDenied")}</option>
              <option value="error">{t("ops.audit.error")}</option>
            </select>
            <input aria-label={t("ops.audit.record")} placeholder={t("ops.audit.record")} value={draft.object ?? ""} onChange={set("object")} />
            <label style={{ fontSize: 13 }}>{t("ops.audit.from")} <input type="date" value={draft.since ?? ""} onChange={set("since")} /></label>
            <label style={{ fontSize: 13 }}>{t("ops.audit.to")} <input type="date" value={draft.until ?? ""} onChange={set("until")} /></label>
            <button className="btn" type="submit" disabled={busy}>{t("ops.audit.find")}</button>
            <button className="btn ghost" type="button" disabled={busy}
              onClick={() => { setDraft({}); setFilter({}); }}>{t("ops.audit.clear")}</button>
            <button className="btn ghost" type="button" disabled={busy || !rows.length} onClick={() => void save()}>{t("ops.audit.save")}</button>
          </form>
        </Card>
      </div>

      {open && <Entry e={open} onClose={() => setOpen(null)} />}

      <div className="grid">
        <Card title={t("ops.audit.shown", { n: rows.length })} sub={t("ops.audit.shownSub")}>
          <Table label={t("ops.audit.title")}
            headers={[t("ops.dash.colHash"), t("ops.dash.colTimeUtc"), t("ops.dash.colWho"), t("ops.dash.colAction"), t("ops.dash.colResult"), t("ops.compliance.colObject"), ""]}
            empty={busy ? t("ops.audit.loading") : t("ops.audit.none")}
            rows={rows.map((e) => [
              e.seq, timeOf(e.at), e.actor_label,
              <span key="a" className="mono">{e.action}</span>,
              <Pill key="r" kind={e.outcome === "allowed" ? "ok" : "bad"}>{e.outcome}{e.reason ? ` / ${e.reason}` : ""}</Pill>,
              <span key="o" className="mono" title={e.object_ref}>{e.object_type}:{e.object_ref.length > 14 ? `${e.object_ref.slice(0, 14)}…` : e.object_ref}</span>,
              <button key="b" className="btn ghost" onClick={() => void show(e.seq)}>{t("ops.audit.open")}</button>,
            ])} />
          {next && (
            <div style={{ marginTop: 12 }}>
              <button className="btn ghost" disabled={busy} onClick={() => void more()}>{t("ops.audit.more")}</button>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}

const ORIGIN = {
  person: "ops.audit.originPerson", system: "ops.audit.originSystem", other: "ops.audit.originOther",
} as const;

function Entry({ e, onClose }: { e: AuditEntry; onClose: () => void }) {
  const intact = e.sealed_ok && e.linked_ok;
  const rows: [string, string][] = [
    [t("ops.dash.colTimeUtc"), e.at],
    [t("ops.dash.colWho"), `${e.actor_label}${e.actor_kind ? ` (${e.actor_kind})` : ""}`],
    [t("ops.dash.colAction"), e.action],
    [t("ops.dash.colResult"), e.outcome + (e.reason ? ` / ${e.reason}` : "")],
    [t("ops.compliance.colObject"), `${e.object_type}:${e.object_ref}`],
    [t("ops.dash.colPurpose"), e.purpose || "-"],
    [t("ops.audit.request"), e.request_id || "-"],
    [t("ops.audit.session"), e.session || "-"],
    [t("ops.audit.origin"), `${t(ORIGIN[e.origin] ?? "ops.audit.originOther")}${e.source_service ? ` (${e.source_service})` : ""}${e.origin_address && e.origin_address !== "system" ? ` · ${e.origin_address}` : ""}`],
    [t("ops.audit.scope"), String(e.details.scope ?? "-")],
    [t("ops.audit.basedOn"), String(e.details.source_ref || e.source_ref || "-")],
    [t("ops.audit.rules"), e.policy_digest || "-"],
    [t("ops.compliance.colFingerprint"), e.hash],
    [t("ops.compliance.colPrevious"), e.prev],
  ];
  return (
    <div className="grid">
      <Card title={t("ops.audit.entry", { seq: e.seq })}
        sub={intact ? undefined : t("ops.audit.brokenSub")}
        action={<>
          {intact ? <Pill kind="ok">{t("ops.audit.intact")}</Pill> : <Pill kind="bad">{t("ops.audit.broken")}</Pill>}{" "}
          <button className="btn ghost" onClick={onClose}>{t("ops.perm.close")}</button>
        </>}>
        <Table label={t("ops.audit.entry", { seq: e.seq })} headers={[t("ops.audit.field"), t("ops.audit.value")]} empty="-"
          rows={rows.map(([k, v]) => [k, <span key="v" className="mono" style={{ wordBreak: "break-all" }}>{v}</span>])} />
        <h3 style={{ margin: "14px 0 6px", fontSize: 14 }}>{t("ops.audit.details")}</h3>
        {Object.keys(e.details).length
          ? <pre className="mono" style={{ whiteSpace: "pre-wrap", margin: 0 }}>{JSON.stringify(e.details, null, 2)}</pre>
          : <div className="empty">{t("ops.audit.noDetails")}</div>}
      </Card>
    </div>
  );
}
