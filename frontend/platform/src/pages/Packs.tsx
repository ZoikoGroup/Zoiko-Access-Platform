import { useCallback, useEffect, useState } from "react";
import { ApiError, createPack, getOnCallStaff, getPackPreflight, getPacksData, packStep, type OnCallPerson, type PackManifest, type PackPreflight, type PackRow, type PacksData } from "../api";
import { Card, Pill } from "../ui";

import { t, translated, directionOf } from "@shared/i18n";
type PillKind = "ok" | "warn" | "bad" | "info";
const STATUS: Record<PackRow["status"], { text: string; kind: PillKind }> = translated({
  draft: { text: "bills.draft", kind: "info" }, validated: { text: "plat.packs.checked", kind: "info" },
  expert_review: { text: "plat.packs.withTheReviewers", kind: "warn" },
  signed: { text: "plat.packs.approvedOnRecord", kind: "ok" },
  suspended: { text: "clin.note.suspended", kind: "bad" }, retired: { text: "ops.ai.wRetired", kind: "info" },
});
const CAPABILITIES: [string, string][] = translated([
  ["provider_directory", "plat.packs.findADoctor"], ["booking", "plat.packs.booking"], ["messaging", "messages.title"],
  ["referrals", "clin.nav.referrals"], ["waiting_list", "ops.nav.waitlist"],
  ["partner_booking", "plat.packs.bookingsConfirmedByA"],
  ["diagnostics", "plat.packs.labOrdersDiagnostics"], ["clinical_ai", "plat.packs.clinicalAiAnyLane"],
  ["record_exchange", "plat.packs.sendingRecordsToPartners"],
  ["emergency_access", "plat.packs.doctorsEmergencyBreakGlass"],
]);
const EVIDENCE: [string, string][] = translated([["legal", "part.key.legal"], ["dpia", "plat.packs.privacyAssessment"], ["cyber", "plat.packs.securityReview"], ["clinical", "plat.packs.clinical"]]);
const EVIDENCE_WORDS: Record<string, string> = translated({ PENDING: "plat.packs.notYet", PROVIDED: "plat.packs.provided", NOT_APPLICABLE_REVIEW_NEEDED: "plat.packs.notApplicableReviewNeeded" });

function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "CONFLICT_VERSION" ? t("plat.packs.thatCannotBeDone")
    : code === "VALIDATION_FAILED" ? t("plat.packs.somethingIsMissingOr")
    : code === "POLICY_DENIED" ? t("plat.packs.yourAccountMayNot")
    : e instanceof Error ? e.message : t("common.didNotWork");
}

/** GHE-04 AT-03 (DEV-740): a pack may be for one UK nation; it can only tighten the deadline. */
const REGIONS: [string, string][] = [["GB-ENG", "England"], ["GB-SCT", "Scotland"], ["GB-WLS", "Wales"], ["GB-NIR", "Northern Ireland"]];

const BLANK: PackManifest = {
  settings: { data_request_days: null, emergency_number: "", default_language: "", time_zone: "" },
  capabilities: {}, evidence: { legal: "PENDING", dpia: "PENDING", cyber: "PENDING", clinical: "PENDING" },
  validity: { expires_on: null },
};

