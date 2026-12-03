import { useState } from "react";
import { t } from "@shared/i18n";
import type { ListFilter } from "./api";

export interface Choice { key: "status" | "state" | "person" | "patient" | "payer" | "identity" | "login"; label: string; any: string; options: { value: string; label: string }[] }

/**
 * The search row above a list: a search box and a date range (where the list has them), a few
 * drop-downs, and a download of everything that matches. Nothing is asked of the server until Search is pressed, so typing never
 * fires a request per letter.
 */
const FIELD = { display: "grid", gap: 4, minWidth: 0, alignContent: "end" } as const;   // label above field
const FULL = { width: "100%", minWidth: 0 } as const;

export function FilterBar({ label, searchLabel, searchMax, dates = true, choices, applied, onSearch, onDownload, downloading }: {
  label: string; searchLabel?: string; searchMax?: number; dates?: boolean; choices: Choice[]; applied: ListFilter;
  onSearch: (f: ListFilter) => void; onDownload: () => void; downloading: boolean;
}) {
  const [draft, setDraft] = useState<ListFilter>(applied);
  const set = (key: keyof ListFilter, value: string) => setDraft((cur) => ({ ...cur, [key]: value }));
  const active = Object.values(applied).some(Boolean) || Object.values(draft).some(Boolean);
  return (
    <form className="form-row" role="search" aria-label={label} style={{ marginBottom: 12, display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 200px), 1fr))", gap: 10 }}
      onSubmit={(e) => { e.preventDefault(); onSearch(draft); }}>
      {searchLabel && (
        <label style={FIELD}>{searchLabel}
          <input style={FULL} value={draft.q ?? ""} maxLength={searchMax} onChange={(e) => set("q", e.target.value)} />
        </label>
      )}
      {choices.map((c) => (
        <label key={c.key} style={FIELD}>{c.label}
          <select style={FULL} value={draft[c.key] ?? ""} onChange={(e) => set(c.key, e.target.value)}>
            <option value="">{c.any}</option>
            {c.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
      ))}
      {dates && <label style={FIELD}>{t("ops.find.from")}<input style={FULL} type="date" value={draft.since ?? ""} onChange={(e) => set("since", e.target.value)} /></label>}
      {dates && <label style={FIELD}>{t("ops.find.to")}<input style={FULL} type="date" value={draft.until ?? ""} onChange={(e) => set("until", e.target.value)} /></label>}
      <div style={{ gridColumn: "1 / -1", display: "flex", flexWrap: "wrap", gap: 8 }}>
      <button className="btn" type="submit">{t("ops.find.search")}</button>
      {active && <button className="btn ghost" type="button" onClick={() => { setDraft({}); onSearch({}); }}>{t("ops.find.clear")}</button>}
      <button className="btn ghost" type="button" disabled={downloading} onClick={onDownload}>
        {downloading ? t("ops.find.downloading") : t("ops.find.download")}
      </button>
      </div>
    </form>
  );
}
