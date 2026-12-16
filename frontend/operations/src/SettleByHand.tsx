import { useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

export const CHECKED_BY: Record<string, MessageKey> = {
  phone: "ops.settle.phone", email: "ops.settle.email",
  partner_portal: "ops.settle.portal", partner_document: "ops.settle.document",
};

// Label above its field, so both fit a narrow screen.
const FIELD = { display: "flex", flexDirection: "column", gap: 4, flex: "1 1 200px", minWidth: 0, textAlign: "start" } as const;
const FULL = { width: "100%", minWidth: 0 } as const;

export function checkedText(s: { checked_by: string; reference: string } | null | undefined): string {
  if (!s) return "";
  return t("ops.settle.checked", { how: CHECKED_BY[s.checked_by] ? t(CHECKED_BY[s.checked_by]) : s.checked_by, reference: s.reference });
}

/** A person's own record of how a partner operation ended (GHE-13 T-63): nothing is settled without
 *  saying how it was checked and the partner's reference. */
export function SettleByHand({ label, busy, onSettle, onCancel }: {
  label: string; busy: boolean; onCancel: () => void;
  onSettle: (outcome: "confirmed" | "rejected", checkedBy: string, reference: string) => void;
}) {
  const [how, setHow] = useState("");
  const [reference, setReference] = useState("");
  const ready = how !== "" && /^[A-Za-z0-9][A-Za-z0-9 ./#_-]{2,35}$/.test(reference.trim());
  return (
    <div className="notice" role="group" aria-label={t("ops.exc.settleLabel", { label })}>
      {t("ops.exc.settleWarning")}
      <div className="form-row">
        <label style={FIELD}>{t("ops.settle.how")}
          <select style={FULL} value={how} onChange={(e) => setHow(e.target.value)}>
            <option value="">{t("ops.settle.choose")}</option>
            {Object.entries(CHECKED_BY).map(([key, name]) => <option key={key} value={key}>{t(name)}</option>)}
          </select>
        </label>
        <label style={FIELD}>{t("ops.settle.reference")}
          <input style={FULL} value={reference} maxLength={36} onChange={(e) => setReference(e.target.value)} />
        </label>
      </div>
      <div className="form-row">
        <button className="btn" disabled={busy || !ready} onClick={() => onSettle("confirmed", how, reference.trim())}>{t("ops.exc.recordConfirmed")}</button>
        <button className="btn" disabled={busy || !ready} onClick={() => onSettle("rejected", how, reference.trim())}>{t("ops.exc.recordRefused")}</button>
        <button className="btn ghost" onClick={onCancel}>{t("ops.exc.cancel")}</button>
      </div>
    </div>
  );
}
