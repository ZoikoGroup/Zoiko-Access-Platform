import { useCallback, useEffect, useState } from "react";
import { getDeliveryAttempts, type AttemptCustomer } from "../api";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
const STATE: Record<string, { text: string; kind: "ok" | "warn" | "bad" | "info" }> = translated({
  pending: { text: "plat.deliveryAttempts.waitingToBeSent", kind: "info" },
  retrying: { text: "plat.deliveryAttempts.willBeTriedAgain", kind: "warn" },
  dead_letter: { text: "plat.deliveryAttempts.gaveUpNeedsThe", kind: "bad" },
  delivered: { text: "part.req.delivered", kind: "ok" },
});

/** Regional support's view of delivery attempts (GHE-13 T-54, DEV-328): status only, never a message. */
export function DeliveryAttempts() {
  const [rows, setRows] = useState<AttemptCustomer[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    setError("");
    try { setRows(await getDeliveryAttempts()); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  return (
    <Card title={t("plat.deliveryAttempts.deliveryAttempts")}>
      <p>{t("plat.deliveryAttempts.messagesZoikoSendsTo")}</p>
      {error && <div className="error" role="alert">{error}</div>}
      {rows && rows.length === 0 && <p>{t("plat.deliveryAttempts.nothingToShowNo")}</p>}
      {(rows ?? []).map((c) => (
        <div key={c.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
          <div className="info">
            <b>{c.name} {c.status !== "active" && <Pill kind="warn">{c.status}</Pill>}</b>
            <small>
              {Object.entries(c.counts).filter(([, n]) => n > 0).map(([s, n]) => `${STATE[s]?.text ?? s}: ${n}`).join(" · ") || t("plat.deliveryAttempts.noMessagesSent")}
              {c.fhir_held > 0 ? t("plat.deliveryAttempts.fhirMessagesHeldFor", { fhir_held: c.fhir_held }) : ""}
            </small>
          </div>
          {c.attempts.length > 0 && (
            <table aria-label={t("plat.deliveryAttempts.openDeliveryAttemptsFor", { name: c.name })} style={{ width: "100%", fontSize: 13 }}>
              <thead><tr><th align="left">{t("part.hook.event")}</th><th align="left">{t("plat.deliveryAttempts.state")}</th><th align="right">{t("part.hook.tries")}</th><th align="right">{t("plat.deliveryAttempts.lastAnswer")}</th><th align="left">{t("plat.deliveryAttempts.nextTry")}</th></tr></thead>
              <tbody>
                {c.attempts.map((a) => (
                  <tr key={a.public_id}>
                    <td>{a.event_type}</td>
                    <td><Pill kind={STATE[a.state]?.kind ?? "info"}>{STATE[a.state]?.text ?? a.state}</Pill></td>
                    <td align="right">{a.attempts}</td>
                    <td align="right">{a.last_status ?? a.last_error ?? "-"}</td>
                    <td>{a.state === "dead_letter" ? "-" : a.next_attempt_at.slice(0, 16).replace("T", " ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      ))}
      <div style={{ marginTop: 8 }}><button className="btn ghost" onClick={() => void load()}>{t("plat.app.refresh")}</button></div>
    </Card>
  );
}
