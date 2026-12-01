import { useCallback, useEffect, useState } from "react";
import { ApiError, getMatrix, importMatrixSeed, type MatrixData } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
const STANDING: Record<string, { text: string; kind: "ok" | "warn" | "bad" }> = {
  met: { text: "Met", kind: "ok" }, partly: { text: "Partly", kind: "warn" }, not_built: { text: "Not built", kind: "bad" },
};

/** The requirements matrix: each requirement of the specifications and how far it is met. */
export function Matrix({ canWrite }: { canWrite: boolean }) {
  const [data, setData] = useState<MatrixData | null>(null);
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try { setData(await getMatrix(source, status)); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : "Could not load"); }
  }, [source, status]);
  useEffect(() => { void load(); }, [load]);

  async function seed() {
    setBusy(true); setError(""); setDone("");
    try {
      const c = await importMatrixSeed();
      setDone(`Loaded: ${c.added} added, ${c.changed} changed, ${c.unchanged} already there.`);
      await load();
    } catch (e) { setError(e instanceof ApiError && e.code === "POLICY_DENIED" ? "Your account may not load requirements." : e instanceof Error ? e.message : "That did not work"); }
    finally { setBusy(false); }
  }
  const sources = data ? Object.keys(data.summary) : [];
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.matrix.requirementsMatrix")}</h1>
        <p>{t("plat.matrix.eachRequirementTakenFrom")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <div className="grid">
        <Card title={t("plat.matrix.howFarEachSpecification")} action={canWrite ? <button className="btn ghost" disabled={busy} onClick={() => void seed()}>{t("plat.matrix.loadTheDeveloperS")}</button> : undefined}>
          {!data ? <div className="empty">{t("common.loading")}</div> : sources.length === 0 ? <div className="empty">{t("plat.incidents.nothingRecordedYet")}</div> : sources.map((s) => {
            const c = data.summary[s];
            return (
              <div key={s} className="appt"><div className="info">
                <b>{s}</b>
                <small>{c.total} requirements: {c.met} met, {c.partly} partly, {c.not_built} not built ({Math.round((c.met / c.total) * 100)}% met).</small>
              </div></div>
            );
          })}
        </Card>
        <Card title={`Requirements (${data?.requirements.length ?? 0})`}>
          <div className="form-row">
            <label>{t("plat.matrix.specification")}<select value={source} onChange={(e) => setSource(e.target.value)}>
                <option value="">{t("find.all")}</option>{sources.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </label>
            <label>{t("plat.matrix.standing")}<select value={status} onChange={(e) => setStatus(e.target.value)}>
                <option value="">{t("find.all")}</option><option value="met">{t("plat.matrix.met")}</option><option value="partly">{t("plat.matrix.partly")}</option><option value="not_built">{t("plat.matrix.notBuilt")}</option>
              </select>
            </label>
          </div>
          {data?.requirements.map((r) => (
            <div key={r.public_id} className="appt"><div className="info">
              <b>{r.source} {r.req_id} <Pill kind={STANDING[r.status].kind}>{STANDING[r.status].text}</Pill></b>
              <small>{r.title}</small>
              {r.evidence && <small>{r.evidence}</small>}
            </div></div>
          ))}
        </Card>
      </div>
    </>
  );
}
