import { useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { advanceAiPermit, getAiPermits, proposeAiPermit, signAiPermit, type AiPermit } from "../api";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill } from "../ui";

// What each state may move to next (the documents' path; anything else is refused by the server too).
const NEXT: Record<string, string[]> = {
  PROPOSED: ["QUALIFICATION"], QUALIFICATION: ["DESIGN_CONTROL"], DESIGN_CONTROL: ["VALIDATION"],
  VALIDATION: ["SANDBOX"], SANDBOX: ["SHADOW"], SHADOW: ["RELEASE_REVIEW"],
  RELEASE_REVIEW: ["AUTHORIZED"], AUTHORIZED: ["SUSPENDED", "CHANGE_REVIEW"],
  SUSPENDED: ["CORRECTIVE_ACTION"], CORRECTIVE_ACTION: ["REVALIDATION"],
  REVALIDATION: ["RELEASE_REVIEW"], CHANGE_REVIEW: ["VALIDATION", "AUTHORIZED"], RETIRED: [],
};
const WORDS: Record<string, MessageKey> = {
  PROPOSED: "ops.ai.wProposed", QUALIFICATION: "ops.ai.wQualification", DESIGN_CONTROL: "ops.ai.wDesignControl",
  VALIDATION: "ops.ai.wValidation", SANDBOX: "ops.ai.wSandbox", SHADOW: "ops.ai.wShadow",
  RELEASE_REVIEW: "ops.ai.wReleaseReview", AUTHORIZED: "ops.ai.wAuthorized", SUSPENDED: "ops.ai.wSuspended",
  CHANGE_REVIEW: "ops.ai.wChangeReview", CORRECTIVE_ACTION: "ops.ai.wCorrectiveAction",
  REVALIDATION: "ops.ai.wRevalidation", RETIRED: "ops.ai.wRetired",
};
const NEEDS_REASON = new Set(["SUSPENDED", "CHANGE_REVIEW", "RETIRED"]);
const LANES: [string, MessageKey][] = [
  ["A", "ops.ai.laneA"], ["B", "ops.ai.laneB"], ["C", "ops.ai.laneC"],
  ["D", "ops.ai.laneD"], ["E", "ops.ai.laneE"],
];
const LEVELS: [string, MessageKey][] = [
  ["A0", "ops.ai.levelA0"], ["A1", "ops.ai.levelA1"], ["A2", "ops.ai.levelA2"],
  ["A3", "ops.ai.levelA3"],
];
const kind = (s: string) => (s === "AUTHORIZED" ? "ok" : s === "SUSPENDED" || s === "RETIRED" ? "bad" : "info") as "ok" | "bad" | "info";
const word = (s: string) => (WORDS[s] ? t(WORDS[s]) : s);

export function AiPermits() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getAiPermits, 15_000, version);
  return <Gate result={result}>{(d) => <View me={d.me} rows={d.permits} onChanged={() => setVersion((v) => v + 1)} />}</Gate>;
}