/** Emergency wording per language (DEV-591). A language left out gets the app's English. */
function Wordings({ texts, onChange }: { texts: Record<string, string>; onChange: (texts: Record<string, string>) => void }) {
  const [code, setCode] = useState("");
  const wanted = code.trim().toLowerCase();
  return (
    <fieldset><legend>{t("plat.packs.emergencyWording")}</legend>
      <small>{t("plat.packs.emergencyWordingNote")}</small>
      {Object.entries(texts).map(([language, wording]) => (
        <div key={language}>
          <label>{t("plat.packs.wordingIn", { language })}
            <textarea rows={3} maxLength={600} lang={language} dir={directionOf(language)} value={wording}
              onChange={(e) => onChange({ ...texts, [language]: e.target.value })} />
          </label>
          <button type="button" className="btn ghost" onClick={() => onChange(Object.fromEntries(Object.entries(texts).filter(([k]) => k !== language)))}>
            {t("plat.packs.removeWording", { language })}
          </button>
        </div>
      ))}
      <label>{t("plat.packs.languageCode")}<input value={code} maxLength={3} placeholder="ar" onChange={(e) => setCode(e.target.value)} /></label>
      <button type="button" className="btn ghost" disabled={!/^[a-z]{2,3}$/.test(wanted) || wanted in texts}
        onClick={() => { onChange({ ...texts, [wanted]: "" }); setCode(""); }}>{t("plat.packs.addWording")}</button>
    </fieldset>
  );
}

/** Who else to call when the emergency number cannot be reached (DEV-606). */
function Alternatives({ list, onChange }: { list: { name: string; phone: string }[]; onChange: (list: { name: string; phone: string }[]) => void }) {
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const ready = name.trim().length >= 3 && /^\+?[0-9][0-9 -]{0,22}$/.test(phone.trim())
    && list.length < 5 && !list.some((x) => x.phone === phone.trim());
  return (
    <fieldset><legend>{t("plat.packs.alternatives")}</legend>
      <small>{t("plat.packs.alternativesNote")}</small>
      {list.map((one) => (
        <div key={one.phone} style={{ overflowWrap: "anywhere" }}>
          <bdi>{one.name}</bdi>: <bdi dir="ltr">{one.phone}</bdi>{" "}
          <button type="button" className="btn ghost" onClick={() => onChange(list.filter((x) => x.phone !== one.phone))}>
            {t("plat.packs.removeAlternative", { name: one.name })}
          </button>
        </div>
      ))}
      <label>{t("plat.packs.alternativeName")}<input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></label>
      <label>{t("plat.packs.alternativePhone")}<input type="tel" value={phone} maxLength={24} onChange={(e) => setPhone(e.target.value)} /></label>
      <button type="button" className="btn ghost" disabled={!ready}
        onClick={() => { onChange([...list, { name: name.trim(), phone: phone.trim() }]); setName(""); setPhone(""); }}>{t("plat.packs.addAlternative")}</button>
    </fieldset>
  );
}

