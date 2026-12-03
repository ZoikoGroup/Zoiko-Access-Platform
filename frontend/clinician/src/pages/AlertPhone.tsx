import { useEffect, useState } from "react";
import { pushApi, confirmAlertPhone, getAlertPhone, setAlertPhone, setCriticalTexts, type AlertPhone as Info } from "../api";
import { Card, Pill } from "../ui";
import { PushCard } from "@shared/PushCard";
import { t } from "@shared/i18n";

/** A doctor's own mobile number for a text when a result they ordered comes back critical (DEV-334). */
export function AlertPhone(_: { admin: boolean }) {
  const [info, setInfo] = useState<Info | null>(null);
  const [number, setNumber] = useState("");
  const [code, setCode] = useState("");
  const [asked, setAsked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { getAlertPhone().then(setInfo).catch(() => setInfo(null)); }, []);
  async function run(fn: () => Promise<Info>, after?: () => void) {
    setBusy(true); setError("");
    try { setInfo(await fn()); after?.(); }
    catch (e) {
      const c = (e as { code?: string }).code;
      setError(c === "VALIDATION_FAILED" ? t("clin.alert.checkIt")
        : c === "RATE_LIMITED" ? t("clin.alert.rateLimited")
        : c === "JURISDICTION_INACTIVE" ? t("clin.alert.notOn")
        : c === "CONFLICT_VERSION" ? t("clin.alert.newCode")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  if (!info) return null;
  return (
    <>
    <Card title={t("clin.alert.title")}>
      <p>{t("clin.alert.lead")}</p>
      {info.number && <p>{t("clin.alert.yourNumber")} <b>{info.number}</b> <Pill kind={info.verified ? "ok" : "warn"}>{info.verified ? t("clin.alert.proved") : t("clin.alert.notProved")}</Pill></p>}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
        <input className="field" aria-label={t("clin.alert.mobile")} placeholder="+44 7700 900123" value={number} onChange={(e) => setNumber(e.target.value)} />
        <button className="btn ghost" disabled={busy || !number.trim()} onClick={() => void run(() => setAlertPhone(number), () => setAsked(true))}>{info.number ? t("clin.alert.change") : t("clin.alert.sendCode")}</button>
      </div>
      {(asked || (info.number && !info.verified)) && (
        <div style={{ display: "flex", gap: 8, marginTop: 8, alignItems: "center" }}>
          <input className="field" aria-label={t("clin.alert.codeFromText")} inputMode="numeric" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.trim())} style={{ width: 120 }} />
          <button className="btn" disabled={busy || code.length !== 6} onClick={() => void run(() => confirmAlertPhone(code), () => { setAsked(false); setCode(""); })}>{t("clin.alert.prove")}</button>
        </div>
      )}
      <label style={{ display: "block", marginTop: 8 }}>
        <input type="checkbox" checked={info.critical_texts} disabled={busy || !info.verified} onChange={(e) => { const on = e.target.checked; void run(() => setCriticalTexts(on)); }} />{" "}
        {t("clin.alert.textMe")}
      </label>
      {!info.texts_available && <small>{t("clin.alert.emailStillGoes")}</small>}
      {error && <div className="error" role="alert">{error}</div>}
    </Card>
    <PushCard api={pushApi} urgent />
    </>
  );
}
