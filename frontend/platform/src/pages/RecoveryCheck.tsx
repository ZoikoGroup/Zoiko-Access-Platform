import { useState } from "react";
import { checkBackup, checkFailover, checkRestore, readLogReach, type BackupCoverage, type FailoverVerdict, type RestoreGap } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
// A dry-run check before moving the service or restoring (A-08, D-03, D-04, D-05; DEV-755).

const VETO = (code: string) => t(`plat.recovery.veto_${code}` as "plat.recovery.veto_plan_unclear");

export function RecoveryCheck() {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [verdict, setVerdict] = useState<FailoverVerdict | null>(null);
  const [gap, setGap] = useState<RestoreGap | null>(null);
  const [f, setF] = useState({ from: "", to: "", policy: "", vendor: "", total: "3", down: "", fenced: false, epoch: "", last: "" });
  const [r, setR] = useState({ asked: "", reach: "" });
  const [b, setB] = useState({ last: "" });
  const [backup, setBackup] = useState<BackupCoverage | null>(null);
  const [readNote, setReadNote] = useState("");
  const whole = (v: string) => (/^\d+$/.test(v.trim()) ? Number(v) : -1);

  async function run(work: () => Promise<void>) {
    setBusy(true); setError("");
    try { await work(); } catch (e) {
      setError((e as { code?: string }).code === "VALIDATION_FAILED" ? t("plat.recovery.error") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }

  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.recovery.title")}</h1>
        <p>{t("plat.recovery.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <Card title={t("plat.recovery.failoverTitle")} sub={t("plat.recovery.failoverSub")}>
        <form onSubmit={(e) => { e.preventDefault(); void run(async () => {
          setVerdict((await checkFailover({
            source_country: f.from.trim(), target_country: f.to.trim(),
            target_policy: f.policy.split(",").map((c) => c.trim()).filter(Boolean), vendor: f.vendor.trim(),
            witnesses_total: whole(f.total), witnesses_down: whole(f.down), old_primary_fenced: f.fenced,
            fence_epoch: whole(f.epoch), last_fence_epoch: whole(f.last),
          })).verdict);
        }); }} style={{ display: "grid", gap: 8, maxWidth: 520 }}>
          <label>{t("plat.recovery.from")}<input className="field" value={f.from} maxLength={2} placeholder="GB" onChange={(e) => setF({ ...f, from: e.target.value })} /></label>
          <label>{t("plat.recovery.to")}<input className="field" value={f.to} maxLength={2} placeholder="GB" onChange={(e) => setF({ ...f, to: e.target.value })} /></label>
          <label>{t("plat.recovery.policy")}<input className="field" value={f.policy} placeholder="GB" onChange={(e) => setF({ ...f, policy: e.target.value })} /></label>
          <label>{t("plat.recovery.vendor")}<input className="field" value={f.vendor} placeholder="aws" onChange={(e) => setF({ ...f, vendor: e.target.value })} /></label>
          <label>{t("plat.recovery.witnessesTotal")}<input className="field" inputMode="numeric" value={f.total} onChange={(e) => setF({ ...f, total: e.target.value })} /></label>
          <label>{t("plat.recovery.witnessesDown")}<input className="field" inputMode="numeric" value={f.down} onChange={(e) => setF({ ...f, down: e.target.value })} /></label>
          <label style={{ display: "flex", gap: 8, alignItems: "center" }}><input type="checkbox" checked={f.fenced} onChange={(e) => setF({ ...f, fenced: e.target.checked })} />{t("plat.recovery.fenced")}</label>
          <label>{t("plat.recovery.epoch")}<input className="field" inputMode="numeric" value={f.epoch} onChange={(e) => setF({ ...f, epoch: e.target.value })} /></label>
          <label>{t("plat.recovery.lastEpoch")}<input className="field" inputMode="numeric" value={f.last} onChange={(e) => setF({ ...f, last: e.target.value })} /></label>
          <div><button className="btn" type="submit" disabled={busy}>{t("plat.recovery.run")}</button></div>
        </form>
        {verdict && (
          <div role="status" style={{ marginTop: 12 }}>
            <p><Pill kind={verdict.allowed ? "ok" : "bad"}>{verdict.allowed ? t("plat.recovery.allowed") : t("plat.recovery.vetoed")}</Pill></p>
            {verdict.vetoes.map((v) => <p key={v}>{VETO(v)}</p>)}
            {verdict.continuity && <p><b>{t("plat.recovery.continuity")}</b></p>}
          </div>
        )}
      </Card>
      <Card title={t("plat.recovery.backupTitle")} sub={t("plat.recovery.backupSub")}>
        <form onSubmit={(e) => { e.preventDefault(); void run(async () => { setBackup((await checkBackup(b.last.trim())).backup); }); }}
          style={{ display: "grid", gap: 8, maxWidth: 520 }}>
          <label>{t("plat.recovery.lastBackup")}<input className="field" value={b.last} onChange={(e) => setB({ last: e.target.value })} /></label>
          <div><button className="btn" type="submit" disabled={busy || !b.last.trim()}>{t("plat.recovery.checkBackup")}</button></div>
        </form>
        {backup && (
          <div role="status" style={{ marginTop: 12 }}>
            <p><Pill kind={backup.covered ? "ok" : "bad"}>{backup.covered ? t("plat.recovery.backupCovered") : t("plat.recovery.backupAtRisk")}</Pill></p>
            <p>{t(backup.covered ? "plat.recovery.backupOk" : "plat.recovery.backupBad", { hours: backup.age_hours, allowed: backup.allowed_hours })}</p>
          </div>
        )}
      </Card>
      <Card title={t("plat.recovery.restoreTitle")} sub={t("plat.recovery.restoreSub")}>
        <form onSubmit={(e) => { e.preventDefault(); void run(async () => { setGap((await checkRestore(r.asked.trim(), r.reach.trim())).restore); }); }}
          style={{ display: "grid", gap: 8, maxWidth: 520 }}>
          <label>{t("plat.recovery.asked")}<input className="field" value={r.asked} onChange={(e) => setR({ ...r, asked: e.target.value })} /></label>
          <label>{t("plat.recovery.reach")}<input className="field" value={r.reach} onChange={(e) => setR({ ...r, reach: e.target.value })} /></label>
          <div>
            <button className="btn ghost" type="button" disabled={busy}
              onClick={() => void run(async () => {
                const { logs } = await readLogReach();
                if (logs.reach) { setR((cur) => ({ ...cur, reach: logs.reach ?? "" })); setReadNote(t("plat.recovery.readFrom", { source: t(`plat.recovery.source_${logs.source}` as "plat.recovery.source_unknown") })); }
                else setReadNote(t("plat.recovery.readNone"));
              })}>{t("plat.recovery.readLogs")}</button>
            {readNote && <p role="status" className="muted">{readNote}</p>}
          </div>
          <div><button className="btn" type="submit" disabled={busy || !r.asked.trim() || !r.reach.trim()}>{t("plat.recovery.measure")}</button></div>
        </form>
        {gap && (
          <div role="status" style={{ marginTop: 12 }}>
            <p><Pill kind={gap.within_objective ? "ok" : "bad"}>{gap.within_objective ? t("plat.recovery.inObjective") : t("plat.recovery.pastObjective")}</Pill></p>
            <p>{t(gap.within_objective ? "plat.recovery.gapOk" : "plat.recovery.gapBad", { seconds: gap.gap_seconds, objective: gap.objective_seconds })}</p>
            <p>{t("plat.recovery.restoredTo", { time: gap.restored_to.slice(0, 16).replace("T", " ") })}</p>
          </div>
        )}
      </Card>
    </>
  );
}
