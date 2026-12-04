import { useCallback, useEffect, useState } from "react";
import { ApiError, getMatrix, importMatrixSeed, updateRequirement, type MatrixData } from "../api";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
const STANDING: Record<string, { text: string; kind: "ok" | "warn" | "bad" }> = translated({
  met: { text: "plat.matrix.met", kind: "ok" }, partly: { text: "plat.matrix.partly", kind: "warn" }, not_built: { text: "plat.matrix.notBuilt", kind: "bad" },
});

type Requirement = MatrixData["requirements"][number];

/** One requirement, and (for regional support) changing how far it is met. */
function Row({ r, canWrite, onDone }: { r: Requirement; canWrite: boolean; onDone: () => Promise<void> }) {
  const [editing, setEditing] = useState(false);
  const [status, setStatus] = useState<string>(r.status);
  const [evidence, setEvidence] = useState(r.evidence);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try { await updateRequirement(r.public_id, status, evidence); setEditing(false); await onDone(); }
    catch (err) {
      const code = err instanceof ApiError ? err.code : "";
      setError(code === "VALIDATION_FAILED" ? t("plat.matrix.toMarkItMet")
        : code === "POLICY_DENIED" ? t("plat.matrix.yourAccountMayNot")
        : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  return (
    <div className="appt">
      <div className="info">
        <b>{r.source} {r.req_id} <Pill kind={STANDING[r.status].kind}>{STANDING[r.status].text}</Pill></b>
        <small>{r.title}</small>
        {r.evidence && <small>{r.evidence}</small>}
      </div>
      {canWrite && !editing && (
        <button className="btn ghost" onClick={() => { setStatus(r.status); setEvidence(r.evidence); setEditing(true); }}>{t("plat.matrix.update")}<span className="sr-only"> {r.source} {r.req_id}</span>
        </button>
      )}
      {editing && (
        <form className="add-form" style={{ flexBasis: "100%" }} onSubmit={(e) => void save(e)}>
          <label>{t("plat.matrix.standingOf", { source: r.source, id: r.req_id })}
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="met">{t("plat.matrix.met")}</option><option value="partly">{t("plat.matrix.partly")}</option><option value="not_built">{t("plat.matrix.notBuilt")}</option>
            </select>
          </label>
          <label>{t("ops.services.evidenceLabel")}<textarea value={evidence} maxLength={1000} onChange={(e) => setEvidence(e.target.value)} />
          </label>
          {error && <div className="error" role="alert">{error}</div>}
          <div className="row">
            <button className="btn" type="submit" disabled={busy}>{busy ? t("insurance.saving") : t("profile.save")}</button>
            <button type="button" className="btn ghost" onClick={() => { setEditing(false); setError(""); }}>{t("notes.close")}</button>
          </div>
        </form>
      )}
    </div>
  );
}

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
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, [source, status]);
  useEffect(() => { void load(); }, [load]);

  async function seed() {
    setBusy(true); setError(""); setDone("");
    try {
      const c = await importMatrixSeed();
      setDone(t("plat.matrix.loadedAddedAddedChanged", { added: c.added, changed: c.changed, unchanged: c.unchanged }));
      await load();
    } catch (e) { setError(e instanceof ApiError && e.code === "POLICY_DENIED" ? t("plat.matrix.yourAccountMayNot2") : e instanceof Error ? e.message : t("common.didNotWork")); }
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
          {data?.requirements.map((r) => <Row key={r.public_id} r={r} canWrite={canWrite} onDone={load} />)}
        </Card>
      </div>
    </>
  );
}
