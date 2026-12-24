import { useCallback, useEffect, useState } from "react";
import { askTransfer, getTransfers, stepTransfer, type TransferCorridor, type TransferData } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
// Data transfers between countries (AT-23, DEV-751): patient data goes from one country to
// another only along a corridor that BOTH countries approved, each on its own.

const KIND: Record<TransferCorridor["state"], "ok" | "warn" | "bad" | "info"> = {
  requested: "warn", approved: "ok", refused: "bad", revoked: "info",
};
const STATE_TEXT = (s: TransferCorridor["state"]) => t(`plat.transfers.state_${s}` as "plat.transfers.state_requested");
const PURPOSE_TEXT = (p: string) => t(`plat.transfers.p_${p}` as "plat.transfers.p_partner_webhooks");

export function Transfers() {
  const [data, setData] = useState<TransferData | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState<Record<string, string>>({});
  const [form, setForm] = useState({ source: "", receiving: "", purpose: "partner_webhooks", reason: "" });

  const load = useCallback(async () => {
    try { setData(await getTransfers()); } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function run(work: () => Promise<unknown>, message: string) {
    setBusy(true); setError(""); setDone("");
    try { await work(); setDone(message); await load(); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "POLICY_DENIED" ? t("plat.transfers.errDenied")
        : code === "VALIDATION_FAILED" ? t("plat.transfers.errInvalid")
        : code === "CONFLICT_VERSION" ? t("plat.transfers.errConflict")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }

  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.transfers.title")}</h1>
        <p>{t("plat.transfers.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <Card title={t("plat.transfers.corridors")} sub={t("plat.transfers.waitingFirst")}>
        {!data ? <p>{t("common.loading")}</p> : data.corridors.length === 0 ? <p>{t("plat.transfers.none")}</p> : data.corridors.map((c) => {
          const pair = `${c.source_country} → ${c.receiving_country}`;
          const live = c.state === "requested" || c.state === "approved";
          return (
            <div key={c.public_id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
              <div className="info">
                <b>{pair} <Pill kind={KIND[c.state]}>{STATE_TEXT(c.state)}</Pill></b>
                <small>{PURPOSE_TEXT(c.purpose)} · {t("plat.transfers.askedBy", { who: c.requested_by ?? "" })}</small>
                <small>{c.reason}</small>
                <small>{c.source_approved_by ? t("plat.transfers.sendingOk", { who: c.source_approved_by }) : t("plat.transfers.sendingWaiting")}</small>
                <small>{c.receiving_approved_by ? t("plat.transfers.receivingOk", { who: c.receiving_approved_by }) : t("plat.transfers.receivingWaiting")}</small>
              </div>
              {live && (data.can_attest || data.can_write) && (
                <div className="form-row">
                  {data.can_attest && c.state === "requested" && !c.source_approved_by && (
                    <button className="btn" disabled={busy} onClick={() => void run(() => stepTransfer(c.public_id, "approve-source"), t("plat.transfers.approved"))}>{t("plat.transfers.approveSending")}</button>
                  )}
                  {data.can_attest && c.state === "requested" && !c.receiving_approved_by && (
                    <button className="btn" disabled={busy} onClick={() => void run(() => stepTransfer(c.public_id, "approve-receiving"), t("plat.transfers.approved"))}>{t("plat.transfers.approveReceiving")}</button>
                  )}
                  <input aria-label={t("plat.transfers.endReasonFor", { pair })} placeholder={t("plat.transfers.endReason")} maxLength={300}
                    value={reason[c.public_id] ?? ""} onChange={(e) => setReason({ ...reason, [c.public_id]: e.target.value })} />
                  <button className="btn ghost" disabled={busy || (reason[c.public_id] ?? "").trim().length < 3}
                    onClick={() => void run(() => stepTransfer(c.public_id, "end", reason[c.public_id] ?? ""), t("plat.transfers.ended"))}>{t("plat.transfers.end")}</button>
                </div>
              )}
            </div>
          );
        })}
      </Card>
      {data?.can_write && (
        <Card title={t("plat.transfers.askTitle")} sub={t("plat.transfers.askSub")}>
          <div className="form-row">
            <input aria-label={t("plat.transfers.from")} placeholder="GB" maxLength={2} value={form.source} onChange={(e) => setForm({ ...form, source: e.target.value })} />
            <input aria-label={t("plat.transfers.to")} placeholder="US" maxLength={2} value={form.receiving} onChange={(e) => setForm({ ...form, receiving: e.target.value })} />
            <select aria-label={t("plat.transfers.purpose")} value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })}>
              {data.purposes.map((p) => <option key={p} value={p}>{PURPOSE_TEXT(p)}</option>)}
            </select>
            <input aria-label={t("plat.transfers.why")} placeholder={t("plat.transfers.why")} maxLength={300} value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} />
            <button className="btn" disabled={busy || form.source.trim().length !== 2 || form.receiving.trim().length !== 2 || form.reason.trim().length < 3}
              onClick={() => void run(async () => { await askTransfer(form); setForm({ ...form, reason: "" }); }, t("plat.transfers.asked"))}>{t("plat.transfers.ask")}</button>
          </div>
        </Card>
      )}
    </>
  );
}
