import { useCallback, useEffect, useState } from "react";
import { codeMapStep, getCodeMaps, getUnits, unitStep, type CodeMapping, type UnitRule } from "../api";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
type PillKind = "ok" | "warn" | "bad" | "info";
const STATE: Record<CodeMapping["state"], { text: string; kind: PillKind }> = translated({
  unmapped: { text: "plat.codeMaps.needsReview", kind: "warn" },
  proposed: { text: "plat.codeMaps.matchProposed", kind: "info" },
  approved: { text: "claims.approved", kind: "ok" },
  rejected: { text: "plat.codeMaps.rejected", kind: "bad" },
});
const REASONS: [string, string][] = translated([
  ["no_equivalent", "plat.codeMaps.noSnomedCtEquivalent"], ["wrong_match", "plat.codeMaps.theProposedMatchIs"], ["other", "part.claim.rOther"],
]);

function Row({ m, me, canPropose, canDecide, onDone }: { m: CodeMapping; me: string; canPropose: boolean; canDecide: boolean; onDone: (released?: number) => Promise<void> }) {
  const [target, setTarget] = useState("");
  const [reason, setReason] = useState("no_equivalent");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function act(step: "propose" | "approve" | "reject") {
    setBusy(true); setError("");
    try { const res = await codeMapStep(m.id, step, step === "propose" ? { target_code: target.trim() } : step === "reject" ? { reason } : {}); await onDone(res.released); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? t("plat.codeMaps.thatIsNotA") : code === "POLICY_DENIED" ? t("plat.codeMaps.someoneElseMustDecide") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const s = STATE[m.state];
  const mine = m.proposed_by === me;
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{m.source_code} {m.source_display && `(${m.source_display})`} <Pill kind={s.kind}>{s.text}</Pill></b>
        <small>{t(m.seen_count === 1 ? "plat.codeMaps.seenOne" : "plat.codeMaps.seenMany", { system: m.source_system, count: m.seen_count })}{m.target_code ? t("plat.codeMaps.snomedCode", { code: m.target_code }) : ""}{m.proposed_by_name ? t("plat.codeMaps.proposedByProposedBy", { proposed_by_name: m.proposed_by_name }) : ""}{m.decided_by_name ? t("plat.codeMaps.decidedByDecidedBy", { decided_by_name: m.decided_by_name }) : ""}</small>
        {m.reject_reason && <small>Reason: {m.reject_reason.replace(/_/g, " ")}</small>}
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {canPropose && (m.state === "unmapped" || m.state === "rejected") && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <input className="field" aria-label={t("plat.codeMaps.snomedCtConceptFor", { source_code: m.source_code })} placeholder={t("plat.codeMaps.snomedCtConceptId")} value={target} onChange={(e) => setTarget(e.target.value)} />
          <button className="btn" disabled={busy || target.trim().length < 6} onClick={() => void act("propose")}>{t("plat.codeMaps.proposeThisMatch")}</button>
        </div>
      )}
      {canDecide && (m.state === "proposed" || m.state === "unmapped") && !mine && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          {m.state === "proposed" && <button className="btn" disabled={busy} onClick={() => void act("approve")}>{t("part.claim.approve")}</button>}
          <select aria-label={t("plat.codeMaps.reasonForRejectingSource", { source_code: m.source_code })} value={reason} onChange={(e) => setReason(e.target.value)}>
            {REASONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <button className="btn ghost" disabled={busy} onClick={() => void act("reject")}>{t("plat.codeMaps.reject")}</button>
        </div>
      )}
      {canDecide && mine && m.state === "proposed" && <small>{t("plat.codeMaps.youProposedThisAnother")}</small>}
    </div>
  );
}

const UNIT_REASONS: [string, string][] = translated([
  ["no_equivalent", "plat.units.cannotConvert"], ["wrong_match", "plat.units.wrongFactor"], ["other", "part.claim.rOther"],
]);

/** One unit a lab sent for a test (DEV-622): support proposes the unit the test is filed in and the
 * factor; a different person, the clinical safety officer, approves. Until then values in it are held. */
