import { useCallback, useEffect, useRef, useState } from "react";
import { language, t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import { ApiError, downloadMessageAttachment, getThread, getThreadsPage, replyToThread, startThread, type MessageThread, type ThreadView } from "../api";
import { ApprovedWording, useEmergency } from "./Emergency";
import { AttachPicker, AttachmentLinks, toPayloads } from "@shared/Attachments";
import { Card, Pill } from "../ui";

function when(iso: string): string {
  return new Date(iso).toLocaleString(language(), { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

// One key for one message: sending the same words twice (a double tap, a retry) posts once. Typing
// something different starts a new message, so it gets a new key.
const newKey = () => crypto.randomUUID().replace(/-/g, "") + "k";

function NewMessage({ onSent }: { onSent: (id: string) => Promise<void> }) {
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [picked, setPicked] = useState<File[]>([]);
  const keyRef = useRef<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    keyRef.current ??= newKey();
    try { const id = await startThread({ subject, body, attachments: await toPayloads(picked) }, keyRef.current); keyRef.current = null; setSubject(""); setBody(""); setPicked([]); await onSent(id); }
    catch (err) {
      setError(err instanceof ApiError && err.status === 429 ? t("messages.tooManyHour")
        : err instanceof ApiError && err.status === 422 ? t("messages.needBoth")
        : err instanceof Error ? err.message : t("messages.couldNotSend"));
    } finally { setBusy(false); }
  }

  return (
    <form className="profile-form" onSubmit={(e) => void submit(e)}>
      <label>{t("messages.subject")}
        <input value={subject} maxLength={120} onChange={(e) => { keyRef.current = null; setSubject(e.target.value); }} required />
      </label>
      <label>{t("messages.yourMessage")}
        <textarea value={body} maxLength={2000} onChange={(e) => { keyRef.current = null; setBody(e.target.value); }} required
          style={{ minHeight: 110, padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }} />
      </label>
      <AttachPicker files={picked} onChange={(f) => { keyRef.current = null; setPicked(f); }} disabled={busy} />
      {error && <div className="error" role="alert">{error}</div>}
      <div><button className="btn" type="submit" disabled={busy || !subject.trim() || !body.trim()}>{busy ? t("rights.sending") : t("messages.sendToClinic")}</button></div>
    </form>
  );
}

function Conversation({ id, onChanged }: { id: string; onChanged: () => Promise<void> }) {
  const [view, setView] = useState<ThreadView | null>(null);
  const [text, setText] = useState("");
  const [picked, setPicked] = useState<File[]>([]);
  const replyKey = useRef<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { setView(await getThread(id)); setError(""); await onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [id]);                                           // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setView(null); void load(); }, [load]);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    replyKey.current ??= newKey();
    try { await replyToThread(id, text, replyKey.current, await toPayloads(picked)); replyKey.current = null; setText(""); setPicked([]); await load(); }
    catch (err) {
      setError(err instanceof ApiError && err.status === 409 ? t("messages.closedStartNew")
        : err instanceof ApiError && err.status === 429 ? t("messages.waitALittle")
        : err instanceof Error ? err.message : t("messages.couldNotSend"));
    } finally { setBusy(false); }
  }

  if (!view) return <Card title={t("messages.conversation")}>{error ? <div className="error">{error}</div> : <div className="empty">{t("common.loading")}</div>}</Card>;
  return (
    <Card title={view.erased ? t("messages.erasedTitle") : view.subject} sub={view.status === "closed" ? t("messages.closedByClinic") : t("messages.open")}>
      {view.messages.map((m) => (
        <div key={m.id} className="appt" style={{ alignItems: "flex-start" }}>
          <div className="info">
            <b>{m.mine ? t("messages.you") : m.side === "staff" ? t("messages.theClinic") : t("messages.someoneYouActFor")}</b>
            <div style={{ whiteSpace: "pre-wrap" }}>{m.body || (view.erased ? t("messages.erasedBody") : t("messages.cannotShow"))}</div>
            <AttachmentLinks items={m.attachments} onOpen={downloadMessageAttachment} />
            <small>{when(m.at)}</small>
            {m.side === "patient" && (
              <small>{m.seen_at ? t("messages.openedBy", { when: when(m.seen_at) }) : t("messages.notOpened")}</small>
            )}
          </div>
        </div>
      ))}
      {view.status === "open" && (
        <form className="profile-form" onSubmit={(e) => void send(e)} style={{ marginTop: 12 }}>
          <textarea value={text} maxLength={2000} onChange={(e) => { replyKey.current = null; setText(e.target.value); }} aria-label={t("messages.yourReply")}
            placeholder={t("messages.writeReply")} style={{ minHeight: 80, padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)" }} />
          <AttachPicker files={picked} onChange={(f) => { replyKey.current = null; setPicked(f); }} disabled={busy} />
          {error && <div className="error" role="alert">{error}</div>}
          <div><button className="btn" type="submit" disabled={busy || !text.trim()}>{busy ? t("rights.sending") : t("messages.reply")}</button></div>
        </form>
      )}
    </Card>
  );
}

const getThreadRows = (p: { threads: MessageThread[] }) => p.threads;
const threadKey = (th: MessageThread) => th.id;

export function Messages({ onChanged }: { onChanged: () => Promise<void> }) {
  const { rows: threads, applyFirst, loadOlder, hasMore, busy, error: moreError } = usePagedList(getThreadsPage, getThreadRows, threadKey);
  const emergency = useEmergency();
  const [open, setOpen] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { applyFirst(await getThreadsPage()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [applyFirst]);
  useEffect(() => { void load(); }, [load]);

  async function sent(id: string) { await load(); setOpen(id); await onChanged(); }
  const unread = (threads ?? []).reduce((n, th) => n + (th.unread_for_me ?? th.unread ?? 0), 0);

  return (
    <>
      <div className="hero"><div>
        <h1>{t("messages.title")}</h1>
        <p>{t("messages.lead")} <b>{t("messages.notEmergency")}</b></p>
        <ApprovedWording emergency={emergency} />
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {/* Said aloud by a screen reader whenever the number changes (GHE-16 TC34, DEV-155). */}
      <div className="sr-only" role="status" aria-live="polite" data-testid="inbox-status">
        {threads === null ? "" : unread === 0 ? t("messages.noNew")
          : t(unread === 1 ? "messages.newOne" : "messages.newMany", { count: unread })}
      </div>
      <div className="grid">
        <Card title={t("messages.conversations", { count: threads?.length ?? 0 })}>
          {threads === null ? <div className="empty">{t("common.loading")}</div> : threads.length === 0
            ? <div className="empty">{t("messages.none")}</div>
            : threads.map((th) => (
              <div className="appt" key={th.id}>
                <div className="info">
                  <b>{th.erased ? t("messages.erasedTitle") : th.subject || t("messages.noSubject")}</b>
                  <small>{t("messages.lastActivity", { when: when(th.last_message_at) })}</small>
                </div>
                {(th.unread_for_me ?? th.unread) > 0 && <Pill kind="warn">{t("messages.newCount", { count: th.unread_for_me ?? th.unread })}</Pill>}
                {th.status === "closed" && <Pill kind="info">{t("messages.closed")}</Pill>}
                <button className="btn ghost" onClick={() => setOpen(open === th.id ? "" : th.id)}>{open === th.id ? t("messages.hide") : t("messages.openButton")}</button>
              </div>
            ))}
          <OlderButton hasMore={hasMore} busy={busy} error={moreError} label={t("common.showOlderConversations")} onMore={loadOlder} />
        </Card>
        {open && <Conversation id={open} onChanged={async () => { await load(); await onChanged(); }} />}
        <Card title={t("messages.newMessage")}><NewMessage onSent={sent} /></Card>
      </div>
    </>
  );
}
