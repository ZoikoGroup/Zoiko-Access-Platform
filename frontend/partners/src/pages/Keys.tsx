import { useState } from "react";
import { addKey, getKeys, keyStep } from "../api";
import type { PartnerKey } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { Gate, useLoad } from "../useLoad";

const STATE: Record<string, MessageKey> = { pending: "part.key.pending", active: "part.hook.active", suspended: "part.team.suspended", revoked: "part.hook.revoked" };
const CHECK_NAME: Record<"identity" | "legal" | "security" | "licence", MessageKey> = { identity: "part.key.identity", legal: "part.key.legal", security: "part.key.security", licence: "part.key.licence" };

function Row({ k, onChanged }: { k: PartnerKey; onChanged: (secret?: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(step: "suspend" | "resume" | "revoke" | "rotate-secret" | "issue-secret") {
    setBusy(true); setError("");
    try {
      const done = await keyStep(k.public_id, step);
      onChanged(done.secret ? t(step === "issue-secret" ? "part.key.secretOnce" : "part.key.newSecretOnce", { label: k.label, secret: done.secret }) : undefined);
    } catch (err) { setError(err instanceof Error ? err.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt">
      <div className="info">
        <b>{k.label} <Pill kind={k.state === "active" ? "ok" : "warn"}>{STATE[k.state] ? t(STATE[k.state]) : k.state}</Pill></b>
        {k.state === "pending" && (
          <small data-testid="checks">{t("part.key.threeChecks")} {(Object.keys(CHECK_NAME) as (keyof typeof CHECK_NAME)[]).filter((c) => c !== "licence" || "licence" in k.checks).map((c) => `${t(CHECK_NAME[c])} ${k.checks[c] ? t("part.key.done") : t("part.hook.waiting")}`).join(", ")}.</small>
        )}
        <small>{k.environment === "sandbox" ? t("part.key.sandboxKey") : t("part.key.liveKey")} · {t("part.key.may", { what: (k.scopes ?? ["events:send"]).map((x) => x === "catalog:read" ? t("part.key.readServices") : x === "orders:read" ? t("part.key.readOrders") : t("part.key.sendEvents")).join(t("part.key.and")) })}</small>
        <small>{t("part.key.idLine", { id: k.key_id, types: k.allowed_types.join(", ") || t("part.key.nothing"), rate: k.rate_per_minute })}{k.last_used_at ? ` · ${t("part.key.lastUsed", { when: k.last_used_at.slice(0, 16).replace("T", " ") })}` : ` · ${t("part.key.neverUsed")}`}</small>
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {k.state === "pending" && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button className="btn" disabled={busy || !k.checks.identity || !k.checks.legal || !k.checks.security || !k.checks.sandbox_test || ("licence" in k.checks && !k.checks.licence)} onClick={() => void run("issue-secret")}>{t("part.key.getSecret")}</button>
          <button className="btn ghost" disabled={busy} onClick={() => void run("revoke")}>{t("part.code.revoke")}</button>
        </div>
      )}
      {k.state !== "revoked" && k.state !== "pending" && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {k.state === "active"
            ? <button className="btn ghost" disabled={busy} onClick={() => void run("suspend")}>{t("part.team.suspend")}</button>
            : <button className="btn ghost" disabled={busy} onClick={() => void run("resume")}>{t("part.hook.resume")}</button>}
          <button className="btn ghost" disabled={busy} onClick={() => void run("rotate-secret")}>{t("part.hook.newSecret")}</button>
          <button className="btn ghost" disabled={busy} onClick={() => void run("revoke")}>{t("part.code.revoke")}</button>
        </div>
      )}
    </div>
  );
}

function Add({ onDone }: { onDone: (secret?: string) => void }) {
  const [label, setLabel] = useState("");
  const [types, setTypes] = useState("partner.booking.");
  const [scopes, setScopes] = useState<string[]>(["events:send"]);
  const [environment, setEnvironment] = useState<"live" | "sandbox">("sandbox");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      const made = await addKey(label, types.split(/[\s,;]+/).filter(Boolean), scopes, environment);
      setLabel("");
      onDone(t("part.key.added", { label: made.label }));
    } catch (err) {
      setError((err as { code?: string }).code === "VALIDATION_FAILED" ? t("part.key.checkTypes") : err instanceof Error ? err.message : t("part.key.couldNotAdd"));
    } finally { setBusy(false); }
  }
  return (
    <form className="ref-form" onSubmit={(e) => void submit(e)}>
      <label>{t("find.name")}<input className="field" value={label} onChange={(e) => setLabel(e.target.value)} required maxLength={80} /></label>
      <label>{t("part.key.types")}<input className="field" value={types} onChange={(e) => setTypes(e.target.value)} required /></label>
      <fieldset style={{ border: 0, padding: 0 }}>
        <legend>{t("part.key.mayDo")}</legend>
        {([["events:send", "part.key.scopeSend"], ["catalog:read", "part.key.scopeRead"], ["orders:read", "part.key.scopeOrders"]] as [string, MessageKey][]).map(([code, text]) => (
          <label key={code} style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <input type="checkbox" checked={scopes.includes(code)}
              onChange={(e) => setScopes((cur) => e.target.checked ? [...cur, code] : cur.filter((x) => x !== code))} />
            {t(text)}
          </label>
        ))}
      </fieldset>
      <label>{t("part.key.environment")}
        <select className="field" value={environment} onChange={(e) => setEnvironment(e.target.value as "live" | "sandbox")}>
          <option value="sandbox">{t("part.key.envSandbox")}</option>
          <option value="live">{t("part.key.envLive")}</option>
        </select>
      </label>
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn" type="submit" disabled={busy || !label.trim() || scopes.length === 0}>{busy ? t("part.adding") : t("part.key.add")}</button>
    </form>
  );
}

export function Keys() {
  const [n, setN] = useState(0);
  const [said, setSaid] = useState("");
  return <KeysInner key={n} said={said} onChanged={(m) => { setSaid(m ?? ""); setN(n + 1); }} />;
}

function KeysInner({ onChanged, said }: { onChanged: (said?: string) => void; said: string }) {
  const keys = useLoad(getKeys, 60_000);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.nav.keys")}</h1>
        <p>{t("part.key.lead")}</p>
      </div></div>
      {said && <div className="notice" role="status" data-testid="secret-note">{said}</div>}
      <div className="grid">
        <Card title={t("part.key.yours")}><Gate result={keys}>{(rows) => rows.length === 0 ? <div className="empty">{t("part.key.none")}</div> : rows.map((k) => <Row key={k.public_id} k={k} onChanged={onChanged} />)}</Gate></Card>
        <Card title={t("part.key.addTitle")}><Add onDone={onChanged} /></Card>
      </div>
    </>
  );
}
