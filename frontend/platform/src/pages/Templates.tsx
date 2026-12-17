import { useCallback, useEffect, useState } from "react";
import { getTemplates, signTemplate, type MessageTemplate, type TemplatesData } from "../api";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
// Message templates (DEV-386, GHE-16 WF-15): every email and text Zoiko sends is fixed wording with
// named gaps. A version is sent only after a safety officer (clinical) AND a different person for
// privacy approve it; until then messages built from it are held, and go the moment it is approved.

const CLASS: Record<string, string> = translated({
  security: "plat.templates.securityNotice", service: "plat.templates.serviceUpdate", clinical_alert: "plat.templates.clinicalAlert", admin: "plat.templates.staffAdmin",
});
const MODE: Record<string, string> = translated({
  enforce: "plat.templates.enforcedMessagesFromAn",
  report: "plat.templates.reportOnlyDevelopmentSent",
  off: "plat.egress.offNotChecked",
});

/** Line-by-line: what was approved before, and what it says now. */
function Diff({ before, now }: { before: string; now: string }) {
  const old = new Set(before.split("\n"));
  const fresh = new Set(now.split("\n"));
  return (
    <pre style={{ whiteSpace: "pre-wrap", fontSize: 13, margin: 0 }} aria-label={t("plat.templates.changesSinceTheLast")}>
      {before.split("\n").filter((l) => !fresh.has(l)).map((l, i) => <div key={`o${i}`} style={{ color: "var(--bad)" }}>- {l}</div>)}
      {now.split("\n").filter((l) => !old.has(l)).map((l, i) => <div key={`n${i}`} style={{ color: "var(--ok)" }}>+ {l}</div>)}
    </pre>
  );
}

function Row({ tpl, mayAs, onSigned }: { tpl: MessageTemplate; mayAs: string[]; onSigned: (m: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  async function sign(as: "clinical" | "privacy") {
    setBusy(true); setError("");
    try {
      const r = await signTemplate(tpl.channel, tpl.key, as);
      onSigned(r.approved ? `${tpl.key} approved${r.released ? `: ${r.released} held message(s) sent` : ""}.` : t("plat.templates.keyYourSignOff", { key: tpl.key }));
    } catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "POLICY_DENIED" ? t("plat.templates.youCannotGiveBoth")
        : code === "CONFLICT_VERSION" ? t("plat.templates.thatSignOffWas") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b><code>{tpl.key}</code> · {tpl.channel} · {CLASS[tpl.class] ?? tpl.class}{" "}
          <Pill kind={tpl.approved ? "ok" : "warn"}>{tpl.approved ? t("claims.approved") : t("plat.templates.notApproved")}</Pill>
          {tpl.held > 0 && <> <Pill kind="bad">{tpl.held} held</Pill></>}
          {tpl.length && <> <Pill kind={tpl.length.fits ? (tpl.length.parts > 1 ? "warn" : "info") : "bad"}>
            {t(tpl.length.parts === 1 ? "plat.templates.textPartsOne" : "plat.templates.textPartsMany", { parts: tpl.length.parts })}
          </Pill></>}</b>
        {tpl.length && (
          <small>{t(tpl.length.encoding === "gsm7" ? "plat.templates.textGsm" : "plat.templates.textUnicode", { units: tpl.length.units })}
            {!tpl.length.fits && <> {t("plat.templates.textTooLong", { max: tpl.length.max_parts })}</>}</small>
        )}
        <small>Version {tpl.version} · gaps: {tpl.variables.length ? tpl.variables.join(", ") : "none"} · health information: {tpl.exposure}
          {tpl.clinical_by ? t("plat.templates.clinicalClinicalBy", { clinical_by: tpl.clinical_by }) : ""}{tpl.privacy_by ? t("plat.templates.privacyPrivacyBy", { privacy_by: tpl.privacy_by }) : ""}</small>
      </div>
      <div><button className="btn ghost" onClick={() => setOpen(!open)}>{open ? t("plat.templates.hideTheWording") : t("plat.templates.readTheWording")}</button></div>
      {open && (
        <>
          <pre style={{ whiteSpace: "pre-wrap", fontSize: 13, background: "var(--bg)", padding: 10, borderRadius: 8 }}>{tpl.wording}</pre>
          {tpl.previous_wording && !tpl.approved && (
            <div><small>{t("plat.templates.changedSinceTheLast")}</small><Diff before={tpl.previous_wording} now={tpl.wording} /></div>
          )}
        </>
      )}
      {!tpl.approved && (
        <div className="form-row">
          {mayAs.includes("clinical") && !tpl.clinical_by && <button className="btn" disabled={busy} onClick={() => void sign("clinical")}>{t("plat.templates.approveAsClinicalSafety")}</button>}
          {mayAs.includes("privacy") && !tpl.privacy_by && <button className="btn" disabled={busy} onClick={() => void sign("privacy")}>{t("plat.templates.approveAsPrivacy")}</button>}
        </div>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}

export function Templates() {
  const [data, setData] = useState<TemplatesData | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const load = useCallback(async () => {
    try { setData(await getTemplates()); } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const waiting = (data?.templates ?? []).filter((tpl) => !tpl.approved).length;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.templates.messageTemplates")}</h1>
        <p>{t("plat.templates.everyEmailAndText")}</p>
        {data && <p><Pill kind={data.mode === "enforce" ? "ok" : "warn"}>{data.mode}</Pill> {MODE[data.mode] ?? ""} {waiting} not approved.</p>}
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <Card title={t("plat.templates.templates")} sub={t("plat.templates.notApprovedFirst")}>
        {!data ? <p>{t("common.loading")}</p> : [...data.templates].sort((a, b) => Number(a.approved) - Number(b.approved)).map((tpl) => (
          <Row key={`${tpl.channel}:${tpl.key}`} tpl={tpl} mayAs={data.may_sign_as} onSigned={(m) => { setDone(m); void load(); }} />
        ))}
      </Card>
    </>
  );
}
