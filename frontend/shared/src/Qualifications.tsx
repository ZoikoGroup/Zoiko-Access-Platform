import { useState } from "react";
import { Pill, type PillKind } from "./ui";
import { t } from "./i18n";
import type { MessageKey } from "./locales/en";

export interface Qualification {
  id: string; kind: string; kind_text: string; title: string; issuer: string; reference: string;
  obtained_on: string | null; expires_on: string | null; area?: string;
  state: "recorded" | "verified" | "withdrawn" | "expired";
  checked_on: string | null; check_note: string; withdrawn_reason: string;
}
export interface Privilege {
  id: string; service: string; service_name: string; valid_from: string; valid_until: string | null;
  note: string; state: "in_force" | "not_started" | "ended" | "withdrawn"; withdrawn_reason: string;
}
export interface NewQualification {
  kind: string; title: string; issuer: string; reference: string; obtained_on: string; expires_on: string;
  area: string;
}

const STATE: Record<Qualification["state"], { text: MessageKey; kind: PillKind }> = {
  recorded: { text: "sh.qual.notChecked", kind: "warn" }, verified: { text: "sh.qual.checked", kind: "ok" },
  expired: { text: "sh.qual.expired", kind: "bad" }, withdrawn: { text: "sh.qual.withdrawnPill", kind: "info" },
};
/** A privilege's state: `text` is a catalogue key, so show it with t(). */
export const PRIVILEGE_STATE: Record<Privilege["state"], { text: MessageKey; kind: PillKind }> = {
  in_force: { text: "sh.qual.inForce", kind: "ok" }, not_started: { text: "sh.qual.notStarted", kind: "info" },
  ended: { text: "sh.qual.ended", kind: "warn" }, withdrawn: { text: "sh.qual.withdrawnPill", kind: "info" },
};
const KINDS: [string, MessageKey][] = [
  ["degree", "sh.qual.kindDegree"], ["registration", "sh.qual.kindRegistration"],
  ["specialty", "sh.qual.kindSpecialty"], ["other", "sh.qual.kindOther"],
];
/** The four UK nations a registration may be limited to (DEV-641), by the codes the server keeps. */
const NATIONS: [string, MessageKey][] = [
  ["GB-ENG", "sh.qual.nationEngland"], ["GB-SCT", "sh.qual.nationScotland"],
  ["GB-WLS", "sh.qual.nationWales"], ["GB-NIR", "sh.qual.nationNorthernIreland"],
];
const nationName = (code: string) => { const k = NATIONS.find(([c]) => c === code)?.[1]; return k ? t(k) : code; };

const EMPTY: NewQualification = { kind: "degree", title: "", issuer: "", reference: "", obtained_on: "", expires_on: "", area: "" };

/** One qualification as the doctor and the clinic see it, with whatever actions the screen adds. */
export function QualificationRow({ q, children }: { q: Qualification; children?: React.ReactNode }) {
  return (
    <div className="appt">
      <div className="info">
        <b>{q.title} <Pill kind={STATE[q.state].kind}>{t(STATE[q.state].text)}</Pill></b>
        <small>{q.kind_text} · {q.issuer}{q.reference ? ` · ${t("sh.qual.number", { ref: q.reference })}` : ""}{q.obtained_on ? ` · ${t("sh.qual.from", { date: q.obtained_on })}` : ""}{q.expires_on ? ` · ${t("sh.qual.until", { date: q.expires_on })}` : ""}{q.area ? ` · ${t("sh.qual.onlyIn", { area: nationName(q.area) })}` : ""}</small>
        {q.checked_on && <small>{t("sh.qual.checkedOn", { date: q.checked_on, note: q.check_note })}</small>}
        {q.withdrawn_reason && <small>{t("sh.qual.withdrawn", { reason: q.withdrawn_reason })}</small>}
      </div>
      {children}
    </div>
  );
}

/** Writing down a new qualification. */
export function QualificationForm({ onAdd }: { onAdd: (q: NewQualification) => Promise<void> }) {
  const [f, setF] = useState<NewQualification>(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const set = (k: keyof NewQualification, v: string) => setF((cur) => ({ ...cur, [k]: v }));
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try { await onAdd(f.kind === "registration" ? f : { ...f, area: "" }); setF(EMPTY); }
    catch (err) {
      setError((err as { code?: string }).code === "VALIDATION_FAILED"
        ? t("sh.qual.checkDetails")
        : err instanceof Error ? err.message : t("sh.didNotWork"));
    } finally { setBusy(false); }
  }
  return (
    <form className="profile-form" onSubmit={(e) => void submit(e)} style={{ marginTop: 16 }}>
      <label>{t("sh.qual.kind")}
        <select value={f.kind} onChange={(e) => set("kind", e.target.value)}>{KINDS.map(([k, v]) => <option key={k} value={k}>{t(v)}</option>)}</select>
      </label>
      <label>{t("sh.qual.name")}<input value={f.title} maxLength={120} onChange={(e) => set("title", e.target.value)} placeholder="MBBS" /></label>
      <label>{t("sh.qual.issuer")}<input value={f.issuer} maxLength={120} onChange={(e) => set("issuer", e.target.value)} /></label>
      <label>{t("sh.qual.reference")}<input value={f.reference} maxLength={64} onChange={(e) => set("reference", e.target.value)} /></label>
      <label>{t("sh.qual.obtained")}<input type="date" value={f.obtained_on} onChange={(e) => set("obtained_on", e.target.value)} /></label>
      <label>{t("sh.qual.validUntil")}<input type="date" value={f.expires_on} onChange={(e) => set("expires_on", e.target.value)} /></label>
      {f.kind === "registration" && <label>{t("sh.qual.area")}<select value={f.area} onChange={(e) => set("area", e.target.value)}><option value="">{t("sh.qual.anyNation")}</option>{NATIONS.map(([c, k]) => <option key={c} value={c}>{t(k)}</option>)}</select></label>}
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn" type="submit" disabled={busy || f.title.trim().length < 2 || f.issuer.trim().length < 2}>{busy ? t("sh.saving") : t("sh.qual.add")}</button>
    </form>
  );
}
