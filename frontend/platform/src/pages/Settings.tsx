import { useState } from "react";
import { ApiError, setCustomerCountry, setCustomerSignUp } from "../api";
import type { TenantRow } from "../types";
import { Card, Pill } from "../ui";
import { Suspensions } from "./Suspensions";

import { t } from "@shared/i18n";
function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "POLICY_DENIED" ? "Your account may not change customer settings."
    : code === "NOT_FOUND" ? "That customer no longer exists. Refresh the page."
    : code === "VALIDATION_FAILED" ? "That setting cannot be changed for this customer."
    : e instanceof Error ? e.message : "That did not work";
}

/** Platform settings. Today there is one: whether patients may create their own account at a customer. */
export function Settings({ tenants, canWrite, onChanged }: {
  tenants: TenantRow[]; canWrite: boolean; onChanged: () => Promise<void>;
}) {
  const customers = tenants.filter((c) => c.type !== "platform");
  const [asking, setAsking] = useState("");        // the customer whose change is waiting for "Yes"
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [codes, setCodes] = useState<Record<string, string>>({});

  async function saveCountry(c: TenantRow) {
    const code = (codes[c.id] ?? c.country ?? "").trim().toUpperCase();
    setBusy(true); setError(""); setDone("");
    try {
      await setCustomerCountry(c.id, code);
      setDone(code ? `${c.name}: country is now ${code}.` : `${c.name}: country cleared.`);
      await onChanged();
    } catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }

  async function change(c: TenantRow, enabled: boolean) {
    setBusy(true); setError(""); setDone("");
    try {
      await setCustomerSignUp(c.id, enabled);
      setDone(`${c.name}: patient sign-up is now ${enabled ? "open" : "closed"}.`);
      setAsking("");
      await onChanged();
    } catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }

  return (
    <>
      <div className="hero">
        <div>
          <h1>{t("plat.settings.settings")}</h1>
          <p>{t("plat.settings.settingsForEachCustomer")}</p>
        </div>
      </div>
      <div className="grid">
        <Card title={t("plat.settings.patientSignUp")} sub={t("plat.settings.whenOpenAnyoneCan")}>
          {error && <div className="error" role="alert">{error}</div>}
          {done && <div className="success" role="status">{done}</div>}
          {customers.length === 0 ? <div className="empty">{t("plat.customers.noCustomersYet")}</div> : customers.map((row) => (
            <div key={row.id} className="appt">
              <div className="info">
                <b>{row.name} <Pill kind={row.self_registration ? "warn" : "ok"}>{row.self_registration ? "Open" : "Closed"}</Pill></b>
                <span className="sub">{row.type.replace("_", " ")} - {row.status}</span>
                {canWrite && (asking === row.id ? (
                  <span className="form-row">
                    <span>{row.self_registration ? "Close sign-up so only invited people can join?" : "Let anyone create a patient account here?"}</span>
                    <button className="btn" disabled={busy} onClick={() => void change(row, !row.self_registration)}>Yes, {row.self_registration ? "close it" : "open it"}</button>
                    <button className="btn ghost" disabled={busy} onClick={() => setAsking("")}>{t("appts.cancel")}</button>
                  </span>
                ) : (
                  <span>
                    <button className="btn ghost" disabled={busy} onClick={() => { setAsking(row.id); setError(""); setDone(""); }}>
                      {row.self_registration ? "Close sign-up" : "Open sign-up"}
                    </button>
                  </span>
                ))}
              </div>
            </div>
          ))}
          {!canWrite && <div className="notice">{t("plat.settings.yourRoleCanLook")}</div>}
        </Card>
        <Card title={t("plat.settings.country")} sub={t("plat.settings.whichCountryACustomer")}>
          {customers.length === 0 ? <div className="empty">{t("plat.customers.noCustomersYet")}</div> : customers.map((row) => (
            <div key={row.id} className="appt">
              <div className="info">
                <b>{row.name} <Pill kind={row.country ? "ok" : "info"}>{row.country || "Not set"}</Pill></b>
                {row.capabilities && (
                  <span className="sub">
                    On: {row.capabilities.on.length ? row.capabilities.on.join(", ") : "none"} · Off: {row.capabilities.off.length ? row.capabilities.off.join(", ") : "none"}
                  </span>
                )}
                {canWrite && (
                  <span className="form-row">
                    <input aria-label={`Country code for ${row.name}`} maxLength={2} value={codes[row.id] ?? row.country ?? ""}
                      onChange={(e) => setCodes({ ...codes, [row.id]: e.target.value })} placeholder={t("plat.packs.gb")} style={{ width: 80 }} />
                    <button className="btn ghost" disabled={busy} onClick={() => void saveCountry(row)}>{t("plat.settings.saveCountry")}</button>
                  </span>
                )}
              </div>
            </div>
          ))}
        </Card>
        <Suspensions tenants={tenants} canWrite={canWrite} onChanged={onChanged} />
      </div>
    </>
  );
}
