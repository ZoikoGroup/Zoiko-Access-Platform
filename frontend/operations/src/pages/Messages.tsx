import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import { closeMessageThread, draftMessageReply, getMessageThread, listMessageThreadsPage, replyMessageThread, type Staff, downloadMessageAttachment } from "../api";
import { AttachPicker, AttachmentLinks, toPayloads } from "@shared/Attachments";
import type { MessageThread, ThreadView } from "../types";
import { Card, Patient, Pill } from "../ui";
import { NoStaff } from "./Appointments";

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

function Conversation({ id, onChanged }: { id: string; onChanged: () => Promise<void> }) {
  const [view, setView] = useState<ThreadView | null>(null);
  const [text, setText] = useState("");
  const [picked, setPicked] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [drafted, setDrafted] = useState(false);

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
          <AttachPicker files={picked} onChange={setPicked} disabled={busy} />
          {error && <div className="error" role="alert">{error}</div>}
          <div>
            <button className="btn" type="submit" disabled={busy || !text.trim()}>{busy ? t("ops.messages.sending") : t("ops.messages.sendReply")}</button>{" "}
            <button className="btn ghost" type="button" disabled={busy} onClick={() => void draft()}>{t("ops.messages.suggestDraft")}</button>
          </div>
        </form>
      )}
    </Card>
  );
}

/** Patients writing to this clinic. Staff answer, and close a conversation when it is finished. */
const getThreads = (p: { threads: MessageThread[] }) => p.threads;
const threadKey = (th: MessageThread) => th.id;

export function Messages({ staff }: { staff: Staff | null }) {
  const { rows: threads, applyFirst, loadOlder, hasMore, busy, error: moreError } = usePagedList(listMessageThreadsPage, getThreads, threadKey);
  const [open, setOpen] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!staff) return;
    try { applyFirst(await listMessageThreadsPage()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.messages.couldNotLoad")); }
  }, [staff, applyFirst]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);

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
          {threads === null ? <div className="empty">{t("common.loading")}</div> : threads.length === 0
            ? <div className="empty">{t("ops.messages.empty")}</div>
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
        {open && <Conversation id={open} onChanged={load} />}
      </div>
    </>
  );
}
