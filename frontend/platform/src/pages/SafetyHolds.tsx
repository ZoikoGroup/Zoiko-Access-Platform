import { useCallback, useEffect, useState } from "react";
import { clearSafetyHold, getSafetyHolds, type SafetyHold } from "../api";
import { Card } from "../ui";

import { t } from "@shared/i18n";

/** Services a clinic withdrew for safety (GHE-18 C-10, DEV-643). Nothing brings one back until the
 *  clinical safety officer clears it here, saying what they checked; the clinic then lists it again
 *  through review and publishing. Service and reason only, never a patient. */
export function SafetyHolds() {
  const [rows, setRows] = useState<SafetyHold[] | null>(null);
  const [canClear, setCanClear] = useState(false);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const load = useCallback(async () => {
    setError("");
    try { const got = await getSafetyHolds(); setRows(got.holds); setCanClear(got.can_clear); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function clear(h: SafetyHold) {
    setBusy(h.id); setError(""); setDone("");
    try {
      await clearSafetyHold(h.customer.id, h.id, notes[h.id] ?? "");
      setDone(t("plat.safetyHolds.cleared", { name: h.name }));
      await load();
    } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
    finally { setBusy(""); }
  }
  return (
    <Card title={t("plat.safetyHolds.title")}>
      <p>{t("plat.safetyHolds.intro")}</p>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="notice" role="status">{done}</div>}
      {rows && rows.length === 0 && <p>{t("plat.safetyHolds.none")}</p>}
      {(rows ?? []).map((h) => (
        <div key={h.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
          <div className="info">
            <b>{h.name}</b>
            <small>{h.customer.name}{h.clinic ? ` · ${h.clinic}` : ""} · {t("plat.safetyHolds.since", { when: h.held_at.slice(0, 16).replace("T", " ") })}</small>
            <small>{t("plat.safetyHolds.reason", { reason: h.reason })}</small>
          </div>
          {canClear ? (
            <form className="form-row" onSubmit={(e) => { e.preventDefault(); void clear(h); }}>
              <label>{t("plat.safetyHolds.whatChecked")}
                <input value={notes[h.id] ?? ""} maxLength={300} onChange={(e) => setNotes({ ...notes, [h.id]: e.target.value })} />
              </label>
              <button className="btn" type="submit" disabled={busy === h.id || (notes[h.id] ?? "").trim().length < 5}>{t("plat.safetyHolds.clear")}</button>
            </form>
          ) : <small>{t("plat.safetyHolds.onlyCso")}</small>}
        </div>
      ))}
      <div style={{ marginTop: 8 }}><button className="btn ghost" onClick={() => void load()}>{t("plat.app.refresh")}</button></div>
    </Card>
  );
}
