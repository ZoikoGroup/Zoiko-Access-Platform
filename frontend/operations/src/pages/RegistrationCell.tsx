import { useState } from "react";
import { recordRegistration, withdrawRegistration } from "../api";
import type { ProviderRow } from "../types";
import { Pill } from "../ui";

const KIND = { current: "ok", expiring: "warn", expired: "bad", withdrawn: "bad", none: "info" } as const;
const WORDS = {
  current: "Registration current", expiring: "Check again soon", expired: "Registration expired",
  withdrawn: "Registration withdrawn", none: "No registration recorded",
} as const;

/** A doctor's professional registration (DEV-414): recorded by an administrator with the date by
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
      setError(err.fields?.includes("number") ? "That number does not look right for this register."
        : err.fields?.includes("check_again_by") ? "Choose a date after today and within five years."
        : err.code === "POLICY_DENIED" ? "Only an administrator, and never for themselves."
        : e instanceof Error ? e.message : "That did not work");
    } finally { setBusy(false); }
  }
  return (
    <span>
      <Pill kind={KIND[r.state]}>{WORDS[r.state]}</Pill>
      {r.state !== "none" && r.register_name && (
        <small style={{ display: "block" }}>{r.register_name} {r.number}{r.check_again_by ? `, check again by ${r.check_again_by}` : ""}</small>
      )}
      {r.state === "withdrawn" && r.reason && <small style={{ display: "block" }}>{r.reason}</small>}
      {canManage && open === "" && (
        <span style={{ display: "block" }}>
          <button className="btn ghost" onClick={() => { setOpen("record"); setError(""); }}>{r.state === "none" ? "Record registration" : "Record again"}</button>
          {(r.state === "current" || r.state === "expiring" || r.state === "expired") && (
            <button className="btn ghost" onClick={() => { setOpen("withdraw"); setError(""); }}>Withdraw</button>
          )}
        </span>
      )}
      {open === "record" && (
        <span className="form-row" style={{ display: "block" }}>
          <select aria-label={`Register for ${who}`} value={register} onChange={(e) => setRegister(e.target.value)}>
            {Object.entries(registers).map(([code, name]) => <option key={code} value={code}>{name}</option>)}
          </select>{" "}
          <input aria-label={`Registration number for ${who}`} placeholder="Number" maxLength={20} value={number} onChange={(e) => setNumber(e.target.value)} />{" "}
          <label>Check again by <input type="date" aria-label={`Check again by, for ${who}`} value={until} onChange={(e) => setUntil(e.target.value)} /></label>{" "}
          <input aria-label={`Note for ${who}`} placeholder="What you checked (optional)" maxLength={200} value={text} onChange={(e) => setText(e.target.value)} />{" "}
          <button className="btn" disabled={busy || !number.trim() || !until} onClick={() => void run(() => recordRegistration(p.id, { register, number, check_again_by: until, note: text }), "Registration recorded.")}>Save</button>{" "}
          <button className="btn ghost" onClick={() => setOpen("")}>Cancel</button>
        </span>
      )}
      {open === "withdraw" && (
        <span className="form-row" style={{ display: "block" }}>
          <input aria-label={`Reason to withdraw the registration of ${who}`} placeholder="Reason (required)" maxLength={200} value={text} onChange={(e) => setText(e.target.value)} />{" "}
          <button className="btn" disabled={busy || text.trim().length < 3} onClick={() => void run(() => withdrawRegistration(p.id, text), "Registration withdrawn.")}>Withdraw</button>{" "}
          <button className="btn ghost" onClick={() => setOpen("")}>Cancel</button>
        </span>
      )}
      {error && <small role="alert" style={{ display: "block", color: "var(--bad)" }}>{error}</small>}
    </span>
  );
}