function ManifestFields({ m, onChange }: { m: PackManifest; onChange: (m: PackManifest) => void }) {
  const set = (s: Partial<PackManifest["settings"]>) => onChange({ ...m, settings: { ...m.settings, ...s } });
  /** Country quiet hours (GHE-16 TC30): both times or none; leaving both empty removes them. */
  const setQuiet = (part: Partial<{ start: string; end: string }>) => {
    const next = { start: "", end: "", ...m.settings.quiet_hours, ...part };
    const { quiet_hours: _gone, ...rest } = m.settings;
    onChange({ ...m, settings: next.start || next.end ? { ...rest, quiet_hours: next } : rest });
  };
  /** The day a kind of evidence stops being good (GHE-04 AT-28); empty removes it. */
  const setUntil = (kind: string, day: string) => {
    const { [kind]: _gone, ...others } = m.validity.evidence_until ?? {};
    const evidence_until = day ? { ...others, [kind]: day } : others;
    const { evidence_until: _old, ...base } = m.validity;
    onChange({ ...m, validity: Object.keys(evidence_until).length ? { ...base, evidence_until } : base });
  };
  return (
    <>
      <label>{t("plat.packs.appliesTo")}
        <select value={m.settings.region ?? ""} onChange={(e) => {
          const { region: _gone, ...rest } = m.settings;
          onChange({ ...m, settings: e.target.value ? { ...rest, region: e.target.value } : rest });
        }}>
          <option value="">{t("plat.packs.wholeCountry")}</option>
          {REGIONS.map(([code, name]) => <option key={code} value={code}>{name}</option>)}
        </select>
        <small>{t("plat.packs.appliesToHelp")}</small>
      </label>
      <label>{t("plat.packs.cells")}
        <input value={(m.settings.cells ?? []).join(", ")} placeholder="UK-01" maxLength={200} onChange={(e) => {
          const { cells: _gone, ...rest } = m.settings;
          const cells = e.target.value.split(",").map((c) => c.trim()).filter(Boolean);
          onChange({ ...m, settings: cells.length ? { ...rest, cells } : rest });
        }} />
        <small>{t("plat.packs.cellsHelp")}</small>
      </label>
      <label>{t("plat.packs.daysAllowedToAnswer")}<input type="number" min={1} max={365} value={m.settings.data_request_days ?? ""} onChange={(e) => set({ data_request_days: e.target.value ? Number(e.target.value) : null })} />
      </label>
      <label>{t("plat.packs.minGroup")}<input type="number" min={2} max={1000} value={m.settings.min_group ?? ""} onChange={(e) => set({ min_group: e.target.value ? Number(e.target.value) : undefined })} />
        <small>{t("plat.packs.minGroupSub")}</small>
      </label>
      <label>{t("plat.packs.emergencyNumber")}<input value={m.settings.emergency_number} onChange={(e) => set({ emergency_number: e.target.value })} placeholder="112" /></label>
      <Alternatives list={m.settings.emergency_alternatives ?? []} onChange={(emergency_alternatives) => set({ emergency_alternatives })} />
      <label>{t("plat.packs.defaultLanguage")}<input value={m.settings.default_language} onChange={(e) => set({ default_language: e.target.value })} placeholder={t("plat.packs.enGb")} /></label>
      <label>{t("plat.packs.timeZone")}<input value={m.settings.time_zone} onChange={(e) => set({ time_zone: e.target.value })} placeholder={t("plat.packs.europeLondon")} /></label>
      <fieldset><legend>{t("plat.packs.quietLegend")}</legend>
        <label>{t("plat.packs.quietFrom")}<input type="time" value={m.settings.quiet_hours?.start ?? ""} onChange={(e) => setQuiet({ start: e.target.value })} /></label>
        <label>{t("plat.packs.quietTo")}<input type="time" value={m.settings.quiet_hours?.end ?? ""} onChange={(e) => setQuiet({ end: e.target.value })} /></label>
        <small>{t("plat.packs.quietHelp")}</small>
      </fieldset>
      <Wordings texts={m.settings.emergency_text ?? {}} onChange={(emergency_text) => set({ emergency_text })} />
      <fieldset><legend>{t("plat.packs.whatThePackSwitches")}</legend>
        {CAPABILITIES.map(([code, text]) => (
          <label key={code} className="check">
            <input type="checkbox" checked={!!m.capabilities[code]} onChange={(e) => onChange({ ...m, capabilities: { ...m.capabilities, [code]: e.target.checked } })} /> {text}
          </label>
        ))}
        <small>{t("plat.packs.resultsComingBackFrom")}</small>
      </fieldset>
      <fieldset><legend>{t("plat.packs.evidenceTheDocumentsThemselves")}</legend>
        {EVIDENCE.map(([code, text]) => (
          <label key={code}>{text}
            <select value={m.evidence[code] ?? "PENDING"} onChange={(e) => onChange({ ...m, evidence: { ...m.evidence, [code]: e.target.value } })}>
              {Object.entries(EVIDENCE_WORDS).map(([v, w]) => <option key={v} value={v}>{w}</option>)}
            </select>
            <input type="date" aria-label={t("plat.packs.goodUntilFor", { kind: text })} value={m.validity.evidence_until?.[code] ?? ""} onChange={(e) => setUntil(code, e.target.value)} />
          </label>
        ))}
      </fieldset>
      <label>{t("plat.packs.reviewAgainByRequired")}<input type="date" value={m.validity.expires_on ?? ""} onChange={(e) => onChange({ ...m, validity: { ...m.validity, expires_on: e.target.value || null } })} />
      </label>
    </>
  );
}

