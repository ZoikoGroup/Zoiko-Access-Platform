import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { approveFamily, familyStep, listFamilyRequests, rejectFamily, type Staff } from "../api";
import type { FamilyRequest } from "../types";
import { Card, Pill } from "../ui";
import { NoStaff } from "./Appointments";

// Where a request or link stands (GHE-06's relationship-grant statuses).
const STATUS: Record<string, { textKey: MessageKey; kind: "ok" | "warn" | "info" | "bad" }> = {
  proposed: { textKey: "ops.family.statusProposed", kind: "warn" },
  proof_required: { textKey: "ops.family.statusProofRequired", kind: "info" },
  approval_pending: { textKey: "ops.family.statusApprovalPending", kind: "info" },
  active: { textKey: "ops.family.statusActive", kind: "ok" },
  suspended: { textKey: "ops.family.statusSuspended", kind: "bad" },
  expired: { textKey: "ops.family.statusExpired", kind: "bad" },
};

const RELATIONSHIP: Record<string, MessageKey> = {
  parent: "ops.family.relParent", guardian: "ops.family.relGuardian", caregiver: "ops.family.relCaregiver",
  lpa_attorney: "ops.family.relLpa", court_deputy: "ops.family.relDeputy",
};
// An adult's attorney or deputy (DEV-352): this document only, checked by one of you, approved by another.
const ADULT_PROOF: Record<string, string> = { lpa_attorney: "lpa_health_welfare", court_deputy: "court_order" };
// What a guardian can be allowed to do. Medical records stay closed; consultation notes are a
// separate part, read only while the child is under 16 (DEV-324).
const SCOPES: [string, MessageKey][] = [
  ["appointments", "ops.family.scopeAppts"],
  ["messages", "ops.family.scopeMessages"],
  ["referrals", "ops.family.scopeReferrals"],
  ["insurance", "ops.family.scopeInsurance"],
  ["notes", "ops.family.scopeNotes"],
];

const PROOF_KINDS: [string, MessageKey][] = [
  ["birth_record", "ops.family.proofBirth"], ["adoption_record", "ops.family.proofAdoption"], ["court_order", "ops.family.proofCourt"],
  ["power_of_attorney", "ops.family.proofPoa"], ["carer_registration", "ops.family.proofCarer"],
  ["lpa_health_welfare", "ops.family.proofLpa"],
  ["patient_written_consent", "ops.family.proofConsent"], ["other_document", "ops.family.proofOther"],
];

function Request({ r, onDone }: { r: FamilyRequest; onDone: () => Promise<void> }) {
  const [checked, setChecked] = useState(false);
  const [until, setUntil] = useState("");
  const [scopes, setScopes] = useState<string[]>(["appointments"]);   // the minimum to start with
  const [proofKind, setProofKind] = useState("");
  const [proofRef, setProofRef] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  const adultProofKey = PROOF_KINDS.find(([v]) => v === ADULT_PROOF[r.relationship])?.[1];
  // AT-15: for a child only the documents that fit the relationship are offered.
  const offered = r.child_proof ? PROOF_KINDS.filter(([v]) => r.child_proof?.includes(v)) : PROOF_KINDS;

  return (
    <div className="appt">
      <div className="info">
        <b>{r.name || t("ops.family.unnamed")} <Pill kind={STATUS[r.status]?.kind ?? "info"}>{STATUS[r.status] ? t(STATUS[r.status].textKey) : r.status}</Pill></b>
        <small>{t("ops.family.bornAskedBy", {
          birth: r.birth_date || t("ops.family.unknown"),
          who: r.requested_by_name ?? r.requested_by,
          rel: RELATIONSHIP[r.relationship] ? t(RELATIONSHIP[r.relationship]) : r.relationship,
        })}</small>
        {ADULT_PROOF[r.relationship] && <small><b>{t("ops.family.anAdultPrefix")}</b>{t("ops.family.anAdultBody", { proof: adultProofKey ? t(adultProofKey) : "" })}</small>}
        {r.child_proof && <small><b>{t("ops.family.aChildPrefix")}</b>{t("ops.family.aChildBody", { proof: offered.map(([, key]) => t(key)).join(", ") })}</small>}
        <small>{t("ops.family.askedOn", { date: r.requested_at.slice(0, 10) })}</small>
        <label style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 6 }}>
          <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
          {t("ops.family.checkedBox")}
        </label>
        <label style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 6 }}>
          {t("ops.family.whatProof")}
          <select value={proofKind} onChange={(e) => setProofKind(e.target.value)}>
            <option value="">{t("ops.family.choose")}</option>
            {offered.map(([v, key]) => <option key={v} value={v}>{t(key)}</option>)}
          </select>
        </label>
        <label style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 6 }}>
          {t("ops.family.whereKept")}
          <input value={proofRef} maxLength={64} onChange={(e) => setProofRef(e.target.value)} placeholder={t("ops.family.refPlaceholder")} />
        </label>
        <fieldset style={{ border: "none", padding: 0, margin: "8px 0 0" }}>
          <legend><small>{t("ops.family.whatMayDo")}</small></legend>
          {SCOPES.map(([code, key]) => (
            <label key={code} style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <input type="checkbox" checked={scopes.includes(code)}
                onChange={(e) => setScopes(e.target.checked ? [...scopes, code] : scopes.filter((s) => s !== code))} />
              {t(key)}
            </label>
          ))}
        </fieldset>
        <label style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 6 }}>
          {t("ops.family.allowUntil")}
          <input type="date" value={until} onChange={(e) => setUntil(e.target.value)}
            style={{ padding: "6px 8px", border: "1px solid var(--line)", borderRadius: 8, background: "var(--bg)" }} />
        </label>
        {error && <small style={{ color: "var(--bad)" }}>{error}</small>}
      </div>
      <span>
        {r.status === "proposed" && <><button className="btn ghost" disabled={busy} onClick={() => void run(() => familyStep(r.id, "proof-needed"))}>{t("ops.family.askForProof")}</button>{" "}</>}
        {(r.status === "proposed" || r.status === "proof_required") && <><button className="btn ghost" disabled={busy} onClick={() => void run(() => familyStep(r.id, "proof-received"))}>{t("ops.family.proofReceived")}</button>{" "}</>}
        <button className="btn" disabled={busy || !checked || scopes.length === 0 || !proofKind || proofRef.length < 4} onClick={() => void run(() => approveFamily(r.id, until, scopes, proofKind, proofRef))}>{t("ops.settings.approve")}</button>{" "}
        <button className="btn ghost" disabled={busy} onClick={() => void run(() => rejectFamily(r.id))}>{t("ops.family.reject")}</button>
      </span>
    </div>
  );
}