function UnitRow({ u, me, canPropose, canDecide, onDone }: { u: UnitRule; me: string; canPropose: boolean; canDecide: boolean; onDone: (released?: number) => Promise<void> }) {
  const [target, setTarget] = useState(u.unit);
  const [factor, setFactor] = useState("1");
  const [reason, setReason] = useState("no_equivalent");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function act(step: "propose" | "approve" | "reject") {
    setBusy(true); setError("");
    try { const res = await unitStep(u.id, step, step === "propose" ? { target_unit: target.trim(), factor: factor.trim() } : step === "reject" ? { reason } : {}); await onDone(res.released); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? t("plat.units.notValid") : code === "POLICY_DENIED" ? t("plat.codeMaps.someoneElseMustDecide") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const s = STATE[u.state];
  const mine = u.proposed_by === me;
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{t("plat.units.title", { unit: u.unit, code: u.concept_code })} <Pill kind={s.kind}>{s.text}</Pill></b>
        <small>{t(u.seen_count === 1 ? "plat.units.seenOne" : "plat.units.seenMany", { count: u.seen_count })}{u.target_unit ? t("plat.units.filedIn", { target: u.target_unit, factor: u.factor ?? "" }) : ""}{u.proposed_by_name ? t("plat.codeMaps.proposedByProposedBy", { proposed_by_name: u.proposed_by_name }) : ""}{u.decided_by_name ? t("plat.codeMaps.decidedByDecidedBy", { decided_by_name: u.decided_by_name }) : ""}</small>
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {canPropose && (u.state === "unmapped" || u.state === "rejected") && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <input className="field" aria-label={t("plat.units.targetFor", { unit: u.unit })} placeholder={t("plat.units.target")} value={target} onChange={(e) => setTarget(e.target.value)} />
          <input className="field" inputMode="decimal" aria-label={t("plat.units.factorFor", { unit: u.unit })} placeholder={t("plat.units.factor")} value={factor} onChange={(e) => setFactor(e.target.value)} />
          <button className="btn" disabled={busy || !target.trim() || !factor.trim()} onClick={() => void act("propose")}>{t("plat.codeMaps.proposeThisMatch")}</button>
        </div>
      )}
      {canDecide && (u.state === "proposed" || u.state === "unmapped") && !mine && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          {u.state === "proposed" && <button className="btn" disabled={busy} onClick={() => void act("approve")}>{t("part.claim.approve")}</button>}
          <select aria-label={t("plat.units.reasonFor", { unit: u.unit })} value={reason} onChange={(e) => setReason(e.target.value)}>
            {UNIT_REASONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <button className="btn ghost" disabled={busy} onClick={() => void act("reject")}>{t("plat.codeMaps.reject")}</button>
        </div>
      )}
      {canDecide && mine && u.state === "proposed" && <small>{t("plat.codeMaps.youProposedThisAnother")}</small>}
    </div>
  );
}

/** Partners' local codes and their SNOMED CT match (DEV-322). Regional support proposes; a
 * different person, the clinical safety officer, approves. Until then the code is never guessed. */
export function CodeMaps() {
  const [data, setData] = useState<{ mappings: CodeMapping[]; me: string; can_propose: boolean; can_decide: boolean } | null>(null);
  const [units, setUnits] = useState<{ units: UnitRule[]; me: string; can_propose: boolean; can_decide: boolean } | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const load = useCallback(async (released?: number) => {
    try {
      const [maps, unitList] = await Promise.all([getCodeMaps(), getUnits()]);
      setData(maps); setUnits(unitList); setError("");
      if (released && released > 0) {
        setDone(released === 1 ? t("plat.codeMaps.releasedOne") : t("plat.codeMaps.releasedMany", { n: released }));
      }
    }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const waiting = (data?.mappings ?? []).filter((m) => m.state === "unmapped" || m.state === "proposed").length;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.codeMaps.codeMapping")}</h1>
        <p>{t("plat.codeMaps.lead")} {waiting > 0 ? t("plat.codeMaps.waiting", { n: waiting }) : ""}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <div className="grid">
        <Card title={`Codes (${data?.mappings.length ?? 0})`}>
          {data === null ? <div className="empty">{t("common.loading")}</div> : data.mappings.length === 0
            ? <div className="empty">{t("plat.codeMaps.noLocalCodesHave")}</div>
            : data.mappings.map((m) => <Row key={m.id} m={m} me={data.me} canPropose={data.can_propose} canDecide={data.can_decide} onDone={load} />)}
        </Card>
        <Card title={t("plat.units.cardTitle", { n: units?.units.length ?? 0 })}>
          <p style={{ marginTop: 0 }}><small>{t("plat.units.lead")}</small></p>
          {units === null ? <div className="empty">{t("common.loading")}</div> : units.units.length === 0
            ? <div className="empty">{t("plat.units.none")}</div>
            : units.units.map((u) => <UnitRow key={u.id} u={u} me={units.me} canPropose={units.can_propose} canDecide={units.can_decide} onDone={load} />)}
        </Card>
      </div>
    </>
  );
}
