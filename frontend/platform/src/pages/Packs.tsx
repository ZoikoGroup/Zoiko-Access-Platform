import { useCallback, useEffect, useState } from "react";
import { ApiError, createPack, getPacks, packStep, type PackManifest, type PackRow } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
type PillKind = "ok" | "warn" | "bad" | "info";
const STATUS: Record<PackRow["status"], { text: string; kind: PillKind }> = {
  draft: { text: "Draft", kind: "info" }, validated: { text: "Checked", kind: "info" },
  expert_review: { text: "With the reviewers", kind: "warn" },
  signed: { text: "Approved on record", kind: "ok" },
  suspended: { text: "Suspended", kind: "bad" }, retired: { text: "Retired", kind: "info" },
};
const CAPABILITIES: [string, string][] = [
  ["provider_directory", "Find a doctor"], ["booking", "Booking"], ["messaging", "Messages"],
  ["referrals", "Referrals"], ["waiting_list", "Waiting list"],
  ["partner_booking", "Bookings confirmed by a partner's system"],
];
const EVIDENCE: [string, string][] = [["legal", "Legal"], ["dpia", "Privacy assessment"], ["cyber", "Security review"], ["clinical", "Clinical"]];
const EVIDENCE_WORDS: Record<string, string> = { PENDING: "Not yet", PROVIDED: "Provided", NOT_APPLICABLE_REVIEW_NEEDED: "Not applicable (review needed)" };

function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "CONFLICT_VERSION" ? "That cannot be done in the pack's present state, or the name is already used."
    : code === "VALIDATION_FAILED" ? "Something is missing or not allowed. Check the fields and the list of what is missing."
    : code === "POLICY_DENIED" ? "Your account may not do that step (nobody approves their own work, and each approval needs the right kind of staff)."
    : e instanceof Error ? e.message : "That did not work";
}

const BLANK: PackManifest = {
  settings: { data_request_days: null, emergency_number: "", default_language: "", time_zone: "" },
  capabilities: {}, evidence: { legal: "PENDING", dpia: "PENDING", cyber: "PENDING", clinical: "PENDING" },
  validity: { expires_on: null },
};

function ManifestFields({ m, onChange }: { m: PackManifest; onChange: (m: PackManifest) => void }) {
  const set = (s: Partial<PackManifest["settings"]>) => onChange({ ...m, settings: { ...m.settings, ...s } });
  return (
    <>
      <label>{t("plat.packs.daysAllowedToAnswer")}<input type="number" min={1} max={365} value={m.settings.data_request_days ?? ""} onChange={(e) => set({ data_request_days: e.target.value ? Number(e.target.value) : null })} />
      </label>
      <label>{t("plat.packs.emergencyNumber")}<input value={m.settings.emergency_number} onChange={(e) => set({ emergency_number: e.target.value })} placeholder="112" /></label>
      <label>{t("plat.packs.defaultLanguage")}<input value={m.settings.default_language} onChange={(e) => set({ default_language: e.target.value })} placeholder={t("plat.packs.enGb")} /></label>
      <label>{t("plat.packs.timeZone")}<input value={m.settings.time_zone} onChange={(e) => set({ time_zone: e.target.value })} placeholder="Europe/London" /></label>
      <fieldset><legend>{t("plat.packs.whatThePackSwitches")}</legend>
        {CAPABILITIES.map(([code, text]) => (
          <label key={code} className="check">
            <input type="checkbox" checked={!!m.capabilities[code]} onChange={(e) => onChange({ ...m, capabilities: { ...m.capabilities, [code]: e.target.checked } })} /> {text}
          </label>
        ))}
        <small>{t("plat.packs.diagnosticsClinicalAiAnd")}</small>
      </fieldset>
      <fieldset><legend>{t("plat.packs.evidenceTheDocumentsThemselves")}</legend>
        {EVIDENCE.map(([code, text]) => (
          <label key={code}>{text}
            <select value={m.evidence[code] ?? "PENDING"} onChange={(e) => onChange({ ...m, evidence: { ...m.evidence, [code]: e.target.value } })}>
              {Object.entries(EVIDENCE_WORDS).map(([v, w]) => <option key={v} value={v}>{w}</option>)}
            </select>
          </label>
        ))}
      </fieldset>
      <label>{t("plat.packs.reviewAgainByRequired")}<input type="date" value={m.validity.expires_on ?? ""} onChange={(e) => onChange({ ...m, validity: { expires_on: e.target.value || null } })} />
      </label>
    </>
  );
}