function View({ me, rows, onChanged }: { me: string; rows: AiPermit[]; onChanged: () => void }) {
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [form, setForm] = useState({ feature_id: "", purpose: "", lane: "A", level: "A1", model: "", prompt: "", tools: "", clinical_owner: "" });
  const [why, setWhy] = useState<Record<string, string>>({});
  const [days, setDays] = useState<Record<string, string>>({});

  async function run(key: string, work: () => Promise<unknown>, success: string) {
    setBusy(key); setError(""); setNote("");
    try { await work(); setNote(success); onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  return (
    <>
      <div className="hero"><div>
        <h1>AI permits</h1>
        <p>AI is switched off. A feature can run only while it holds an authorized permit, and a permit needs two
          other people to sign it off first. Nothing here turns anything on by itself, and no patient text is ever
          stored: only fingerprints. Only administrators see this page. Any lane except admin assist is clinical AI: where
          country packs are enforced it can be authorized, tried in shadow or run only if your country's pack switches clinical AI on.</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
      <div className="grid">
        <Card title={t("ops.ai.proposeTitle")} sub={t("ops.ai.proposeSub")}>
          <div className="form-row" style={{ flexWrap: "wrap", gap: 8 }}>
            <input aria-label={t("ops.ai.featureId")} placeholder={t("ops.ai.featureIdPlaceholder")} value={form.feature_id} onChange={set("feature_id")} />
            <input aria-label={t("ops.ai.purpose")} placeholder={t("ops.ai.purposePlaceholder")} value={form.purpose} onChange={set("purpose")} />
            <select aria-label={t("ops.ai.lane")} value={form.lane} onChange={set("lane")}>{LANES.map(([v, key]) => <option key={v} value={v}>{t(key)}</option>)}</select>
            <select aria-label={t("ops.ai.level")} value={form.level} onChange={set("level")}>{LEVELS.map(([v, key]) => <option key={v} value={v}>{t(key)}</option>)}</select>
            <input aria-label={t("ops.ai.modelPlaceholder")} placeholder={t("ops.ai.modelPlaceholder")} value={form.model} onChange={set("model")} />
            <input aria-label={t("ops.ai.prompt")} placeholder={t("ops.ai.promptPlaceholder")} value={form.prompt} onChange={set("prompt")} />
            <input aria-label={t("ops.ai.tools")} placeholder={t("ops.ai.toolsPlaceholder")} value={form.tools} onChange={set("tools")} />
            <input aria-label={t("ops.ai.clinicalOwner")} placeholder={t("ops.ai.clinicalOwnerPlaceholder")} value={form.clinical_owner} onChange={set("clinical_owner")} />
            <button className="btn" disabled={busy === "new" || !form.feature_id || !form.purpose || !form.model || !form.prompt}
              onClick={() => void run("new", () => proposeAiPermit(form), t("ops.ai.proposedDone"))}>{t("ops.retention.propose")}</button>
          </div>
        </Card>
        <Card title={t("ops.ai.permitsTitle", { count: rows.length })}>
          {rows.length === 0 ? <div className="empty">{t("ops.ai.noPermits")}</div> : rows.map((p) => (
            <div key={p.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
              <div className="info">
                <b>{p.feature_id} <Pill kind={kind(p.state)}>{word(p.state)}</Pill></b>
                <small>{t("ops.ai.metaLine", { purpose: p.purpose, lane: p.lane, level: p.level })}</small>
                {p.allowed_tools.length > 0 && <small>{t("ops.ai.mayUse", { tools: p.allowed_tools.join(", ") })}</small>}
                {p.expiry && <small>{t("ops.ai.validUntil", { date: new Date(p.expiry).toLocaleDateString() })}</small>}
                {p.steps.length > 0 && <small>{t("ops.ai.historyLine", { steps: p.steps.map((s) => `${word(s.to)}${s.reason ? ` (${s.reason})` : ""}`).join(" > ") })}</small>}
              </div>
              {(p.state === "RELEASE_REVIEW" || p.state === "CHANGE_REVIEW") && (
                // CHANGE_REVIEW: sign and authorize = the change is approved as NOT material; "Move to Validation" = material.
                <div className="form-row">
                  <span>{t("ops.ai.signedCount", { count: p.signers.length })}</span>
                  <button className="btn ghost" disabled={busy === p.id || p.created_by === me || p.signers.includes(me)}
                    onClick={() => void run(p.id, () => signAiPermit(p.id), t("ops.ai.signedDone"))}>
                    {p.created_by === me ? t("ops.ai.youProposedSign") : p.signers.includes(me) ? t("ops.ai.youSigned") : t("ops.ai.signOff")}
                  </button>
                  <input aria-label={t("ops.ai.daysValidAria", { feature: p.feature_id })} placeholder={t("ops.ai.daysValidPlaceholder")} value={days[p.id] ?? ""}
                    onChange={(e) => setDays({ ...days, [p.id]: e.target.value })} style={{ width: 150 }} />
                  <button className="btn" disabled={busy === p.id || p.signers.length < 2 || !days[p.id]}
                    onClick={() => void run(p.id, () => advanceAiPermit(p.id, "AUTHORIZED", "", Number(days[p.id])), t("ops.ai.authorizedDone"))}>{t("ops.ai.authorize")}</button>
                </div>
              )}
              {(NEXT[p.state] ?? []).filter((nextState) => nextState !== "AUTHORIZED").map((to) => (
                <div key={to} className="form-row">
                  {NEEDS_REASON.has(to) && (
                    <input aria-label={t("ops.ai.reasonMoveAria", { feature: p.feature_id, state: word(to) })} placeholder={t("ops.providers.reasonRequiredPlaceholder")} value={why[p.id] ?? ""}
                      onChange={(e) => setWhy({ ...why, [p.id]: e.target.value })} />
                  )}
                  <button className="btn ghost" disabled={busy === p.id || (NEEDS_REASON.has(to) && !(why[p.id] ?? "").trim())}
                    onClick={() => void run(p.id, () => advanceAiPermit(p.id, to, why[p.id] ?? ""), t("ops.ai.movedTo", { state: word(to) }))}>
                    {t("ops.ai.moveTo", { state: word(to) })}
                  </button>
                </div>
              ))}
              {p.state !== "RETIRED" && (
                <div className="form-row">
                  <input aria-label={t("ops.ai.reasonRetireAria", { feature: p.feature_id })} placeholder={t("ops.ai.reasonRetirePlaceholder")} value={why[`r${p.id}`] ?? ""}
                    onChange={(e) => setWhy({ ...why, [`r${p.id}`]: e.target.value })} />
                  <button className="btn ghost" disabled={busy === p.id || !(why[`r${p.id}`] ?? "").trim()}
                    onClick={() => void run(p.id, () => advanceAiPermit(p.id, "RETIRED", why[`r${p.id}`]), t("ops.ai.retiredDone"))}>{t("ops.ai.retireBtn")}</button>
                </div>
              )}
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
