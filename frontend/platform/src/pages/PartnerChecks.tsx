import { useCallback, useEffect, useState } from "react";
import { ApiError, getPartnerChecks, recordPartnerCheck, type PartnerCheckName, type PartnerCheckRow } from "../api";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
const NAMES: { id: PartnerCheckName; label: string; hint: string }[] = translated([
  { id: "identity", label: "part.key.identity", hint: "plat.partnerChecks.whoIsThisPartner" },
  { id: "legal", label: "plat.partnerChecks.signedContract", hint: "plat.partnerChecks.isTheContractSigned" },
  { id: "security", label: "plat.partnerChecks.securityQuestionnaire", hint: "plat.partnerChecks.didTheyCompleteZoiko" },
  { id: "sandbox_test", label: "plat.partnerChecks.passedSandboxTest", hint: "plat.partnerChecks.didTheirSystemPass" },
  { id: "independent_test", label: "plat.partnerChecks.independentTest", hint: "plat.partnerChecks.independentHint" },
  { id: "dpia", label: "plat.partnerChecks.dpia", hint: "plat.partnerChecks.dpiaHint" },
  { id: "licence", label: "plat.partnerChecks.localLicence", hint: "plat.partnerChecks.haveYouSeenTheir" },
]);

function friendly(e: unknown): string {
  const code = e instanceof ApiError ? e.code : "";
  return code === "VALIDATION_FAILED" ? t("plat.partnerChecks.writeANoteOf")
    : code === "CONFLICT_VERSION" ? t("plat.partnerChecks.thatPartnerAlreadyHas")
    : e instanceof ApiError && e.fields?.includes("independent") ? t("plat.partnerChecks.notSamePerson")
    : code === "POLICY_DENIED" ? t("plat.partnerChecks.yourAccountMayNot")
    : code === "NOT_FOUND" ? t("plat.partnerChecks.thatPartnerNoLonger")
    : e instanceof Error ? e.message : t("common.didNotWork");
}

function PartnerBlock({ row, canWrite, onDone }: { row: PartnerCheckRow; canWrite: boolean; onDone: () => Promise<void> }) {
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  async function save(check: PartnerCheckName) {
    setBusy(check); setError("");
    try { await recordPartnerCheck(row.customer_ref, row.public_id, check, notes[check] ?? ""); setNotes((all) => ({ ...all, [check]: "" })); await onDone(); }
    catch (e) { setError(friendly(e)); }
    finally { setBusy(""); }
  }
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{row.label} <small>for {row.customer_name}</small></b>
        <small>Key {row.key_id}. May send: {row.allowed_types.join(" ")}.</small>
        {error && <small style={{ color: "var(--bad)" }} role="alert">{error}</small>}
      </div>
      {NAMES.filter((n) => n.id in row.checks).map((n) => (
        <div key={n.id} className="form-row" style={{ alignItems: "center" }}>
          <span style={{ minWidth: 80 }}><b>{n.label}</b> {row.checks[n.id] ? <Pill kind="ok">{t("plat.partnerChecks.recorded")}</Pill> : <Pill kind="warn">{t("appts.waiting")}</Pill>}</span>
          {!row.checks[n.id] && canWrite && (
            <>
              <input aria-label={t("plat.partnerChecks.labelCheckNoteFor", { label: n.label, label2: row.label })} placeholder={n.hint} maxLength={300}
                value={notes[n.id] ?? ""} onChange={(ev) => { const v = ev.target.value; setNotes((all) => ({ ...all, [n.id]: v })); }} />
              <button className="btn ghost" disabled={busy !== ""} onClick={() => void save(n.id)}>Record {n.label.toLowerCase()} check</button>
            </>
          )}
        </div>
      ))}
    </div>
  );
}

/** Partners added by a customer wait here until a support person records all three checks. */
export function PartnerChecks({ canWrite }: { canWrite: boolean }) {
  const [rows, setRows] = useState<PartnerCheckRow[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setRows(await getPartnerChecks()); setError(""); }
    catch (e) { setError(friendly(e)); setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  return (
    <Card title={t("plat.partnerChecks.partnerChecks")}
      sub={t("plat.partnerChecks.aCustomerSNew")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
        ? <div className="empty">{t("plat.partnerChecks.noPartnerIsWaiting")}</div>
        : rows.map((r) => <PartnerBlock key={`${r.customer_ref}/${r.public_id}`} row={r} canWrite={canWrite} onDone={load} />)}
    </Card>
  );
}
