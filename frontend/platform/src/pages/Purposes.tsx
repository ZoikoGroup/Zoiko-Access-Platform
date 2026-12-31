import { useCallback, useEffect, useState } from "react";
import { addCareOperator, addManufacturer, ApiError, getCareOperators, getManufacturers, getClaimHistory, getPurposes, proposePurpose, purposeStep, retireCareOperator, retireManufacturer, type CareOperatorRow, type ManufacturerRow, type PurposeRow } from "../api";
import { Card, Pill } from "../ui";
import type { ClaimVersion } from "../api";

function ClaimHistory({ capability }: { capability: string }) {
  const [open, setOpen] = useState(false);
  const [versions, setVersions] = useState<ClaimVersion[] | null>(null);
  const [failed, setFailed] = useState(false);
  async function toggle() {
    if (open) { setOpen(false); return; }
    setOpen(true); setFailed(false);
    try { setVersions((await getClaimHistory(capability)).versions); } catch { setFailed(true); }
  }
  return (
    <span className="sub">
      <button className="btn ghost" aria-expanded={open} onClick={() => void toggle()}>{open ? t("plat.purposes.claimsHide") : t("plat.purposes.claimsShow")}</button>
      {open && (failed ? <span className="error" role="alert">{t("plat.purposes.claimsFailed")}</span> : versions === null ? t("common.loading") : (
        <ol aria-label={t("plat.purposes.claimsFor", { capability })} style={{ margin: "6px 0 0", paddingLeft: 18 }}>
          {versions.map((v) => (
            <li key={v.public_id} style={{ overflowWrap: "anywhere" }}>
              <b>{t("plat.purposes.claimVersion", { version: v.version })}</b> {v.marketing_claim ? `“${v.marketing_claim}”` : t("plat.purposes.claimNone")}
              {v.changed && <> <Pill kind="warn">{t("plat.purposes.claimChanged")}</Pill></>}
              <small style={{ display: "block" }}>{v.trail.map((e) => `${e.what.replace("_", " ")} ${new Date(e.at).toLocaleDateString()}${e.by ? ` · ${e.by}` : ""}`).join(" → ")}</small>
            </li>
          ))}
        </ol>
      ))}
    </span>
  );
}

import { t, translated } from "@shared/i18n";
const CLASS = translated({
  administrative: "plat.purposes.administrativeBookingMessagesPaperwork",
  clinical_support: "plat.purposes.clinicalSupportInformsA",
  regulated: "plat.purposes.regulatedMayBeA",
} as const);
const STATUS = translated({
  draft: { text: "ops.ai.wProposed", kind: "warn" }, approved: { text: "claims.approved", kind: "ok" },
  superseded: { text: "plat.purposes.replaced", kind: "info" }, retired: { text: "claims.withdrawn", kind: "bad" },
} as const);

const ROLES = ["R01", "R02", "R03", "R04", "R05", "R06", "R09", "R13"] as const;
const roleName = (code: string) => t(`plat.purposes.role.${code as (typeof ROLES)[number]}`);

function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "VALIDATION_FAILED" ? t("plat.purposes.checkTheFormA")
    : code === "POLICY_DENIED" ? t("plat.purposes.youCannotDoThat")
    : code === "CONFLICT_VERSION" ? t("plat.purposes.thatStatementHasAlready")
    : e instanceof Error ? e.message : t("common.didNotWork");
}

