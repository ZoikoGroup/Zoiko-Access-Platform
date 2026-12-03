import { useCallback, useEffect, useState } from "react";
import { ApiError, addReference, getReferences, withdrawReference, type RecordReference } from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const KIND: Record<string, MessageKey> = {
  consultation_note: "clin.refs.kindNote", result: "clin.refs.kindResult", letter: "clin.refs.kindLetter", imaging: "clin.refs.kindImaging", other: "clin.refs.kindOther",
};
const REASON: Record<string, MessageKey> = {
  entered_in_error: "clin.refs.inError", wrong_patient: "clin.refs.wrongPatient",
  removed_at_source: "clin.refs.removedAtSource", other: "clin.refs.other",
};
const REASON_SHOWN: Record<string, MessageKey> = { ...REASON, retention_period: "clin.refs.retention" };

function why(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "POLICY_DENIED" ? t("clin.refs.notTreating")
    : code === "VALIDATION_FAILED" ? t("clin.refs.checkDetails")
    : code === "CONFLICT_VERSION" ? t("clin.refs.alreadyListed")
    : e instanceof Error ? e.message : t("common.didNotWork");
}

function Row({ r, onDone }: { r: RecordReference; onDone: () => Promise<void> }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function withdraw() {
    setBusy(true); setError("");
    try { await withdrawReference(r.id, reason); await onDone(); }
    catch (e) { setError(why(e)); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt">
      <div className="info">
        <b>{KIND[r.kind] ? t(KIND[r.kind]) : r.kind} <Pill kind={r.status === "active" ? "ok" : "warn"}>{r.status === "active" ? t("clin.refs.held") : t("clin.refs.withdrawnPill")}</Pill></b>
        <small>{t("clin.refs.line", { date: r.refers_to, org: r.organization.name, system: r.system, record: r.external_id })}</small>
        {r.withdrawn_reason && <small>{t("clin.refs.withdrawn", { reason: REASON_SHOWN[r.withdrawn_reason] ? t(REASON_SHOWN[r.withdrawn_reason]) : r.withdrawn_reason })}</small>}
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {r.status === "active" && (
        <div className="row">
          <select aria-label={t("clin.refs.whyWithdrawRecord", { record: r.external_id })} value={reason} onChange={(e) => setReason(e.target.value)}>
            <option value="">{t("clin.refs.whyWithdraw")}</option>
            {Object.entries(REASON).map(([k, v]) => <option key={k} value={k}>{t(v)}</option>)}
          </select>
          <button className="btn ghost" disabled={busy || !reason} onClick={() => void withdraw()}>{t("clin.refs.withdraw")}</button>
        </div>
      )}
    </div>
  );
}

/** Pointers to one patient's records in a clinic's own system. Never the record itself. */
export function RecordReferences({ person, name, onClose }: { person: string; name: string; onClose: () => void }) {
  const [rows, setRows] = useState<RecordReference[] | null>(null);
  const [off, setOff] = useState(false);
  const [error, setError] = useState("");
  const [form, setForm] = useState({ system: "", external_id: "", kind: "result", refers_to: "" });
  const [busy, setBusy] = useState(false);
  const set = (k: string, v: string) => setForm((f) => ({ ...f, [k]: v }));

  const load = useCallback(async () => {
    try { setRows(await getReferences(person)); setError(""); }
    catch (e) {
      if (e instanceof ApiError && e.code === "NOT_FOUND") setOff(true);
      else setError(why(e));
    }
  }, [person]);
  useEffect(() => { setRows(null); setOff(false); void load(); }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try { await addReference(person, form); setForm({ system: "", external_id: "", kind: "result", refers_to: "" }); await load(); }
    catch (err) { setError(why(err)); }
    finally { setBusy(false); }
  }

  return (
    <Card title={t("clin.refs.title", { name })} sub={t("clin.refs.sub")}
      action={<button className="btn ghost" onClick={onClose}>{t("clin.refs.close")}</button>}>
      {off ? <div className="notice" role="status">{t("clin.refs.off")}</div> : (
        <>
          {rows === null ? <div className="empty">{error ? t("clin.refs.couldNotLoad") : t("common.loading")}</div>
            : rows.length === 0 ? <div className="empty">{t("clin.refs.nothing")}</div>
            : rows.map((r) => <Row key={r.id} r={r} onDone={load} />)}
          {error && <div className="error" role="alert">{error}</div>}
          <form className="ref-form" onSubmit={(e) => void add(e)} style={{ marginTop: 16 }}>
            <label>{t("clin.refs.kind")}
              <select value={form.kind} onChange={(e) => set("kind", e.target.value)}>
                {Object.entries(KIND).map(([k, v]) => <option key={k} value={k}>{t(v)}</option>)}
              </select>
            </label>
            <label>{t("clin.refs.system")}
              <input value={form.system} maxLength={40} onChange={(e) => set("system", e.target.value.toLowerCase())} required />
            </label>
            <label>{t("clin.refs.recordNo")}
              <input value={form.external_id} maxLength={64} onChange={(e) => set("external_id", e.target.value.trim())} required />
            </label>
            <label>{t("clin.refs.date")}
              <input type="date" value={form.refers_to} max={new Date().toISOString().slice(0, 10)} onChange={(e) => set("refers_to", e.target.value)} required />
            </label>
            <div><button className="btn" type="submit" disabled={busy || !form.system || !form.external_id || !form.refers_to}>{busy ? t("clin.refs.saving") : t("clin.refs.add")}</button></div>
          </form>
        </>
      )}
    </Card>
  );
}
