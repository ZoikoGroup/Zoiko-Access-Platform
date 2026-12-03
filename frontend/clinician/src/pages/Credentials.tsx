import { useCallback, useEffect, useState } from "react";
import { PRIVILEGE_STATE, QualificationForm, QualificationRow, type Privilege, type Qualification } from "@shared/Qualifications";
import { addQualification, getMyCredentials } from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";

/** The doctor's own qualifications and what the clinic lets them do. */
export function Credentials() {
  const [data, setData] = useState<{ qualifications: Qualification[]; privileges: Privilege[]; registration_in_force?: boolean; registration_expires_soon?: string | null } | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setData(await getMyCredentials()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("clin.cred.title")}</h1>
        <p>{t("clin.cred.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {data && data.registration_in_force === false && <div className="notice" role="status">{t("clin.cred.noRegistration")}</div>}
      {data?.registration_expires_soon && <div className="notice" role="status">{t("clin.cred.expiresSoon", { date: data.registration_expires_soon })}</div>}
      <div className="grid">
        <Card title={t("clin.cred.qualifications", { n: data?.qualifications.length ?? 0 })}>
          {data === null ? <div className="empty">{error ? t("clin.cred.couldNotLoad") : t("common.loading")}</div>
            : data.qualifications.length === 0 ? <div className="empty">{t("clin.cred.nothingWritten")}</div>
            : data.qualifications.map((q) => <QualificationRow key={q.id} q={q} />)}
          <QualificationForm onAdd={async (q) => { await addQualification(q); await load(); }} />
        </Card>
        <Card title={t("clin.cred.privileges")} sub={t("clin.cred.privilegesSub")}>
          {data === null ? <div className="empty">{error ? t("clin.cred.couldNotLoad") : t("common.loading")}</div>
            : data.privileges.length === 0 ? <div className="empty">{t("clin.cred.nothingRecorded")}</div>
            : data.privileges.map((p) => (
              <div key={p.id} className="appt"><div className="info">
                <b>{p.service_name} <Pill kind={PRIVILEGE_STATE[p.state].kind}>{t(PRIVILEGE_STATE[p.state].text)}</Pill></b>
                <small>{t("clin.cred.from", { date: p.valid_from })}{p.valid_until ? ` ${t("clin.cred.until", { date: p.valid_until })}` : ""}{p.note ? ` · ${p.note}` : ""}</small>
                {p.withdrawn_reason && <small>{t("clin.cred.withdrawn", { reason: p.withdrawn_reason })}</small>}
              </div></div>
            ))}
        </Card>
      </div>
    </>
  );
}
