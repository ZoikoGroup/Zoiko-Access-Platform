import { useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { recordRegistration, withdrawRegistration } from "../api";
import type { ProviderRow } from "../types";
import { Pill } from "../ui";

const KIND = { current: "ok", expiring: "warn", expired: "bad", withdrawn: "bad", none: "info" } as const;
const WORDS: Record<keyof typeof KIND, MessageKey> = {
  current: "ops.reg.current", expiring: "ops.reg.expiring", expired: "ops.reg.expired",
  withdrawn: "ops.reg.withdrawn", none: "ops.reg.none",
};

/** A doctor's professional registration (DEV-417): recorded by an administrator with the date by
 *  which it must be checked again. Without a current one the doctor cannot sign notes, review
 *  results or prescribe. */
export function RegistrationCell({ p, canManage, registers, onChanged }: {
  p: ProviderRow; canManage: boolean; registers: Record<string, string>; onChanged: (message: string) => void;
}) {
  const r = p.registration ?? { state: "none" as const };
  const [open, setOpen] = useState<"" | "record" | "withdraw">("");
  const [register, setRegister] = useState("gmc");
  const [number, setNumber] = useState("");
  const [until, setUntil] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const who = p.name || p.id;
  async function run(work: () => Promise<unknown>, done: string) {
    setBusy(true); setError("");
    try { await work(); setOpen(""); setNumber(""); setUntil(""); setText(""); onChanged(done); }
    catch (e) {
      const err = e as { code?: string; fields?: string[] };
      setError(err.fields?.includes("number") ? t("ops.reg.errNumber")
        : err.fields?.includes("check_again_by") ? t("ops.reg.errDate")
        : err.code === "POLICY_DENIED" ? t("ops.reg.errPolicy")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  return (
    <span>
      <Pill kind={KIND[r.state]}>{t(WORDS[r.state])}</Pill>
      {r.state !== "none" && r.register_name && (
        <small style={{ display: "block" }}>{r.register_name} {r.number}{r.check_again_by ? t("ops.reg.checkAgainSuffix", { date: r.check_again_by }) : ""}</small>
      )}
      {r.state === "withdrawn" && r.reason && <small style={{ display: "block" }}>{r.reason}</small>}
      {canManage && open === "" && (
        <span style={{ display: "block" }}>
          <button className="btn ghost" onClick={() => { setOpen("record"); setError(""); }}>{r.state === "none" ? t("ops.reg.recordBtn") : t("ops.reg.recordAgainBtn")}</button>
          {(r.state === "current" || r.state === "expiring" || r.state === "expired") && (
            <button className="btn ghost" onClick={() => { setOpen("withdraw"); setError(""); }}>{t("ops.services.withdraw")}</button>
          )}
        </span>
      )}
      {open === "record" && (
        <span className="form-row" style={{ display: "block" }}>
          <select aria-label={t("ops.reg.registerAria", { who })} value={register} onChange={(e) => setRegister(e.target.value)}>
            {Object.entries(registers).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
          </select>{" "}
          <input aria-label={t("ops.reg.numberAria", { who })} placeholder={t("ops.reg.numberPlaceholder")} maxLength={20} value={number} onChange={(e) => setNumber(e.target.value)} />{" "}
          <label>{t("ops.reg.checkAgainBy")} <input type="date" aria-label={t("ops.reg.checkAgainAria", { who })} value={until} onChange={(e) => setUntil(e.target.value)} /></label>{" "}
          <input aria-label={t("ops.providers.noteAria", { name: who })} placeholder={t("ops.reg.whatCheckedPlaceholder")} maxLength={200} value={text} onChange={(e) => setText(e.target.value)} />{" "}
          <button className="btn" disabled={busy || !number.trim() || !until} onClick={() => void run(() => recordRegistration(p.id, { register, number, check_again_by: until, note: text }), t("ops.reg.recordedMsg"))}>{t("ops.settings.save")}</button>{" "}
          <button className="btn ghost" onClick={() => setOpen("")}>{t("ops.services.cancel")}</button>
        </span>
      )}
      {open === "withdraw" && (
        <span className="form-row" style={{ display: "block" }}>
          <input aria-label={t("ops.reg.reasonWithdrawAria", { who })} placeholder={t("ops.providers.reasonRequiredPlaceholder")} maxLength={200} value={text} onChange={(e) => setText(e.target.value)} />{" "}
          <button className="btn" disabled={busy || text.trim().length < 3} onClick={() => void run(() => withdrawRegistration(p.id, text), t("ops.reg.withdrawnMsg"))}>{t("ops.services.withdraw")}</button>{" "}
          <button className="btn ghost" onClick={() => setOpen("")}>{t("ops.services.cancel")}</button>
        </span>
      )}
      {error && <small role="alert" style={{ display: "block", color: "var(--bad)" }}>{error}</small>}
    </span>
  );
}
