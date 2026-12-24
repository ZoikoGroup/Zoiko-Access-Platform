import { useState } from "react";
import { ApiError, setCustomerCountry, setCustomerSignUp, setSsoOutage } from "../api";
import type { TenantRow } from "../types";
import { Card, Pill } from "../ui";
import { Suspensions } from "./Suspensions";

import { t } from "@shared/i18n";
function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "POLICY_DENIED" ? t("plat.settings.yourAccountMayNot")
    : code === "NOT_FOUND" ? t("plat.settings.thatCustomerNoLonger")
    : code === "VALIDATION_FAILED" ? t("plat.settings.thatSettingCannotBe")
    : e instanceof Error ? e.message : t("common.didNotWork");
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
      setDone(code ? t("plat.settings.nameCountryIsNow", { name: c.name, code }) : t("plat.settings.nameCountryCleared", { name: c.name }));
      await onChanged();
    } catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }

  const [outage, setOutage] = useState<Record<string, { minutes: string; reason: string }>>({});
  async function openOutage(c: TenantRow) {
    const f = outage[c.id] ?? { minutes: "60", reason: "" };
    setBusy(true); setError(""); setDone("");
    try {
      await setSsoOutage(c.id, { minutes: Number(f.minutes), reason: f.reason });
      setDone(t("plat.settings.outageOpened", { name: c.name }));
      await onChanged();
    } catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }
  async function endOutage(c: TenantRow) {
    setBusy(true); setError(""); setDone("");
    try {
      await setSsoOutage(c.id, { end: true });
      setDone(t("plat.settings.outageEnded", { name: c.name }));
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
                <b>{row.name} <Pill kind={row.self_registration ? "warn" : "ok"}>{row.self_registration ? t("messages.open") : t("messages.closed")}</Pill></b>
                <span className="sub">{row.type.replace("_", " ")} - {row.status}</span>
                {canWrite && (asking === row.id ? (
                  <span className="form-row">
                    <span>{row.self_registration ? t("plat.settings.closeSignUpSo") : t("plat.settings.letAnyoneCreateA")}</span>
                    <button className="btn" disabled={busy} onClick={() => void change(row, !row.self_registration)}>Yes, {row.self_registration ? t("plat.settings.closeIt") : t("plat.settings.openIt")}</button>
                    <button className="btn ghost" disabled={busy} onClick={() => setAsking("")}>{t("appts.cancel")}</button>
                  </span>
                ) : (
                  <span>
                    <button className="btn ghost" disabled={busy} onClick={() => { setAsking(row.id); setError(""); setDone(""); }}>
                      {row.self_registration ? t("plat.settings.closeSignUp") : t("plat.settings.openSignUp")}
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
                <b>{row.name} <Pill kind={row.country ? "ok" : "info"}>{row.country || t("plat.settings.notSet")}</Pill></b>
                {row.capabilities && (
                  <span className="sub">
                    On: {row.capabilities.on.length ? row.capabilities.on.join(", ") : "none"} · Off: {row.capabilities.off.length ? row.capabilities.off.join(", ") : "none"}
                  </span>
                )}
                {canWrite && (
                  <span className="form-row">
                    <input aria-label={t("plat.settings.countryCodeForName", { name: row.name })} maxLength={2} value={codes[row.id] ?? row.country ?? ""}
                      onChange={(e) => setCodes({ ...codes, [row.id]: e.target.value })} placeholder={t("plat.packs.gb")} style={{ width: 80 }} />
                    <button className="btn ghost" disabled={busy} onClick={() => void saveCountry(row)}>{t("plat.settings.saveCountry")}</button>
                  </span>
                )}
              </div>
            </div>
          ))}
        </Card>
        <Card title={t("plat.settings.outageTitle")} sub={t("plat.settings.outageSub")}>
          {customers.filter((c) => c.staff_sso_required).length === 0 ? <div className="empty">{t("plat.settings.outageNone")}</div> : customers.filter((c) => c.staff_sso_required).map((row) => {
            const open = !!row.sso_outage_until && new Date(row.sso_outage_until) > new Date();
            const f = outage[row.id] ?? { minutes: "60", reason: "" };
            return (
              <div key={row.id} className="appt">
                <div className="info">
                  <b>{row.name} <Pill kind={open ? "warn" : "ok"}>{open ? t("plat.settings.outageOpenPill") : t("plat.settings.outageClosedPill")}</Pill></b>
                  {open && <span className="sub">{t("plat.settings.outageUntil", { time: new Date(row.sso_outage_until as string).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) })}</span>}
                  {canWrite && (open
                    ? <span><button className="btn ghost" disabled={busy} onClick={() => void endOutage(row)}>{t("plat.settings.outageEnd")}</button></span>
                    : <span className="form-row">
                        <input aria-label={t("plat.settings.outageMinutesFor", { name: row.name })} type="number" min={1} max={240} value={f.minutes} style={{ width: 90 }}
                          onChange={(e) => setOutage({ ...outage, [row.id]: { ...f, minutes: e.target.value } })} />
                        <input aria-label={t("plat.settings.outageReasonFor", { name: row.name })} maxLength={300} value={f.reason} placeholder={t("plat.settings.outageReasonHint")}
                          onChange={(e) => setOutage({ ...outage, [row.id]: { ...f, reason: e.target.value } })} />
                        <button className="btn" disabled={busy || f.reason.trim().length < 10} onClick={() => void openOutage(row)}>{t("plat.settings.outageOpen")}</button>
                      </span>)}
                </div>
              </div>
            );
          })}
        </Card>
        <Suspensions tenants={tenants} canWrite={canWrite} onChanged={onChanged} />
      </div>
    </>
  );
}