/** What each capability is for. A capability with no approved statement cannot go live in a release. */
export function Purposes({ canPropose, canDecide }: { canPropose: boolean; canDecide: boolean }) {
  const [rows, setRows] = useState<PurposeRow[] | null>(null);
  const [caps, setCaps] = useState<string[]>([]);
  const [makers, setMakers] = useState<ManufacturerRow[]>([]);
  const [maker, setMaker] = useState("");
  const [operators, setOperators] = useState<CareOperatorRow[]>([]);
  const [operator, setOperator] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ capability: "", statement: "", classification: "", intended_users: "", legal_manufacturer: "", rto: "", allowed_roles: [] as string[], specialties: "", min_age: "", max_age: "", marketing_claim: "", care_operator_required: false, care_operator: "", excluded_conditions: [] as string[] });
  const [conditions, setConditions] = useState<Record<string, string>>({});
  const [reason, setReason] = useState<{ id: string; value: string } | null>(null);

  const load = useCallback(async () => {
    try { const r = await getPurposes(); setRows(r.purposes); setCaps(r.capabilities); setConditions(r.conditions ?? {}); setMakers((await getManufacturers()).manufacturers); setOperators((await getCareOperators()).care_operators); setError(""); }
    catch (e) { setError(friendly(e)); setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function run(work: () => Promise<unknown>, success: string, after?: () => void) {
    setBusy(true); setError(""); setDone("");
    try { await work(); setDone(success); after?.(); await load(); }
    catch (e) { setError(friendly(e)); }
    finally { setBusy(false); }
  }

  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.purposes.intendedPurposes")}</h1>
        <p>{t("plat.purposes.aWrittenStatementOf")}</p>
      </div></div>
      <div className="grid">
        {canPropose && (
          <Card title={t("plat.purposes.proposeAStatement")}>
            <form className="profile-form" onSubmit={(e) => { e.preventDefault(); void run(() => proposePurpose({ ...form, rto_minutes: form.rto ? Number(form.rto) : null, allowed_specialties: form.specialties.split(",").map((s) => s.trim()).filter(Boolean), min_age: form.min_age === "" ? null : Number(form.min_age), max_age: form.max_age === "" ? null : Number(form.max_age) }), t("plat.purposes.proposedASafetyOfficer"), () => setForm({ ...form, statement: "", allowed_roles: [], specialties: "", min_age: "", max_age: "", marketing_claim: "", care_operator_required: false, care_operator: "", excluded_conditions: [] })); }}>
              <label>{t("plat.purposes.capability")}<select value={form.capability} onChange={(e) => setForm({ ...form, capability: e.target.value })} required>
                  <option value="">{t("plat.purposes.chooseOne")}</option>{caps.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              </label>
              <label>{t("plat.purposes.class")}<select value={form.classification} onChange={(e) => setForm({ ...form, classification: e.target.value })} required>
                  <option value="">{t("plat.purposes.chooseOne")}</option>
                  {(Object.keys(CLASS) as (keyof typeof CLASS)[]).map((k) => <option key={k} value={k}>{CLASS[k]}</option>)}
                </select>
              </label>
              <label>{t("plat.purposes.whatItIsFor")}<textarea rows={3} maxLength={500} value={form.statement} onChange={(e) => setForm({ ...form, statement: e.target.value })} required />
              </label>
              <label>{t("plat.purposes.whoUsesIt")}<input maxLength={200} value={form.intended_users} onChange={(e) => setForm({ ...form, intended_users: e.target.value })} required /></label>
              <fieldset style={{ minWidth: 0 }}><legend>{t("plat.purposes.onlyThese")}</legend>
                {ROLES.map((code) => <label key={code} style={{ display: "flex", flexDirection: "row", gap: 8, alignItems: "center" }}><input type="checkbox" style={{ width: "auto" }} checked={form.allowed_roles.includes(code)} onChange={(e) => setForm({ ...form, allowed_roles: e.target.checked ? [...form.allowed_roles, code] : form.allowed_roles.filter((r) => r !== code) })} />{roleName(code)}</label>)}
              </fieldset>
              <label>{t("plat.purposes.specialties")}<input maxLength={400} value={form.specialties} aria-describedby="spec-hint" onChange={(e) => setForm({ ...form, specialties: e.target.value })} /><small id="spec-hint">{t("plat.purposes.specialtiesHint")}</small></label>
              <label>{t("plat.purposes.minAge")}<input type="number" min={0} max={120} value={form.min_age} aria-describedby="age-hint" onChange={(e) => setForm({ ...form, min_age: e.target.value })} /></label>
              <label>{t("plat.purposes.maxAge")}<input type="number" min={0} max={120} value={form.max_age} aria-describedby="age-hint" onChange={(e) => setForm({ ...form, max_age: e.target.value })} /><small id="age-hint">{t("plat.purposes.ageHint")}</small></label>
              <fieldset style={{ minWidth: 0 }} aria-describedby="cond-hint"><legend>{t("plat.purposes.notForConditions")}</legend>
                {Object.entries(conditions).map(([code, label]) => <label key={code} style={{ display: "flex", flexDirection: "row", gap: 8, alignItems: "center" }}><input type="checkbox" style={{ width: "auto" }} checked={form.excluded_conditions.includes(code)} onChange={(e) => setForm({ ...form, excluded_conditions: e.target.checked ? [...form.excluded_conditions, code] : form.excluded_conditions.filter((c) => c !== code) })} />{label}</label>)}
                <small id="cond-hint" className="sub">{t("plat.purposes.notForConditionsHint")}</small>
              </fieldset>
              <label>{t("plat.purposes.legalManufacturerNeededTo")}<input list="makers" maxLength={120} value={form.legal_manufacturer} onChange={(e) => setForm({ ...form, legal_manufacturer: e.target.value })} /></label>
              <label>{t("plat.purposes.marketingClaim")}<input maxLength={300} value={form.marketing_claim} aria-describedby="claim-hint" onChange={(e) => setForm({ ...form, marketing_claim: e.target.value })} /><small id="claim-hint" className="sub">{t("plat.purposes.marketingClaimHint")}</small></label>
              <label style={{ display: "flex", flexDirection: "row", gap: 8, alignItems: "center" }}><input type="checkbox" style={{ width: "auto" }} checked={form.care_operator_required} onChange={(e) => setForm({ ...form, care_operator_required: e.target.checked })} />{t("plat.purposes.careOperatorRequired")}</label>
              {form.care_operator_required && <label>{t("plat.purposes.careOperatorName")}<input list="operators" maxLength={120} value={form.care_operator} onChange={(e) => setForm({ ...form, care_operator: e.target.value })} required /></label>}
              <label>{t("plat.purposes.rto")}<input type="number" min={1} max={10080} value={form.rto} required={form.classification === "clinical_support" || form.classification === "regulated"} onChange={(e) => setForm({ ...form, rto: e.target.value })} /></label>
              <div><button className="btn" type="submit" disabled={busy}>{t("plat.egress.propose")}</button></div>
            </form>
          </Card>
        )}
        <Card title={t("plat.purposes.manufacturers")}>
          <p className="sub">{t("plat.purposes.manufacturersIntro")}</p>
          <datalist id="makers">{makers.filter((m) => m.status === "active").map((m) => <option key={m.public_id} value={m.name} />)}</datalist>
          {makers.length === 0 ? <div className="empty">{t("plat.purposes.noManufacturers")}</div> : makers.map((m) => (
            <div key={m.public_id} className="appt"><div className="info">
              <b>{m.name} {m.status === "retired" && <Pill kind="bad">{t("plat.purposes.takenOff")}</Pill>}</b>
              {canDecide && m.status === "active" && <span className="form-row"><button className="btn ghost" disabled={busy} aria-label={t("plat.purposes.retireManufacturer", { name: m.name })} onClick={() => void run(() => retireManufacturer(m.public_id), t("plat.purposes.manufacturerRetired"))}>{t("plat.purposes.takeOff")}</button></span>}
            </div></div>
          ))}
          {canDecide && (
            <form className="profile-form" onSubmit={(e) => { e.preventDefault(); void run(() => addManufacturer(maker), t("plat.purposes.manufacturerAdded"), () => setMaker("")); }}>
              <label>{t("plat.purposes.manufacturerName")}<input maxLength={120} value={maker} onChange={(e) => setMaker(e.target.value)} required /></label>
              <div><button className="btn" type="submit" disabled={busy || maker.trim().length < 2}>{t("plat.purposes.addManufacturer")}</button></div>
            </form>
          )}
        </Card>
        <Card title={t("plat.purposes.careOperators")}>
          <p className="sub">{t("plat.purposes.careOperatorsIntro")}</p>
          <datalist id="operators">{operators.filter((o) => o.status === "active").map((o) => <option key={o.public_id} value={o.name} />)}</datalist>
          {operators.length === 0 ? <div className="empty">{t("plat.purposes.noCareOperators")}</div> : operators.map((o) => (
            <div key={o.public_id} className="appt"><div className="info">
              <b>{o.name} {o.status === "retired" && <Pill kind="bad">{t("plat.purposes.takenOff")}</Pill>}</b>
              {canDecide && o.status === "active" && <span className="form-row"><button className="btn ghost" disabled={busy} aria-label={t("plat.purposes.retireCareOperator", { name: o.name })} onClick={() => void run(() => retireCareOperator(o.public_id), t("plat.purposes.careOperatorRetired"))}>{t("plat.purposes.takeOff")}</button></span>}
            </div></div>
          ))}
          {canDecide && (
            <form className="profile-form" onSubmit={(e) => { e.preventDefault(); void run(() => addCareOperator(operator), t("plat.purposes.careOperatorAdded"), () => setOperator("")); }}>
              <label>{t("plat.purposes.careOperatorName")}<input maxLength={120} value={operator} onChange={(e) => setOperator(e.target.value)} required /></label>
              <div><button className="btn" type="submit" disabled={busy || operator.trim().length < 2}>{t("plat.purposes.addCareOperator")}</button></div>
            </form>
          )}
        </Card>
        <Card title={t("plat.purposes.statements")}>
          {error && <div className="error" role="alert">{error}</div>}
          {done && <div className="success" role="status">{done}</div>}
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0 ? <div className="empty">{t("plat.purposes.nothingProposedYetUntil")}</div> : rows.map((r) => (
            <div key={r.public_id} className="appt"><div className="info">
              <b>{r.capability} <small>version {r.version}</small> <Pill kind={STATUS[r.status].kind}>{STATUS[r.status].text}</Pill> <Pill kind={r.classification === "regulated" ? "bad" : "info"}>{r.classification.replace("_", " ")}</Pill>{r.reclassifies && <> <Pill kind="warn">{t("plat.purposes.changesTheClass")}</Pill></>}</b>
              <span style={{ whiteSpace: "pre-wrap" }}>{r.statement}</span>
              {r.status === "draft" && r.reclassifies && <span className="sub">This changes what the capability is classed as or claims, so two different safety officers must review it. Reviews so far: {r.reviews} of {r.reviews_needed}.</span>}
              <span className="sub">For {r.intended_users}.{r.allowed_roles?.length ? t("plat.purposes.limitedTo", { roles: r.allowed_roles.map(roleName).join(", ") }) : ""}{r.allowed_specialties?.length ? t("plat.purposes.specialtiesNeeded", { names: r.allowed_specialties.join(", ") }) : ""}{r.min_age != null || r.max_age != null ? t("plat.purposes.ages", { range: r.min_age != null && r.max_age != null ? `${r.min_age} to ${r.max_age}` : r.min_age != null ? `${r.min_age} and over` : `up to ${r.max_age}` }) : ""}{r.excluded_conditions?.length ? t("plat.purposes.notForShown", { names: r.excluded_conditions.map((c) => conditions[c] ?? c).join(", ") }) : ""}{r.legal_manufacturer ? t("plat.purposes.legalManufacturerLegalManufacturer", { legal_manufacturer: r.legal_manufacturer }) : ""}{r.marketing_claim ? t("plat.purposes.marketingClaimShown", { claim: r.marketing_claim }) : ""}{r.care_operator_required ? t("plat.purposes.careOperatorShown", { name: r.care_operator ?? "" }) : ""}{r.note ? t("plat.purposes.withdrawnNote", { note: r.note }) : ""}{r.rto_minutes ? t("plat.purposes.rtoShown", { minutes: r.rto_minutes }) : ""}</span>
              <ClaimHistory capability={r.capability} />
              {canDecide && (r.status === "draft" || r.status === "approved") && (reason?.id === r.public_id ? (
                <span className="form-row">
                  <input aria-label={t("plat.purposes.whyWithdrawCapabilityVersion", { capability: r.capability, version: r.version })} placeholder={t("plat.purposes.why3To300")} maxLength={300} value={reason.value} onChange={(e) => setReason({ id: r.public_id, value: e.target.value })} />
                  <button className="btn" disabled={busy || reason.value.trim().length < 3} onClick={() => void run(() => purposeStep(r.public_id, "retire", reason.value), t("plat.purposes.withdrawn"), () => setReason(null))}>{t("plat.purposes.withdrawIt")}</button>
                  <button className="btn ghost" onClick={() => setReason(null)}>{t("appts.cancel")}</button>
                </span>
              ) : (
                <span className="form-row">
                  {r.status === "draft" && <button className="btn" disabled={busy} onClick={() => void run(() => purposeStep(r.public_id, "approve"), t("plat.purposes.approved"))}>{r.reclassifies ? t("plat.purposes.review") : t("part.claim.approve")} {r.capability} version {r.version}</button>}
                  <button className="btn ghost" onClick={() => setReason({ id: r.public_id, value: "" })}>{t("plat.purposes.withdraw")}</button>
                </span>
              ))}
            </div></div>
          ))}
        </Card>
      </div>
    </>
  );
}
