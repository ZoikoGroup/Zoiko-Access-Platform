import { useCallback, useEffect, useState } from "react";
import { ApiError, clearCondition, getConditions, setCondition, type ConditionFlag } from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";

function why(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "POLICY_DENIED" ? t("clin.cond.notTreating")
    : code === "CONFLICT_VERSION" ? t("clin.cond.alreadyFlagged")
    : e instanceof Error ? e.message : t("common.didNotWork");
}

/** Coded condition flags on one patient: a code from a short list, never text (DEV-786). */
export function ConditionFlags({ person, name, onClose }: { person: string; name: string; onClose: () => void }) {
  const [rows, setRows] = useState<ConditionFlag[] | null>(null);
  const [codes, setCodes] = useState<Record<string, string>>({});
  const [pick, setPick] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try { const r = await getConditions(person); setRows(r.conditions); setCodes(r.codes); setError(""); }
    catch (e) { setError(why(e)); setRows([]); }
  }, [person]);
  useEffect(() => { setRows(null); void load(); }, [load]);

  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); setPick(""); await load(); }
    catch (e) { setError(why(e)); }
    finally { setBusy(false); }
  }
  const active = (rows ?? []).filter((r) => r.status === "active");
  const free = Object.entries(codes).filter(([c]) => !active.some((r) => r.code === c));

  return (
    <Card title={t("clin.cond.title", { name })} sub={t("clin.cond.sub")}
      action={<button className="btn ghost" onClick={onClose}>{t("clin.refs.close")}</button>}>
      {rows === null ? <div className="empty">{t("common.loading")}</div>
        : rows.length === 0 ? <div className="empty">{t("clin.cond.none")}</div>
        : rows.map((r) => (
          <div key={r.id} className="appt">
            <div className="info">
              <b>{r.label} <Pill kind={r.status === "active" ? "warn" : "ok"}>{r.status === "active" ? t("clin.cond.active") : t("clin.cond.cleared")}</Pill></b>
              <small>{t("clin.cond.line", { date: r.set_at.slice(0, 10) })}</small>
            </div>
            {r.status === "active" && (
              <button className="btn ghost" disabled={busy} onClick={() => void run(() => clearCondition(r.id))}>
                {t("clin.cond.clear")}<span className="sr-only"> {r.label}</span>
              </button>
            )}
          </div>
        ))}
      {error && <div className="error" role="alert">{error}</div>}
      <form className="ref-form" style={{ marginTop: 16 }} onSubmit={(e) => { e.preventDefault(); void run(() => setCondition(person, pick)); }}>
        <label>{t("clin.cond.add")}
          <select value={pick} onChange={(e) => setPick(e.target.value)} required>
            <option value="">{t("clin.cond.choose")}</option>
            {free.map(([c, label]) => <option key={c} value={c}>{label}</option>)}
          </select>
        </label>
        <div><button className="btn" type="submit" disabled={busy || !pick}>{busy ? t("clin.refs.saving") : t("clin.cond.set")}</button></div>
      </form>
    </Card>
  );
}