function PackCard({ p, canWrite, canAttest, onDone }: { p: PackRow; canWrite: boolean; canAttest: boolean; onDone: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [draft, setDraft] = useState<PackManifest | null>(null);
  async function run(step: string, body: Record<string, unknown> = {}) {
    setBusy(true); setError("");
    try { await packStep(p.id, step, body); setNote(""); setDraft(null); await onDone(); }
    catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }
  const reviewer = canWrite || canAttest;
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{p.country} · {p.pack_ref} (revision {p.revision}) <Pill kind={STATUS[p.status].kind}>{STATUS[p.status].text}</Pill>{p.expired && <> <Pill kind="bad">{t("plat.packs.reviewDatePassed")}</Pill></>}{p.signature && !p.signature.valid && <> <Pill kind="bad">{t("plat.packs.signatureDoesNotMatch")}</Pill></>}</b>
        <small>Written by {p.author}. Fingerprint {p.content_hash.slice(0, 12)}.{p.signature?.valid && ` Signed with key ${p.signature.key_id}.`}</small>
        <small>Data requests: {p.manifest.settings.data_request_days ? `${p.manifest.settings.data_request_days} days` : "no deadline set"}. Emergency number: {p.manifest.settings.emergency_number || "not set"}. Review by {p.manifest.validity.expires_on ?? "not set"}.</small>
        {p.missing.length > 0 && <small>Still missing: {p.missing.join(", ")}.</small>}
        {Object.keys(p.approvals).length > 0 && <small>Approved by: {Object.entries(p.approvals).map(([r, a]) => `${r} (${a.by})`).join(", ")}.</small>}
        {p.note && <small>Last note: {p.note}</small>}
        {error && <small style={{ color: "var(--bad)" }} role="alert">{error}</small>}
      </div>
      {draft && (
        <form className="add-form" onSubmit={(e) => { e.preventDefault(); void run("edit", { manifest: draft }); }}>
          <ManifestFields m={draft} onChange={setDraft} />
          <div><button className="btn" type="submit" disabled={busy}>{t("plat.packs.saveChanges")}</button> <button className="btn ghost" type="button" onClick={() => setDraft(null)}>{t("appts.cancel")}</button></div>
        </form>
      )}
      <div className="form-row">
        {canWrite && p.status === "draft" && !draft && <button className="btn ghost" disabled={busy} onClick={() => setDraft(p.manifest)}>{t("plat.packs.edit")}</button>}
        {canWrite && p.status === "draft" && <button className="btn ghost" disabled={busy || p.missing.length > 0} onClick={() => void run("validate")}>{t("plat.packs.markAsChecked")}</button>}
        {canWrite && p.status === "validated" && <button className="btn ghost" disabled={busy} onClick={() => void run("submit")}>{t("plat.packs.sendToTheReviewers")}</button>}
        {canWrite && p.status === "expert_review" && !p.approvals.legal && <button className="btn" disabled={busy} onClick={() => void run("approve-legal")}>{t("plat.packs.approveLegal")}</button>}
        {canAttest && p.status === "expert_review" && !p.approvals.clinical && <button className="btn" disabled={busy} onClick={() => void run("approve-clinical")}>{t("plat.packs.approveClinicalSafety")}</button>}
        {reviewer && ["validated", "expert_review", "signed"].includes(p.status) && (
          <>
            <input aria-label={`Reason for ${p.pack_ref}`} placeholder={t("plat.packs.reasonNeededToSend")} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
            {p.status !== "signed" && <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run("reject", { note })}>{t("plat.packs.sendBack")}</button>}
            {p.status === "signed" && <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run("suspend", { note })}>{t("part.team.suspend")}</button>}
          </>
        )}
        {canWrite && p.status === "suspended" && <button className="btn ghost" disabled={busy} onClick={() => void run("revalidate")}>{t("plat.packs.startANewRevision")}</button>}
        {canWrite && (p.status === "signed" || p.status === "suspended") && <button className="btn ghost" disabled={busy} onClick={() => void run("retire")}>{t("plat.hazards.retire")}</button>}
      </div>
    </div>
  );
}

/** Country packs: the recorded rules per country, how far they have been reviewed. Never makes one live. */
export function Packs({ canWrite, canAttest }: { canWrite: boolean; canAttest: boolean }) {
  const [rows, setRows] = useState<PackRow[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ pack_ref: "", country: "", service: "care_navigation" });
  const [manifest, setManifest] = useState<PackManifest>(BLANK);
  const load = useCallback(async () => {
    try { setRows(await getPacks()); setError(""); } catch (e) { setError(friendly(e)); setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function add(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try { await createPack({ ...form, country: form.country.toUpperCase(), manifest }); setForm({ ...form, pack_ref: "" }); setManifest(BLANK); await load(); }
    catch (err) { setError(friendly(err)); }
    finally { setBusy(false); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.packs.countryPacks")}</h1>
        <p>{t("plat.packs.theRecordedRulesFor")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        {canWrite && (
          <Card title={t("plat.packs.startAPack")} sub={t("plat.packs.needsSupportRightsIt")}>
            <form className="add-form" onSubmit={(e) => void add(e)}>
              <label>{t("plat.packs.nameLowercaseWithDashes")}<input value={form.pack_ref} maxLength={64} onChange={(e) => setForm({ ...form, pack_ref: e.target.value })} placeholder={t("plat.packs.gbCareNavigation")} required /></label>
              <label>{t("plat.packs.countryCode2Letters")}<input value={form.country} maxLength={2} onChange={(e) => setForm({ ...form, country: e.target.value })} placeholder={t("plat.packs.gb")} required /></label>
              <ManifestFields m={manifest} onChange={setManifest} />
              <div><button className="btn" type="submit" disabled={busy}>{busy ? "Adding…" : "Start the pack"}</button></div>
            </form>
          </Card>
        )}
        <Card title={`${rows?.length ?? 0} pack${rows?.length === 1 ? "" : "s"}`}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0 ? <div className="empty">{t("plat.packs.noCountryPackYet")}</div>
            : rows.map((p) => <PackCard key={p.id} p={p} canWrite={canWrite} canAttest={canAttest} onDone={load} />)}
        </Card>
      </div>
    </>
  );
}
