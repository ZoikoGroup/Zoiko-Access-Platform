import { useState } from "react";
import { t, formatWhen } from "./i18n";
import type { MessageKey } from "./locales/en";

/** One step of a claim or a partner request. Who did it is a side, never a person's name. */
export interface Step { what: string; side: string; at: string }

const WHAT: Record<string, MessageKey> = {
  sent: "sh.steps.sent", accept: "sh.steps.accepted", decline: "sh.steps.declined", start: "sh.steps.started",
  deliver: "sh.steps.delivered", correct: "sh.steps.corrected", review: "sh.steps.reviewed",
  followup_accepted: "sh.steps.followup",
  cancel: "sh.steps.cancelled", approve: "sh.steps.approved", pay: "sh.steps.paid", withdraw: "sh.steps.withdrawn",
  consent_granted: "sh.steps.agreed", consent_agree: "sh.steps.agreed",
  consent_declined: "sh.steps.saidNo", consent_decline: "sh.steps.saidNo",
  consent_withdrawn: "sh.steps.tookBack", consent_withdraw: "sh.steps.tookBack",
  on_hold: "sh.steps.onHold", released: "sh.steps.offHold", hold_escalated: "sh.steps.holdEscalated",
  identity_erased: "sh.steps.erased",
};
const SIDE: Record<string, MessageKey> = {
  clinic: "sh.steps.sideClinic", partner: "sh.steps.sidePartner", payer: "sh.steps.sidePayer", patient: "sh.steps.sidePatient", platform: "sh.steps.sideZoiko",
};

/** A button that shows every step of one record, oldest first. Loaded when asked for. */
export function StepHistory({ label, load }: { label: string; load: () => Promise<Step[]> }) {
  const [steps, setSteps] = useState<Step[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function toggle() {
    if (steps !== null) { setSteps(null); return; }
    setBusy(true); setError("");
    try { setSteps(await load()); }
    catch (e) { setError(e instanceof Error ? e.message : t("sh.bhist.couldNotLoad")); }
    finally { setBusy(false); }
  }
  return (
    <div className={steps === null ? "step-history" : "step-history open"}>
      <button type="button" className="btn ghost" aria-expanded={steps !== null} disabled={busy} onClick={() => void toggle()}>
        {steps === null ? t("sh.steps.show") : t("sh.steps.hide")}<span className="sr-only"> {t("sh.of", { label })}</span>
      </button>
      {error && <div className="error" role="alert">{error}</div>}
      {steps !== null && (steps.length === 0 ? <p>{t("sh.steps.none")}</p> : (
        <ol>
          {steps.map((s, i) => (
            <li key={`${s.at}-${i}`}>
              {WHAT[s.what] ? t(WHAT[s.what]) : s.what.replace(/_/g, " ")}
              <small> · {t("sh.steps.by", { side: SIDE[s.side] ? t(SIDE[s.side]) : s.side })} · {formatWhen(s.at)}</small>
            </li>
          ))}
        </ol>
      ))}
    </div>
  );
}
