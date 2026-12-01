import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getDeath, recordDeath, withdrawDeath, type DeathInfo } from "../api";
import { Card } from "../ui";

const SOURCES: [string, MessageKey][] = [
  ["death_certificate", "ops.death.srcCert"],
  ["hospital_notice", "ops.death.srcHospital"],
  ["family_notice", "ops.death.srcFamily"],
  ["other", "ops.death.srcOther"],
];

/** Recording that a patient has died (DEV-333): an administrator records it, a second one withdraws a mistake. */
export function PatientDeath({ person, onChanged }: { person: string; onChanged: () => void }) {
  const [info, setInfo] = useState<DeathInfo | null>(null);
  const [day, setDay] = useState("");
  const [source, setSource] = useState("death_certificate");
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => { getDeath(person).then((r) => setInfo(r.death)).catch(() => setInfo(null)); }, [person]);
  async function run(fn: () => Promise<{ death: DeathInfo; bookings_cancelled?: number; waitlist_closed?: number; requests_cancelled?: number }>, done: (n: number, w: number, q: number) => string) {
    setBusy(true); setError(""); setNotice("");
    try { const r = await fn(); setInfo({ ...info, ...r.death } as DeathInfo); setNotice(done(r.bookings_cancelled ?? 0, r.waitlist_closed ?? 0, r.requests_cancelled ?? 0)); onChanged(); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? t("ops.death.errFuture") : code === "POLICY_DENIED" ? t("ops.death.errPolicy") : code === "CONFLICT_VERSION" ? t("ops.death.errConflict") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  if (!info) return null;
  const srcKey = SOURCES.find(([k]) => k === info.source)?.[1];
  return (
    <Card title={t("ops.death.title")}>
      {info.died_on ? (
        <>
          <p>{t("ops.death.recordedPart1")}<b>{info.died_on}</b>{t("ops.death.recordedPart2", { source: srcKey ? t(srcKey) : (info.source ?? ""), by: info.recorded_by_name || t("ops.death.anAdmin") })}</p>
          {info.can_record && !info.recorded_by_me && (
            <button className="btn ghost" disabled={busy} onClick={() => void run(() => withdrawDeath(person, "recorded_in_error"), () => t("ops.death.withdrawnMsg"))}>
              {t("ops.death.withdrawBtn")}
            </button>
          )}
          {info.recorded_by_me && <small>{t("ops.death.onlyOtherWithdraw")}</small>}
        </>
      ) : info.can_record ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <label>{t("ops.death.dateOfDeath")} <input className="field" type="date" value={day} onChange={(e) => setDay(e.target.value)} /></label>
          <label>{t("ops.death.howClinicKnows")}{" "}
            <select value={source} onChange={(e) => setSource(e.target.value)}>
              {SOURCES.map(([k, key]) => <option key={k} value={k}>{t(key)}</option>)}
            </select>
          </label>
          <label><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} />{t("ops.death.confirmBox")}</label>
          <div><button className="btn" disabled={busy || !day || !sure} onClick={() => void run(() => recordDeath(person, day, source), (n, w, q) => t("ops.death.recordedDone", {
            bookings: t(n === 1 ? "ops.death.apptCountOne" : "ops.death.apptCountMany", { count: n }),
            requests: t(q === 1 ? "ops.death.labCountOne" : "ops.death.labCountMany", { count: q }),
            waitlist: t(w === 1 ? "ops.death.wlCountOne" : "ops.death.wlCountMany", { count: w }),
          }))}>{t("ops.death.recordBtn")}</button></div>
        </div>
      ) : <p>{t("ops.death.noneRecorded")}</p>}
      {notice && <div className="notice" role="status">{notice}</div>}
      {error && <div className="error" role="alert">{error}</div>}
    </Card>
  );
}
