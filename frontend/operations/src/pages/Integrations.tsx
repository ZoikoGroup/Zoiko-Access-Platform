import { useCallback, useEffect, useState } from "react";
import { formatWhen, t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { addWebhook, listPartners, offboardIntegrations, fhirQuarantineStep, listFhirQuarantine, listImagingEvidence, listPartnerNotices, listWebhookDeliveries, listWebhooks, redriveDelivery, webhookStep } from "../api";
import type { FhirQuarantineItem, FhirQuarantineState, PartnerClient, WebhookDelivery, WebhookEndpoint } from "../types";
import type { ImagingEvidence, OffboardReason, OffboardResult, PartnerNotice } from "../api";
import { Card, Pill, Table, type PillKind } from "../ui";
import { Partners } from "./Partners";

// The kinds of event a partner can ask for: the families the system really emits (GHE-13).
const TOPICS: [string, MessageKey][] = [
  ["booking.", "ops.integ.topicBookings"], ["message.", "ops.integ.topicMessages"], ["waitlist.", "ops.integ.topicWaitlist"],
  ["slot.", "ops.integ.topicSlots"], ["family.", "ops.integ.topicFamily"], ["delegation.", "ops.integ.topicDelegation"],
  ["professional.", "ops.integ.topicProfessional"],
];
// Who receives what is sent (DEV-592). An employer or payer is only ever sent events that never
// concern a person; the server refuses anything else, this list only spares the round trip.
type ReceiverKind = NonNullable<WebhookEndpoint["receiver_kind"]>;
const RECEIVERS: [ReceiverKind, MessageKey][] = [
  ["clinic_system", "ops.integ.receiverOwn"], ["employer", "ops.integ.receiverEmployer"],
  ["payer", "ops.integ.receiverPayer"], ["partner", "ops.integ.receiverPartner"],
];
const PARTNER_TOPICS = ["partner_workflow."];      // DEV-827: all a partner's address may take
const NOT_ABOUT_A_PERSON = ["professional.", "slot."];
const ENDPOINT_STATE: Record<WebhookEndpoint["state"], { textKey: MessageKey; kind: PillKind }> = {
  pending_verification: { textKey: "ops.integ.epPending", kind: "warn" },
  active: { textKey: "ops.integ.epActive", kind: "ok" },
  paused: { textKey: "ops.integ.epPaused", kind: "info" },
  revoked: { textKey: "ops.integ.epRevoked", kind: "bad" },
};
const DELIVERY_STATE: Record<WebhookDelivery["state"], { textKey: MessageKey; kind: PillKind }> = {
  pending: { textKey: "ops.integ.delPending", kind: "info" }, retrying: { textKey: "ops.integ.delRetrying", kind: "warn" },
  delivered: { textKey: "ops.integ.delDelivered", kind: "ok" }, dead_letter: { textKey: "ops.integ.delDead", kind: "bad" },
};
const QUARANTINE_STATE: Record<FhirQuarantineState, { textKey: MessageKey; kind: PillKind }> = {
  held: { textKey: "ops.integ.qHeld", kind: "warn" },
  discarded: { textKey: "ops.integ.qDiscarded", kind: "bad" },
  resend_requested: { textKey: "ops.integ.qResend", kind: "info" },
  released: { textKey: "ops.integ.qReleased", kind: "ok" },
  superseded: { textKey: "ops.integ.qSuperseded", kind: "info" },
};
// Why a held message closed on its own (DEV-585); the server keeps the code as the note.
const SUPERSEDED_WHY: Record<string, MessageKey> = {
  newer_result: "ops.integ.supersededNewer", withdrawn: "ops.integ.supersededWithdrawn", cancelled: "ops.integ.supersededCancelled",
};

function FhirQuarantineRow({ item, onDone }: { item: FhirQuarantineItem; onDone: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notePrompt, setNotePrompt] = useState<"discard" | "re-request" | null>(null);
  const [note, setNote] = useState("");

  async function retry() {
    setBusy(true); setError("");
    try {
      const done = await fhirQuarantineStep(item.public_id, "retry");
      if (done.state === "held") setError(t("ops.integ.stillHeld", { issue: done.issues?.[0]?.text ?? t("ops.integ.doesNotPassYet") }));
      else await onDone();
    } catch (err) { setError(err instanceof Error ? err.message : t("ops.integ.actionFailed")); }
    finally { setBusy(false); }
  }

  async function handleStep(step: "discard" | "re-request") {
    setBusy(true);
    setError("");
    try {
      await fhirQuarantineStep(item.public_id, step, note.trim() || undefined);
      setNotePrompt(null);
      setNote("");
      await onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("ops.integ.actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  const badge = QUARANTINE_STATE[item.state];

  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>
          {item.resource_type || t("ops.integ.resourceFallback")}{" "}
          <Pill kind={badge?.kind ?? "info"}>{badge ? t(badge.textKey) : item.state}</Pill>
        </b>
        <small>
          {t("ops.integ.partnerLine")}<b>{item.partner_label || item.partner_client_id}</b>{t("ops.integ.deliveryIdSep")}<code>{item.delivery_id}</code>
          {item.partner_ref ? t("ops.integ.refSep", { ref: item.partner_ref }) : ""}
        </small>
        <small>
          {t("ops.integ.receivedLine", { at: item.created_at.slice(0, 16).replace("T", " ") })}<code>{item.body_digest.slice(0, 10)}</code>
        </small>
        {item.issues && item.issues.length > 0 && (
          <div style={{ marginTop: "4px" }}>
            <span style={{ fontSize: "0.85rem", fontWeight: 600 }}>{t("ops.integ.validationIssues")}</span>
            <ul style={{ margin: "4px 0", paddingInlineStart: 20, fontSize: "0.85rem" }}>
              {item.issues.map((iss, idx) => (
                <li key={idx}>
                  <code>{iss.path || "root"}</code>: {iss.text} {iss.code ? `(${iss.code})` : ""}
                </li>
              ))}
            </ul>
          </div>
        )}
        {item.state === "superseded" && SUPERSEDED_WHY[item.decision_note ?? ""] && (
          <small>{t(SUPERSEDED_WHY[item.decision_note ?? ""])}</small>
        )}
        {item.decided_at && item.state !== "superseded" && (
          <small style={{ color: "var(--muted)" }}>
            {t("ops.integ.decidedByOn", { by: item.decided_by ?? "", at: item.decided_at.slice(0, 16).replace("T", " "), note: item.decision_note ? `: "${item.decision_note}"` : "" })}
          </small>
        )}
        {error && <small style={{ color: "var(--bad)" }} role="alert">{error}</small>}
      </div>

      {item.state === "held" && (
        <div style={{ marginTop: "8px" }}>
          {notePrompt ? (
            <div className="form-row" style={{ alignItems: "center", gap: "8px" }}>
              <input
                type="text"
                placeholder={notePrompt === "discard" ? t("ops.integ.discardNotePlaceholder") : t("ops.integ.resendNotePlaceholder")}
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={200}
                style={{ flex: 1 }}
              />
              <button
                className={`btn ${notePrompt === "discard" ? "bad" : ""}`}
                disabled={busy}
                onClick={() => void handleStep(notePrompt)}
              >
                {busy ? t("ops.pdetails.saving") : notePrompt === "discard" ? t("ops.integ.confirmDiscard") : t("ops.integ.confirmRequest")}
              </button>
              <button className="btn ghost" disabled={busy} onClick={() => { setNotePrompt(null); setNote(""); }}>
                {t("ops.services.cancel")}
              </button>
            </div>
          ) : (
            <div className="form-row">
              <button className="btn ghost" disabled={busy} onClick={() => setNotePrompt("discard")}>
                {t("ops.integ.discard")}
              </button>
              <button className="btn ghost" disabled={busy} onClick={() => setNotePrompt("re-request")}>
                {t("ops.integ.askToResend")}
              </button>
              <button className="btn ghost" disabled={busy} onClick={() => void retry()} title={t("ops.integ.retryTitle")}>
                {t("ops.integ.tryAgain")}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const OFFBOARD_CONFIRM = "END ALL CONNECTIONS";
const OFFBOARD_REASONS: [OffboardReason, MessageKey][] = [
  ["contract_ended", "ops.integ.offReasonContract"], ["security_concern", "ops.integ.offReasonSecurity"],
  ["customer_leaving", "ops.integ.offReasonLeaving"], ["other", "ops.integ.offReasonOther"],
];

/** End every outside connection at once (T-56, DEV-594). Nothing received or sent is deleted. */
function OffboardCard({ onDone }: { onDone: () => Promise<void> }) {
  const [reason, setReason] = useState<OffboardReason>("contract_ended");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<OffboardResult | null>(null);
  async function run(ev: React.FormEvent) {
    ev.preventDefault();
    setBusy(true); setError("");
    try { setDone(await offboardIntegrations(reason, confirm)); setConfirm(""); await onDone(); }
    catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.integ.offTitle")} sub={t("ops.integ.offSub")}>
      <form className="profile-form" onSubmit={(ev) => void run(ev)}>
        <label>{t("ops.integ.offReason")}
          <select value={reason} onChange={(ev) => setReason(ev.target.value as OffboardReason)}>
            {OFFBOARD_REASONS.map(([code, key]) => <option key={code} value={code}>{t(key)}</option>)}
          </select>
        </label>
        <label>{t("ops.integ.offConfirm", { phrase: OFFBOARD_CONFIRM })}
          <input value={confirm} onChange={(ev) => setConfirm(ev.target.value)} autoComplete="off" />
        </label>
        {error && <div className="error" role="alert">{error}</div>}
        {done && <div className="success" role="status">{t("ops.integ.offDone", {
          keys: done.revoked.partner_keys, addresses: done.revoked.webhook_addresses,
          closed: done.revoked.deliveries_closed, messages: done.kept.messages_received, deliveries: done.kept.deliveries })}</div>}
        <div><button className="btn" type="submit" disabled={busy || confirm !== OFFBOARD_CONFIRM}>{t("ops.integ.offBtn")}</button></div>
      </form>
    </Card>
  );
}

function FhirQuarantineCard() {
  const [items, setItems] = useState<FhirQuarantineItem[] | null>(null);
  const [filter, setFilter] = useState<string>("held");
  const [more, setMore] = useState<string | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const res = await listFhirQuarantine(filter === "all" ? undefined : filter);
      setItems(res.items);
      setMore(res.next_cursor ?? null);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : t("ops.integ.couldNotLoadQuarantine"));
    }
  }, [filter]);

  useEffect(() => {
    void load();
  }, [load]);

  const countHeld = items?.filter((i) => i.state === "held").length ?? 0;

  return (
    <Card
      title={t("ops.integ.quarantineTitle", { held: countHeld > 0 ? t("ops.integ.quarantineHeldCount", { count: countHeld }) : "" })}
      sub={t("ops.integ.quarantineSub")}
    >
      <div className="form-row" style={{ marginBottom: "12px", gap: "8px" }}>
        <button
          className={`btn ${filter === "held" ? "" : "ghost"}`}
          onClick={() => setFilter("held")}
        >
          {t("ops.integ.heldInQuarantine")}
        </button>
        <button
          className={`btn ${filter === "all" ? "" : "ghost"}`}
          onClick={() => setFilter("all")}
        >
          {t("ops.integ.allHistory")}
        </button>
      </div>

      {error && <div className="error" role="alert">{error}</div>}

      {items === null ? (
        <div className="empty">{t("ops.integ.loadingQuarantine")}</div>
      ) : items.length === 0 ? (
        <div className="empty">{t("ops.integ.noQuarantined")}</div>
      ) : (
        items.map((item) => <FhirQuarantineRow key={item.public_id} item={item} onDone={load} />)
      )}
      {more && (
        <button className="btn ghost" onClick={() => void (async () => {
          try {
            const res = await listFhirQuarantine(filter === "all" ? undefined : filter, more);
            setItems([...(items ?? []), ...res.items]); setMore(res.next_cursor ?? null);
          } catch (e) { setError(e instanceof Error ? e.message : t("ops.integ.couldNotLoadOlderMsgs")); }
        })()}>{t("ops.integ.showOlderMessages")}</button>
      )}
    </Card>
  );
}


const NOTICE_STATE: Record<PartnerNotice["state"], { textKey: MessageKey; kind: PillKind }> = {
  sent: { textKey: "ops.integ.pnSent", kind: "info" },
  delivered: { textKey: "ops.integ.pnDelivered", kind: "ok" },
  not_delivered: { textKey: "ops.integ.pnNotDelivered", kind: "bad" },
  in_progress: { textKey: "ops.integ.pnInProgress", kind: "warn" },
};

/** GHE-16 TC57-TC58: notices partners asked us to send patients, and what they said happened.
 *  One that lost its order never appears here: it is in the held list above. */
function PartnerNoticesCard() {
  const [items, setItems] = useState<PartnerNotice[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    listPartnerNotices().then(setItems).catch((e) => setError(e instanceof Error ? e.message : t("ops.integ.pnCouldNotLoad")));
  }, []);
  return (
    <Card title={t("ops.integ.pnTitle")} sub={t("ops.integ.pnSub")}>
      {error && <div className="error">{error}</div>}
      {items === null ? (!error && <div className="empty">{t("common.loading")}</div>) : (
        <Table headers={[t("ops.integ.pnColWhen"), t("ops.integ.pnColPartner"), t("ops.integ.pnColNotice"), t("ops.integ.pnColOutcome")]}
          empty={t("ops.integ.pnEmpty")}
          rows={items.map((n) => [
            formatWhen(n.sent_at),
            n.partner,
            <span key="n">{t(`ops.integ.pn.${n.notice}` as MessageKey)}{n.priority === "urgent" && <> <Pill kind="bad">{t("ops.integ.pnUrgent")}</Pill></>}</span>,
            <span key="o"><Pill kind={NOTICE_STATE[n.state].kind}>{t(NOTICE_STATE[n.state].textKey)}</Pill>
              {n.fact?.medium ? ` ${t("ops.integ.pnBy", { medium: n.fact.medium.toLowerCase() })}` : ""}
              {n.fact?.sent_at ? ` · ${formatWhen(n.fact.sent_at)}` : ""}</span>,
          ])} />
      )}
    </Card>
  );
}

/** GHE-13 T-28: studies a partner filed by identity only. A refused one is in the held list above. */
function ImagingEvidenceCard() {
  const [items, setItems] = useState<ImagingEvidence[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    listImagingEvidence().then(setItems).catch((e) => setError(e instanceof Error ? e.message : t("ops.integ.imgCouldNotLoad")));
  }, []);
  return (
    <Card title={t("ops.integ.imgTitle")} sub={t("ops.integ.imgSub")}>
      {error && <div className="error">{error}</div>}
      {items === null ? (!error && <div className="empty">{t("common.loading")}</div>) : (
        <Table headers={[t("ops.integ.imgColWhen"), t("ops.integ.imgColPartner"), t("ops.integ.imgColStudy"), t("ops.integ.imgColSeries"), t("ops.integ.imgColState")]}
          empty={t("ops.integ.imgEmpty")}
          rows={items.map((s) => [
            formatWhen(s.received_at),
            s.partner,
            <span key="u" style={{ overflowWrap: "anywhere" }}>{s.study_uid} · {t("ops.integ.imgVersion", { n: String(s.version) })}</span>,
            String(s.series),
            <Pill key="s" kind={s.state === "current" ? "ok" : "info"}>{t(s.state === "current" ? "ops.integ.imgCurrent" : "ops.integ.imgSuperseded")}</Pill>,
          ])} />
      )}
    </Card>
  );
}

function EndpointRow({ e, onDone }: { e: WebhookEndpoint; onDone: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [secret, setSecret] = useState("");
  async function run(step: "verify" | "pause" | "resume" | "revoke" | "rotate-secret") {
    setBusy(true); setError("");
    try {
      const done = await webhookStep(e.public_id, step);
      setSecret(step === "rotate-secret" ? done.secret ?? "" : "");
      await onDone();
    } catch (err) {
      const notApproved = (err as { code?: string }).code === "POLICY_DENIED";
      setError(step === "verify" && notApproved
        ? t("ops.integ.verifyNotApproved")
        : step === "verify"
        ? t("ops.integ.verifyFailed")
        : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  const revoked = e.state === "revoked";
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{e.label} <Pill kind={ENDPOINT_STATE[e.state].kind}>{t(ENDPOINT_STATE[e.state].textKey)}</Pill></b>
        <small>{e.url}</small>
        {e.receiver_kind && e.receiver_kind !== "clinic_system" && (
          <small><Pill kind="info">{t(e.receiver_kind === "employer" ? "ops.integ.receiverEmployer" : e.receiver_kind === "partner" ? "ops.integ.receiverPartner" : "ops.integ.receiverPayer")}</Pill>{t(e.receiver_kind === "partner" ? "ops.integ.partnerNote" : "ops.integ.receiverNote")}</small>
        )}
        {e.address_permit && e.address_permit !== "approved" && (
          <small><Pill kind={e.address_permit === "proposed" ? "warn" : "bad"}>
            {e.address_permit === "proposed" ? t("ops.integ.permitProposed")
              : e.address_permit === "none" ? t("ops.integ.permitNone")
              : t("ops.integ.permitOther", { permit: e.address_permit })}</Pill>{t("ops.integ.nothingSentUntilApproved")}</small>
        )}
        <small>{t("ops.integ.sendsLine", { topics: e.topics.join(" "), keyId: e.key_id, failures: e.failure_streak > 0 ? t("ops.integ.failuresInRow", { count: e.failure_streak }) : "" })}</small>
        {secret && <small role="status">{t("ops.integ.newSecretCopied")}<b>{secret}</b></small>}
        {error && <small style={{ color: "var(--bad)" }} role="alert">{error}</small>}
      </div>
      {!revoked && (
        <div className="form-row">
          <button className="btn ghost" disabled={busy} onClick={() => void run("verify")}>{e.verified_at ? t("ops.integ.checkAddressAgain") : t("ops.integ.checkAddress")}</button>
          {e.state === "active" && <button className="btn ghost" disabled={busy} onClick={() => void run("pause")}>{t("ops.family.pause")}</button>}
          {e.state === "paused" && <button className="btn ghost" disabled={busy || !e.verified_at} onClick={() => void run("resume")}>{t("ops.family.resume")}</button>}
          <button className="btn ghost" disabled={busy} onClick={() => void run("rotate-secret")}>{t("ops.integ.newSecretBtn")}</button>
          <button className="btn ghost" disabled={busy} onClick={() => void run("revoke")}>{t("ops.integ.revoke")}</button>
        </div>
      )}
    </div>
  );
}

function NewEndpoint({ onDone }: { onDone: () => Promise<void> }) {
  const [label, setLabel] = useState("");
  const [url, setUrl] = useState("");
  const [topics, setTopics] = useState<string[]>(["booking."]);
  const [receiver, setReceiver] = useState<ReceiverKind>("clinic_system");
  const allowed = receiver === "partner" ? [] : receiver === "clinic_system" ? TOPICS : TOPICS.filter(([code]) => NOT_ABOUT_A_PERSON.includes(code));
  const [keys, setKeys] = useState<PartnerClient[]>([]);
  const [partnerKey, setPartnerKey] = useState("");
  useEffect(() => {
    if (receiver !== "partner") return;
    listPartners().then((all) => setKeys(all.filter((c) => c.state !== "revoked"
      && c.allowed_types.some((type) => type.startsWith("partner.workflow."))))).catch(() => setKeys([]));
  }, [receiver]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [secret, setSecret] = useState("");
  async function save(ev: React.FormEvent) {
    ev.preventDefault();
    setBusy(true); setError(""); setSecret("");
    try {
      const made = await addWebhook(label, url, receiver === "partner" ? PARTNER_TOPICS : topics, receiver, receiver === "partner" ? partnerKey : "");
      setSecret(made.secret ?? ""); setLabel(""); setUrl("");
      await onDone();
    } catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.integ.addAddressTitle")} sub={t("ops.integ.addAddressSub")}>
      <form className="profile-form" onSubmit={(ev) => void save(ev)}>
        <label>{t("ops.services.colName")}<input value={label} maxLength={80} onChange={(ev) => setLabel(ev.target.value)} required /></label>
        <label>{t("ops.integ.addressHttps")}<input type="url" value={url} maxLength={500} onChange={(ev) => setUrl(ev.target.value)} placeholder={t("ops.integ.urlPlaceholder")} required /></label>
        <label>{t("ops.integ.receiver")}
          <select value={receiver} onChange={(ev) => {
            const next = ev.target.value as ReceiverKind;
            setReceiver(next);
            if (next !== "clinic_system") setTopics(topics.filter((topic) => NOT_ABOUT_A_PERSON.includes(topic)));
            if (next !== "partner") setPartnerKey("");
          }}>
            {RECEIVERS.map(([code, key]) => <option key={code} value={code}>{t(key)}</option>)}
          </select>
        </label>
        {receiver !== "clinic_system" && receiver !== "partner" && <small>{t("ops.integ.receiverNote")}</small>}
        {receiver === "partner" && (
          <>
            <label>{t("ops.integ.partnerKey")}
              <select value={partnerKey} onChange={(ev) => setPartnerKey(ev.target.value)} required>
                <option value="">-</option>
                {keys.map((c) => <option key={c.public_id} value={c.public_id}>{c.label}</option>)}
              </select>
            </label>
            <small>{t("ops.integ.partnerNote")}</small>
          </>
        )}
        {receiver !== "partner" && <fieldset>
          <legend>{t("ops.integ.whatToSend")}</legend>
          {allowed.map(([code, key]) => (
            <label key={code} className="check">
              <input type="checkbox" checked={topics.includes(code)}
                onChange={(ev) => setTopics(ev.target.checked ? [...topics, code] : topics.filter((topic) => topic !== code))} /> {t(key)}
            </label>
          ))}
        </fieldset>}
        {error && <div className="error" role="alert">{error}</div>}
        {secret && <div className="success" role="status">{t("ops.integ.addedSigningSecretBefore")}<b>{secret}</b>{t("ops.integ.addedSigningSecretAfter")}</div>}
        <div><button className="btn" type="submit" disabled={busy || (receiver === "partner" ? !partnerKey : topics.length === 0)}>{busy ? t("ops.integ.addingBtn") : t("ops.integ.addAddressBtn")}</button></div>
      </form>
    </Card>
  );
}

/** Outbound signed webhooks: addresses, and what happened to each delivery. Administrators only. */
export function Integrations() {
  const [endpoints, setEndpoints] = useState<WebhookEndpoint[] | null>(null);
  const [rows, setRows] = useState<WebhookDelivery[]>([]);
  const [more, setMore] = useState<string | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      setEndpoints(await listWebhooks());
      const page = await listWebhookDeliveries();
      setRows(page.deliveries); setMore(page.next_cursor ?? null);
      setError("");
    } catch (e) { setError(e instanceof Error ? e.message : t("ops.integ.couldNotLoad")); }
  }, []);
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);
  async function redrive(id: string) {
    try { await redriveDelivery(id); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
  }
  const parked = rows.filter((r) => r.state === "dead_letter");
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.integrations")}</h1>
        <p>{t("ops.integ.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <NewEndpoint onDone={load} />
        <Card title={t((endpoints?.length ?? 0) === 1 ? "ops.integ.addressCountOne" : "ops.integ.addressCountMany", { count: endpoints?.length ?? 0 })}>
          {endpoints === null ? <div className="empty">{t("common.loading")}</div> : endpoints.length === 0
            ? <div className="empty">{t("ops.integ.noAddressYet")}</div>
            : endpoints.map((e) => <EndpointRow key={e.public_id} e={e} onDone={load} />)}
        </Card>
        <Card title={t("ops.integ.recentDeliveriesTitle", { parked: parked.length ? t("ops.integ.gaveUpSuffix", { count: parked.length }) : "" })}>
          {rows.length === 0 ? <div className="empty">{t("ops.integ.nothingSentYet")}</div> : rows.map((d) => (
            <div key={d.public_id} className="appt">
              <div className="info">
                <b>{d.event_type} <Pill kind={DELIVERY_STATE[d.state].kind}>{t(DELIVERY_STATE[d.state].textKey)}</Pill></b>
                <small>{t(d.attempts === 1 ? "ops.integ.attemptsOne" : "ops.integ.attemptsMany", { count: d.attempts })}{d.last_status ? t("ops.integ.lastAnswer", { status: d.last_status }) : ""}{d.last_error ? `, ${d.last_error}` : ""}. {d.created_at.slice(0, 16).replace("T", " ")}{d.owner_name ? t("ops.integ.ownerSuffix", { name: d.owner_name }) : ""}{d.body_digest ? t("ops.integ.fingerprintSuffix", { digest: d.body_digest.slice(0, 10) }) : ""}</small>
              </div>
              {d.state === "dead_letter" && <button className="btn ghost" onClick={() => void redrive(d.public_id)}>{t("ops.integ.sendAgain")}</button>}
            </div>
          ))}
          {more && (
            <button className="btn ghost" onClick={() => void (async () => {
              try { const page = await listWebhookDeliveries(more); setRows([...rows, ...page.deliveries]); setMore(page.next_cursor ?? null); }
              catch (e) { setError(e instanceof Error ? e.message : t("ops.integ.couldNotLoadOlderDel")); }
            })()}>{t("ops.integ.showOlderDeliveries")}</button>
          )}
        </Card>
        <FhirQuarantineCard />
        <PartnerNoticesCard />
        <ImagingEvidenceCard />
        <Partners />
        <OffboardCard onDone={load} />
      </div>
    </>
  );
}
