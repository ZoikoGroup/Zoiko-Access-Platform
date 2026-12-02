import { useCallback, useEffect, useState } from "react";
import {
  ApiError, approveSuspension, cancelSuspension, getSuspensions, rejectSuspension, requestSuspension,
  type SuspensionRow,
} from "../api";
import type { TenantRow } from "../types";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "POLICY_DENIED" ? t("plat.suspensions.youCannotDoThat")
    : code === "CONFLICT_VERSION" ? t("plat.suspensions.thatNoLongerFits")
    : code === "NOT_FOUND" ? t("plat.suspensions.thatCustomerOrRequest")
    : code === "VALIDATION_FAILED" ? t("plat.suspensions.checkTheTextA")
    : e instanceof Error ? e.message : t("common.didNotWork");
}

const STATUS = translated({
  pending: { text: "plat.suspensions.waitingForASecond", kind: "warn" },
  applied: { text: "plat.suspensions.approvedAndApplied", kind: "ok" },
  rejected: { text: "plat.codeMaps.rejected", kind: "bad" },
  cancelled: { text: "plat.suspensions.takenBack2", kind: "info" },
} as const);

/** Suspending or reinstating a customer takes two different support people: one asks, another approves. */
export function Suspensions({ tenants, canWrite, onChanged }: {
  tenants: TenantRow[]; canWrite: boolean; onChanged: () => Promise<void>;
}) {
  const customers = tenants.filter((c) => c.type !== "platform");
  const [rows, setRows] = useState<SuspensionRow[] | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState<{ id: string; value: string } | null>(null);   // reason or note being typed
  const [plan, setPlan] = useState("");    // H-05: who looks after patients still in the middle of something

  const load = useCallback(async () => {
    try { setRows(await getSuspensions()); } catch (e) { setError(friendly(e)); setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function run(work: () => Promise<unknown>, success: string) {
    setBusy(true); setError(""); setDone("");
    try { await work(); setDone(success); setText(null); await load(); await onChanged(); }
    catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }

  const waitingFor = (id: string) => rows?.find((r) => r.customer === id && r.status === "pending");
  const history = rows?.filter((r) => r.status !== "pending").slice(0, 10) ?? [];

  return (
    <Card title={t("plat.suspensions.suspendOrReinstateA")}
      sub={t("plat.suspensions.takesTwoDifferentSupport")}>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      {customers.length === 0 ? <div className="empty">{t("plat.customers.noCustomersYet")}</div> : customers.map((row) => {
        const waiting = waitingFor(row.id);
        const suspended = row.status === "suspended";
        const open = text?.id === row.id;
        return (
          <div key={row.id} className="appt">
            <div className="info">
              <b>{row.name} <Pill kind={suspended ? "bad" : "ok"}>{suspended ? t("clin.note.suspended") : row.status === "active" ? t("clin.note.active") : row.status}</Pill></b>
              {waiting ? (
                <>
                  <span>{waiting.kind === "suspend" ? t("plat.suspensions.suspension") : t("plat.suspensions.reinstatement")} requested by {waiting.requested_by}: {waiting.reason}</span>
                  {waiting.open_items > 0 && <span className="sub">{waiting.open_items} referral(s) or partner request(s) still open. Continuity plan: {waiting.continuity_plan}</span>}
                  {canWrite && waiting.mine && (
                    <span><button className="btn ghost" disabled={busy} onClick={() => void run(() => cancelSuspension(waiting.id), t("plat.suspensions.requestTakenBack"))}>{t("plat.suspensions.takeMyRequestBack")}</button>
                      {" "}<span className="sub">{t("plat.suspensions.anotherSupportPersonHas")}</span></span>
                  )}
                  {canWrite && !waiting.mine && (open ? (
                    <span className="form-row">
                      <input aria-label={t("plat.suspensions.noteOptional")} placeholder={t("plat.suspensions.noteOptional")} maxLength={300}
                        value={text.value} onChange={(e) => setText({ id: row.id, value: e.target.value })} />
                      <button className="btn" disabled={busy}
                        onClick={() => void run(() => approveSuspension(waiting.id), waiting.kind === "suspend" ? t("plat.suspensions.customerSuspended") : t("plat.suspensions.customerReinstated"))}>{t("plat.suspensions.approveAndApply")}</button>
                      <button className="btn ghost" disabled={busy}
                        onClick={() => void run(() => rejectSuspension(waiting.id, text.value), t("plat.suspensions.requestRejected"))}>{t("plat.codeMaps.reject")}</button>
                      <button className="btn ghost" onClick={() => setText(null)}>{t("appts.cancel")}</button>
                    </span>
                  ) : <span><button className="btn" onClick={() => setText({ id: row.id, value: "" })}>{t("plat.suspensions.reviewThisRequest")}</button></span>)}
                </>
              ) : canWrite && (open ? (
                <span className="form-row">
                  <input aria-label={t("clin.ref.reason")} placeholder={t("plat.suspensions.reasonNoPatientDetails")} maxLength={500}
                    value={text.value} onChange={(e) => setText({ id: row.id, value: e.target.value })} />
                  {!suspended && (
                    <textarea aria-label={t("plat.suspensions.continuityPlan")} rows={2} maxLength={1000} value={plan} onChange={(e) => setPlan(e.target.value)}
                      placeholder={t("plat.suspensions.continuityPlanWhoLooks")} />
                  )}
                  <button className="btn" disabled={busy || !text.value.trim()}
                    onClick={() => void run(() => requestSuspension(row.id, suspended ? "reinstate" : "suspend", text.value, suspended ? "" : plan), t("plat.suspensions.requestSentASecond"), )}>{t("plat.suspensions.sendRequest")}</button>
                  <button className="btn ghost" onClick={() => setText(null)}>{t("appts.cancel")}</button>
                </span>
              ) : (
                <span><button className="btn ghost" onClick={() => { setText({ id: row.id, value: "" }); setError(""); setDone(""); }}>
                  {suspended ? t("plat.suspensions.askToReinstate") : t("plat.suspensions.askToSuspend")}
                </button></span>
              ))}
            </div>
          </div>
        );
      })}
      {history.length > 0 && (
        <>
          <h3 style={{ marginTop: 16 }}>{t("plat.suspensions.recentDecisions")}</h3>
          {history.map((r) => (
            <div key={r.id} className="appt" style={{ padding: "6px 0" }}>
              <div className="info">
                <b>{r.customer_name} <Pill kind={STATUS[r.status].kind}>{STATUS[r.status].text}</Pill></b>
                <span className="sub">{r.kind === "suspend" ? t("plat.suspensions.suspension") : t("plat.suspensions.reinstatement")} asked by {r.requested_by}: {r.reason}
                  {r.decided_by ? ` - ${r.status === "cancelled" ? t("plat.suspensions.takenBack") : "decided"} by ${r.decided_by}` : ""}
                  {r.decision_note ? ` (${r.decision_note})` : ""}</span>
              </div>
            </div>
          ))}
        </>
      )}
      {!canWrite && <div className="notice">{t("plat.suspensions.yourRoleCanLook")}</div>}
    </Card>
  );
}
