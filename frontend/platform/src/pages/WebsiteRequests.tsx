import { useCallback, useEffect, useState } from "react";
import { listInquiries, stepInquiry, type Inquiry, type InquiryStatus, type InquiryStep } from "../api";
import { Card, Pill } from "../ui";

import { formatWhen, t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
// Website requests (DEV-451, screen DEV-476): demo and partnership requests from the public
// website's form. Support reads them, contacts the person, and closes or reopens each one with an
// optional note. Opening the list is recorded; requests are deleted after the keep period.

const FILTERS: { id: InquiryStatus | ""; label: MessageKey }[] = [
  { id: "new", label: "plat.inquiries.new" },
  { id: "contacted", label: "plat.inquiries.contacted" },
  { id: "closed", label: "plat.inquiries.closed" },
  { id: "", label: "plat.inquiries.all" },
];

// What each state may do next, and the words on its button.
const NEXT: Record<InquiryStatus, { step: InquiryStep; label: MessageKey }[]> = {
  new: [{ step: "contacted", label: "plat.inquiries.markContacted" }, { step: "close", label: "plat.inquiries.close" }],
  contacted: [{ step: "close", label: "plat.inquiries.close" }],
  closed: [{ step: "reopen", label: "plat.inquiries.reopen" }],
};

const PILL = { new: "warn", contacted: "info", closed: "ok" } as const;

export function WebsiteRequests() {
  const [status, setStatus] = useState<InquiryStatus | "">("new");
  const [rows, setRows] = useState<Inquiry[] | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try { setRows(await listInquiries(status || undefined)); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [status]);
  useEffect(() => { void load(); }, [load]);

  async function act(id: string, step: InquiryStep) {
    setBusy(true); setError("");
    try {
      await stepInquiry(id, step, notes[id] ?? "");
      setNotes((n) => { const { [id]: _done, ...rest } = n; return rest; });
      await load();
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.inquiries.title")}</h1>
        <p>{t("plat.inquiries.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("plat.inquiries.show")}>
          <label>{t("plat.inquiries.status")}<select value={status} onChange={(e) => setStatus(e.target.value as InquiryStatus | "")}>
            {FILTERS.map((f) => <option key={f.id} value={f.id}>{t(f.label)}</option>)}
          </select></label>
        </Card>
        {rows !== null && (
          <Card title={t(rows.length === 1 ? "plat.inquiries.countOne" : "plat.inquiries.countMany", { count: rows.length })}>
            {rows.length === 0 && <div className="empty">{t("plat.inquiries.none")}</div>}
            {rows.map((r) => (
              <div key={r.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
                <div className="info">
                  <b>{r.organization} <Pill kind={PILL[r.status]}>{t(`plat.inquiries.${r.status}` as MessageKey)}</Pill>{" "}
                    <Pill kind="info">{r.topic === "partner" ? t("plat.inquiries.topicPartner") : t("plat.inquiries.topicDemo")}</Pill></b>
                  <small>
                    {r.name} · <a href={`mailto:${r.email}`}>{r.email}</a>{r.phone && <> · {r.phone}</>}
                    {" · "}{r.kind.replace("_", " ")}{r.city && <> · {r.city}</>}
                    {" · "}{t("plat.inquiries.received", { when: formatWhen(r.received_at) })}
                  </small>
                  {r.message && <p style={{ margin: "6px 0", whiteSpace: "pre-wrap" }}>{r.message}</p>}
                  {r.note && <small>{t("plat.inquiries.noteShown", { note: r.note })}{r.handled_at && <> ({formatWhen(r.handled_at)})</>}</small>}
                </div>
                <div className="form-row">
                  <input className="field" maxLength={300} placeholder={t("plat.inquiries.notePlaceholder")}
                    aria-label={t("plat.inquiries.notePlaceholder")}
                    value={notes[r.id] ?? ""} onChange={(e) => setNotes((n) => ({ ...n, [r.id]: e.target.value }))} />
                  {NEXT[r.status].map((n) => (
                    <button key={n.step} className="btn" disabled={busy} onClick={() => void act(r.id, n.step)}>{t(n.label)}</button>
                  ))}
                </div>
              </div>
            ))}
          </Card>
        )}
      </div>
    </>
  );
}
