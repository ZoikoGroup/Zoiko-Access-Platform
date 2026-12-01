import { useState } from "react";
import { addHook, getDeliveriesPage, getHooks, hookStep } from "../api";
import type { Hook } from "../types";
import { Card, Pill, Table } from "../ui";
import { t } from "@shared/i18n";
import { OlderButton, usePagedLoad } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { Gate, useLoad } from "../useLoad";

const STATE: Record<string, MessageKey> = {
  pending_verification: "part.hook.notVerified", active: "part.hook.active", paused: "part.hook.paused", revoked: "part.hook.revoked",
};
const DELIVERY: Record<string, MessageKey> = {
  pending: "part.hook.waiting", retrying: "part.hook.retrying", delivered: "part.hook.delivered", dead_letter: "part.hook.gaveUp",
};
const word = (map: Record<string, MessageKey>, key: string) => (map[key] ? t(map[key]) : key);

function Row({ h, onChanged }: { h: Hook; onChanged: (said?: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(step: "verify" | "pause" | "resume" | "revoke" | "rotate-secret") {
    setBusy(true); setError("");
    try {
      const done = await hookStep(h.public_id, step);
      onChanged(done.secret ? t("part.hook.newSecretFor", { label: h.label, secret: done.secret }) : undefined);
    } catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt">
      <div className="info">
        <b>{h.label} <Pill kind={h.state === "active" ? "ok" : "warn"}>{word(STATE, h.state)}</Pill></b>
        <small>{h.url} · {h.topics.join(", ") || t("part.hook.noTopics")}{h.failure_streak > 0 ? ` · ${t("part.hook.failures", { n: h.failure_streak })}` : ""}</small>
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {h.state !== "revoked" && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {h.state === "pending_verification" && <button className="btn" disabled={busy} onClick={() => void run("verify")}>{t("part.hook.verify")}</button>}
          {h.state === "active" && <button className="btn ghost" disabled={busy} onClick={() => void run("pause")}>{t("part.hook.pause")}</button>}
          {h.state === "paused" && <button className="btn ghost" disabled={busy} onClick={() => void run("resume")}>{t("part.hook.resume")}</button>}
          <button className="btn ghost" disabled={busy} onClick={() => void run("rotate-secret")}>{t("part.hook.newSecret")}</button>
          <button className="btn ghost" disabled={busy} onClick={() => void run("revoke")}>{t("part.code.revoke")}</button>
        </div>
      )}
    </div>
  );
}

function Add({ onDone }: { onDone: (said?: string) => void }) {
  const [label, setLabel] = useState("");
  const [url, setUrl] = useState("https://");
  const [topics, setTopics] = useState("booking.");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      const made = await addHook(label, url, topics.split(/[\s,;]+/).filter(Boolean));
      setLabel("");
      onDone(t("part.hook.secretOnce", { label: made.label, secret: made.secret ?? "" }));
    } catch (err) {
      setError((err as { code?: string }).code === "VALIDATION_FAILED"
        ? t("part.hook.checkAddress")
        : err instanceof Error ? err.message : t("part.hook.couldNotAdd"));
    } finally { setBusy(false); }
  }
  return (
    <form className="ref-form" onSubmit={(e) => void submit(e)}>
      <label>{t("find.name")}<input className="field" value={label} onChange={(e) => setLabel(e.target.value)} required maxLength={80} /></label>
      <label>{t("part.hook.address")}<input className="field" type="url" value={url} onChange={(e) => setUrl(e.target.value)} required /></label>
      <label>{t("part.hook.topics")}<input className="field" value={topics} onChange={(e) => setTopics(e.target.value)} required /></label>
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn" type="submit" disabled={busy || !label.trim()}>{busy ? t("part.adding") : t("part.hook.add")}</button>
    </form>
  );
}

export function Webhooks() {
  const [n, setN] = useState(0);
  const [said, setSaid] = useState("");
  return <WebhooksInner key={n} said={said} onChanged={(m) => { setSaid(m ?? ""); setN(n + 1); }} />;
}

function WebhooksInner({ onChanged, said }: { onChanged: (said?: string) => void; said: string }) {
  const hooks = useLoad(getHooks, 60_000);
  const firstDeliveries = useLoad(() => getDeliveriesPage(), 30_000);
  const deliveries = usePagedLoad(firstDeliveries, (c) => getDeliveriesPage(c), (p) => p.deliveries, (d) => d.public_id);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.nav.webhooks")}</h1>
        <p>{t("part.hook.lead")}</p>
      </div></div>
      {said && <div className="notice" role="status" data-testid="secret-note">{said}</div>}
      <div className="grid">
        <Card title={t("part.hook.yours")}><Gate result={hooks}>{(rows) => rows.length === 0 ? <div className="empty">{t("part.hook.none")}</div> : rows.map((h) => <Row key={h.public_id} h={h} onChanged={onChanged} />)}</Gate></Card>
        <Card title={t("part.hook.addTitle")}><Add onDone={onChanged} /></Card>
        <Card title={t("part.hook.recent")}>
          <Gate result={deliveries.result}>
            {(rows) => (
              <>
                <Table label={t("part.hook.recent")} headers={[t("part.hook.event"), t("part.hook.result"), t("part.hook.tries"), t("clin.ref.colSent")]}
                  rows={rows.map((d) => [d.event_type, word(DELIVERY, d.state), String(d.attempts), d.created_at.slice(0, 16).replace("T", " ")])}
                  empty={t("part.hook.nothingSent")} />
                <OlderButton hasMore={deliveries.hasMore} busy={deliveries.busy} error={deliveries.error} label={t("common.showOlderDeliveries")} onMore={deliveries.more} />
              </>
            )}
          </Gate>
        </Card>
      </div>
    </>
  );
}
