import { useCallback, useEffect, useState } from "react";
import { ApiError, decideEscalation, getEscalationProtocols, proposeEscalation, type EscalationProtocolRow } from "../api";
import { Card, Pill } from "../ui";

import { formatWhen, t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

// GHE-18 E-10 (DEV-741): the escalation protocol for clinical handoffs nobody accepts. A safety
// officer writes how long one may wait; a different officer approves it; the worker then tells the
// clinic administrator by itself, whether or not anyone is using the app.

const STATE: Record<EscalationProtocolRow["status"], { text: MessageKey; kind: "ok" | "warn" | "info" | "bad" }> = {
  proposed: { text: "plat.escalation.waiting", kind: "warn" },
  approved: { text: "plat.escalation.inForce", kind: "ok" },
  superseded: { text: "plat.escalation.replaced", kind: "info" },
  rejected: { text: "plat.escalation.notApproved", kind: "bad" },
};

function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "POLICY_DENIED" ? t("plat.escalation.notYours")
    : code === "CONFLICT_VERSION" ? t("plat.escalation.alreadyWaiting")
    : code === "VALIDATION_FAILED" ? t("plat.escalation.checkForm")
    : e instanceof Error ? e.message : t("common.didNotWork");
}

export function EscalationProtocol() {
  const [rows, setRows] = useState<EscalationProtocolRow[] | null>(null);
  const [canDecide, setCanDecide] = useState(false);
  const [hours, setHours] = useState<number | null>(null);
  const [me, setMe] = useState("");
  const [form, setForm] = useState({ wait: "4", basis: "" });
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const d = await getEscalationProtocols();
      setRows(d.protocols); setCanDecide(d.can_decide); setHours(d.wait_hours); setMe(d.me); setError("");
    } catch (e) { setError(friendly(e)); setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function run(work: () => Promise<unknown>, message: string) {
    setBusy(true); setError(""); setDone("");
    try { await work(); setDone(message); setReason(""); await load(); }
    catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }

  const waiting = (rows ?? []).find((r) => r.status === "proposed");
  const wait = Number(form.wait);
  return (
    <Card title={t("plat.escalation.title")} sub={t("plat.escalation.sub")}>
      {rows === null ? <div className="empty">{t("common.loading")}</div> : (
        <>
          <p>{hours === null
            ? <><Pill kind="warn">{t("plat.escalation.noneShort")}</Pill> {t("plat.escalation.none")}</>
            : <><Pill kind="ok">{t("plat.escalation.inForce")}</Pill> {t("plat.escalation.now", { hours })}</>}</p>
          {error && <div className="error" role="alert">{error}</div>}
          {done && <div className="success" role="status">{done}</div>}
          {rows.map((r) => (
            <div key={r.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
              <div className="info">
                <b>{t("plat.escalation.revision", { revision: r.revision, hours: r.wait_hours })} <Pill kind={STATE[r.status].kind}>{t(STATE[r.status].text)}</Pill></b>
                <small>{r.basis}</small>
                {r.note && <small>{t("plat.escalation.whyNot", { note: r.note })}</small>}
                {r.decided_at && <small>{t("plat.escalation.decided", { when: formatWhen(r.decided_at) })}</small>}
              </div>
              {canDecide && r.status === "proposed" && (r.proposed_by === me
                ? <small>{t("plat.escalation.anotherMustApprove")}</small>
                : <div className="form-row">
                    <input className="field" maxLength={200} value={reason} placeholder={t("plat.escalation.reasonPlaceholder")}
                      aria-label={t("plat.escalation.reasonPlaceholder")} onChange={(e) => setReason(e.target.value)} />
                    <button className="btn" disabled={busy} onClick={() => void run(() => decideEscalation(r.id, "approve"), t("plat.escalation.approved"))}>{t("plat.escalation.approve")}</button>
                    <button className="btn ghost" disabled={busy || reason.trim().length < 3} onClick={() => void run(() => decideEscalation(r.id, "reject", reason), t("plat.escalation.rejected"))}>{t("plat.escalation.reject")}</button>
                  </div>)}
            </div>
          ))}
          {canDecide && !waiting && (
            <form onSubmit={(e) => { e.preventDefault(); void run(() => proposeEscalation(wait, form.basis), t("plat.escalation.proposed")); }}>
              <label>{t("plat.escalation.waitHours")}<input type="number" min={1} max={24} value={form.wait} onChange={(e) => setForm({ ...form, wait: e.target.value })} /></label>
              <label>{t("plat.escalation.basis")}<textarea rows={3} maxLength={300} value={form.basis} onChange={(e) => setForm({ ...form, basis: e.target.value })} /></label>
              <div><button className="btn" type="submit" disabled={busy || !Number.isInteger(wait) || wait < 1 || wait > 24 || form.basis.trim().length < 10}>{t("plat.escalation.propose")}</button></div>
            </form>
          )}
        </>
      )}
    </Card>
  );
}
