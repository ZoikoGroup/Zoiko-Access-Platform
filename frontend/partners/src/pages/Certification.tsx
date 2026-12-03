import { useCallback, useEffect, useState } from "react";
import { applyForCertification, getCertification, type CertApplication } from "../api";
import { Card, Pill, type PillKind } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATUS: Record<CertApplication["status"], { text: MessageKey; kind: PillKind }> = {
  submitted: { text: "part.cert.waitingZoiko", kind: "warn" },
  accepted: { text: "part.cert.inCertification", kind: "info" },
  declined: { text: "part.cert.declined", kind: "bad" },
};
const STAGE: Record<string, { text: MessageKey; kind: PillKind }> = {
  sandbox: { text: "part.cert.stageSandbox", kind: "info" },
  certified: { text: "part.cert.stageCertified", kind: "warn" },
  live: { text: "part.cert.stageLive", kind: "ok" },
  suspended: { text: "part.cert.stageSuspended", kind: "bad" },
};

/** Ask Zoiko to certify your system, and follow each step (DEV-373). Three different Zoiko people stand
 *  behind a live system: who enrolled it, who certified it and who put it live. */
export function Certification() {
  const [rows, setRows] = useState<CertApplication[] | null>(null);
  const [form, setForm] = useState({ connector_key: "", profile_version: "1", note: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const load = useCallback(async () => {
    try { setRows(await getCertification()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); setRows([]); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(""); setDone("");
    try {
      await applyForCertification(form);
      setDone(t("part.cert.sent")); setForm({ ...form, note: "" }); await load();
    } catch (err) {
      const code = (err as { code?: string }).code;
      setError(code === "CONFLICT_VERSION" ? t("part.cert.alreadyWaiting")
        : code === "VALIDATION_FAILED" ? t("part.cert.checkFields")
        : err instanceof Error ? err.message : t("part.cert.couldNotSend"));
    } finally { setBusy(false); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.cert.title")}</h1>
        <p>{t("part.cert.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <div className="grid">
        <Card title={t("part.cert.apply")} sub={t("part.cert.applySub")}>
          <form className="add-form" onSubmit={(e) => void submit(e)}>
            <label>{t("part.cert.systemName")}<input value={form.connector_key} maxLength={64} placeholder="acme-lab" required onChange={(e) => setForm({ ...form, connector_key: e.target.value.trim().toLowerCase() })} /></label>
            <label>{t("part.cert.version")}<input value={form.profile_version} maxLength={32} required onChange={(e) => setForm({ ...form, profile_version: e.target.value.trim() })} /></label>
            <label>{t("part.cert.note")}<input value={form.note} maxLength={300} onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
            <div><button className="btn" type="submit" disabled={busy}>{busy ? t("part.cert.sending") : t("part.cert.applyButton")}</button></div>
          </form>
        </Card>
        <Card title={t("part.cert.yours")}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0 ? <div className="empty">{t("part.cert.none")}</div> : rows.map((a) => (
            <div key={a.id} className="appt">
              <div className="info">
                <b>{t("part.cert.systemVersion", { system: a.connector_key, version: a.profile_version })} <Pill kind={STATUS[a.status].kind}>{t(STATUS[a.status].text)}</Pill>
                  {a.stage && <> <Pill kind={STAGE[a.stage]?.kind ?? "info"}>{STAGE[a.stage] ? t(STAGE[a.stage].text) : a.stage}</Pill></>}</b>
                <small>{t("part.cert.sentOn", { date: new Date(a.created_at).toLocaleDateString() })}{a.note ? ` ${t("part.cert.youWrote", { note: a.note })}` : ""}</small>
                {a.status === "declined" && a.decision_note && <small>{t("part.cert.reason", { reason: a.decision_note })}</small>}
                {a.status === "submitted" && !a.known_here && <small>{t("part.cert.notInstalled")}</small>}
              </div>
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
