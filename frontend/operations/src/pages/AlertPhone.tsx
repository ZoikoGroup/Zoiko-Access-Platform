import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { pushApi, confirmAlertPhone, getAlertPhone, setAlertPhone, setCriticalTexts, setHoldTexts, type AlertPhone as Info } from "../api";
import { Card, Pill } from "../ui";
import { PushCard } from "@shared/PushCard";

/** A staff member's own mobile for urgent texts (DEV-334, DEV-336): critical results they ordered, and (administrators) held requests. */
export function AlertPhone({ admin }: { admin: boolean }) {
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
      setError(c === "VALIDATION_FAILED" ? t("ops.alert.errValidation")
        : c === "RATE_LIMITED" ? t("ops.alert.errRate")
        : c === "JURISDICTION_INACTIVE" ? t("ops.alert.errJurisdiction")
        : c === "CONFLICT_VERSION" ? t("ops.alert.errConflict")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  if (!info) return null;
  return (
    <>
    <Card title={t("ops.alert.title")}>
      <p>{t("ops.alert.lead")}</p>
      {info.number && <p>{t("ops.alert.yourNumber")}<b>{info.number}</b> <Pill kind={info.verified ? "ok" : "warn"}>{info.verified ? t("ops.alert.proved") : t("ops.alert.notProvedYet")}</Pill></p>}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
        <input className="field" aria-label={t("ops.alert.mobileAria")} placeholder={t("ops.alert.mobilePlaceholder")} value={number} onChange={(e) => setNumber(e.target.value)} />
        <button className="btn ghost" disabled={busy || !number.trim()} onClick={() => void run(() => setAlertPhone(number), () => setAsked(true))}>{info.number ? t("ops.alert.changeAndSendCode") : t("ops.alert.sendMeCode")}</button>
      </div>
      {(asked || (info.number && !info.verified)) && (
        <div style={{ display: "flex", gap: 8, marginTop: 8, alignItems: "center" }}>
          <input className="field" aria-label={t("ops.alert.codeAria")} inputMode="numeric" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.trim())} style={{ width: 120 }} />
          <button className="btn" disabled={busy || code.length !== 6} onClick={() => void run(() => confirmAlertPhone(code), () => { setAsked(false); setCode(""); })}>{t("ops.alert.proveNumber")}</button>
        </div>
      )}
      <label style={{ display: "block", marginTop: 8 }}>
        <input type="checkbox" checked={info.critical_texts} disabled={busy || !info.verified} onChange={(e) => { const on = e.target.checked; void run(() => setCriticalTexts(on)); }} />{" "}
        {t("ops.alert.criticalLabel")}
      </label>
      {admin && (
        <label style={{ display: "block", marginTop: 4 }}>
          <input type="checkbox" checked={info.hold_texts} disabled={busy || !info.verified} onChange={(e) => { const on = e.target.checked; void run(() => setHoldTexts(on)); }} />{" "}
          {t("ops.alert.holdLabel")}
        </label>
      )}
      {!info.texts_available && <small>{t("ops.alert.textsNotOn")}</small>}
      {error && <div className="error" role="alert">{error}</div>}
    </Card>
    <PushCard api={pushApi} urgent />
    </>
  );
}