function PackOwner({ p, canChange, busy, onSet }: { p: PackRow; canChange: boolean; busy: boolean; onSet: (owner: string) => void }) {
  const [staff, setStaff] = useState<OnCallPerson[] | null>(null);
  const [choice, setChoice] = useState("");
  const drifted = p.status === "signed" && p.signature !== null && !p.signature.valid;
  return (
    <span className="sub">
      {p.owner ? t("plat.packs.ownerIs", { name: p.owner }) : <>{drifted ? <Pill kind="bad">{t("plat.packs.noOwnerDrift")}</Pill> : t("plat.packs.noOwner")}</>}
      {canChange && staff === null && <> <button className="btn ghost" disabled={busy} onClick={() => void getOnCallStaff().then(setStaff).catch(() => setStaff([]))}>{p.owner ? t("plat.packs.changeOwner") : t("plat.packs.nameOwner")}</button></>}
      {canChange && staff !== null && (
        <span className="form-row">
          <select aria-label={t("plat.packs.ownerOf", { pack_ref: p.pack_ref })} value={choice} onChange={(e) => setChoice(e.target.value)}>
            <option value="">{t("plat.packs.chooseOwner")}</option>
            {staff.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          <button className="btn" disabled={busy || !choice} onClick={() => onSet(choice)}>{t("plat.packs.saveOwner")}</button>
        </span>
      )}
    </span>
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
        <b>{p.country} · {p.pack_ref} (revision {p.revision}) <Pill kind={STATUS[p.status].kind}>{STATUS[p.status].text}</Pill>{p.expired && <> <Pill kind="bad">{t("plat.packs.reviewDatePassed")}</Pill></>}{p.days_left !== null && p.days_left >= 0 && p.days_left <= 30 && <> <Pill kind="warn">{t("plat.packs.reviewDueIn", { days: p.days_left })}</Pill></>}{p.signature && !p.signature.valid && <> <Pill kind="bad">{t("plat.packs.signatureDoesNotMatch")}</Pill></>}</b>
        <small>Written by {p.author}. Fingerprint {p.content_hash.slice(0, 12)}.{p.signature?.valid && t("plat.packs.signedWithKeyKey", { key_id: p.signature.key_id })}</small>
        <small>{p.manifest.settings.cells && p.manifest.settings.cells.length > 0 && <>{t("plat.packs.forCells", { cells: p.manifest.settings.cells.join(", ") })} </>}{p.manifest.settings.region && <>{t("plat.packs.onlyFor", { region: REGIONS.find(([c]) => c === p.manifest.settings.region)?.[1] ?? p.manifest.settings.region })} </>}Data requests: {p.manifest.settings.data_request_days ? `${p.manifest.settings.data_request_days} days` : t("plat.packs.noDeadlineSet")}. Emergency number: {p.manifest.settings.emergency_number || t("ops.services.noMap")}. Review by {p.manifest.validity.expires_on ?? t("ops.services.noMap")}.{p.manifest.validity.evidence_until && Object.keys(p.manifest.validity.evidence_until).length > 0 && <> {t("plat.packs.evidenceGoodUntil", { list: Object.entries(p.manifest.validity.evidence_until).map(([k, d]) => `${k} ${d}`).join(", ") })}</>}</small>
        <small>{t("plat.packs.wordingLanguages", { list: Object.keys(p.manifest.settings.emergency_text ?? {}).join(", ") || t("plat.packs.englishOnly") })}</small>
        {!!p.manifest.settings.emergency_alternatives?.length && <small style={{ overflowWrap: "anywhere" }}>{t("plat.packs.alternativeList", { list: p.manifest.settings.emergency_alternatives.map((x) => `${x.name} ${x.phone}`).join(", ") })}</small>}
        {p.missing.length > 0 && <small>{t("plat.packs.stillMissing", { list: p.missing.join(", ") })}</small>}
        {p.status !== "retired" && p.no_purpose.length > 0 && <small style={{ color: "var(--bad)" }}>{t("plat.packs.noPurpose", { list: p.no_purpose.map((c) => c.replace(/_/g, " ")).join(", ") })}</small>}
        {Object.keys(p.approvals).length > 0 && <small>{t("plat.packs.approvedBy", { list: Object.entries(p.approvals).map(([r, a]) => `${r} (${a.by})`).join(", ") })}</small>}
        {p.note && <small>{t("plat.packs.lastNote", { note: p.note })}</small>}
        {error && <small style={{ color: "var(--bad)" }} role="alert">{error}</small>}
        {["draft", "validated", "expert_review"].includes(p.status) && !preview && (
          <div><button className="btn ghost" disabled={busy} onClick={() => void look()}>{t("plat.packs.whatWouldSigningChange")}</button></div>
        )}
        {preview && (
          <div className="notice" role="status">
            <b>{t("plat.packs.ifThisPackWere")}</b> {t("plat.packs.nothingIsChangedBy")}<ul style={{ margin: "6px 0 0", paddingInlineStart: 18 }}>
              <li>{t("plat.packs.switchedOnFor", { country: preview.country, list: preview.would_enable.length ? preview.would_enable.map((c) => c.replace(/_/g, " ")).join(", ") : t("plat.packs.nothing") })}</li>
              <li>{t("plat.packs.newFor", { country: preview.country, list: preview.newly_enabled.length ? preview.newly_enabled.map((c) => c.replace(/_/g, " ")).join(", ") : t("plat.packs.nothingNewEverythingIt") })}</li>
              {preview.missing.length > 0 && <li>{t("plat.packs.stillNeeds", { list: preview.missing.join(", ") })}</li>}
              {(preview.conflicts?.length ?? 0) > 0 && <li><b>{t("plat.packs.conflicts", { list: (preview.conflicts ?? []).map((c) => c.replace(/_/g, " ")).join(", ") })}</b></li>}
              {preview.rehearsal && <li>{t("plat.packs.rehearsed", {
                customers: preview.rehearsal.customers,
                changed: preview.rehearsal.changed.length ? preview.rehearsal.changed.map((c) => c.replace(/_/g, " ")).join(", ") : t("plat.packs.nothing"),
              })} {preview.rehearsal.rolled_back ? t("plat.packs.rehearsalUndone") : t("plat.packs.rehearsalNotUndone")}</li>}
            </ul>
            <button className="btn ghost" onClick={() => setPreview(null)}>{t("notes.close")}</button>
          </div>
        )}
      </div>
      {draft && (
        <form className="add-form" onSubmit={(e) => { e.preventDefault(); void run("edit", { manifest: draft }); }}>
          <ManifestFields m={draft} onChange={setDraft} />
          <div><button className="btn" type="submit" disabled={busy}>{t("plat.packs.saveChanges")}</button> <button className="btn ghost" type="button" onClick={() => setDraft(null)}>{t("appts.cancel")}</button></div>
        </form>
      )}
      {(p.status === "signed" || p.status === "suspended") && <PackOwner p={p} canChange={reviewer} busy={busy} onSet={(owner) => void run("owner", { owner })} />}
      <div className="form-row">
        {canWrite && p.status === "draft" && !draft && <button className="btn ghost" disabled={busy} onClick={() => setDraft(p.manifest)}>{t("plat.packs.edit")}</button>}
        {canWrite && p.status === "draft" && <button className="btn ghost" disabled={busy || p.missing.length > 0} onClick={() => void run("validate")}>{t("plat.packs.markAsChecked")}</button>}
        {canWrite && p.status === "validated" && <button className="btn ghost" disabled={busy} onClick={() => void run("submit")}>{t("plat.packs.sendToTheReviewers")}</button>}
        {canWrite && p.status === "expert_review" && !p.approvals.legal && <button className="btn" disabled={busy || p.no_purpose.length > 0} onClick={() => void run("approve-legal")}>{t("plat.packs.approveLegal")}</button>}
        {canAttest && p.status === "expert_review" && !p.approvals.clinical && <button className="btn" disabled={busy || p.no_purpose.length > 0} onClick={() => void run("approve-clinical")}>{t("plat.packs.approveClinicalSafety")}</button>}
        {reviewer && ["validated", "expert_review", "signed"].includes(p.status) && (
          <>
            <input aria-label={t("plat.packs.reasonForPackRef", { pack_ref: p.pack_ref })} placeholder={t("plat.packs.reasonNeededToSend")} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
            {p.status !== "signed" && <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run("reject", { note })}>{t("plat.packs.sendBack")}</button>}
            {p.status === "signed" && <button className="btn ghost" disabled={busy || note.trim().length < 3} onClick={() => void run("suspend", { note })}>{t("part.team.suspend")}</button>}
          </>
        )}
        {reviewer && p.status === "signed" && p.signature && !p.signature.valid && <><span className="sub" role="status">{t("plat.packs.noLongerMatches")}</span><button className="btn" disabled={busy} onClick={() => void run("restore")}>{t("plat.packs.restoreApprovedVersion")}</button></>}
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
        <h1>{t("plat.packs.countryPacks")}</h1>
        <p>{t("plat.packs.theRecordedRulesFor")}</p>
        <p>{t("plat.packs.thisIsTheOne")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        {canWrite && (
          <Card title={t("plat.packs.startAPack")} sub={t("plat.packs.needsSupportRightsIt")}>
            <form className="add-form" onSubmit={(e) => void add(e)}>
              <label>{t("plat.packs.nameLowercaseWithDashes")}<input value={form.pack_ref} maxLength={64} onChange={(e) => setForm({ ...form, pack_ref: e.target.value })} placeholder={t("plat.packs.gbCareNavigation")} required /></label>
              <label>{t("plat.packs.countryCode2Letters")}<input value={form.country} maxLength={2} onChange={(e) => setForm({ ...form, country: e.target.value })} placeholder={t("plat.packs.gb")} required /></label>
              <ManifestFields m={manifest} onChange={setManifest} />
              <div><button className="btn" type="submit" disabled={busy}>{busy ? t("part.adding") : t("plat.packs.startThePack")}</button></div>
            </form>
          </Card>
        )}
        {market && (
          <Card title={t("plat.packs.inForceNowBy")}
            sub={market.enforced ? t("plat.packs.enforcedBookingMessagesAnd")
              : t("plat.packs.notEnforcedOnThis")}>
            {market.countries.length === 0 ? <div className="empty">{t("plat.packs.noCountryHasA")}</div> : market.countries.map((c) => (
              <div key={c.country} className="appt">
                <div className="info">
                  <b>{c.country} <Pill kind={c.on.length ? "ok" : "info"}>{c.on.length ? t("plat.packs.oncountSwitchedOn", { onCount: c.on.length }) : t("plat.packs.nothingInForce")}</Pill></b>
                  <small>{c.on.length ? c.on.map((x) => x.replace(/_/g, " ")).join(", ") : t("plat.packs.noSignedCurrentPack")} · {t(c.customers === 1 ? "plat.packs.customersOne" : "plat.packs.customersMany", { count: c.customers })}</small>
                </div>
              </div>
            ))}
          </Card>
        )}
        <Card title={t(rows?.length === 1 ? "plat.packs.countOne" : "plat.packs.countMany", { count: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0 ? <div className="empty">{t("plat.packs.noCountryPackYet")}</div>
            : rows.map((p) => <PackCard key={p.id} p={p} canWrite={canWrite} canAttest={canAttest} onDone={load} />)}
        </Card>
      </div>
    </>
  );
}
