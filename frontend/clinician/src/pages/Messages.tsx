import { useCallback, useEffect, useRef, useState } from "react";
import { AttachPicker, AttachmentLinks, toPayloads } from "@shared/Attachments";
import { ApiError, downloadMessageAttachment, getThread, getThreadsPage, replyToThread } from "../api";
import type { Thread, ThreadView } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import { OlderButton, usePagedLoad } from "@shared/paging";
import { Gate, useLoad } from "../useLoad";

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

// One key for one reply: sending the same words twice (a double tap, a retry) posts once.
const newKey = () => crypto.randomUUID().replace(/-/g, "") + "k";

function Conversation({ id, onChanged }: { id: string; onChanged: () => void }) {
  const [view, setView] = useState<ThreadView | null>(null);
  const [text, setText] = useState("");
  const [picked, setPicked] = useState<File[]>([]);
  const key = useRef<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { setView(await getThread(id)); setError(""); onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [id]);                                           // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setView(null); void load(); }, [load]);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    key.current ??= newKey();
    try { await replyToThread(id, text, key.current, await toPayloads(picked)); key.current = null; setText(""); setPicked([]); await load(); }
    catch (err) {
      setError(err instanceof ApiError && err.code === "CONFLICT_VERSION" ? t("clin.msg.closedConv")
        : err instanceof ApiError && err.code === "RATE_LIMITED" ? t("clin.msg.wait")
        : err instanceof ApiError && err.code === "POLICY_DENIED" ? t("clin.msg.onlyTreating")
        : err instanceof ApiError && err.code === "VALIDATION_FAILED" ? t("clin.msg.checkFiles")
        : err instanceof Error ? err.message : t("clin.msg.couldNotSend"));
    } finally { setBusy(false); }
  }

  if (!view) return <Card title={t("clin.msg.conversation")}>{error ? <div className="error" role="alert">{error}</div> : <div className="empty">{t("common.loading")}</div>}</Card>;
  return (
    <Card title={view.erased ? t("clin.msg.erased") : view.subject} sub={`${view.patient_name || view.patient} · ${view.status === "closed" ? t("clin.msg.closed") : t("clin.msg.open")}`}>
      {view.messages.map((m) => (
        <div key={m.id} className="appt" style={{ alignItems: "flex-start" }}>
          <div className="info">
            <b>{m.mine ? t("clin.msg.you") : m.side === "staff" ? (m.from || t("clin.msg.theClinic")) : view.patient_name || t("clin.msg.thePatient")}</b>
            <div style={{ whiteSpace: "pre-wrap" }}>{m.body || (view.erased ? t("clin.msg.erasedBody") : t("clin.msg.cannotShow"))}</div>
            <AttachmentLinks items={m.attachments} onOpen={downloadMessageAttachment} />
            <small>{when(m.at)}</small>
          </div>
        </div>
      ))}
      {view.status === "open" && (
        <form className="ref-form" onSubmit={(e) => void send(e)} style={{ marginTop: 12 }}>
          <label>{t("clin.msg.yourReply")}
            <textarea value={text} maxLength={2000} onChange={(e) => { key.current = null; setText(e.target.value); }} placeholder={t("clin.msg.writeReply")} />
          </label>
          <AttachPicker files={picked} onChange={(f) => { key.current = null; setPicked(f); }} disabled={busy} />
          <small>{t("clin.msg.replyNote")}</small>
          {error && <div className="error" role="alert">{error}</div>}
          <div><button className="btn" type="submit" disabled={busy || !text.trim()}>{busy ? t("appts.sending") : t("clin.msg.reply")}</button></div>
        </form>
      )}
    </Card>
  );
}

function List({ threads, open, onOpen }: { threads: Thread[]; open: string; onOpen: (id: string) => void }) {
  if (threads.length === 0) return <div className="empty">{t("clin.msg.none")}</div>;
  return (
    <>
      {threads.map((th) => {
        const unread = th.unread_for_me ?? th.unread;
        return (
          <div className="appt" key={th.id}>
            <div className="info">
              <b>{th.erased ? t("clin.msg.erased") : th.subject || t("clin.msg.noSubject")}</b>
              <small>{t("clin.msg.lastActivity", { who: th.patient_name || th.patient, when: when(th.last_message_at) })}</small>
            </div>
            {unread > 0 && <Pill kind="warn">{t("clin.msg.newCount", { n: unread })}</Pill>}
            {th.status === "closed" && <Pill kind="info">{t("clin.msg.closed")}</Pill>}
            <button className="btn ghost" onClick={() => onOpen(open === th.id ? "" : th.id)}>{open === th.id ? t("clin.msg.hide") : t("clin.msg.open")}</button>
          </div>
        );
      })}
    </>
  );
}

export function Messages() {
  const first = useLoad(() => getThreadsPage(), 30_000);
  const paged = usePagedLoad(first, (c) => getThreadsPage(c), (p) => p.threads, (th) => th.id);
  const [open, setOpen] = useState("");
  const waiting = (paged.result.data ?? []).filter((th) => (th.unread_for_me ?? th.unread) > 0).length;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("clin.nav.messages")}</h1>
        <p>{t("clin.msg.lead")} {waiting > 0 ? t("clin.msg.withNew", { n: waiting }) : ""}</p>
      </div></div>
      {/* Said aloud by a screen reader whenever the number changes (GHE-16 TC34, DEV-162). */}
      <div className="sr-only" role="status" aria-live="polite" data-testid="inbox-status">
        {paged.result.data === null ? "" : waiting === 0 ? t("clin.msg.noneWaiting") : t(waiting === 1 ? "clin.msg.oneWaiting" : "clin.msg.manyWaiting", { n: waiting })}
      </div>
      <div className="grid">
        <Card title={t("clin.msg.conversations", { n: paged.result.data?.length ?? 0 })}>
          <Gate result={paged.result}>{(rows) => (
            <>
              <List threads={rows} open={open} onOpen={setOpen} />
              <OlderButton hasMore={paged.hasMore} busy={paged.busy} error={paged.error} label={t("common.showOlderConversations")} onMore={paged.more} />
            </>
          )}</Gate>
        </Card>
        {open && <Conversation id={open} onChanged={() => undefined} />}
      </div>
    </>
  );
}