function Approved({ r, onDone }: { r: FamilyRequest; onDone: () => Promise<void> }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); setReason(""); await onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  const kindKey = PROOF_KINDS.find(([v]) => v === r.proof_kind)?.[1];
  return (
    <div className="appt">
      <div className="info">
        <b>{r.name || t("ops.family.unnamed")} <Pill kind={STATUS[r.status]?.kind ?? "info"}>{STATUS[r.status] ? t(STATUS[r.status].textKey) : r.status}</Pill></b>
        <small>{t("ops.family.actsForThem", { who: r.requested_by_name ?? r.requested_by, scopes: (r.scopes ?? []).join(", ") })}</small>
        {r.proof_kind && <small>{t("ops.family.proofSeen", { kind: kindKey ? t(kindKey) : r.proof_kind, ref: r.proof_ref ? ` (${r.proof_ref})` : "" })}</small>}
        {r.review_reason === "age_of_majority" && (
          <small>{t("ops.family.comeOfAge")}</small>
        )}
        {error && <small style={{ color: "var(--bad)" }}>{error}</small>}
      </div>
      {r.status === "active" && (
        <span>
          <input aria-label={t("ops.family.reasonPauseAria", { name: r.name })} placeholder={t("ops.family.reasonPausePlaceholder")} value={reason} maxLength={200}
            onChange={(e) => setReason(e.target.value)} />{" "}
          <button className="btn ghost" disabled={busy || reason.trim().length < 3} onClick={() => void run(() => familyStep(r.id, "suspend", reason))}>{t("ops.family.pause")}</button>
        </span>
      )}
      {r.status === "suspended" && !r.review_reason && <button className="btn" disabled={busy} onClick={() => void run(() => familyStep(r.id, "resume"))}>{t("ops.family.resume")}</button>}
      {(r.status === "active" || r.status === "expired") && ADULT_PROOF[r.relationship] && (
        <button className="btn ghost" disabled={busy} title={t("ops.family.yearlyReviewTitle")}
          onClick={() => void run(() => familyStep(r.id, "review"))}>{t("ops.family.yearlyReview", { due: r.valid_until ? t("ops.family.dueSuffix", { date: r.valid_until.slice(0, 10) }) : "" })}</button>
      )}
    </div>
  );
}

/** Guardians waiting for approval. The clinic checks documents at the desk, then ticks the box and approves. */
export function FamilyRequests({ staff }: { staff: Staff | null }) {
  const [rows, setRows] = useState<FamilyRequest[] | null>(null);
  const [approved, setApproved] = useState<FamilyRequest[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!staff) return;
    try { const d = await listFamilyRequests(); setRows(d.requests); setApproved(d.approved); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.family.couldNotLoad")); }
  }, [staff]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);

  if (!staff) return <NoStaff />;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.family")}</h1>
        <p>{t("ops.family.lead")}</p>
      </div></div>
      {error && <div className="error">{error}</div>}
      <div className="grid">
        <Card title={t("ops.waitlist.waitingTitle", { count: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
            ? <div className="empty">{t("ops.family.noWaiting")}</div>
            : rows.map((r) => <Request key={r.id} r={r} onDone={load} />)}
        </Card>
        <Card title={t(approved.length === 1 ? "ops.family.approvedOne" : "ops.family.approvedMany", { count: approved.length })}
          sub={t("ops.family.approvedSub")}>
          {approved.length === 0 ? <div className="empty">{t("ops.family.noApproved")}</div>
            : approved.map((r) => <Approved key={r.id} r={r} onDone={load} />)}
        </Card>
      </div>
    </>
  );
}
