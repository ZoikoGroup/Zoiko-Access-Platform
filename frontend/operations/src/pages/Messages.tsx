import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import { assistMessage, type AssistSuggestion, closeMessageThread, downloadMessageEvidence, draftMessageReply, EVIDENCE_REASONS, type EvidenceReason, getMessageThread, getPatients, listMessageThreadsPage, replyMessageThread, type ListFilter, type Staff, downloadMessageAttachment } from "../api";
import { FilterBar } from "../FilterBar";
import { allRows, saveCsv } from "../listCsv";
import { AttachPicker, AttachmentLinks, toPayloads } from "@shared/Attachments";
import type { MessageThread, PatientRow, ThreadView } from "../types";
import { Card, Patient, Pill } from "../ui";
import { NoStaff } from "./Appointments";

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

/** GHE-16 TC53 (DEV-822): the clinic administrator takes a conversation out as evidence, only
 *  with a reason from the list. The server checks the role and records every download. */
function Evidence({ id }: { id: string }) {
  const [reason, setReason] = useState<EvidenceReason | "">("");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState("");
  const [error, setError] = useState("");
  async function go() {
    if (!reason) return;
    setBusy(true); setError(""); setSaid("");
    try { await downloadMessageEvidence(id, reason); setSaid(t("ops.messages.evidenceSaved")); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <details style={{ marginTop: 12 }}>
      <summary>{t("ops.messages.evidenceTitle")}</summary>
      <div className="row" style={{ marginTop: 8 }}>
        <label>{t("ops.messages.evidenceWhy")}{" "}
          <select value={reason} onChange={(e) => setReason(e.target.value as EvidenceReason | "")}>
            <option value="">{t("ops.messages.evidencePick")}</option>
            {EVIDENCE_REASONS.map((r) => <option key={r} value={r}>{t(`ops.messages.reason.${r}`)}</option>)}
          </select>
        </label>{" "}
        <button className="btn ghost" type="button" disabled={busy || !reason} onClick={() => void go()}>{t("ops.messages.evidenceDownload")}</button>
      </div>
      <small>{t("ops.messages.evidenceNote")}</small>
      {said && <div role="status">{said}</div>}
      {error && <div className="error" role="alert">{error}</div>}
    </details>
  );
}

/** DEV-892: the Messages helper's suggestion. Nothing here changes a booking, a bill or a message:
 *  "Use this draft" only fills the reply box, and staff send it themselves. */
function Suggestion({ s, onUse, onDismiss }: { s: AssistSuggestion; onUse: (draft: string) => void; onDismiss: () => void }) {
  return (
    <section aria-labelledby="assist-title" style={{ marginTop: 12, padding: "10px 12px", border: "1px solid var(--line)", borderRadius: 10 }}>
      <h3 id="assist-title" style={{ margin: "0 0 6px", fontSize: 15 }}>{t("ops.assist.title")}</h3>
      {s.urgent && <div className="error" role="alert">{t("ops.assist.urgent")}</div>}
      <div>{t("ops.assist.about", { category: t(`ops.assist.category.${s.category}`) })}</div>
      <div><b>{t("ops.assist.step", { action: t(`ops.assist.action.${s.action}`) })}</b></div>
      {s.time && <div>{t("ops.assist.time", { when: when(s.time.starts_at) })}</div>}
      <div>{t("ops.assist.why", { reason: s.reason })}</div>
      <small>{t("ops.assist.facts", { upcoming: s.facts.upcoming, free: s.facts.free_times, bills: s.facts.open_bills })}</small>
      <div style={{ whiteSpace: "pre-wrap", margin: "8px 0", padding: 8, background: "var(--bg)", borderRadius: 8 }}>{s.draft}</div>
      <small>{t("ops.assist.notice")}</small>
      <div style={{ marginTop: 6 }}>
        <button className="btn" type="button" onClick={() => onUse(s.draft)}>{t("ops.assist.use")}</button>{" "}
        <button className="btn ghost" type="button" onClick={onDismiss}>{t("ops.assist.dismiss")}</button>
      </div>
    </section>
  );
}

function Conversation({ id, onChanged, admin }: { id: string; onChanged: () => Promise<void>; admin: boolean }) {
  const [view, setView] = useState<ThreadView | null>(null);
  const [text, setText] = useState("");
  const [picked, setPicked] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [drafted, setDrafted] = useState(false);
  const [suggested, setSuggested] = useState<AssistSuggestion | null>(null);
  const [assistNote, setAssistNote] = useState("");

  async function assist() {
    setBusy(true); setError(""); setAssistNote(""); setSuggested(null);
    try {
      const got = await assistMessage(id);
      if (got.suggestion) setSuggested(got.suggestion); else setAssistNote(t("ops.assist.none"));
    } catch { setAssistNote(t("ops.assist.unavailable")); }
    finally { setBusy(false); }
  }

  async function draft() {
    setBusy(true); setError("");
    try {
      const got = await draftMessageReply(id);
      if (got.draft) { setText(got.draft); setDrafted(true); } else setError(t("ops.messages.noDraft"));
    } catch { setError(t("ops.messages.draftUnavailable")); }
    finally { setBusy(false); }
  }

  const load = useCallback(async () => {
    try { setView(await getMessageThread(id)); setError(""); await onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [id]);                                           // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setView(null); void load(); }, [load]);

  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); setText(""); setPicked([]); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  if (!view) return <Card title={t("ops.messages.conversation")}>{error ? <div className="error">{error}</div> : <div className="empty">{t("common.loading")}</div>}</Card>;
  return (
    <Card title={view.erased ? t("ops.messages.erased") : view.subject} sub={view.status === "closed" ? t("ops.messages.closed") : t("ops.messages.open")}
      action={view.status === "open" ? <button className="btn ghost" disabled={busy} onClick={() => void run(() => closeMessageThread(id))}>{t("ops.messages.closeConversation")}</button> : undefined}>
      {view.messages.map((m) => (
        <div key={m.id} className="appt" style={{ alignItems: "flex-start" }}>
          <div className="info">
            <b>{m.side === "staff" ? (m.mine ? t("ops.messages.you") : m.from || t("ops.messages.clinicStaff")) : <Patient name={view.patient_name} id={view.patient} />}</b>
            <div style={{ whiteSpace: "pre-wrap" }}>{m.body || (view.erased ? t("ops.messages.erasedBody") : t("ops.messages.cannotShow"))}</div>
            <AttachmentLinks items={m.attachments} onOpen={downloadMessageAttachment} />
            <small>{when(m.at)}</small>
            {m.side === "staff" && (
              <small>{m.seen_at ? t("ops.messages.openedByPatient", { when: when(m.seen_at) }) : t("ops.messages.notOpenedYet")}</small>
            )}
          </div>
        </div>
      ))}
      {view.status === "open" && (
        <form className="add-form" style={{ marginTop: 12 }} onSubmit={(e) => { e.preventDefault(); void run(async () => replyMessageThread(id, text, await toPayloads(picked))); }}>
          <textarea value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} aria-label={t("ops.messages.yourReplyAria")}
            placeholder={t("ops.messages.writeReplyPlaceholder")} style={{ minHeight: 80, padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }} />
          {drafted && <small>{t("ops.messages.draftNotice")}</small>}
          {suggested && <Suggestion s={suggested} onDismiss={() => setSuggested(null)}
            onUse={(d) => { setText(d); setDrafted(true); setSuggested(null); }} />}
          {assistNote && <div role="status">{assistNote}</div>}
          <AttachPicker files={picked} onChange={setPicked} disabled={busy} />
          {error && <div className="error" role="alert">{error}</div>}
          <div>
            <button className="btn" type="submit" disabled={busy || !text.trim()}>{busy ? t("ops.messages.sending") : t("ops.messages.sendReply")}</button>{" "}
            <button className="btn ghost" type="button" disabled={busy} onClick={() => void draft()}>{t("ops.messages.suggestDraft")}</button>{" "}
            <button className="btn ghost" type="button" disabled={busy} onClick={() => void assist()}>{t("ops.assist.button")}</button>
          </div>
        </form>
      )}
      {admin && <Evidence id={id} />}
    </Card>
  );
}

/** Patients writing to this clinic. Staff answer, and close a conversation when it is finished. */
const getThreads = (p: { threads: MessageThread[] }) => p.threads;
const threadKey = (th: MessageThread) => th.id;

export function Messages({ staff, admin = false }: { staff: Staff | null; admin?: boolean }) {
  const [filter, setFilter] = useState<ListFilter>({});
  // A new search starts the list again from its newest page.
  return <Inbox key={JSON.stringify(filter)} staff={staff} admin={admin} filter={filter} onFilter={setFilter} />;
}

function Inbox({ staff, admin, filter, onFilter }: { staff: Staff | null; admin: boolean; filter: ListFilter; onFilter: (f: ListFilter) => void }) {
  const page = useCallback((cursor?: string | null) => listMessageThreadsPage(cursor, filter), [filter]);
  const { rows: threads, applyFirst, loadOlder, hasMore, busy, error: moreError } = usePagedList(page, getThreads, threadKey);
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [downloading, setDownloading] = useState(false);
  const [note, setNote] = useState("");
  useEffect(() => { getPatients().then(setPatients).catch(() => setPatients([])); }, []);
  const filtered = Object.values(filter).some(Boolean);
  const [open, setOpen] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!staff) return;
    try { applyFirst(await page()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.messages.couldNotLoad")); }
  }, [staff, applyFirst, page]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);

  /** Who, when and whether open: never the subject or the words of a message. */
  async function download() {
    setDownloading(true); setError(""); setNote("");
    try {
      const got = await allRows(async (cursor) => { const r = await page(cursor); return { rows: r.threads, next: r.next_cursor }; });
      saveCsv("zoiko-conversations",
        ["Patient", "Patient reference", "State", "Started", "Last message", "New for you"],
        got.rows.map((r) => [r.patient_name ?? "", r.patient, r.status, r.created_at, r.last_message_at, r.unread_for_me ?? r.unread]));
      if (got.cut) setNote(t("ops.find.cut", { count: got.rows.length }));
    } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
    finally { setDownloading(false); }
  }

  if (!staff) return <NoStaff />;
  const waiting = (threads ?? []).filter((row) => (row.unread_for_me ?? row.unread) > 0).length;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.messages")}</h1>
        <p>{t("ops.messages.lead", { org: staff.organizationName })}{waiting > 0 ? t("ops.messages.unreadCount", { count: waiting }) : ""}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {/* Said aloud by a screen reader whenever the number changes (GHE-16 TC34, DEV-157). */}
      <div className="sr-only" role="status" aria-live="polite" data-testid="inbox-status">
        {threads === null ? "" : waiting === 0 ? t("ops.messages.noWaiting") : t(waiting === 1 ? "ops.messages.waitingOne" : "ops.messages.waitingMany", { count: waiting })}
      </div>
      <div className="grid">
        <Card title={t("ops.messages.conversationsTitle", { count: threads?.length ?? 0 })}>
          <FilterBar label={t("ops.find.messagesLabel")} applied={filter} onSearch={onFilter} downloading={downloading} onDownload={() => void download()}
            choices={[
              { key: "status", label: t("ops.find.status"), any: t("ops.find.allStatuses"), options: [{ value: "open", label: t("ops.messages.open") }, { value: "closed", label: t("ops.messages.closed") }] },
              { key: "person", label: t("ops.find.patient"), any: t("ops.find.allPatients"), options: patients.map((p) => ({ value: p.id, label: p.patient_name ?? p.id })) },
            ]} />
          <small>{t("ops.find.messagesCsvNote")}</small>
          {note && <div className="info" role="status">{note}</div>}
          {threads === null ? <div className="empty">{t("common.loading")}</div> : threads.length === 0
            ? <div className="empty">{filtered ? t("ops.find.noThread") : t("ops.messages.empty")}</div>
            : threads.map((row) => (
              <div className="appt" key={row.id}>
                <div className="info">
                  <b>{row.erased ? t("ops.messages.erased") : row.subject || t("ops.messages.noSubject")}</b>
                  <small><Patient name={row.patient_name} id={row.patient} />{t("ops.messages.lastActivity", { when: when(row.last_message_at) })}</small>
                </div>
                {(row.unread_for_me ?? row.unread) > 0 && <Pill kind="warn">{t("ops.messages.newBadge", { count: row.unread_for_me ?? row.unread })}</Pill>}
                {row.status === "closed" && <Pill kind="info">{t("ops.messages.closed")}</Pill>}
                <button className="btn ghost" onClick={() => setOpen(open === row.id ? "" : row.id)}>{open === row.id ? t("ops.services.hide") : t("ops.dash.open")}</button>
              </div>
            ))}
          <OlderButton hasMore={hasMore} busy={busy} error={moreError} label={t("common.showOlderConversations")} onMore={loadOlder} />
        </Card>
        {open && <Conversation id={open} onChanged={load} admin={admin} />}
      </div>
    </>
  );
}
