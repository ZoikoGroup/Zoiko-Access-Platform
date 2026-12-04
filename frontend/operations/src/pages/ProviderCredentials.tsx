import { useCallback, useEffect, useState } from "react";
import { PRIVILEGE_STATE, QualificationForm, QualificationRow, type Privilege, type Qualification } from "@shared/Qualifications";
import { addProviderQualification, decideQualification, getProviderCredentials, grantPrivilege, withdrawPrivilege, type ProviderCredentialsData } from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";

const why = (e: unknown) => {
  const code = (e as { code?: string }).code;
  return code === "POLICY_DENIED" ? t("ops.pcred.notAllowed")
    : code === "CONFLICT_VERSION" ? t("ops.pcred.alreadySo")
    : code === "VALIDATION_FAILED" ? t("ops.pcred.checkTyped")
    : e instanceof Error ? e.message : t("common.didNotWork");
};

/** One text box and a button: checking, or withdrawing, always says why. */
function Say({ label, action, disabled, onSend }: { label: string; action: string; disabled: boolean; onSend: (text: string) => void }) {
  const [text, setText] = useState("");
  return (
    <form className="row" onSubmit={(e) => { e.preventDefault(); onSend(text); }}>
      <input aria-label={label} placeholder={label} value={text} maxLength={200} onChange={(e) => setText(e.target.value)} />
      <button className="btn ghost" type="submit" disabled={disabled || text.trim().length < 3}>{action}</button>
    </form>
  );
}

/** One doctor's qualifications and privileges, for the clinic. Only an administrator changes them. */
export function ProviderCredentials({ doctor, name, onClose }: { doctor: string; name: string; onClose: () => void }) {
  const [data, setData] = useState<ProviderCredentialsData | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [grant, setGrant] = useState({ service: "", valid_until: "", note: "" });
  const load = useCallback(async () => {
    try { setData(await getProviderCredentials(doctor)); }
    catch (e) { setError(why(e)); }
  }, [doctor]);
  useEffect(() => { setData(null); setError(""); void load(); }, [load]);
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) { setError(why(e)); }
    finally { setBusy(false); }
  }
  const can = !!data?.can_manage;
  return (
    <>
      <Card title={t("ops.pcred.title", { name })} sub={t("ops.pcred.sub")}
        action={<button className="btn ghost" onClick={onClose}>{t("ops.pcred.close")}</button>}>
        {error && <div className="error" role="alert">{error}</div>}
        {data === null ? <div className="empty">{error ? t("ops.pcred.couldNotLoad") : t("common.loading")}</div>
          : data.qualifications.length === 0 ? <div className="empty">{t("ops.pcred.nothingWritten")}</div>
          : data.qualifications.map((q: Qualification) => (
            <QualificationRow key={q.id} q={q}>
              {can && q.state === "recorded" && <Say label={t("ops.pcred.whatChecked", { title: q.title })} action={t("ops.pcred.recordCheck")} disabled={busy} onSend={(text) => void run(() => decideQualification(doctor, q.id, "verify", text))} />}
              {can && q.state !== "withdrawn" && <Say label={t("ops.pcred.whyWithdraw", { what: q.title })} action={t("ops.pcred.withdraw")} disabled={busy} onSend={(text) => void run(() => decideQualification(doctor, q.id, "withdraw", text))} />}
            </QualificationRow>
          ))}
        {can && <QualificationForm onAdd={async (q) => { await addProviderQualification(doctor, q); await load(); }} />}
      </Card>
      <Card title={t("ops.pcred.mayDo", { name })} sub={t("ops.pcred.mayDoSub")}>
        {data === null ? null : data.privileges.length === 0 ? <div className="empty">{t("ops.pcred.nothingRecorded")}</div>
          : data.privileges.map((p: Privilege) => (
            <div key={p.id} className="appt">
              <div className="info">
                <b>{p.service_name} <Pill kind={PRIVILEGE_STATE[p.state].kind}>{t(PRIVILEGE_STATE[p.state].text)}</Pill></b>
                <small>{t("ops.pcred.from", { date: p.valid_from })}{p.valid_until ? ` ${t("ops.pcred.until", { date: p.valid_until })}` : ""}{p.note ? ` · ${p.note}` : ""}</small>
                {p.withdrawn_reason && <small>{t("ops.pcred.withdrawn", { reason: p.withdrawn_reason })}</small>}
              </div>
              {can && p.state !== "withdrawn" && <Say label={t("ops.pcred.whyWithdraw", { what: p.service_name })} action={t("ops.pcred.withdraw")} disabled={busy} onSend={(text) => void run(() => withdrawPrivilege(doctor, p.id, text))} />}
            </div>
          ))}
        {can && data && (
          <form className="profile-form" style={{ marginTop: 16 }} onSubmit={(e) => { e.preventDefault(); void run(async () => { await grantPrivilege(doctor, grant); setGrant({ service: "", valid_until: "", note: "" }); }); }}>
            <label>{t("ops.pcred.service")}
              <select value={grant.service} onChange={(e) => setGrant({ ...grant, service: e.target.value })}>
                <option value="">{t("ops.pcred.chooseService")}</option>
                {data.services.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            </label>
            <label>{t("ops.pcred.untilOptional")}<input type="date" value={grant.valid_until} onChange={(e) => setGrant({ ...grant, valid_until: e.target.value })} /></label>
            <label>{t("ops.pcred.noteOptional")}<input value={grant.note} maxLength={200} onChange={(e) => setGrant({ ...grant, note: e.target.value })} /></label>
            <button className="btn" type="submit" disabled={busy || !grant.service}>{t("ops.pcred.allow")}</button>
          </form>
        )}
      </Card>
    </>
  );
}
