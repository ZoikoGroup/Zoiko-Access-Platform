import { useCallback, useEffect, useState } from "react";
import { ApiError, createPack, getPackPreflight, getPacksData, packStep, type PackManifest, type PackPreflight, type PackRow, type PacksData } from "../api";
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
  ["diagnostics", "Lab orders (diagnostics)"], ["clinical_ai", "Clinical AI (any lane except admin assist)"],
  ["record_exchange", "Sending records to partners (pharmacy, home care, record references)"],
  ["emergency_access", "Doctors' emergency (break-glass) access"],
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
        <small>Results coming back from partners are never refused, whatever the pack says.</small>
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
  const [preview, setPreview] = useState<PackPreflight | null>(null);
  async function look() {
    setBusy(true); setError("");
    try { setPreview(await getPackPreflight(p.id)); } catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }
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
        {["draft", "validated", "expert_review"].includes(p.status) && !preview && (
          <div><button className="btn ghost" disabled={busy} onClick={() => void look()}>What would signing change?</button></div>
        )}
        {preview && (
          <div className="notice" role="status">
            <b>If this pack were signed now</b> (nothing is changed by looking):
            <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
              <li>Switched on for {preview.country}: {preview.would_enable.length ? preview.would_enable.map((c) => c.replace(/_/g, " ")).join(", ") : "nothing"}.</li>
              <li>New for {preview.country}: {preview.newly_enabled.length ? preview.newly_enabled.map((c) => c.replace(/_/g, " ")).join(", ") : "nothing new: everything it switches on is already on"}.</li>
              {preview.missing.length > 0 && <li>Before it can be signed it still needs: {preview.missing.join(", ")}.</li>}
            </ul>
            <button className="btn ghost" onClick={() => setPreview(null)}>Close</button>
          </div>
        )}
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
  const [market, setMarket] = useState<Omit<PacksData, "packs"> | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ pack_ref: "", country: "", service: "care_navigation" });
  const [manifest, setManifest] = useState<PackManifest>(BLANK);
  const load = useCallback(async () => {
    try { const d = await getPacksData(); setRows(d.packs); setMarket({ enforced: d.enforced, countries: d.countries }); setError(""); }
    catch (e) { setError(friendly(e)); setRows([]); }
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
        <h1>Country packs</h1>
        <p>The recorded rules for one country: data-request deadline, emergency number, language, what is switched on, and what evidence exists. A pack moves from draft to "approved on record" only when it is complete and two different people (support and clinical safety, neither the author) approve the exact content. "Approved on record" is not a licence and does not make anything live: going live needs steps that are not built yet.</p>
        <p>This is the one country-pack system: everything that depends on a country (booking, messages, referrals when enforced; partner booking, texts, workflows, data-request deadlines, the emergency number and go-live readiness) reads the signed packs here, for each customer's own country.</p>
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
        {market && (
          <Card title="In force now, by country"
            sub={market.enforced ? "Enforced: booking, messages and referrals are refused for a customer whose country has no signed, current pack switching them on."
              : "Not enforced on this server (ZOIKO_PACKS_ENFORCED is off): booking, messages and referrals work everywhere. The other country features still follow the packs."}>
            {market.countries.length === 0 ? <div className="empty">No country has a pack yet.</div> : market.countries.map((c) => (
              <div key={c.country} className="appt">
                <div className="info">
                  <b>{c.country} <Pill kind={c.on.length ? "ok" : "info"}>{c.on.length ? `${c.on.length} switched on` : "Nothing in force"}</Pill></b>
                  <small>{c.on.length ? c.on.map((x) => x.replace(/_/g, " ")).join(", ") : "No signed, current pack."} · {c.customers} customer{c.customers === 1 ? "" : "s"} in this country</small>
                </div>
              </div>
            ))}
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
