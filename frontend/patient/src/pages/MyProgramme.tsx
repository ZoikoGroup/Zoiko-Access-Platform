import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { getMyProgrammes, joinProgramme, leaveProgramme, type MyProgramme } from "../api";
import { Card } from "../ui";

export function MyProgramme() {
  const [rows, setRows] = useState<MyProgramme[] | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const load = () => getMyProgrammes().then(setRows).catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  useEffect(() => { void load(); }, []);
  async function join() {
    setBusy(true); setError(""); setDone("");
    try { const p = await joinProgramme(code); setCode(""); setDone(t("programme.joined", { employer: p.employer })); await load(); }
    catch (e) {
      const c = (e as { code?: string }).code;
      setError(c === "NOT_FOUND" ? t("programme.codeWrong")
        : c === "CONFLICT_VERSION" ? t("programme.alreadyIn")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  async function leave(id: string) {
    setBusy(true); setError(""); setDone("");
    try { await leaveProgramme(id); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>{t("programme.title")}</h1>
        <p>{t("programme.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      <div className="grid">
        <Card title={t("programme.joinTitle")}>
          <label>{t("programme.codeLabel")}
            <input className="field" value={code} onChange={(e) => setCode(e.target.value)} placeholder="XXXXX-XXXXX" maxLength={14} />
          </label>
          <div style={{ marginTop: 8 }}><button className="btn" disabled={busy || code.trim().length < 10} onClick={() => void join()}>{t("programme.agree")}</button></div>
        </Card>
        <Card title={t("programme.yours", { count: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
            ? <div className="empty">{t("programme.none")}</div>
            : rows.map((p) => (
              <div className="appt" key={p.id}>
                <div className="info"><b>{p.employer}</b><small>{t("programme.joinedOn", { date: p.linked_at?.slice(0, 10) ?? "" })}</small></div>
                <button className="btn ghost" disabled={busy} onClick={() => void leave(p.id)}>{t("programme.leave")}</button>
              </div>
            ))}
        </Card>
      </div>
    </>
  );
}
