import { useCallback, useEffect, useState } from "react";
import { formatWhen, t } from "./i18n";
import type { MessageKey } from "./locales/en";
import { Pill } from "./ui";

/** Where a reviewed result's follow-up is (GHE-13 T-57, DEV-862), as the request lists carry it. */
export interface HandoffSummary {
  id: string; state: "offered" | "accepted" | "declined" | "timed_out" | "cancelled";
  holder_name: string; to_name: string; decided_at: string | null; due_at: string; escalated: boolean;
}

export interface ResultHandoffRow {
  id: string; state: HandoffSummary["state"]; from_name?: string; holder_name?: string;
  note: string; decline_reason: string; offered_at: string; due_at: string; decided_at: string | null;
  escalated_at: string | null;
}

export interface ResultHandoffData {
  handoffs: ResultHandoffRow[]; reviewed: boolean; colleagues: { id: string; name: string }[];
}

const STATE: Record<HandoffSummary["state"], { text: MessageKey; kind: "ok" | "warn" | "info" | "bad" }> = {
  offered: { text: "sh.rh.offered", kind: "info" },
  accepted: { text: "sh.rh.accepted", kind: "ok" },
  declined: { text: "sh.rh.declined", kind: "warn" },
  timed_out: { text: "sh.rh.timedOut", kind: "bad" },
  cancelled: { text: "sh.rh.cancelled", kind: "info" },
};

/** One line on a reviewed result: whether its follow-up was handed on, and where it is now. */
export function HandoffPill({ h }: { h: HandoffSummary | null | undefined }) {
  if (!h) return null;
  const s = STATE[h.state];
  return <Pill kind={s.kind}>{t(s.text, { name: h.holder_name || h.to_name || t("sh.rh.aColleague") })}</Pill>;
}

/** Hand on the follow-up of a reviewed result to a named colleague, who accepts it (DEV-862).
 *  A doctor uses it on the result; the clinic administrator uses it from the work queue when nobody
 *  accepted in time. The app supplies the two server calls. */
export function ResultHandoffPanel({ load, offer, onDone }: {
  load: () => Promise<ResultHandoffData>;
  offer: (body: { to: string; fallback: string; note: string }) => Promise<unknown>;
  onDone?: () => void;
}) {
  const [data, setData] = useState<ResultHandoffData | null>(null);
  const [form, setForm] = useState({ to: "", fallback: "", note: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const refresh = useCallback(() => {
    load().then(setData).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, [load]);
  useEffect(refresh, [refresh]);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try { await offer(form); setForm({ to: "", fallback: "", note: "" }); refresh(); onDone?.(); }
    catch (err) {
      const fields = (err as { fields?: string[] }).fields ?? [];
      setError(fields.includes("handoff") ? t("sh.rh.alreadyOpen")
        : fields.includes("state") ? t("sh.rh.notReviewed")
        : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }

  if (!data) return error ? <div className="error" role="alert">{error}</div> : <p>{t("common.loading")}</p>;
  const open = data.handoffs.find((h) => h.state === "offered" || h.state === "accepted");
  return (
    <div role="region" aria-label={t("sh.rh.title")}>
      {data.handoffs.map((h) => (
        <p key={h.id} style={{ margin: "4px 0" }}>
          <Pill kind={STATE[h.state].kind}>{t(STATE[h.state].text, { name: h.holder_name || t("sh.rh.aColleague") })}</Pill>{" "}
          <small>{t("sh.rh.line", { from: h.from_name || t("sh.rh.aColleague"), when: formatWhen(h.offered_at), note: h.note })}</small>
          {h.state === "offered" && <small>{" "}{t("sh.rh.acceptBy", { when: formatWhen(h.due_at) })}</small>}
          {h.decline_reason && h.state !== "offered" && <small>{" "}{t("sh.rh.reason", { reason: h.decline_reason })}</small>}
          {h.escalated_at && <small>{" "}{t("sh.rh.toAdmin")}</small>}
        </p>
      ))}
      {!open && data.reviewed && (
        <form className="add-form" onSubmit={(e) => void send(e)}>
          <label>{t("sh.rh.to")}
            <select value={form.to} required onChange={(e) => setForm({ ...form, to: e.target.value })}>
              <option value="">{t("sh.rh.choose")}</option>
              {data.colleagues.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
          <label>{t("sh.rh.fallback")}
            <select value={form.fallback} onChange={(e) => setForm({ ...form, fallback: e.target.value })}>
              <option value="">{t("sh.rh.noFallback")}</option>
              {data.colleagues.filter((c) => c.id !== form.to).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
          <label>{t("sh.rh.note")}
            <input value={form.note} required minLength={3} maxLength={300} placeholder={t("sh.rh.notePh")}
              onChange={(e) => setForm({ ...form, note: e.target.value })} />
          </label>
          <button className="btn" type="submit" disabled={busy || !form.to || form.note.trim().length < 3}>{t("sh.rh.handOn")}</button>
          <small style={{ display: "block", marginTop: 4 }}>{t("sh.rh.explain")}</small>
        </form>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}
